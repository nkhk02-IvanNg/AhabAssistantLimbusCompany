"""Unit tests for speed and stability optimizations (V1.6.2.8 - V1.6.2.9)."""

from __future__ import annotations

import importlib
import os
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
from PIL import Image

from module.automation.automation import Automation
from module.automation.input_handlers.input import WindowMoveInput
from module.automation.screenshot import ScreenShot
from module.config import TeamSetting, cfg
from tasks.base import retry as retry_mod
from tasks.battle.battle import Battle
from tasks.mirror import search_road as search_road_mod
from tasks.mirror import select_theme_pack as select_pack_mod
from tasks.mirror.in_shop import Shop
from utils.image_utils import ImageUtils
from utils.path_manager import path_manager


def test_existing_image_paths_cache_and_invalidation(monkeypatch) -> None:
    ImageUtils.clear_path_cache()
    path_manager.initialize_paths(reset_eliminations=True)

    exists_calls: list[str] = []

    def fake_exists(p: str) -> bool:
        exists_calls.append(p)
        return "default/zh_cn" in p or "default/en" in p

    monkeypatch.setattr(os.path, "exists", fake_exists)

    first = ImageUtils.existing_image_paths("base/retry.png")
    assert len(exists_calls) == len(path_manager.pic_path)

    second = ImageUtils.existing_image_paths("base/retry.png")
    assert second == first
    assert len(exists_calls) == len(path_manager.pic_path)

    # Changing language must compute a different cache entry.
    path_manager.set_language("en")
    third = ImageUtils.existing_image_paths("base/retry.png")
    assert third == ["default/en"]
    assert len(exists_calls) > len(path_manager.pic_path)

    ImageUtils.clear_path_cache()
    path_manager.initialize_paths(reset_eliminations=True)


def test_automation_screenshot_array_cache_and_freshness() -> None:
    auto_inst = Automation.__new__(Automation)
    auto_inst.screenshot = Image.new("L", (200, 100), color=128)
    auto_inst._screenshot_array = None
    auto_inst._screenshot_array_source = None
    auto_inst._latest_screenshot_monotonic = time.monotonic()
    auto_inst._logged_missing_targets = set()

    arr1 = auto_inst._get_screenshot_array()
    arr2 = auto_inst._get_screenshot_array()
    assert arr1 is arr2
    assert arr1.shape == (100, 200)
    assert auto_inst.is_screenshot_fresh(max_age=0.6)

    auto_inst.screenshot = Image.new("L", (320, 180), color=64)
    arr3 = auto_inst._get_screenshot_array()
    assert arr3 is not arr1
    assert arr3.shape == (180, 320)

    auto_inst._latest_screenshot_monotonic = time.monotonic() - 2.0
    assert not auto_inst.is_screenshot_fresh(max_age=0.6)


def test_missing_template_error_logged_once(monkeypatch) -> None:
    auto_inst = Automation.__new__(Automation)
    auto_inst.screenshot = Image.new("L", (100, 100), color=0)
    auto_inst._screenshot_array = None
    auto_inst._screenshot_array_source = None
    auto_inst._logged_missing_targets = set()
    auto_inst.memory_protection = False
    auto_inst.img_cache = {}
    auto_inst._unavailable_feature_templates = set()

    monkeypatch.setattr(ImageUtils, "existing_image_paths", staticmethod(lambda _t: []))
    errors: list[str] = []
    with patch("module.automation.automation.log.error", side_effect=errors.append):
        assert auto_inst.find_image_element("missing/does_not_exist.png", 0.8) is None
        assert auto_inst.find_image_element("missing/does_not_exist.png", 0.8) is None
    assert len(errors) == 1


def test_background_screenshot_bitmap_error_no_unbound_local() -> None:
    fake_handle = SimpleNamespace(
        hwnd=12345,
        isMinimized=False,
        isActive=False,
        isStealthBackground=True,
        isOffscreenParked=True,
        isTransparent=False,
        rect=lambda client=True: (0, 0, 100, 100),
    )
    fake_dc = MagicMock()
    fake_save_dc = MagicMock()
    fake_dc.CreateCompatibleDC.return_value = fake_save_dc
    fake_bmp = MagicMock()
    fake_bmp.CreateCompatibleBitmap.side_effect = RuntimeError("GDI bitmap alloc failed")

    with (
        patch("module.automation.screenshot.screen.handle", fake_handle),
        patch("module.automation.screenshot.win32gui.GetWindowDC", return_value=99),
        patch("module.automation.screenshot.win32ui.CreateDCFromHandle", return_value=fake_dc),
        patch("module.automation.screenshot.win32ui.CreateBitmap", return_value=fake_bmp),
        patch("module.automation.screenshot.win32gui.DeleteObject"),
        patch("module.automation.screenshot.win32gui.ReleaseDC") as mock_release_dc,
    ):
        try:
            ScreenShot.background_screenshot(gray=True)
        except RuntimeError as exc:
            assert "GDI bitmap alloc failed" in str(exc)
        else:
            raise AssertionError("Expected RuntimeError from CreateCompatibleBitmap")

    fake_save_dc.SelectObject.assert_not_called()
    fake_save_dc.DeleteDC.assert_called_once()
    mock_release_dc.assert_called_once_with(12345, 99)


def test_retry_reuses_fresh_screenshot_and_applies_modal_crop_offset(monkeypatch) -> None:
    screenshot = Image.new("L", (1000, 500), color=0)
    fake_auto = SimpleNamespace(
        screenshot=screenshot,
        take_screenshot=MagicMock(return_value=screenshot),
        is_screenshot_fresh=MagicMock(return_value=True),
        get_restore_time=lambda: 0,
        find_element=MagicMock(return_value=None),
        click_element=MagicMock(return_value=False),
        mouse_click=MagicMock(),
        mouse_to_blank=MagicMock(),
    )
    monkeypatch.setattr(retry_mod, "auto", fake_auto)
    monkeypatch.setattr(retry_mod, "check_times", lambda _st: False)
    monkeypatch.setattr(retry_mod, "ensure_simulator_game_started", lambda: False)
    monkeypatch.setattr(retry_mod.screen, "handle", SimpleNamespace(hwnd=111))

    retry_mod.retry()
    fake_auto.take_screenshot.assert_not_called()
    checked_targets = [call.args[0] for call in fake_auto.find_element.call_args_list]
    assert checked_targets.count("base/retry.png") == 1
    assert checked_targets.count("base/retry_countdown.png") == 1

    # Simulate retry.png hit on first pass, cleared on second pass.
    calls = {"retry": 0}

    def fake_find(target, **_kwargs):
        if target == "base/retry.png":
            calls["retry"] += 1
            return (100, 50) if calls["retry"] == 1 else None
        return None

    fake_auto.find_element = MagicMock(side_effect=fake_find)
    fake_auto.take_screenshot.reset_mock()
    fake_auto.mouse_click.reset_mock()

    retry_mod.retry()
    # modal_crop for 1000x500 is (150, 100, 850, 440) -> (150+100, 100+50) = (250, 150)
    fake_auto.mouse_click.assert_called_once_with(250, 150)
    fake_auto.take_screenshot.assert_called_once()


def test_kill_game_hwnd_zero_no_long_sleep(monkeypatch) -> None:
    monkeypatch.setattr(retry_mod.cfg, "simulator", False)
    monkeypatch.setattr(retry_mod.platform, "system", lambda: "Windows")
    monkeypatch.setattr(retry_mod.screen, "handle", SimpleNamespace(hwnd=0))
    monkeypatch.setattr(retry_mod, "_game_processes", list)
    term_mock = MagicMock(return_value=0)
    sleep_mock = MagicMock()
    monkeypatch.setattr(retry_mod, "_terminate_game_processes", term_mock)
    monkeypatch.setattr(retry_mod, "sleep", sleep_mock)

    retry_mod.kill_game()
    term_mock.assert_called_once()
    for call in sleep_mock.call_args_list:
        assert call.args[0] < 5


def test_battle_operation_p_enter_refreshes_screenshot_for_pause_check(monkeypatch) -> None:
    battle = Battle()
    battle.mouse_click_rate = False
    battle.defense_all_time = False

    fake_auto = SimpleNamespace(
        mouse_click_blank=MagicMock(),
        key_press=MagicMock(),
        find_element=MagicMock(return_value=(10, 10)),
        click_element=MagicMock(return_value=False),
    )
    battle_mod = importlib.import_module("tasks.battle.battle")
    monkeypatch.setattr(battle_mod, "auto", fake_auto)
    monkeypatch.setattr(battle_mod, "sleep", lambda _t: None)
    monkeypatch.setattr(cfg, "win_input_type", "window_move")

    battle._battle_operation(
        first_turn=True,
        defense_first_round=False,
        avoid_skill_3=False,
        prioritize_skill_3=False,
    )
    fake_auto.mouse_click_blank.assert_not_called()
    fake_auto.find_element.assert_called_with("battle/pause_assets.png", threshold=0.75, take_screenshot=True)
    assert battle.mouse_click_rate is False


def test_window_move_input_border_cache_and_mouse_up_on_active() -> None:
    inp = WindowMoveInput.__new__(WindowMoveInput)
    inp.use_post_message = True
    inp.is_pause = False
    inp.restore_time = 0
    inp._border_offset_cache = None

    active_state = {"val": False}

    class FakeHandle:
        hwnd = 42
        isMinimized = False
        isStealthBackground = True
        isOffscreenParked = False
        client_to_window = MagicMock(return_value=(-8, -31))
        set_stealth_background = MagicMock()
        sync_user_resting_pos = MagicMock()
        park_offscreen = MagicMock()

        @property
        def isActive(self) -> bool:
            return active_state["val"]

        @staticmethod
        def is_user_dragging_window() -> bool:
            return False

    fake_handle = FakeHandle()

    mouse_events: list[str] = []
    inp.set_active = MagicMock()
    inp._send_mouse_move = MagicMock()
    inp.mouse_down = MagicMock(side_effect=lambda *_a: mouse_events.append("down"))
    inp.mouse_up = MagicMock(side_effect=lambda *_a: mouse_events.append("up"))
    inp.get_mouse_position = MagicMock(return_value=(500, 500))
    inp.wait_pause = MagicMock()

    with (
        patch("module.automation.input_handlers.input.screen.handle", fake_handle),
        patch("module.automation.input_handlers.input.win32gui.SetWindowPos"),
    ):
        assert inp._get_border_offset(42) == (-8, -31)
        assert inp._get_border_offset(42) == (-8, -31)
        fake_handle.client_to_window.assert_called_once_with(0, 0)

        # Simulate window becoming foreground while holding left click.
        def fake_hold(_x, _y, _d, *, abort_on_active=False):
            if mouse_events == ["down"]:
                active_state["val"] = True
                return False
            return True

        inp._hold_aligned = fake_hold  # type: ignore[method-assign]
        inp.mouse_click(100, 100, times=2)

    assert mouse_events == ["down", "up"]


def test_shop_enter_fuse_reuses_same_keyword_and_reenters_on_change(monkeypatch) -> None:
    shop = Shop(TeamSetting())
    shop.system = "burn"
    shop.second_system = True
    shop.second_system_select = "tremor"
    shop.second_system_action = [1, 0, 0, 0]
    shop.fuse_IV = False
    shop.fuse_second_IV = False
    shop.fuse_aggressive_switch = True
    shop._current_fuse_keyword = "burn"

    fake_auto = SimpleNamespace(
        model="clam",
        take_screenshot=MagicMock(return_value=np.zeros((10, 10), dtype=np.uint8)),
        find_element=MagicMock(return_value=(100, 100)),
        click_element=MagicMock(return_value=True),
        mouse_to_blank=MagicMock(),
        mouse_click_blank=MagicMock(),
    )
    monkeypatch.setattr("tasks.mirror.in_shop.auto", fake_auto)
    monkeypatch.setattr("tasks.mirror.in_shop.sleep", lambda _t: None)

    assert shop.enter_fuse() is True
    fake_auto.click_element.assert_not_called()

    # Switching target keyword must dismiss old fuse screen and re-select.
    shop.fuse_IV = True
    assert shop.enter_fuse() is True
    fake_auto.mouse_click_blank.assert_called_once_with(times=2)
    clicked_targets = [c.args[0] for c in fake_auto.click_element.call_args_list]
    assert "mirror/shop/keyword/keyword_tremor.png" in clicked_targets


def test_retry_uses_1500ms_freshness_threshold(monkeypatch) -> None:
    screenshot = Image.new("L", (400, 300), color=0)
    is_fresh = MagicMock(return_value=True)
    fake_auto = SimpleNamespace(
        screenshot=screenshot,
        take_screenshot=MagicMock(return_value=screenshot),
        is_screenshot_fresh=is_fresh,
        get_restore_time=lambda: 0,
        find_element=MagicMock(return_value=None),
        click_element=MagicMock(return_value=False),
        mouse_click=MagicMock(),
        mouse_to_blank=MagicMock(),
    )
    monkeypatch.setattr(retry_mod, "auto", fake_auto)
    monkeypatch.setattr(retry_mod, "check_times", lambda _st: False)
    monkeypatch.setattr(retry_mod, "ensure_simulator_game_started", lambda: False)
    monkeypatch.setattr(retry_mod.screen, "handle", SimpleNamespace(hwnd=111))

    retry_mod.retry()
    is_fresh.assert_called_once_with(max_age=1.5)


def test_fight_resets_identify_keyword_turn_and_avoids_pre_exit_center_click(monkeypatch) -> None:
    battle = Battle()
    battle.identify_keyword_turn = False
    battle.is_tool = False

    battle_mod = importlib.import_module("tasks.battle.battle")
    seen_targets: list[str] = []

    def fake_find(target, **_kw):
        seen_targets.append(target)
        # Keep line 292 legend early-return inactive; hit acquire_ego_gift_card at line 550
        # so the loop runs past the old pre-exit center-click site.
        if target == "mirror/road_in_mir/acquire_ego_gift_card.png":
            return (50, 50)
        return None

    fake_auto = SimpleNamespace(
        model="clam",
        screenshot=np.zeros((10, 10), dtype=np.uint8),
        take_screenshot=MagicMock(return_value=np.zeros((10, 10), dtype=np.uint8)),
        get_restore_time=MagicMock(return_value=None),
        find_element=MagicMock(side_effect=fake_find),
        click_element=MagicMock(return_value=False),
        find_language_text=MagicMock(return_value=False),
        mouse_click=MagicMock(),
        mouse_to_blank=MagicMock(),
    )
    monkeypatch.setattr(battle_mod, "auto", fake_auto)
    monkeypatch.setattr(battle_mod, "retry", lambda: True)
    monkeypatch.setattr(battle_mod, "sleep", lambda _t: None)

    battle.fight()
    assert battle.identify_keyword_turn is True
    assert "battle/more_information_assets.png" in seen_targets
    fake_auto.mouse_click.assert_not_called()


def test_select_theme_pack_waits_for_banner_and_aborts_stuck_drag_early(monkeypatch) -> None:
    state = {"packs": [(100, 100), (900, 100)], "cleared": False}

    def fake_find(target, **_kw):
        if target == "mirror/theme_pack/theme_pack_features.png":
            return list(state["packs"])
        if target == "mirror/theme_pack/normal_assets.png":
            return (200, 50) if state["cleared"] else None
        if target == "mirror/theme_pack/hard_assets.png":
            return None
        if target == "mirror/theme_pack/feature_theme_pack_assets.png":
            return (200, 80)
        return None

    fake_auto = SimpleNamespace(
        find_element=MagicMock(side_effect=fake_find),
        take_screenshot=MagicMock(return_value=np.zeros((10, 10), dtype=np.uint8)),
        mouse_drag_down=MagicMock(),
    )
    clock = {"now": 10.0}
    monkeypatch.setattr(select_pack_mod, "auto", fake_auto)
    monkeypatch.setattr(select_pack_mod, "sleep", lambda _t: None)
    monkeypatch.setattr(select_pack_mod, "monotonic", lambda: clock["now"])

    # Blocked by banner: only 2 packs visible -> returns None while within deadline.
    assert select_pack_mod._find_ready_theme_packs(20.0) is None

    # Banner clears: 3 packs + difficulty visible -> ready immediately.
    state["packs"] = [(100, 100), (400, 100), (900, 100)]
    state["cleared"] = True
    ready = select_pack_mod._find_ready_theme_packs(20.0)
    assert ready is not None and len(ready) == 3

    # Stuck drag with >=3 packs and header still visible aborts at ~1.25s rather than waiting 10s.
    def advance_clock(**_kw):
        clock["now"] += 0.35
        return np.zeros((10, 10), dtype=np.uint8)

    fake_auto.take_screenshot = MagicMock(side_effect=advance_clock)
    assert select_pack_mod._drag_select_pack((400, 100), timeout=10.0, interval=0.25) is False
    assert clock["now"] < 12.0

    # Long Floor-1 transition: pack page disappears completely for >=4 frames before legend_assets fades in.
    clock["now"] = 10.0
    state["packs"] = []
    state["cleared"] = False

    def fake_find_off_pack(target, **_kw):
        return None

    fake_auto.find_element = MagicMock(side_effect=fake_find_off_pack)
    assert select_pack_mod._drag_select_pack((400, 100), timeout=2.0, interval=0.25) is True


def test_open_game_preview_centers_unminimizes_and_bumps_front(monkeypatch) -> None:
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    assert app is not None
    from app.farming_interface import FarmingInterface

    fi = FarmingInterface()
    fi.resize(1080, 600)
    fi.move(400, 180)
    left = fi.interface_left

    monkeypatch.setattr("app.widget.game_preview.win32gui.SetWindowPos", MagicMock())
    left.open_game_preview()
    preview = left._game_preview
    assert preview is not None
    assert preview.isVisible()

    # Minimizing preview and clicking again must restore and re-show it.
    preview.showMinimized()
    app.processEvents()
    left.open_game_preview()
    app.processEvents()
    assert not preview.isMinimized()
    assert preview.isVisible()
    preview.close()


def test_search_road_keyboard_enter_polls_fast(monkeypatch) -> None:
    attempts = {"count": 0}

    def fake_click(target, **_kw):
        attempts["count"] += 1
        return target == "mirror/road_in_mir/enter_assets.png" and attempts["count"] == 2

    fake_auto = SimpleNamespace(
        key_press=MagicMock(),
        click_element=MagicMock(side_effect=fake_click),
    )
    monkeypatch.setattr(search_road_mod, "auto", fake_auto)
    monkeypatch.setattr(search_road_mod, "sleep", lambda _t: None)
    monkeypatch.setattr(search_road_mod.cfg, "mirror_keyboard_navigation", True)

    road_map = search_road_mod.MirrorMap()
    assert road_map.enter_next_node("U") is True
    fake_auto.key_press.assert_called_once_with("up")
    assert attempts["count"] == 2


def test_shop_fuse_gift_skips_enhance_when_do_not_enhance_enabled(monkeypatch) -> None:
    setting = TeamSetting()
    setting.do_not_enhance = True
    setting.after_level_IV = True
    setting.after_level_IV_select = 3
    shop = Shop(setting)
    shop.fuse_IV = True
    shop.fuse_switch = False
    shop.fuse_aggressive_switch = False
    shop.enhance_gifts = MagicMock()

    fake_auto = SimpleNamespace(mouse_click_blank=MagicMock())
    monkeypatch.setattr("tasks.mirror.in_shop.auto", fake_auto)

    shop.fuse_gift()
    shop.enhance_gifts.assert_not_called()


def test_unattended_start_skips_blocking_update_and_resource_modals(monkeypatch) -> None:
    from PySide6.QtWidgets import QLabel, QWidget

    from app.resource_sync_coordinator import ResourceSyncCoordinator
    from app.workers.resource_sync import ResourceCheckPayload
    from module.resource_sync import ResourceCheckResult, ResourceCheckStatus, ResourceSyncPlan

    continued = {"count": 0}
    win = QWidget()
    lbl = QLabel()
    coord = ResourceSyncCoordinator(
        window=win,
        status_label=lbl,
        startup_argv=["AALC.exe", "start", "--exit", "autodaily"],
        continue_startup=lambda: continued.__setitem__("count", continued["count"] + 1),
        set_progress=lambda _v: None,
        has_running_script=lambda: False,
    )
    assert coord._is_unattended_launch() is True

    captured_kwargs: dict[str, object] = {}

    def fake_check_update(*_a, **kw):
        captured_kwargs.update(kw)

    monkeypatch.setattr("app.resource_sync_coordinator.check_update", fake_check_update)
    coord.start_startup_check()
    assert captured_kwargs["show_update_dialog"] is False
    assert captured_kwargs["show_success"] is False

    confirm_mock = MagicMock()
    monkeypatch.setattr(coord, "_confirm_apply_resource_sync", confirm_mock)
    coord._resource_sync_worker_context = "startup_auto"
    plan = ResourceSyncPlan(files_to_delete=["stale.png"])
    check_res = ResourceCheckResult(
        status=ResourceCheckStatus.UPDATE_AVAILABLE,
        message="ok",
    )
    coord._on_resource_sync_check_finished(ResourceCheckPayload(check_result=check_res, sync_plan=plan))
    confirm_mock.assert_not_called()
    assert continued["count"] == 1


def test_game_start_and_screen_init_handle_avoid_triple_launch(monkeypatch) -> None:
    game_mod = importlib.import_module("module.game_and_screen.game")
    screen_mod = importlib.import_module("module.game_and_screen.screen")
    from module.game_and_screen.game import Game
    from module.game_and_screen.screen import Screen

    Game._instances.pop(Game, None)
    Screen._instances.pop(Screen, None)

    alive_checks = {"count": 0}
    game = Game(MagicMock())
    monkeypatch.setattr(game, "game_path", __file__)

    def fake_alive():
        alive_checks["count"] += 1
        return alive_checks["count"] >= 3

    monkeypatch.setattr(game, "check_game_alive", fake_alive)
    popen_mock = MagicMock()
    open_mock = MagicMock()
    startfile_mock = MagicMock()
    monkeypatch.setattr(game, "_resolve_steam_exe", lambda: r"C:\Steam\steam.exe")
    monkeypatch.setattr(game_mod.subprocess, "Popen", popen_mock)
    monkeypatch.setattr(game_mod.webbrowser, "open", open_mock)
    monkeypatch.setattr(game_mod.os, "startfile", startfile_mock)
    monkeypatch.setattr(game_mod, "sleep", lambda _t: None)

    assert game.start_game() is True
    popen_mock.assert_called_once_with([r"C:\Steam\steam.exe", "-applaunch", "1973530", "-force-d3d11"])
    open_mock.assert_not_called()
    startfile_mock.assert_not_called()
    assert game.did_launch_recently(45.0) is True

    # Screen.init_handle should call start_game at most once while polling for hwnd.
    scr = Screen("LimbusCompany", game)
    hwnd_calls = {"count": 0}
    start_mock = MagicMock()
    monkeypatch.setattr(game, "check_game_alive", lambda: False)
    monkeypatch.setattr(game, "start_game", start_mock)
    monkeypatch.setattr(screen_mod, "sleep", lambda _t: None)

    def fake_init_handle(_title=None, **_kwargs):
        hwnd_calls["count"] += 1
        scr.handle._hwnd = 777 if hwnd_calls["count"] >= 3 else 0

    monkeypatch.setattr(scr.handle, "init_handle", fake_init_handle)
    assert scr.init_handle() is True
    start_mock.assert_called_once()

    Game._instances.pop(Game, None)
    Screen._instances.pop(Screen, None)


def test_init_game_detects_cold_start_and_enters_home(monkeypatch) -> None:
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

    monkeypatch.setattr(sts.game_process, "check_game_alive", lambda: False)
    monkeypatch.setattr(sts.game_process, "start_game", MagicMock(return_value=True))
    monkeypatch.setattr(sts.screen, "init_handle", lambda: True)
    monkeypatch.setattr(sts.auto, "init_input", MagicMock())
    monkeypatch.setattr(sts.auto, "clear_img_cache", MagicMock())
    monkeypatch.setattr(sts.auto, "click_element", MagicMock(return_value=False))
    monkeypatch.setattr(sts.retry_monitor, "start", MagicMock())
    monkeypatch.setattr(sts.retry_monitor, "stop", MagicMock())
    monkeypatch.setattr(sts.path_manager, "initialize_paths", MagicMock())
    monkeypatch.setattr(sts, "get_after_completion_config", lambda: ([], "none"))
    monkeypatch.setattr(sts, "execute_after_completion", lambda *_a: False)

    back_mock = MagicMock()
    monkeypatch.setattr(sts, "back_init_menu", back_mock)
    sts.script_task()
    back_mock.assert_called_once()


def test_schedule_helper_enables_wake_to_run(monkeypatch) -> None:
    from module.system.scheduler import WindowsTaskScheduler

    helper = WindowsTaskScheduler.__new__(WindowsTaskScheduler)
    fake_settings = SimpleNamespace(
        Enabled=False,
        Hidden=True,
        ExecutionTimeLimit="",
        DisallowStartIfOnBatteries=True,
        StopIfGoingOnBatteries=True,
        WakeToRun=False,
        StartWhenAvailable=False,
    )
    fake_trigger = SimpleNamespace(StartBoundary="", DaysInterval=0, Enabled=False)
    fake_action = SimpleNamespace(Path="", Arguments="", WorkingDirectory="")
    fake_task_def = SimpleNamespace(
        RegistrationInfo=SimpleNamespace(Description="", Author=""),
        Triggers=SimpleNamespace(Create=lambda _t: fake_trigger),
        Actions=SimpleNamespace(Create=lambda _t: fake_action),
        Principal=SimpleNamespace(RunLevel=0, LogonType=0, Id=""),
        Settings=fake_settings,
    )
    helper.scheduler = SimpleNamespace(NewTask=lambda _f: fake_task_def)
    helper.root = SimpleNamespace(RegisterTaskDefinition=MagicMock())

    helper.register_daily_task("AALC Daily Task", "start --exit autodaily", 4, 0)
    assert fake_settings.WakeToRun is True
    assert fake_settings.StartWhenAvailable is True
    assert "autodaily" in fake_action.Arguments


def test_schedule_helper_start_boundary_rolls_past_time_to_tomorrow(monkeypatch) -> None:
    import datetime as real_datetime

    import module.system.scheduler as sh_mod

    class FakeDateTime(real_datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 23, 18, 30, 0, tzinfo=tz)

    monkeypatch.setattr(
        sh_mod,
        "datetime",
        SimpleNamespace(datetime=FakeDateTime, timedelta=real_datetime.timedelta),
    )

    helper = sh_mod.WindowsTaskScheduler.__new__(sh_mod.WindowsTaskScheduler)
    fake_settings = SimpleNamespace(
        Enabled=False,
        Hidden=True,
        ExecutionTimeLimit="",
        DisallowStartIfOnBatteries=True,
        StopIfGoingOnBatteries=True,
        WakeToRun=False,
        StartWhenAvailable=False,
    )
    fake_trigger = SimpleNamespace(StartBoundary="", DaysInterval=0, Enabled=False)
    fake_action = SimpleNamespace(Path="", Arguments="", WorkingDirectory="")
    fake_task_def = SimpleNamespace(
        RegistrationInfo=SimpleNamespace(Description="", Author=""),
        Triggers=SimpleNamespace(Create=lambda _t: fake_trigger),
        Actions=SimpleNamespace(Create=lambda _t: fake_action),
        Principal=SimpleNamespace(RunLevel=0, LogonType=0, Id=""),
        Settings=fake_settings,
    )
    helper.scheduler = SimpleNamespace(NewTask=lambda _f: fake_task_def)
    helper.root = SimpleNamespace(RegisterTaskDefinition=MagicMock())

    helper.register_daily_task("AALC Daily Task", "start --exit autodaily", 4, 10)
    assert fake_trigger.StartBoundary == "2026-12-24T04:10:00"

    helper.register_daily_task("AALC Daily Task", "start --exit autodaily", 18, 35)
    assert fake_trigger.StartBoundary == "2026-12-23T18:35:00"


def test_schedule_helper_unregister_ignores_missing_and_reraises_other_errors() -> None:
    import pytest
    from pywintypes import com_error

    from module.system.scheduler import WindowsTaskScheduler

    helper = WindowsTaskScheduler.__new__(WindowsTaskScheduler)
    helper.root = SimpleNamespace(
        DeleteTask=MagicMock(
            side_effect=com_error(-2147352567, "err", (0, None, None, None, 0, -2147024894), None)
        )
    )
    helper.unregister_task("AALC Daily Task")

    helper.root = SimpleNamespace(
        DeleteTask=MagicMock(
            side_effect=com_error(-2147352567, "err", (0, None, None, None, 0, -2147024891), None)
        )
    )
    with pytest.raises(com_error):
        helper.unregister_task("AALC Daily Task")


def test_daily_setting_card_time_change_connects_once_and_guards_unchecked(monkeypatch) -> None:
    from PySide6.QtCore import QTime
    from PySide6.QtWidgets import QApplication
    from qfluentwidgets import FluentIcon as FIF

    import app.base_combination as bc_mod

    QApplication.instance() or QApplication([])

    state = {"autodaily": True, "autodaily_time": "04:10"}

    def fake_get_value(key, default=None):
        return state.get(key, default)

    def fake_set_value(key, value):
        state[key] = value

    monkeypatch.setattr(bc_mod.cfg, "get_value", fake_get_value)
    monkeypatch.setattr(bc_mod.cfg, "set_value", fake_set_value)

    fake_helper = SimpleNamespace(
        register_daily_task=MagicMock(),
        unregister_task=MagicMock(),
    )
    monkeypatch.setattr(bc_mod, "ScheduleHelper", lambda: fake_helper)

    card = bc_mod.DailySettingCard(FIF.HISTORY, "定时执行 1", "desc", "autodaily")
    card.autodaily_timepicker.timeChanged.emit(QTime(5, 30))

    assert state["autodaily_time"] == "05:30"
    fake_helper.register_daily_task.assert_called_once_with("AALC Daily Task", "start --exit autodaily", 5, 30)
    fake_helper.unregister_task.assert_not_called()

    fake_helper.register_daily_task.reset_mock()
    card.switchButton.blockSignals(True)
    card.switchButton.setChecked(False)
    card.switchButton.blockSignals(False)

    card.autodaily_timepicker.timeChanged.emit(QTime(6, 45))
    assert state["autodaily_time"] == "06:45"
    fake_helper.register_daily_task.assert_not_called()
    fake_helper.unregister_task.assert_not_called()


def test_handle_send_to_background_avoids_sw_hide_and_minimizes_when_needed(monkeypatch) -> None:
    screen_mod = importlib.import_module("module.game_and_screen.screen")
    h = screen_mod.Handle()
    calls: list[tuple[str, object]] = []
    state = {"active": True}

    monkeypatch.setattr(screen_mod.cfg.config, "background_click", True)
    monkeypatch.setattr(screen_mod, "sleep", lambda _s: None)
    monkeypatch.setattr(screen_mod.Handle, "hwnd", property(lambda _self: 12345))
    monkeypatch.setattr(screen_mod.Handle, "isActive", property(lambda _self: state["active"]))
    monkeypatch.setattr(h, "_find_focus_targets", lambda _exclude: [])
    monkeypatch.setattr(h, "set_stealth_background", lambda enabled=True: calls.append(("stealth", enabled)))
    monkeypatch.setattr(h, "park_offscreen", lambda: calls.append(("park", None)))
    monkeypatch.setattr(h, "restore", lambda: calls.append(("restore", None)))

    def fake_show(hwnd, cmd):
        calls.append(("show", (hwnd, cmd)))
        if cmd == screen_mod.win32con.SW_MINIMIZE:
            state["active"] = False

    monkeypatch.setattr(screen_mod.win32gui, "ShowWindow", fake_show)

    result = h.send_to_background()
    assert result is True
    assert all(cmd != screen_mod.win32con.SW_HIDE for kind, cmd in [(k, v[1]) for k, v in calls if k == "show"])
    assert calls == [
        ("stealth", True),
        ("park", None),
        ("show", (12345, screen_mod.win32con.SW_MINIMIZE)),
        ("restore", None),
        ("stealth", True),
        ("park", None),
    ]


def test_window_move_auto_launch_grace_demotion(monkeypatch) -> None:
    input_mod = importlib.import_module("module.automation.input_handlers.input")
    inp = WindowMoveInput()

    class FakeHandle:
        def __init__(self, active_values: list[bool]):
            self.hwnd = 999
            self.isStealthBackground = False
            self.isOffscreenParked = False
            self.isMinimized = False
            self._active_values = list(active_values)
            self._idx = 0
            self.send_to_background = MagicMock(side_effect=self._demote)
            self.set_stealth_background = MagicMock()
            self.sync_user_resting_pos = MagicMock()

        def _demote(self, **_kwargs):
            self._active_values = [False]
            self._idx = 0
            return True

        @property
        def isActive(self) -> bool:
            val = self._active_values[min(self._idx, len(self._active_values) - 1)]
            self._idx += 1
            return val

        def is_user_dragging_window(self) -> bool:
            return False

    sleep_mock = MagicMock()
    monkeypatch.setattr(input_mod, "sleep", sleep_mock)

    # Case 1: Inside grace window + idle >= 1.5s -> demote immediately without pausing
    fake_handle_1 = FakeHandle([True, True, False])
    monkeypatch.setattr(input_mod.screen, "handle", fake_handle_1)
    monkeypatch.setattr(inp, "_get_user_idle_seconds", lambda: 5.0)
    inp.mark_auto_launch_grace(30.0)
    inp._wait_until_background()
    fake_handle_1.send_to_background.assert_called_once()
    sleep_mock.assert_not_called()

    # Case 2: Inside grace window + user active (idle 0.2s) -> wait, do NOT demote
    fake_handle_2 = FakeHandle([True, True, False])
    monkeypatch.setattr(input_mod.screen, "handle", fake_handle_2)
    monkeypatch.setattr(inp, "_get_user_idle_seconds", lambda: 0.2)
    inp.mark_auto_launch_grace(30.0)
    inp._wait_until_background()
    fake_handle_2.send_to_background.assert_not_called()
    sleep_mock.assert_called()

    # Case 3: Outside grace window + idle 10.0s -> wait, do NOT demote
    sleep_mock.reset_mock()
    fake_handle_3 = FakeHandle([True, True, False])
    monkeypatch.setattr(input_mod.screen, "handle", fake_handle_3)
    monkeypatch.setattr(inp, "_get_user_idle_seconds", lambda: 10.0)
    inp._auto_launch_grace_until = 0.0
    inp._wait_until_background()
    fake_handle_3.send_to_background.assert_not_called()
    sleep_mock.assert_called()


def test_back_init_menu_resets_timeout_after_foreground_pause(monkeypatch) -> None:
    bim = importlib.import_module("tasks.base.back_init_menu")

    mono_values = iter([100.0, 200.0, 201.0])
    monkeypatch.setattr(bim, "monotonic", lambda: next(mono_values, 201.0))
    restore_values = iter([0.0, 1700000000.0, 1700000000.0])
    monkeypatch.setattr(bim.auto, "get_restore_time", lambda: next(restore_values, 1700000000.0))
    monkeypatch.setattr(bim, "get_task_stall_timeout", lambda: 90)
    monkeypatch.setattr(bim, "ensure_simulator_game_started", lambda: False)
    monkeypatch.setattr(bim, "retry", lambda: True)
    monkeypatch.setattr(bim.auto, "click_element", lambda name, **_kw: name == "home/window_assets.png")
    monkeypatch.setattr(bim.auto, "find_element", lambda name, **_kw: name == "home/mail_assets.png")

    kill_mock = MagicMock()
    restart_mock = MagicMock()
    monkeypatch.setattr(retry_mod, "kill_game", kill_mock)
    monkeypatch.setattr(retry_mod, "restart_game", restart_mock)

    assert bim.back_init_menu() is True
    kill_mock.assert_not_called()
    restart_mock.assert_not_called()


def test_window_move_unattended_retries_demotion_inside_wait_loop(monkeypatch) -> None:
    input_mod = importlib.import_module("module.automation.input_handlers.input")
    inp = WindowMoveInput()

    class FakeHandle:
        def __init__(self):
            self.hwnd = 999
            self.isStealthBackground = False
            self.isOffscreenParked = False
            self.isMinimized = False
            self.active = True
            self.send_to_background = MagicMock(side_effect=self._demote)
            self.set_stealth_background = MagicMock()
            self.sync_user_resting_pos = MagicMock()

        def _demote(self, **_kwargs):
            self.active = False
            return True

        @property
        def isActive(self) -> bool:
            return self.active

        def is_user_dragging_window(self) -> bool:
            return False

    fake_handle = FakeHandle()
    monkeypatch.setattr(input_mod.screen, "handle", fake_handle)
    monkeypatch.setattr(input_mod, "sleep", lambda _s: None)
    mono_seq = iter([100.0, 100.0, 100.0, 111.0, 111.0, 111.0, 111.0])
    monkeypatch.setattr(input_mod, "monotonic", lambda: next(mono_seq, 111.0))
    monkeypatch.setattr(inp, "_get_user_idle_seconds", lambda: 15.0)
    inp._auto_launch_grace_until = 0.0
    inp.set_unattended_mode(True)
    try:
        inp._wait_until_background()
    finally:
        inp.set_unattended_mode(False)

    fake_handle.send_to_background.assert_called_once()
    assert fake_handle.active is False


def test_handle_send_to_background_alt_unlock_and_failure_diagnostic(monkeypatch) -> None:
    screen_mod = importlib.import_module("module.game_and_screen.screen")
    h = screen_mod.Handle()
    state = {"active": True, "alt_taps": 0, "try_calls": []}
    warnings: list[str] = []

    monkeypatch.setattr(screen_mod.cfg.config, "background_click", True)
    monkeypatch.setattr(screen_mod, "sleep", lambda _s: None)
    monkeypatch.setattr(screen_mod.Handle, "hwnd", property(lambda _self: 12345))
    monkeypatch.setattr(screen_mod.Handle, "isActive", property(lambda _self: state["active"]))
    monkeypatch.setattr(screen_mod.Handle, "isMinimized", property(lambda _self: False))
    monkeypatch.setattr(h, "_find_focus_targets", lambda _exclude: [777])
    monkeypatch.setattr(h, "set_stealth_background", lambda enabled=True: None)
    monkeypatch.setattr(h, "park_offscreen", lambda: None)
    monkeypatch.setattr(h, "restore", lambda: None)

    def fake_try(fg_hwnd, target_hwnd):
        state["try_calls"].append((fg_hwnd, target_hwnd, state["alt_taps"]))
        if state["alt_taps"] >= 1:
            state["active"] = False
            return True, 0
        return False, 5

    def fake_tap():
        state["alt_taps"] += 1
        h.last_synthetic_alt_tick = 424242

    monkeypatch.setattr(h, "_try_focus_target", fake_try)
    monkeypatch.setattr(h, "_tap_alt_for_foreground_unlock", fake_tap)
    monkeypatch.setattr(screen_mod.win32gui, "ShowWindow", lambda _h, _c: None)
    monkeypatch.setattr(screen_mod.win32gui, "GetForegroundWindow", lambda: 12345)
    monkeypatch.setattr(screen_mod.log, "warning", warnings.append)

    assert h.send_to_background(allow_alt_unlock=True) is True
    assert state["alt_taps"] == 1
    assert state["try_calls"] == [(12345, 777, 0), (12345, 777, 1)]
    assert h.last_synthetic_alt_tick == 424242
    assert warnings == []

    # When both normal and alt passes plus SW_MINIMIZE fail, logs diagnostic once unless quiet=True.
    state["active"] = True
    state["alt_taps"] = 0
    monkeypatch.setattr(h, "_try_focus_target", lambda _f, _t: (False, 5))
    assert h.send_to_background(allow_alt_unlock=True, quiet=False) is False
    assert len(warnings) == 1
    assert "fg=12345" in warnings[0]
    assert h.send_to_background(allow_alt_unlock=True, quiet=True) is False
    assert len(warnings) == 1


def test_window_move_unattended_foreground_bypass_and_user_yield(monkeypatch) -> None:
    input_mod = importlib.import_module("module.automation.input_handlers.input")
    inp = WindowMoveInput()

    class FakeHandle:
        def __init__(self):
            self.hwnd = 999
            self.isStealthBackground = True
            self.isOffscreenParked = True
            self.isMinimized = False
            self.active = True
            self.unattended_foreground_bypass = False
            self.last_synthetic_alt_tick = 1000
            self.set_stealth_background = MagicMock()
            self.park_offscreen = MagicMock()
            self.sync_user_resting_pos = MagicMock()
            self.send_to_background = MagicMock(return_value=False)

        def set_unattended_foreground_bypass(self, enabled: bool) -> None:
            self.unattended_foreground_bypass = bool(enabled)

        @property
        def isActive(self) -> bool:
            return self.active

        def is_user_dragging_window(self) -> bool:
            return False

    fake_handle = FakeHandle()
    clock = {"now": 100.0}
    idle = {"val": 60.0}
    mouse_events: list[str] = []

    monkeypatch.setattr(input_mod.screen, "handle", fake_handle)
    monkeypatch.setattr(input_mod, "sleep", lambda s: clock.__setitem__("now", clock["now"] + max(s, 3.1)))
    monkeypatch.setattr(input_mod, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(inp, "_get_user_idle_seconds", lambda: idle["val"])
    monkeypatch.setattr(inp, "set_active", MagicMock())
    monkeypatch.setattr(inp, "_set_window_pos", MagicMock())
    monkeypatch.setattr(inp, "_send_mouse_move", MagicMock())
    monkeypatch.setattr(inp, "mouse_down", MagicMock(side_effect=lambda *_a: mouse_events.append("down")))
    monkeypatch.setattr(inp, "mouse_up", MagicMock(side_effect=lambda *_a: mouse_events.append("up")))
    monkeypatch.setattr(inp, "wait_pause", MagicMock())
    monkeypatch.setattr(inp, "_hold_aligned", lambda *_a, **_kw: True)

    inp._auto_launch_grace_until = 0.0
    inp.set_unattended_mode(True)
    try:
        # Advance into bypass after 2 failed unattended send_to_background attempts.
        inp._wait_until_background()
        assert fake_handle.send_to_background.call_count == 2
        assert fake_handle.unattended_foreground_bypass is True
        # Must NOT strip stealth while unattended & idle.
        assert all(c.args != (False,) for c in fake_handle.set_stealth_background.call_args_list)

        # Clicks and mouse_to_blank must proceed invisibly without stalling.
        inp.mouse_click(100, 100)
        assert mouse_events == ["down", "up"]
        assert all(c.args != (False,) for c in fake_handle.set_stealth_background.call_args_list)
        inp.mouse_to_blank()
        assert all(c.args != (False,) for c in fake_handle.set_stealth_background.call_args_list)

        # The instant user activity appears (idle < 1.5s), bypass clears and stealth drops.
        idle["val"] = 0.2
        inp.mouse_to_blank()
        assert fake_handle.unattended_foreground_bypass is False
        fake_handle.set_stealth_background.assert_called_with(False)
    finally:
        inp.set_unattended_mode(False)


def test_window_move_synthetic_alt_tick_preserves_idle_time(monkeypatch) -> None:
    input_mod = importlib.import_module("module.automation.input_handlers.input")
    inp = WindowMoveInput()
    clock = {"now": 200.0}
    win_tick = {"tick": 50000, "last": 45000}

    monkeypatch.setattr(input_mod, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(input_mod.win32api, "GetTickCount", lambda: win_tick["tick"])
    monkeypatch.setattr(input_mod.win32api, "GetLastInputInfo", lambda: win_tick["last"])

    inp._synthetic_input_state = (45000, 120.0, 200.0)
    clock["now"] = 205.0
    assert inp._get_user_idle_seconds() == 125.0

    # Any real user input advances GetLastInputInfo() and immediately invalidates the synthetic snapshot.
    win_tick["last"] = 49900
    assert inp._get_user_idle_seconds() == 0.1
    assert inp._synthetic_input_state is None


def test_background_screenshot_keeps_stealth_during_unattended_fg_bypass() -> None:
    fake_handle = SimpleNamespace(
        hwnd=12345,
        isMinimized=False,
        isActive=True,
        isStealthBackground=True,
        isOffscreenParked=True,
        isTransparent=True,
        unattended_foreground_bypass=True,
        set_stealth_background=MagicMock(),
        set_window_transparent=MagicMock(),
        sync_user_resting_pos=MagicMock(),
        rect=lambda client=True: (0, 0, 100, 100),
    )
    fake_dc = MagicMock()
    fake_save_dc = MagicMock()
    fake_dc.CreateCompatibleDC.return_value = fake_save_dc
    fake_bmp = MagicMock()
    fake_bmp.CreateCompatibleBitmap.side_effect = RuntimeError("stop after stealth check")

    with (
        patch("module.automation.screenshot.screen.handle", fake_handle),
        patch("module.automation.screenshot.win32gui.GetWindowDC", return_value=99),
        patch("module.automation.screenshot.win32ui.CreateDCFromHandle", return_value=fake_dc),
        patch("module.automation.screenshot.win32ui.CreateBitmap", return_value=fake_bmp),
        patch("module.automation.screenshot.win32gui.DeleteObject"),
        patch("module.automation.screenshot.win32gui.ReleaseDC"),
    ):
        try:
            ScreenShot.background_screenshot(gray=True)
        except RuntimeError:
            pass

    fake_handle.set_stealth_background.assert_not_called()
    fake_handle.set_window_transparent.assert_not_called()


def test_back_init_menu_dismisses_event_popup_before_home_check(monkeypatch) -> None:
    bim = importlib.import_module("tasks.base.back_init_menu")
    state = {"popup": True, "clicks": []}

    def fake_click(name, **_kw):
        state["clicks"].append(name)
        if name == "home/close_event_popup_assets.png" and state["popup"]:
            state["popup"] = False
            return True
        if name == "home/window_assets.png":
            return True
        return False

    monkeypatch.setattr(bim, "sleep", lambda _s: None)
    monkeypatch.setattr(bim, "ensure_simulator_game_started", lambda: False)
    monkeypatch.setattr(bim, "retry", lambda: True)
    monkeypatch.setattr(bim.auto, "click_element", fake_click)
    monkeypatch.setattr(bim.auto, "find_element", lambda name, **_kw: name == "home/mail_assets.png")

    assert bim.back_init_menu() is True
    assert state["popup"] is False
    assert state["clicks"][0] == "home/close_event_popup_assets.png"
    assert "home/window_assets.png" in state["clicks"][1:]


def test_make_enkephalin_module_dismisses_event_popup_and_falls_back_to_esc(monkeypatch) -> None:
    mem = importlib.import_module("tasks.base.make_enkephalin_module")

    # Case 1: Known event popup X closes immediately and resets flow so panel opens.
    state = {"popup": True, "panel": False, "clicks": []}

    def fake_click_1(name, **_kw):
        state["clicks"].append(name)
        if name == "home/close_event_popup_assets.png" and state["popup"]:
            state["popup"] = False
            return True
        if name == "home/enkephalin_box_assets.png" and not state["popup"]:
            state["panel"] = True
            return True
        if name == "enkephalin/all_in_assets.png" and state["panel"]:
            return True
        return False

    fake_auto_1 = SimpleNamespace(
        get_restore_time=lambda: None,
        take_screenshot=lambda: np.zeros((10, 10), dtype=np.uint8),
        mouse_to_blank=MagicMock(),
        find_element=lambda name, **_kw: name == "enkephalin/all_in_assets.png" and state["panel"],
        click_element=fake_click_1,
        key_press=MagicMock(),
    )
    monkeypatch.setattr(mem, "auto", fake_auto_1)
    monkeypatch.setattr(mem, "sleep", lambda _s: None)
    monkeypatch.setattr(mem, "retry", lambda: True)

    assert mem.make_enkephalin_module(cancel=False, skip=False) is True
    assert state["popup"] is False
    assert state["clicks"][0] == "home/close_event_popup_assets.png"
    fake_auto_1.key_press.assert_not_called()

    # Case 2: Unknown modal blocks 3 consecutive box clicks -> aggressive close miss -> Esc dismisses popup.
    state2 = {"blocked": True, "panel": False, "esc": 0, "models": []}

    def fake_click_2(name, **kw):
        if name == "home/close_event_popup_assets.png":
            state2["models"].append(kw.get("model"))
            return False
        if name == "home/enkephalin_box_assets.png":
            if not state2["blocked"]:
                state2["panel"] = True
            return True
        if name == "enkephalin/all_in_assets.png" and state2["panel"]:
            return True
        return False

    def fake_key_press(key):
        if key == "esc":
            state2["esc"] += 1
            state2["blocked"] = False

    fake_auto_2 = SimpleNamespace(
        get_restore_time=lambda: None,
        take_screenshot=lambda: np.zeros((10, 10), dtype=np.uint8),
        mouse_to_blank=MagicMock(),
        find_element=lambda name, **_kw: name == "enkephalin/all_in_assets.png" and state2["panel"],
        click_element=fake_click_2,
        key_press=fake_key_press,
    )
    clock = {"now": 100.0}
    import time as time_mod

    monkeypatch.setattr(time_mod, "time", lambda: clock["now"])
    monkeypatch.setattr(mem, "sleep", lambda s: clock.__setitem__("now", clock["now"] + max(float(s), 0.6)))
    monkeypatch.setattr(mem, "auto", fake_auto_2)

    assert mem.make_enkephalin_module(cancel=False, skip=False) is True
    assert state2["esc"] == 1
    assert "aggressive" in state2["models"]
