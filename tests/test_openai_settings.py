# -*- coding: utf-8 -*-
"""从设置页接口验证 OpenAI 配置。只用临时文件和模拟翻译，不启动主程序。"""
import sys
import threading
from unittest.mock import ANY, Mock

import pytest

from glance import openai_key, openai_translation, translate
from glance.config import Config

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="只在 Windows 上跑")
KEY = "sk-proj-fictional-test-only"
MODEL = "gpt-test-model"


@pytest.fixture
def settings(tmp_path, monkeypatch):
    from glance import api, app

    monkeypatch.setattr(app, "DATA", tmp_path)
    monkeypatch.setattr(openai_key, "_KEY_FILE", tmp_path / "openai.key")
    monkeypatch.setattr(openai_translation, "translate", Mock(return_value="早上好。"))
    monkeypatch.setattr(translate, "configure", Mock())
    monkeypatch.setattr(app, "autostart", Mock(enabled=Mock(return_value=False)))
    monkeypatch.setattr(app, "log", Mock())
    monkeypatch.setattr(api, "log", Mock())
    instance = app.App.__new__(app.App)
    instance.cfg = Config(tmp_path / "config.json")
    instance._settings_lock = threading.Lock()
    instance.engine = instance.capture = instance.hotkeys = instance.tray = None
    instance.engine_ready = threading.Event()
    instance.ecdict_state = {}
    instance.wm = Mock()
    return api.SettingsApi(instance)


def test_connection_only_sends_sample_without_saving(settings):
    cfg = settings._app.cfg
    before = cfg.path.read_bytes()
    result = settings.openai_settings("test", KEY, MODEL)
    assert result["ok"] and "早上好" in result["message"]
    openai_translation.translate.assert_called_once_with("Good morning.", "zh", api_key=KEY, model=MODEL,
                                                       options=openai_translation.Options(), on_delta=ANY)
    translate.configure.assert_not_called()
    assert cfg.path.read_bytes() == before
    assert not settings.get_settings()["openai_enabled"]
    assert not openai_key.has_key()


def test_enable_reuse_disable_and_clear(settings):
    result = settings.openai_settings("enable", KEY, MODEL)
    state = settings.get_settings()
    assert result["ok"] and result["settings"] == state
    assert state["openai_enabled"] and state["openai_key_saved"]
    assert state["openai_model"] == MODEL
    path = settings._app.cfg.path
    assert Config(path)["openai_enabled"]
    assert KEY not in repr(result) and KEY not in path.read_text(encoding="utf-8")
    assert openai_key.load_key() == KEY
    openai_translation.translate.assert_not_called()

    disabled = settings.openai_settings("disable", "", "")["settings"]
    assert not disabled["openai_enabled"] and disabled["openai_key_saved"]
    assert not translate.configure.call_args.kwargs["openai_enabled"]
    updated = settings.openai_settings("enable", "  ", "gpt-other")["settings"]
    assert updated["openai_enabled"] and updated["openai_model"] == "gpt-other"
    assert settings.openai_settings("test", "", "gpt-other")["ok"]
    assert openai_translation.translate.call_args.kwargs["api_key"] == KEY

    cleared = settings.openai_settings("clear", "", "")["settings"]
    assert not cleared["openai_enabled"] and not cleared["openai_key_saved"]
    assert not openai_key.has_key()
    assert not settings.openai_settings("enable", "", MODEL)["ok"]


def test_online_switch_reconfigures_and_blocks_requests(settings):
    assert settings.openai_settings("enable", KEY, MODEL)["ok"]
    for online in (False, True):
        result = settings.save_settings({"online_translate": online})
        assert result["ok"] and result["settings"]["online_translate"] is online
        translate.configure.assert_called_with("", "", online=online, openai_enabled=True, openai_model=MODEL,
                                               openai_options=result["settings"]["openai_options"])
        if not online:
            for action in ("test", "enable"):
                assert not settings.openai_settings(action, "", MODEL)["ok"]
            openai_translation.translate.assert_not_called()
    assert settings.openai_settings("test", "", MODEL)["ok"]


def test_key_in_model_field_is_rejected(settings):
    result = settings.openai_settings("enable", KEY, KEY)
    assert not result["ok"] and KEY not in result["error"]
    settings.save_settings({"openai_model": KEY, "openai_key": KEY, "openai_enabled": True})
    assert not settings.get_settings()["openai_enabled"]
    assert KEY not in repr(settings.get_settings())
    assert KEY not in settings._app.cfg.path.read_text(encoding="utf-8")
    assert not openai_key.has_key()


def test_failed_key_save_rolls_back_config(settings, monkeypatch):
    cfg = settings._app.cfg
    before = dict(cfg)
    failure = openai_key.KeyStorageError("无法保存密钥")
    monkeypatch.setattr(openai_key, "save_key", Mock(side_effect=failure))
    result = settings.openai_settings("enable", KEY, MODEL)
    assert result == {"ok": False, "error": str(failure)}
    assert cfg == Config(cfg.path) == before
    translate.configure.assert_not_called()


def test_unexpected_connection_error_hides_key(settings):
    openai_translation.translate.side_effect = RuntimeError(KEY)
    result = settings.openai_settings("test", KEY, MODEL)
    assert not result["ok"] and KEY not in result["error"]
    assert not openai_key.has_key()


def test_settings_window_flow(settings, tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    from glance.paths import UI_DIR
    from glance.server import ResourceServer

    server = ResourceServer(UI_DIR, tmp_path, lambda: None)
    try:
        with playwright.sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page(viewport={"width": 746, "height": 660})
            page.set_default_timeout(5000)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            for name in ("get_settings", "save_settings", "openai_settings"):
                page.expose_function(name, getattr(settings, name))
            page.add_init_script("""window.pywebview = {api: {
                ready: async () => ({}), get_settings: () => window.get_settings(),
                save_settings: x => window.save_settings(x),
                openai_settings: (...args) => window.openai_settings(...args)
            }}""")
            page.goto(server.page("settings"))
            page.click('[data-s="voice"]')
            expect = playwright.expect
            expect(page.locator("#aiModel")).to_have_value(openai_translation.DEFAULT_MODEL)
            expect(page.locator("#aiBase")).to_have_value(openai_translation.DEFAULT_BASE)
            expect(page.locator("#aiStream")).to_be_checked()
            expect(page.locator("#aiReason")).to_have_value("auto")
            expect(page.locator("#aiKey")).to_have_attribute("type", "password")
            page.screenshot(path=tmp_path / "settings.png")
            page.click("#aiTest")
            expect(page.locator("#aiFeedback")).to_contain_text("请先填写")
            openai_translation.translate.assert_not_called()
            page.fill("#aiKey", KEY)
            page.fill("#aiModel", MODEL)
            page.click("#aiTest")
            expect(page.locator("#aiFeedback")).to_contain_text("早上好")
            assert not openai_key.has_key()
            page.click("#aiSave")
            expect(page.locator("#aiState")).to_have_text("已启用")
            expect(page.locator("#aiKey")).to_have_value("")
            assert openai_key.load_key() == KEY
            page.reload()
            page.click('[data-s="voice"]')
            expect(page.locator("#aiModel")).to_have_value(MODEL)
            expect(page.locator("#aiKey")).to_have_value("")
            page.select_option("#aiProfile", "")
            page.fill("#aiBase", "https://translator.example.invalid/v1")
            expect(page.locator("#aiClear")).to_be_hidden()
            page.click("#aiTest")
            expect(page.locator("#aiFeedback")).to_contain_text("请先填写")
            page.fill("#aiKey", "dummy-key-one")
            page.fill("#aiBase", "https://second.example.invalid/v1")
            expect(page.locator("#aiKey")).to_have_value("")
            page.fill("#aiKey", "dummy-key-two")
            page.fill("#aiModel", "vendor/translate:free")
            page.select_option("#aiReason", "default")
            page.uncheck("#aiStream")
            page.click("#aiSave")
            expect(page.locator("#onlineHint")).to_contain_text("second.example.invalid")
            page.select_option("#aiProfile", openai_translation.DEFAULT_BASE)
            expect(page.locator("#aiStream")).to_be_checked()
            expect(page.locator("#aiModel")).to_have_value(MODEL)
            page.click("#aiSave")
            expect(page.locator("#onlineHint")).to_contain_text("OpenAI")
            page.set_viewport_size({"width": 470, "height": 330})
            page.emulate_media(color_scheme="dark")
            page.locator("#ai").screenshot(path=tmp_path / "narrow.png")
            assert page.locator("#main").evaluate("el => el.scrollWidth <= el.clientWidth")
            page.click('[data-key="online_translate"] + span')
            expect(page.locator("#aiTest")).to_be_disabled()
            expect(page.locator("#aiSave")).to_be_disabled()
            page.click("#aiDisable")
            expect(page.locator("#baidu")).to_be_visible()
            page.on("dialog", lambda dialog: dialog.accept())
            page.click("#aiClear")
            expect(page.locator("#aiClear")).to_be_hidden()
            assert not openai_key.has_key() and not errors
            browser.close()
    finally:
        server.close()


def test_keys_are_bound_to_the_full_normalized_base(settings):
    custom = "https://compatible.invalid/tenant/v1"
    test_key = "test-only-tenant-key"
    assert settings.openai_settings("enable", KEY, MODEL)["ok"]
    assert not settings.openai_settings("test", "", MODEL, {"base_url": custom})["ok"]
    openai_translation.translate.assert_not_called()
    options = {"base_url": custom + "/chat/completions", "reasoning": "default", "stream": False}
    assert settings.openai_settings("enable", test_key, "group/model:v1", options)["ok"]
    assert openai_key.load_key(custom + "/") == test_key
    assert openai_key.load_key(custom + "2") == ""
    assert openai_key.load_key() == KEY
    assert settings.openai_settings("test", "", "group/model:v1", options)["ok"]
    assert openai_translation.translate.call_args.kwargs["api_key"] == test_key
    cfg = Config(settings._app.cfg.path)
    assert cfg["openai_options"]["base_url"] == custom
    assert cfg["openai_options"]["protocol"] == "chat"
    assert not cfg["openai_options"]["stream"]
    for k in (KEY, test_key):
        assert k not in repr(cfg) and k not in repr(settings.get_settings())
    assert settings.openai_settings("clear", "", "", {"base_url": openai_translation.DEFAULT_BASE})["ok"]
    assert not openai_key.has_key()
    assert settings.get_settings()["openai_enabled"]
    assert openai_key.load_key(custom) == test_key
    assert settings.openai_settings("clear", "", "", options)["ok"]
    assert not openai_key.has_key(custom)
    assert not settings.get_settings()["openai_enabled"]
