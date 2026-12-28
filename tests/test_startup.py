# -*- coding: utf-8 -*-
"""只测启动参数与单实例通信，不开窗口、不发系统事件、不写自启项。"""
import sys
from unittest.mock import Mock, call

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="只在 Windows 上跑")


@pytest.fixture()
def startup(monkeypatch):
    from glance import app

    monkeypatch.setattr(sys, "argv", ["Glance.exe"])
    monkeypatch.setattr(app, "App", Mock())
    monkeypatch.setattr(app, "migrate_old_data", Mock())
    monkeypatch.setattr(app, "log", Mock())
    monkeypatch.setattr(app.time, "sleep", Mock())
    win = Mock(QUIT_EVENT="quit", SHOW_EVENT="show")
    win.single_instance.return_value = True
    win.signal_event.return_value = True
    monkeypatch.setattr(app, "win32", win)
    return app


@pytest.mark.parametrize("args, show", [([], True), (["--background"], False)])
def test_startup_window(startup, args, show):
    sys.argv.extend(args)
    startup.main()
    startup.win32.single_instance.assert_called_once_with()
    startup.App.assert_called_once_with(show_lookup=show)
    startup.App.return_value.run.assert_called_once_with()


@pytest.mark.parametrize("frozen", [True, False])
def test_autostart_is_in_background(monkeypatch, frozen):
    from glance import autostart

    monkeypatch.setattr(autostart, "FROZEN", frozen)
    assert "--background" in autostart.command().split()


@pytest.mark.parametrize("flag", ["--restart", "--force"])
def test_restart_reacquires_mutex(startup, flag):
    sys.argv.append(flag)
    win = startup.win32
    win.single_instance.side_effect = [False, True]  # 旧实例还没退出
    startup.main()
    win.signal_event.assert_called_once_with(win.QUIT_EVENT)
    assert win.single_instance.call_count == 2
    startup.App.return_value.run.assert_called_once_with()


def test_background_launch_leaves_existing_window_alone(startup):
    sys.argv.append("--background")
    startup.win32.single_instance.return_value = False
    startup.main()
    startup.App.assert_not_called()
    startup.win32.signal_event.assert_not_called()


@pytest.mark.parametrize("results", [[True], [False, True]])
def test_second_launch_shows_existing_window(startup, results):
    win = startup.win32
    win.single_instance.return_value = False
    win.signal_event.side_effect = results
    startup.main()
    startup.App.assert_not_called()
    assert win.signal_event.call_args_list == [call(win.SHOW_EVENT)] * len(results)
    if len(results) > 1:
        startup.time.sleep.assert_called()
