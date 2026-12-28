# -*- coding: utf-8 -*-
"""只使用 pytest 临时目录和虚构字符串。"""
import sys
from pathlib import Path

import pytest

from glance import openai_key as store


@pytest.fixture
def key_file(tmp_path, monkeypatch):
    path = tmp_path / "本机测试" / "openai.key"
    monkeypatch.setattr(store, "_KEY_FILE", path)
    return path


def test_missing_key_and_empty_input(key_file):
    assert store.load_key() == ""
    store.clear_key()
    with pytest.raises(store.KeyStorageError):
        store.save_key("  ")
    assert not key_file.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows DPAPI")
def test_dpapi_round_trip_replace_and_clear(key_file):
    secret = "fictional-Glance-test-value-测试"
    store.save_key(" " + secret + " ")
    assert secret.encode() not in key_file.read_bytes()
    assert store.load_key() == secret
    store.save_key("second-test-value")
    assert store.load_key() == "second-test-value"
    assert list(key_file.parent.iterdir()) == [key_file]
    store.clear_key()
    assert not key_file.exists()
    assert store.load_key() == ""


@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows DPAPI")
def test_invalid_file_never_read_as_plaintext(key_file):
    key_file.parent.mkdir()
    key_file.write_bytes(b"not-a-valid-blob")
    with pytest.raises(store.KeyStorageError) as err:
        store.load_key()
    assert "not-a-valid-blob" not in str(err.value)


def test_write_failure_preserves_previous_file(key_file, monkeypatch):
    key_file.parent.mkdir()
    key_file.write_bytes(b"previous-blob")
    monkeypatch.setattr(store, "_dpapi", lambda data, protect: b"new-blob")

    def fail_replace(self, target):
        assert self.read_bytes() == b"new-blob"
        raise OSError("test-failure")

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(store.KeyStorageError) as err:
        store.save_key("fictional-key")
    assert "test-failure" not in str(err.value) and "fictional-key" not in str(err.value)
    assert list(key_file.parent.iterdir()) == [key_file]
    assert key_file.read_bytes() == b"previous-blob"


def test_no_plaintext_fallback(key_file, monkeypatch):
    monkeypatch.setattr(store.sys, "platform", "unsupported")
    with pytest.raises(store.KeyStorageError):
        store.save_key("fictional-key")
    assert not key_file.exists()
