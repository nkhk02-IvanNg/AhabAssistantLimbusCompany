import os
import threading
from collections.abc import Iterable

from module.after_completion_types import (
    ACTION_EXIT_AALC,
    ACTION_EXIT_EMULATOR,
    ACTION_EXIT_GAME,
    POWER_ACTION_HIBERNATE,
    POWER_ACTION_LOCK,
    POWER_ACTION_NONE,
    POWER_ACTION_SHUTDOWN,
    POWER_ACTION_SLEEP,
    normalize_after_actions,
    normalize_after_completion_config,
    normalize_power_action,
)
from module.config import cfg
from module.logger import log
from module.system.power import apply_power_keep_awake, run_power_action
from module.system.shell import run_command

__all__ = [
    "apply_power_keep_awake",
    "autodaily_exit_to_after_completion_config",
    "execute_abort_cleanup",
    "execute_after_completion",
    "get_after_completion_config",
    "is_unattended_run_active",
    "set_after_completion_config",
    "set_unattended_run_active",
    "suspend_completion_actions",
]

_completion_actions_suspended = threading.Event()
_unattended_run_active = threading.Event()


def set_unattended_run_active(active: bool) -> None:
    """标记当前是否处于无人值守（命令行/定时任务）运行态。"""
    if active:
        _unattended_run_active.set()
    else:
        _unattended_run_active.clear()


def is_unattended_run_active() -> bool:
    return _unattended_run_active.is_set()


def suspend_completion_actions(suspended: bool) -> None:
    """排队期间仅抑制执行阶段的收尾动作，不修改用户保存的配置。"""
    if suspended:
        _completion_actions_suspended.set()
    else:
        _completion_actions_suspended.clear()


def get_after_completion_config() -> tuple[list[str], str]:
    # 纯读用户配置：界面摘要与编辑器都依赖它，运行期抑制只在 execute_after_completion 生效。
    # 统一在这里做规范化，避免 UI/任务层各自处理动作协议。
    return normalize_after_completion_config(
        cfg.get_value("after_completion_actions", []),
        cfg.get_value("after_completion_power_action", POWER_ACTION_NONE),
    )


def set_after_completion_config(actions: Iterable[str] | None, power_action: str | None) -> None:
    normalized_actions, normalized_power = normalize_after_completion_config(actions, power_action)
    cfg.set_value("after_completion_actions", normalized_actions)
    cfg.set_value("after_completion_power_action", normalized_power)


def autodaily_exit_to_after_completion_config(exit_setting: list[bool] | tuple[bool, ...]) -> tuple[list[str], str]:
    """
    将 autodaily_task_exit([exit_game, exit_aalc, sleep, hibernate, shutdown, lock, exit_emulator]) 转换为统一动作配置。
    """
    values = list(exit_setting) if isinstance(exit_setting, (list, tuple)) else []
    original_len = len(values)
    while len(values) < 7:
        values.append(False)

    actions: list[str] = []
    if values[0]:
        actions.append(ACTION_EXIT_GAME)
        if original_len < 7:
            actions.append(ACTION_EXIT_EMULATOR)
    if original_len >= 7 and values[6]:
        actions.append(ACTION_EXIT_EMULATOR)
    if values[1]:
        actions.append(ACTION_EXIT_AALC)

    power_action = POWER_ACTION_NONE
    if values[5]:
        power_action = POWER_ACTION_LOCK
    elif values[4]:
        power_action = POWER_ACTION_SHUTDOWN
    elif values[3]:
        power_action = POWER_ACTION_HIBERNATE
    elif values[2]:
        power_action = POWER_ACTION_SLEEP

    return actions, power_action


def _kill_game_processes_psutil(process_name: str) -> bool:
    if not process_name:
        return False
    import psutil

    target = process_name.lower()
    killed = False
    for proc in psutil.process_iter(["name", "pid"]):
        try:
            name = (proc.info.get("name") or "").lower()
            if name == target:
                proc.kill()
                killed = True
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return killed


def _action_exit_game() -> None:
    from module.game_and_screen import game_process, screen

    if os.name != "nt":
        log.info("跳过退出游戏：仅支持 Windows")
        return

    if cfg.get_value("simulator", False):
        if cfg.get_value("simulator_type", 0) == 0:
            from module.automation.input_handlers.simulator.mumu_control import (
                MumuControl,
            )

            if MumuControl.connection_device is not None:
                MumuControl.connection_device.close_current_app()
        else:
            from module.automation.input_handlers.simulator.simulator_control import (
                SimulatorControl,
            )

            if SimulatorControl.connection_device is not None:
                SimulatorControl.connection_device.close_current_app()
        log.info("已执行：退出游戏（模拟器）")
        return

    if not game_process.check_game_alive():
        log.info("跳过退出游戏：游戏进程未运行")
        return

    try:
        hwnd = getattr(screen.handle, "hwnd", 0)
        if hwnd:
            try:
                import win32process
            except ImportError:
                win32process = None
            if win32process is not None:
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                if pid and pid > 0:
                    ret = run_command(["taskkill", "/F", "/PID", str(pid)])
                    if ret == 0:
                        log.info("已执行：退出游戏")
                        return
        # 兜底：按进程名结束
        game_process_name = cfg.get_value("game_process_name", "")
        ret = run_command(["taskkill", "/F", "/IM", game_process_name]) if game_process_name else 1
        if ret == 0:
            log.info("已执行：退出游戏（进程名兜底）")
        elif _kill_game_processes_psutil(game_process_name):
            log.info("已执行：退出游戏（psutil 兜底）")
        else:
            log.warning("退出游戏失败：未找到可关闭进程或权限不足")
    except Exception:
        log.exception("退出游戏失败")


def _action_exit_emulator() -> None:
    if not cfg.get_value("simulator", False):
        log.info("跳过退出模拟器：当前未启用模拟器模式")
        return
    simulator_type = cfg.get_value("simulator_type", 0)
    if simulator_type == 0:
        from module.automation.input_handlers.simulator.mumu_control import (
            MumuControl,
        )

        if MumuControl.connection_device is not None:
            MumuControl.connection_device.close_simulator()
            log.info("已执行：退出 MuMu 模拟器")
        else:
            log.info("跳过退出 MuMu：未建立连接")
    elif simulator_type == 1:
        from module.automation.input_handlers.simulator.simulator_control import (
            SimulatorControl,
        )

        if SimulatorControl.connection_device is not None:
            SimulatorControl.connection_device.close_simulator()
            log.info("已执行：退出 BlueStacks 5 模拟器")
        else:
            log.info("跳过退出 BlueStacks 5：未建立连接")
    else:
        log.error("退出模拟器失败：暂不支持非 MuMu 模拟器的整机关闭")


def execute_after_completion(actions: Iterable[str], power_action: str) -> bool:
    """
    执行结束后动作。
    返回值表示是否需要退出 AALC（由 exit_aalc 动作决定）。
    """
    if os.name != "nt":
        return False

    if _completion_actions_suspended.is_set():
        # 队列中仍有等待启动的任务：整体跳过本次收尾，
        # 避免退出 AALC / 关机 / 关模拟器打断后续排队任务。
        log.info("仍有排队中的自动任务，跳过本次结束后的收尾动作")
        return False

    normalized_actions = normalize_after_actions(actions)
    normalized_power = normalize_power_action(power_action)
    should_exit_aalc = ACTION_EXIT_AALC in normalized_actions

    for action in normalized_actions:
        if action == ACTION_EXIT_GAME:
            _action_exit_game()
        elif action == ACTION_EXIT_EMULATOR:
            _action_exit_emulator()
        elif action == ACTION_EXIT_AALC:
            # 在 finally 中统一退出，避免提前中断后续动作执行
            continue

    try:
        run_power_action(normalized_power.value)
    except Exception:
        log.exception("执行电源动作失败")

    return should_exit_aalc


def execute_abort_cleanup() -> bool:
    """无人值守定时任务因卡死或异常中止时的安全收尾。

    仅执行退出游戏/模拟器/AALC 等进程清理动作，跳过关机/休眠/锁屏等电源动作，
    避免游戏与 AALC 在无人值守异常后长期滞留，同时不触发意外电源操作。
    """
    if os.name != "nt" or not is_unattended_run_active():
        return False
    if _completion_actions_suspended.is_set():
        log.info("仍有排队中的自动任务，跳过本次异常中止收尾动作")
        return False

    actions, _ = get_after_completion_config()
    if not actions:
        return False
    log.warning(f"无人值守任务异常中止，执行安全收尾动作（跳过电源动作）: {actions}")
    return execute_after_completion(actions, POWER_ACTION_NONE)
