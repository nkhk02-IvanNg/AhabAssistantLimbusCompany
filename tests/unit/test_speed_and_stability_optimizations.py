"""Unit tests for speed and stability optimizations (V1.6.2.8)."""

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
