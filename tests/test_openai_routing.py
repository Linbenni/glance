# -*- coding: utf-8 -*-
"""划词翻译的 OpenAI 路由。隔离本机密钥、网络和其他测试的缓存。"""
import threading
from unittest.mock import Mock

import pytest

from glance import openai_key, openai_translation, translate as tr


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(tr, "_SETTINGS", tr._SETTINGS.copy())
    monkeypatch.setattr(tr, "_CACHE", {})
    monkeypatch.setattr(tr, "_DOWN", {})
    monkeypatch.setattr(tr, "_LOCAL", threading.local())
    monkeypatch.setattr(tr, "_WARM", {"at": 0.0})
    monkeypatch.setattr(tr, "SOURCES", [("必应翻译", Mock(return_value="传统译文"))])
    monkeypatch.setattr(openai_key, "load_key", Mock(return_value="fake-key"))
    request = Mock()
    monkeypatch.setattr(openai_translation, "translate", request)
    tr.configure(openai_enabled=True)
    return request


@pytest.mark.parametrize("source, target, result", [
    ("Good morning.", "zh", "早上好。"),
    ("早上好。", "en", "Good morning."),
])
def test_openai_direction(client, source, target, result):
    client.return_value = result
    assert tr.translate(source) == result
    assert tr.last_source() == "OpenAI" and tr.last_status() == "ok"
    assert not tr.last_error()
    assert client.call_args.args == (source, target)
    assert client.call_args.kwargs["api_key"] == "fake-key"
    assert client.call_args.kwargs["model"] == openai_translation.DEFAULT_MODEL
    assert client.call_args.kwargs["timeout"] > 0


def test_switch_model_or_disable_invalidates_cache(client):
    client.side_effect = ["早安", "早上好"]
    assert tr.translate("Good morning") == "早安"
    assert tr.translate("Good morning") == "早安"
    client.assert_called_once()
    tr.configure(openai_enabled=True, openai_model="another-model")
    assert tr.translate("Good morning") == "早上好"
    assert client.call_args.kwargs["model"] == "another-model"
    tr.configure()
    assert tr.translate("Good morning") == "传统译文"
    assert tr.last_source() == "必应翻译"
    assert client.call_count == 2


def test_openai_failure_never_warms_or_uses_other_sources(client, monkeypatch):
    with monkeypatch.context() as patch:
        submit = Mock()
        patch.setattr(tr._POOL, "submit", submit)
        tr.warm()
        submit.assert_not_called()
    client.side_effect = [openai_translation.TranslationError("翻译超时"), "译文"]
    assert tr.translate("Private text") is None
    assert tr.last_status() == "failed" and tr.last_error() == "翻译超时"
    tr.SOURCES[0][1].assert_not_called()
    assert tr.translate("Private text") == "译文"
    assert not tr.last_error()


def test_key_read_failure_stops_before_request(client):
    openai_key.load_key.side_effect = openai_key.KeyStorageError("无法读取 OpenAI 密钥")
    assert tr.translate("Private text") is None
    assert tr.last_status() == "failed" and tr.last_error() == "无法读取 OpenAI 密钥"
    client.assert_not_called()
    tr.SOURCES[0][1].assert_not_called()


def test_offline_skips_key_and_all_translation_sources(client):
    tr.configure(online=False, openai_enabled=True)
    assert tr.translate("Private text") is None
    openai_key.load_key.assert_not_called()
    client.assert_not_called()
    tr.SOURCES[0][1].assert_not_called()
