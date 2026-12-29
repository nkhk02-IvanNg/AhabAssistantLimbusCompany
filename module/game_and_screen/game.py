import os
import subprocess
import webbrowser
from time import sleep, time

import psutil

from module.config import cfg
from utils.os_flags import IS_WINDOWS
from utils.singletonmeta import SingletonMeta

if IS_WINDOWS:
    import win32gui


class Game(metaclass=SingletonMeta):
    def __init__(self, logger):
        self.game_path = cfg.game_path
        self.game_url = "steam://rungameid/1973530"
        self.log = logger
        self.process_name = cfg.game_process_name
        self.game_path_exists = True
        self.last_check_time = None
        self.check_in_short_time = 0
        self._last_launch_time = 0.0

    def did_launch_recently(self, window: float = 45.0) -> bool:
        """判断近期是否由脚本主动拉起过游戏。"""
        return self._last_launch_time > 0.0 and (time() - self._last_launch_time) <= window

    def _resolve_steam_exe(self) -> str | None:
        """定位本机 steam.exe 路径，以便通过 -applaunch 传递 -force-d3d11 等启动参数。"""
        if os.name == "nt":
            try:
                import winreg

                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                    steam_exe, _ = winreg.QueryValueEx(key, "SteamExe")
                if steam_exe:
                    normalized = os.path.normpath(str(steam_exe))
                    if os.path.exists(normalized):
                        return normalized
            except OSError:
                pass
        for proc in psutil.process_iter(["name", "exe"]):
            try:
                if (proc.info.get("name") or "").lower() == "steam.exe":
                    exe_path = proc.info.get("exe")
                    if exe_path and os.path.exists(exe_path):
                        return exe_path
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        default_steam = r"C:\Program Files (x86)\Steam\steam.exe"
        return default_steam if os.path.exists(default_steam) else None

    def check_game_alive(self):
        """检查游戏是否存活：进程与主窗口都在才算存活。

        仅有进程不等于游戏正常——崩溃残留的"僵尸进程"没有窗口，
        会骗过启动逻辑导致永远无法真正重启，这里顺手清理。
        刚启动的游戏还没来得及创建窗口，给宽限期避免误杀。
        """
        for proc in psutil.process_iter(["name", "pid"]):
            try:
                # 获取进程的可执行文件名（如 "notepad.exe"）
                proc_name = proc.info["name"]
                # 精确匹配进程名（区分大小写，取决于系统）
                if self.process_name in proc_name:
                    if win32gui.FindWindow("UnityWndClass", cfg.game_title_name):
                        self.log.debug(f"游戏已启动：{self.process_name}，进程ID：{proc.pid}")
                        return True
                    if time() - proc.create_time() < 180:
                        # 正在启动的游戏进程窗口尚未创建，视为存活
                        return True
                    # 进程在但窗口长期缺失 = 僵尸进程，清理后以便重新启动
                    self.log.warning(f"发现无窗口的僵尸游戏进程 {proc.pid}，正在清理")
                    psutil.Process(proc.pid).kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                # 忽略已终止、无权限或僵尸进程
                continue
        return False

    def start_game(self) -> bool:
        """启动游戏"""
        if self.check_game_alive():
            if self.last_check_time is None or time() - self.last_check_time > 60:
                self.last_check_time = time()
                self.check_in_short_time = 0
            else:
                self.check_in_short_time += 1
            if self.check_in_short_time > 5:
                from tasks.base.retry import kill_game

                kill_game()
                self.check_in_short_time = 0
            else:
                return True

        if time() - self._last_launch_time < 20:
            self.log.debug("20 秒内已发起过游戏启动请求，等待进程拉起")
            for _ in range(10):
                if self.check_game_alive():
                    return True
                sleep(1)
            return self.check_game_alive()

        if not os.path.exists(self.game_path):
            self.log.error(f"游戏路径不存在：{self.game_path}，使用steam命令启动...")
            self.game_path_exists = False

        try:
            self._last_launch_time = time()
            steam_exe = self._resolve_steam_exe()
            if steam_exe:
                subprocess.Popen([steam_exe, "-applaunch", "1973530", "-force-d3d11"])
                self.log.info(f"使用 Steam 启动游戏（-force-d3d11）：{steam_exe}")
            else:
                # 兜底：调用系统打开 Steam 协议 URL
                webbrowser.open(self.game_url)
                self.log.info("使用steam命令启动游戏")
            for _ in range(15):
                if self.check_game_alive():
                    return True
                sleep(1)
            if self.game_path_exists:
                try:
                    subprocess.Popen(
                        [self.game_path, "-force-d3d11"],
                        cwd=os.path.dirname(self.game_path) or None,
                    )
                except OSError:
                    os.startfile(self.game_path)
                self.log.info(f"Steam 唤起超时，改由可执行路径启动（-force-d3d11）：{self.game_path}")
                for _ in range(8):
                    if self.check_game_alive():
                        return True
                    sleep(1)
            return True
        except Exception as e:
            self.log.error(f"启动游戏时发生错误：{e}")
        return False
