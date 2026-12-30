"""Unit tests for fork hardening, runtime log bug fixes, and CI release resilience."""

from __future__ import annotations

import importlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import pywintypes
import yaml

from module.automation.automation import Automation
from module.automation.input_handlers.input import BackgroundInput, WindowMoveInput
from utils.image_utils import ImageUtils
from utils.path_manager import path_manager

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_invalid_hwnd_error(func_name: str = "SetLayeredWindowAttributes") -> pywintypes.error:
    return pywintypes.error(1400, func_name, "无效的窗口句柄。")


def test_handle_invalid_hwnd_1400_recovers_gracefully_without_crashing(monkeypatch) -> None:
    screen_mod = importlib.import_module("module.game_and_screen.screen")
    h = screen_mod.Handle()
    monkeypatch.setattr(screen_mod.cfg.config, "background_click", True)
    monkeypatch.setattr(screen_mod.win32gui, "IsWindow", lambda _hwnd: True)
    monkeypatch.setattr(screen_mod.win32gui, "GetWindowLong", lambda _h, _i: 0)
    monkeypatch.setattr(screen_mod.win32gui, "SetWindowLong", lambda _h, _i, _v: 0)
    monkeypatch.setattr(screen_mod.win32gui, "GetWindowRect", lambda _h: (100, 100, 1000, 600))
    monkeypatch.setattr(screen_mod.win32gui, "IsIconic", lambda _h: False)
    monkeypatch.setattr(
        screen_mod.Handle,
        "monitor_info",
        property(lambda _s: {"Monitor": (0, 0, 1920, 1080), "Work": (0, 0, 1920, 1040)}),
    )

    # 1. Production crash site: SetLayeredWindowAttributes raising error 1400 mid-stealth
    h._hwnd = 8519942
    monkeypatch.setattr(
        screen_mod.win32gui,
        "SetLayeredWindowAttributes",
        MagicMock(side_effect=_make_invalid_hwnd_error("SetLayeredWindowAttributes")),
    )
    h.set_stealth_background(True)
    assert h._hwnd == 0
    assert h.isStealthBackground is False
    assert h.isOffscreenParked is False

    # 2. park_offscreen raising error 1400
    h._hwnd = 8519942
    monkeypatch.setattr(
        screen_mod.win32gui,
        "SetWindowPos",
        MagicMock(side_effect=_make_invalid_hwnd_error("SetWindowPos")),
    )
    assert h.park_offscreen() is None
    assert h._hwnd == 0

    # 3. ensure_window_visible_on_screen raising error 1400
    h._hwnd = 8519942
    h._is_offscreen_parked = True
    h.ensure_window_visible_on_screen()
    assert h._hwnd == 0
    assert h.isOffscreenParked is False

    # 4. set_window_transparent raising error 1400
    h._hwnd = 8519942
    h.set_window_transparent(True)
    assert h._hwnd == 0
    assert h.isTransparent is False

    # 5. set_window_pos raising error 1400
    h._hwnd = 8519942
    h.set_window_pos(10, 20)
    assert h._hwnd == 0

    # 6. restore raising error 1400
    h._hwnd = 8519942
    monkeypatch.setattr(
        screen_mod.win32gui,
        "ShowWindow",
        MagicMock(side_effect=_make_invalid_hwnd_error("ShowWindow")),
    )
    h.restore()
    assert h._hwnd == 0

    # 7. isMinimized raising error 1400
    h._hwnd = 8519942
    monkeypatch.setattr(
        screen_mod.win32gui,
        "IsIconic",
        MagicMock(side_effect=_make_invalid_hwnd_error("IsIconic")),
    )
    assert h.isMinimized is False
    assert h._hwnd == 0

    # 8. Non-1400 errors (e.g. Access Denied = 5) must NOT be silently swallowed.
    h._hwnd = 8519942
    monkeypatch.setattr(screen_mod.win32gui, "IsIconic", lambda _h: False)
    monkeypatch.setattr(
        screen_mod.win32gui,
        "SetLayeredWindowAttributes",
        MagicMock(side_effect=pywintypes.error(5, "SetLayeredWindowAttributes", "拒绝访问。")),
    )
    with pytest.raises(pywintypes.error):
        h.set_stealth_background(True)


def test_handle_set_stealth_false_and_reset_win_clear_bypass_and_handle_zero_hwnd(monkeypatch) -> None:
    screen_mod = importlib.import_module("module.game_and_screen.screen")
    h = screen_mod.Handle()
    h._hwnd = 12345
    h._stealth_background = True
    h._is_offscreen_parked = True
    h._unattended_foreground_bypass = True

    monkeypatch.setattr(screen_mod.win32gui, "IsWindow", lambda _hwnd: True)
    monkeypatch.setattr(screen_mod.win32gui, "GetWindowLong", lambda _h, _i: 0)
    monkeypatch.setattr(screen_mod.win32gui, "SetWindowLong", lambda _h, _i, _v: 0)
    monkeypatch.setattr(screen_mod.win32gui, "SetWindowPos", MagicMock())
    monkeypatch.setattr(h, "ensure_window_visible_on_screen", MagicMock())

    h.set_stealth_background(False)
    assert h.unattended_foreground_bypass is False
    assert h.isStealthBackground is False
    assert h.isOffscreenParked is False

    # Screen.reset_win when hwnd == 0 must skip Win32 calls and return False cleanly.
    screen_mod.Screen._instances.pop(screen_mod.Screen, None)
    scr = screen_mod.Screen("LimbusCompany", MagicMock())
    scr.handle._hwnd = 0
    scr.handle._stealth_background = True
    scr.handle._unattended_foreground_bypass = True
    monkeypatch.setattr(scr.handle, "init_handle", lambda *_a, **_kw: 0)
    set_pos_mock = MagicMock()
    monkeypatch.setattr(screen_mod.win32gui, "SetWindowPos", set_pos_mock)

    assert scr.reset_win(activate=False) is False
    assert scr.handle.isStealthBackground is False
    assert scr.handle.unattended_foreground_bypass is False
    set_pos_mock.assert_not_called()
    screen_mod.Screen._instances.pop(screen_mod.Screen, None)


def test_handle_send_to_background_returns_false_when_window_closes_during_minimize(monkeypatch) -> None:
    screen_mod = importlib.import_module("module.game_and_screen.screen")
    h = screen_mod.Handle()
    state = {"hwnd": 12345, "active": True}

    monkeypatch.setattr(screen_mod.cfg.config, "background_click", True)
    monkeypatch.setattr(screen_mod, "sleep", lambda _s: None)
    monkeypatch.setattr(screen_mod.Handle, "hwnd", property(lambda _self: state["hwnd"]))
    monkeypatch.setattr(screen_mod.Handle, "isActive", property(lambda _self: state["hwnd"] != 0 and state["active"]))
    monkeypatch.setattr(h, "_find_focus_targets", lambda _exclude: [])
    monkeypatch.setattr(h, "set_stealth_background", MagicMock())
    monkeypatch.setattr(h, "park_offscreen", MagicMock())
    restore_mock = MagicMock()
    monkeypatch.setattr(h, "restore", restore_mock)

    def fake_show(_hwnd, _cmd):
        state["hwnd"] = 0
        state["active"] = False

    monkeypatch.setattr(screen_mod.win32gui, "ShowWindow", fake_show)

    assert h.send_to_background() is False
    restore_mock.assert_not_called()


def test_handle_init_handle_log_on_miss_suppresses_error_spam(monkeypatch) -> None:
    screen_mod = importlib.import_module("module.game_and_screen.screen")
    h = screen_mod.Handle()
    errors: list[str] = []
    monkeypatch.setattr(screen_mod.win32gui, "FindWindow", lambda _c, _t: 0)
    monkeypatch.setattr(screen_mod.win32gui, "EnumWindows", lambda _cb, _extra: None)
    monkeypatch.setattr(screen_mod.log, "error", lambda msg, **_kw: errors.append(str(msg)))

    assert h.init_handle("LimbusCompany", log_on_miss=False) == 0
    assert errors == []

    assert h.init_handle("LimbusCompany", log_on_miss=True) == 0
    assert len(errors) == 1

    # Screen.init_handle polling should log ERROR at most once (at the end on failure).
    errors.clear()
    screen_mod.Screen._instances.pop(screen_mod.Screen, None)
    fake_game = SimpleNamespace(check_game_alive=lambda: True, start_game=MagicMock())
    scr = screen_mod.Screen("LimbusCompany", fake_game)
    monkeypatch.setattr(screen_mod, "sleep", lambda _s: None)
    monkeypatch.setattr(scr.handle, "init_handle", lambda title="LimbusCompany", *, log_on_miss=True: (
        errors.append("unexpected") if log_on_miss else None
    ) or 0)
    assert scr.init_handle() is False
    assert errors == ["未能获取到游戏窗口: LimbusCompany"]
    screen_mod.Screen._instances.pop(screen_mod.Screen, None)


def test_screen_set_win_stops_cleanly_when_window_vanishes(monkeypatch) -> None:
    screen_mod = importlib.import_module("module.game_and_screen.screen")
    screen_mod.Screen._instances.pop(screen_mod.Screen, None)
    scr = screen_mod.Screen("LimbusCompany", MagicMock())
    monkeypatch.setattr(screen_mod.cfg, "set_windows", False)
    monkeypatch.setattr(screen_mod.cfg, "background_click", True)
    monkeypatch.setattr(screen_mod, "sleep", lambda _s: None)
    monkeypatch.setattr(scr.handle, "init_handle", lambda *_a, **_kw: 0)
    scr.handle._hwnd = 0

    scr.set_win()  # Must return cleanly without spinning infinitely.
    screen_mod.Screen._instances.pop(screen_mod.Screen, None)


def test_window_move_get_user_idle_seconds_handles_tick_skew_and_wraparound(monkeypatch) -> None:
    input_mod = importlib.import_module("module.automation.input_handlers.input")
    inp = WindowMoveInput()
    inp._synthetic_input_state = None
    call_order: list[str] = []

    def fake_last():
        call_order.append("last")
        return 50015

    def fake_tick():
        call_order.append("tick")
        return 50000

    monkeypatch.setattr(input_mod.win32api, "GetLastInputInfo", fake_last)
    monkeypatch.setattr(input_mod.win32api, "GetTickCount", fake_tick)

    # Skew where last > tick must clamp to 0.0 instead of wrapping to ~49.7 days!
    assert inp._get_user_idle_seconds() == 0.0
    assert call_order == ["last", "tick"]

    # Normal 32-bit wraparound across 0xFFFFFFFF -> 0x00000000 works accurately.
    monkeypatch.setattr(input_mod.win32api, "GetLastInputInfo", lambda: 0xFFFFFF00)
    monkeypatch.setattr(input_mod.win32api, "GetTickCount", lambda: 0x00000100)
    assert inp._get_user_idle_seconds() == pytest.approx(0.512)


def test_window_move_aborts_cleanly_when_hwnd_vanishes_during_wait_or_input(monkeypatch) -> None:
    input_mod = importlib.import_module("module.automation.input_handlers.input")
    inp = WindowMoveInput()
    inp.use_post_message = True
    inp.is_pause = False
    inp._unattended_mode = False
    inp._unattended_fg_bypass = False
    inp._auto_launch_grace_until = 0.0

    state = {"hwnd": 999, "active": True}

    class FakeHandle:
        isStealthBackground = False
        isOffscreenParked = False
        isMinimized = False
        set_stealth_background = MagicMock()
        sync_user_resting_pos = MagicMock()
        park_offscreen = MagicMock()
        width = MagicMock(return_value=1920)
        height = MagicMock(return_value=1080)

        @property
        def hwnd(self) -> int:
            return state["hwnd"]

        @property
        def isActive(self) -> bool:
            return state["hwnd"] != 0 and state["active"]

        @staticmethod
        def is_user_dragging_window() -> bool:
            return False

    fake_handle = FakeHandle()
    info_logs: list[str] = []
    monkeypatch.setattr(input_mod.screen, "handle", fake_handle)
    monkeypatch.setattr(input_mod.log, "info", info_logs.append)
    monkeypatch.setattr(inp, "set_active", MagicMock())
    monkeypatch.setattr(inp, "mouse_down", MagicMock())
    monkeypatch.setattr(inp, "mouse_up", MagicMock())
    monkeypatch.setattr(inp, "wait_pause", MagicMock())

    def close_game_on_sleep(_s):
        state["hwnd"] = 0
        state["active"] = False

    monkeypatch.setattr(input_mod, "sleep", close_game_on_sleep)

    # Game closes while paused in foreground -> mouse_click must abort immediately and NOT claim return to background.
    assert inp.mouse_click(100, 100) is False
    inp.set_active.assert_not_called()
    inp.mouse_down.assert_not_called()
    inp.mouse_up.assert_not_called()
    assert not any("自动恢复无抢鼠标后台挂机" in m for m in info_logs)

    # mouse_drag / mouse_drag_down / mouse_scroll / key_press / mouse_to_blank all no-op when hwnd == 0.
    inp.mouse_drag(10, 10, dx=50, dy=50)
    inp.mouse_drag_down(10, 10)
    inp.mouse_swipe_for_scroll(10, 10, dy=-100)
    inp.mouse_drag_link([(10, 10), (50, 50)])
    assert inp.mouse_scroll(-3) is False
    inp.key_press("p")
    inp.mouse_to_blank()
    inp.set_active.assert_not_called()

    # Low-level Send/PostMessage with pywintypes.error(1400) must not crash.
    state["hwnd"] = 555
    state["active"] = False
    monkeypatch.setattr(
        input_mod.win32api,
        "PostMessage",
        MagicMock(side_effect=_make_invalid_hwnd_error("PostMessage")),
    )
    inp._send_mouse_move(10, 10)
    inp.mouse_down(10, 10)
    inp.mouse_up(10, 10)
    inp.key_down("p")
    inp.key_up("p")

    # mouse_scroll must re-fetch hwnd after _wait_until_background instead of using a stale pre-wait handle.
    state["hwnd"] = 111
    state["active"] = True
    posted_hwnds: list[int] = []
    monkeypatch.setattr(
        input_mod.win32api,
        "PostMessage",
        lambda hwnd, *_a: posted_hwnds.append(hwnd),
    )
    monkeypatch.setattr(inp, "_set_window_pos", MagicMock())
    monkeypatch.setattr(inp, "_send_mouse_move", MagicMock())
    monkeypatch.setattr(inp, "_hold_aligned", lambda *_a, **_kw: True)
    monkeypatch.setattr(inp, "get_mouse_position", lambda: (500, 500))

    def replace_hwnd_on_wait(_s):
        state["hwnd"] = 222
        state["active"] = False

    monkeypatch.setattr(input_mod, "sleep", replace_hwnd_on_wait)
    assert inp.mouse_scroll(-3) is True
    assert posted_hwnds == [222]


def test_window_move_drag_releases_mouse_up_on_active_abort(monkeypatch) -> None:
    input_mod = importlib.import_module("module.automation.input_handlers.input")
    inp = WindowMoveInput()
    inp.use_post_message = True
    inp.is_pause = False
    inp._unattended_mode = False
    inp._unattended_fg_bypass = False
    inp._auto_launch_grace_until = 0.0

    state = {"active": False}

    class FakeHandle:
        hwnd = 777
        isMinimized = False
        isStealthBackground = True
        isOffscreenParked = False
        set_stealth_background = MagicMock()
        park_offscreen = MagicMock()
        sync_user_resting_pos = MagicMock()

        @property
        def isActive(self) -> bool:
            return state["active"]

        @staticmethod
        def is_user_dragging_window() -> bool:
            return False

    monkeypatch.setattr(input_mod.screen, "handle", FakeHandle())
    monkeypatch.setattr(input_mod, "sleep", lambda _s: None)
    monkeypatch.setattr(inp, "set_active", MagicMock())
    monkeypatch.setattr(inp, "_set_window_pos", MagicMock())
    monkeypatch.setattr(inp, "_send_mouse_move", MagicMock())
    monkeypatch.setattr(inp, "_hold_aligned", lambda *_a, **_kw: True)

    events: list[str] = []
    monkeypatch.setattr(inp, "mouse_down", MagicMock(side_effect=lambda *_a: events.append("down")))
    monkeypatch.setattr(inp, "mouse_up", MagicMock(side_effect=lambda *_a: events.append("up")))

    def fail_mid_drag(*_a, **_kw):
        raise RuntimeError("mid-drag error")

    monkeypatch.setattr(inp, "_window_move_between", fail_mid_drag)

    with pytest.raises(RuntimeError, match="mid-drag error"):
        inp.mouse_drag(100, 100, drag_time=0.2, dx=50, dy=0)

    assert events == ["down", "up"]


def test_window_move_manual_pause_prevents_unattended_demote_and_clears_parked(monkeypatch) -> None:
    input_mod = importlib.import_module("module.automation.input_handlers.input")
    inp = WindowMoveInput()
    inp.is_pause = False
    inp._unattended_mode = True
    inp._unattended_fg_bypass = True

    fake_handle = SimpleNamespace(
        hwnd=999,
        isActive=True,
        isStealthBackground=False,
        isOffscreenParked=True,
        isMinimized=False,
        set_stealth_background=MagicMock(),
        set_unattended_foreground_bypass=MagicMock(),
        is_user_dragging_window=lambda: False,
    )
    monkeypatch.setattr(input_mod.screen, "handle", fake_handle)
    monkeypatch.setattr(inp, "_get_user_idle_seconds", lambda: 120.0)

    try:
        # Pause must clear stealth even when only isOffscreenParked was True.
        inp.set_pause()
        assert inp.is_pause is True
        fake_handle.set_stealth_background.assert_called_once_with(False)
        fake_handle.set_unattended_foreground_bypass.assert_called_with(False)

        # While manually paused, unattended auto-background retry must NOT trigger.
        assert inp._should_retry_auto_background(pause_started_at=0.0) is False
    finally:
        inp.is_pause = False
        inp.set_unattended_mode(False)


def test_automation_preserves_unattended_mode_across_init_input(monkeypatch) -> None:
    auto_mod = importlib.import_module("module.automation.automation")
    auto_inst = Automation.__new__(Automation)
    auto_inst.windows_title = "LimbusCompany"
    auto_inst.input_handler = None
    auto_inst._unattended_mode = False

    monkeypatch.setattr(auto_mod.cfg, "simulator", False)
    monkeypatch.setattr(auto_mod.cfg, "win_input_type", "background")
    auto_inst.init_input()
    assert isinstance(auto_inst.input_handler, BackgroundInput)

    # Set unattended mode BEFORE switching input handler to window_move.
    auto_inst.set_unattended_mode(True)
    monkeypatch.setattr(auto_mod.cfg, "win_input_type", "window_move")
    auto_inst.init_input()
    assert isinstance(auto_inst.input_handler, WindowMoveInput)
    assert auto_inst.input_handler._unattended_mode is True

    auto_inst.set_unattended_mode(False)
    assert auto_inst.input_handler._unattended_mode is False


def test_resource_sync_coordinator_skips_upstream_sync_on_fork(monkeypatch) -> None:
    from PySide6.QtWidgets import QApplication, QLabel, QWidget

    import app.resource_sync_coordinator as rsc_mod
    from app.workers.update import UpdateStatus

    QApplication.instance() or QApplication([])
    continued = {"count": 0}
    win = QWidget()
    lbl = QLabel()
    coord = rsc_mod.ResourceSyncCoordinator(
        window=win,
        status_label=lbl,
        startup_argv=["AALC.exe"],
        continue_startup=lambda: continued.__setitem__("count", continued["count"] + 1),
        set_progress=lambda _v: None,
        has_running_script=lambda: False,
    )
    infobar_mock = MagicMock()
    monkeypatch.setattr(coord, "_show_resource_sync_infobar", infobar_mock)

    fake_thread = SimpleNamespace(is_prerelease=False, is_current_version_latest=True, new_version="V1.6.2.15")

    # On fork (DEFAULT_REPO_OWNER != KIYI671), upstream resource sync is skipped.
    monkeypatch.setattr(rsc_mod, "DEFAULT_REPO_OWNER", "nkhk02-IvanNg")
    assert coord._is_resource_sync_version_ready(UpdateStatus.SUCCESS, fake_thread, notify_user=False) is False
    infobar_mock.assert_not_called()

    # Manual trigger informs the user via InfoBar.
    assert coord._is_resource_sync_version_ready(UpdateStatus.SUCCESS, fake_thread, notify_user=True) is False
    infobar_mock.assert_called_once()

    # Startup gate still continues startup sequence immediately without querying upstream manifest.
    worker_start_mock = MagicMock()
    monkeypatch.setattr(coord, "_start_resource_sync_worker", worker_start_mock)
    coord._on_resource_sync_gate_check_finished(
        UpdateStatus.SUCCESS,
        fake_thread,
        trigger="startup",
        notify_user_when_blocked=False,
    )
    worker_start_mock.assert_not_called()
    assert continued["count"] == 1

    # Upstream owner preserves normal version-ready behavior.
    monkeypatch.setattr(rsc_mod, "DEFAULT_REPO_OWNER", "KIYI671")
    assert coord._is_resource_sync_version_ready(UpdateStatus.SUCCESS, fake_thread, notify_user=False) is True


def test_get_pass_prize_optional_templates_avoid_missing_error_in_en_mode(monkeypatch) -> None:
    import tasks.daily.get_prize as gp_mod

    # conftest runs tests in a temp dir without assets/images; chdir read-only to repo root.
    monkeypatch.chdir(REPO_ROOT)
    ImageUtils.clear_path_cache()
    path_manager.initialize_paths(reset_eliminations=True)
    path_manager.set_language("en")

    fake_auto = SimpleNamespace(
        find_element=MagicMock(return_value=None),
        click_element=MagicMock(return_value=False),
    )
    monkeypatch.setattr(gp_mod, "auto", fake_auto)

    try:
        # pass/daily2_assets.png only exists under default/zh_cn, so EN mode skips it cleanly.
        assert gp_mod._find_optional_template("pass/daily2_assets.png") is None
        assert gp_mod._click_optional_template("pass/weekly2_assets.png") is False
        fake_auto.find_element.assert_not_called()
        fake_auto.click_element.assert_not_called()

        # In zh_cn mode, pass/daily2_assets.png exists and is queried normally.
        ImageUtils.clear_path_cache()
        path_manager.initialize_paths(reset_eliminations=True)
        path_manager.set_language("zh_cn")
        gp_mod._find_optional_template("pass/daily2_assets.png")
        gp_mod._click_optional_template("pass/weekly2_assets.png")
        fake_auto.find_element.assert_called_once_with("pass/daily2_assets.png")
        fake_auto.click_element.assert_called_once_with("pass/weekly2_assets.png")
    finally:
        ImageUtils.clear_path_cache()
        path_manager.initialize_paths(reset_eliminations=True)


def test_game_preview_throttles_missing_hwnd_without_error_spam(monkeypatch) -> None:
    from PySide6.QtWidgets import QApplication

    import app.widget.game_preview as gp_mod

    QApplication.instance() or QApplication([])
    preview = gp_mod.GamePreviewWindow()
    clock = {"now": 10.0}
    probe_calls: list[tuple[str, bool]] = []

    fake_handle = SimpleNamespace(
        _hwnd=0,
        init_handle=lambda title="LimbusCompany", *, log_on_miss=True: (
            probe_calls.append((title, log_on_miss)) or 0
        ),
    )
    monkeypatch.setattr(gp_mod.screen, "handle", fake_handle)
    monkeypatch.setattr(gp_mod, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(gp_mod.win32gui, "IsWindow", lambda _h: False)

    # 5 rapid ticks within 0.4s should probe at most ONCE with log_on_miss=False.
    for _ in range(5):
        preview._refresh_frame()
        clock["now"] += 0.08
    assert len(probe_calls) == 1
    assert probe_calls[0][1] is False

    # After 1.0s elapses, next tick probes again.
    clock["now"] += 1.0
    preview._refresh_frame()
    assert len(probe_calls) == 2
    preview.close()


def test_script_task_restores_stealth_window_even_without_reduce_miscontact(monkeypatch) -> None:
    import tasks.base.script_task_scheme as sts

    monkeypatch.setattr(sts.cfg, "simulator", False)
    monkeypatch.setattr(sts.cfg, "set_windows", False)
    monkeypatch.setattr(sts.cfg, "experimental_hdr_warning", False)
    monkeypatch.setattr(sts.cfg, "skip_enkephalin", True)
    monkeypatch.setattr(sts.cfg, "set_win_size", 1080)
    monkeypatch.setattr(sts.cfg, "resonate_with_Ahab", False)
    monkeypatch.setattr(sts.cfg, "daily_task", False)
    monkeypatch.setattr(sts.cfg, "get_reward", False)
    monkeypatch.setattr(sts.cfg, "buy_enkephalin", False)
    monkeypatch.setattr(sts.cfg, "mirror", False)
    monkeypatch.setattr(sts.cfg, "set_reduce_miscontact", False)
    monkeypatch.setattr(sts, "_get_game_rendering_scale", lambda: 1)

    monkeypatch.setattr(sts.game_process, "check_game_alive", lambda: True)
    monkeypatch.setattr(sts.game_process, "start_game", MagicMock(return_value=True))
    monkeypatch.setattr(sts.screen, "init_handle", lambda: True)
    reset_mock = MagicMock(return_value=True)
    monkeypatch.setattr(sts.screen, "reset_win", reset_mock)
    monkeypatch.setattr(
        sts.screen,
        "handle",
        SimpleNamespace(hwnd=0, isStealthBackground=True, isOffscreenParked=True, isActive=False),
    )
    monkeypatch.setattr(sts.auto, "init_input", MagicMock())
    monkeypatch.setattr(sts.auto, "clear_img_cache", MagicMock())
    monkeypatch.setattr(sts.auto, "take_screenshot", MagicMock(return_value=None))
    monkeypatch.setattr(sts.auto, "click_element", MagicMock(return_value=False))
    monkeypatch.setattr(sts.retry_monitor, "start", MagicMock())
    monkeypatch.setattr(sts.retry_monitor, "stop", MagicMock())
    monkeypatch.setattr(sts.path_manager, "initialize_paths", MagicMock())
    monkeypatch.setattr(sts, "get_after_completion_config", lambda: ([], "none"))
    monkeypatch.setattr(sts, "execute_after_completion", lambda *_a: False)

    sts.script_task()
    reset_mock.assert_called_once_with(activate=False)


def test_sync_upstream_workflow_has_timeouts_and_resilient_release_upload() -> None:
    wf_path = REPO_ROOT / ".github" / "workflows" / "sync-upstream.yml"
    wf = yaml.safe_load(wf_path.read_text(encoding="utf-8"))

    # Preserve existing workflow_dispatch inputs.
    dispatch_inputs = wf[True]["workflow_dispatch"]["inputs"]
    assert "force_release" in dispatch_inputs
    assert "skip_upstream_sync" in dispatch_inputs

    # Verify timeouts & resilient release upload configuration.
    sync_job = wf["jobs"]["sync"]
    assert isinstance(sync_job.get("timeout-minutes"), int) and sync_job["timeout-minutes"] <= 15

    rel_job = wf["jobs"]["release"]
    assert rel_job["runs-on"] == "ubuntu-latest"
    assert isinstance(rel_job.get("timeout-minutes"), int) and rel_job["timeout-minutes"] <= 20

    publish_step = next(s for s in rel_job["steps"] if s["name"] == "Publish Fork Release")
    assert isinstance(publish_step.get("timeout-minutes"), int) and publish_step["timeout-minutes"] <= 15
    run_script = publish_step["run"]
    assert "--draft" in run_script
    assert "timeout " in run_script
    assert "gh release upload" in run_script
    assert "--clobber" in run_script
    assert "--draft=false" in run_script
    assert "--latest" in run_script
    assert "--repo \"$GH_REPO\"" in run_script


def test_unattended_stall_and_abort_cleanup_exits_game_and_aalc_without_power_or_modal(monkeypatch) -> None:
    import time as time_mod

    import app.my_app as my_app_mod
    import app.workers.script_task as worker_mod
    import module.system_actions as sa_mod
    import tasks.base.make_enkephalin_module as mem_mod
    from module.my_error.my_error import notWaitError, userStopError

    # 1. MainWindow.show_warning must skip blocking MessageBoxWarning in unattended mode.
    fake_win = SimpleNamespace(_unattended_task_active=True, tr=lambda s: s)
    modal_mock = MagicMock()
    monkeypatch.setattr(my_app_mod, "MessageBoxWarning", modal_mock)
    my_app_mod.MainWindow.show_warning(fake_win, "脚本卡死在体力换饼")
    modal_mock.assert_not_called()

    fake_win._unattended_task_active = False
    my_app_mod.MainWindow.show_warning(fake_win, "交互模式警告")
    modal_mock.assert_called_once()

    # 2. _on_enkephalin_stall skips QThread.terminate (link_start) in unattended mode, keeps it interactively.
    link_start_mock = MagicMock()
    warning_mock = MagicMock()
    monkeypatch.setattr(worker_mod.mediator, "link_start", SimpleNamespace(emit=link_start_mock))
    monkeypatch.setattr(worker_mod.mediator, "warning", SimpleNamespace(emit=warning_mock))

    sa_mod.set_unattended_run_active(True)
    try:
        worker_mod._on_enkephalin_stall("stall msg")
        link_start_mock.assert_not_called()
        warning_mock.assert_called_once_with("stall msg")

        # 3. make_enkephalin_module raises notWaitError cleanly after >60s stall in unattended mode.
        clock = {"now": 100.0}

        def advance_time():
            val = clock["now"]
            clock["now"] += 65.0
            return val

        monkeypatch.setattr(time_mod, "time", advance_time)
        monkeypatch.setattr(
            mem_mod,
            "auto",
            SimpleNamespace(
                get_restore_time=lambda: None,
                take_screenshot=lambda: None,
                mouse_to_blank=MagicMock(),
            ),
        )
        stall_cb = MagicMock()
        with pytest.raises(notWaitError, match="体力换饼"):
            mem_mod.make_enkephalin_module(cancel=True, skip=False, on_stall=stall_cb)
        stall_cb.assert_called_once()

        # 4. execute_abort_cleanup executes exit_game + exit_aalc but ALWAYS skips power actions.
        sa_mod.suspend_completion_actions(False)
        monkeypatch.setattr(
            sa_mod,
            "get_after_completion_config",
            lambda: (["exit_game", "exit_aalc"], "shutdown"),
        )
        exit_game_mock = MagicMock()
        power_mock = MagicMock()
        monkeypatch.setattr(sa_mod, "_action_exit_game", exit_game_mock)
        monkeypatch.setattr(sa_mod, "run_power_action", power_mock)

        assert sa_mod.execute_abort_cleanup() is True
        exit_game_mock.assert_called_once()
        power_mock.assert_called_once_with("none")

        # Suspended queue must suppress abort cleanup so queued scheduled tasks still run.
        exit_game_mock.reset_mock()
        sa_mod.suspend_completion_actions(True)
        assert sa_mod.execute_abort_cleanup() is False
        exit_game_mock.assert_not_called()
        sa_mod.suspend_completion_actions(False)

        # 5. my_script_task.run() runs execute_abort_cleanup and emits kill_signal on unattended exception,
        #    but does NOT run it on userStopError.
        kill_mock = MagicMock()
        cleanup_mock = MagicMock(return_value=True)
        monkeypatch.setattr(worker_mod.mediator, "kill_signal", SimpleNamespace(emit=kill_mock))
        monkeypatch.setattr(worker_mod, "execute_abort_cleanup", cleanup_mock)
        monkeypatch.setattr(worker_mod.retry_monitor, "stop", MagicMock())
        monkeypatch.setattr(worker_mod.cfg, "simulator", True)

        task = worker_mod.my_script_task()
        monkeypatch.setattr(task, "_run", MagicMock(side_effect=notWaitError("stalled")))
        task.run()
        cleanup_mock.assert_called_once()
        kill_mock.assert_called_once()

        cleanup_mock.reset_mock()
        kill_mock.reset_mock()
        monkeypatch.setattr(task, "_run", MagicMock(side_effect=userStopError("user stopped")))
        task.run()
        cleanup_mock.assert_not_called()
        kill_mock.assert_not_called()
    finally:
        sa_mod.set_unattended_run_active(False)
        sa_mod.suspend_completion_actions(False)

    # Interactive mode still emits link_start + warning.
    link_start_mock.reset_mock()
    warning_mock.reset_mock()
    worker_mod._on_enkephalin_stall("interactive stall")
    link_start_mock.assert_called_once()
    warning_mock.assert_called_once_with("interactive stall")


def test_action_exit_game_guards_zero_pid_and_falls_back_to_psutil(monkeypatch) -> None:
    import module.game_and_screen as gas_mod
    import module.system_actions as sa_mod

    monkeypatch.setattr(sa_mod.cfg, "get_value", lambda k, d=None: {
        "simulator": False,
        "game_process_name": "LimbusCompany.exe",
    }.get(k, d))
    monkeypatch.setattr(gas_mod.game_process, "check_game_alive", lambda: True)
    monkeypatch.setattr(gas_mod.screen, "handle", SimpleNamespace(hwnd=12345))

    import win32process

    monkeypatch.setattr(win32process, "GetWindowThreadProcessId", lambda _h: (0, 0))
    commands: list[list[str]] = []
    monkeypatch.setattr(sa_mod, "run_command", lambda cmd: (commands.append(cmd) or 1))
    psutil_fallback = MagicMock(return_value=True)
    monkeypatch.setattr(sa_mod, "_kill_game_processes_psutil", psutil_fallback)

    sa_mod._action_exit_game()
    # Must NOT invoke taskkill /F /PID 0; falls back to /IM and then psutil.
    assert commands == [["taskkill", "/F", "/IM", "LimbusCompany.exe"]]
    psutil_fallback.assert_called_once_with("LimbusCompany.exe")
