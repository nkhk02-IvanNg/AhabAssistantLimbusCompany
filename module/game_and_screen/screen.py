import ctypes
import os
from ctypes import wintypes
from time import sleep
from typing import TYPE_CHECKING, Callable, overload

from module.config import cfg
from module.logger import log
from utils.os_flags import IS_WINDOWS
from utils.singletonmeta import SingletonMeta

if IS_WINDOWS:
    import pywintypes
    import win32api
    import win32con
    import win32gui
    import win32process

if TYPE_CHECKING:
    from .game import Game

_GUI_INMOVESIZE = 0x0002
_WS_EX_NOACTIVATE = 0x08000000
_WS_EX_APPWINDOW = 0x00040000
_ERROR_INVALID_WINDOW_HANDLE = 1400


def _is_invalid_hwnd_error(exc: BaseException) -> bool:
    """判断异常是否为 Win32 ERROR_INVALID_WINDOW_HANDLE (1400)。"""
    if not IS_WINDOWS:
        return False
    if isinstance(exc, pywintypes.error):
        winerror = getattr(exc, "winerror", None)
        if winerror == _ERROR_INVALID_WINDOW_HANDLE:
            return True
        if exc.args and exc.args[0] == _ERROR_INVALID_WINDOW_HANDLE:
            return True
    return False


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


class Handle:
    """提供统一的获取窗口信息的接口"""

    _hwnd: int = 0
    _transparent = False
    _stealth_background = False
    _stealth_saved_ex_style: int | None = None
    _park_saved_pos: tuple[int, int] | None = None
    _is_offscreen_parked = False
    _unattended_foreground_bypass = False
    last_synthetic_alt_tick: int | None = None

    def __init__(self):
        self._enum_windows_list = []

    def _reset_stealth_state(self) -> None:
        self._transparent = False
        self._stealth_background = False
        self._stealth_saved_ex_style = None
        self._park_saved_pos = None
        self._is_offscreen_parked = False
        self._unattended_foreground_bypass = False

    def init_handle(
        self,
        title: str = "LimbusCompany",
        class_name: str = "UnityWndClass",
        *,
        log_on_miss: bool = True,
    ) -> int:
        """获取窗口句柄"""
        prev_hwnd = self._hwnd
        hwnd = win32gui.FindWindow(class_name, title)
        if hwnd:
            self._hwnd = hwnd
        else:
            self._hwnd = 0
            try:
                self._enum_windows_list.clear()
                win32gui.EnumWindows(self._enum_windows_callback, None)
            except win32gui.error:
                pass
            except Exception as e:
                log.error(f"枚举窗口时发生错误: {e}", stacklevel=3)
            if self._hwnd == 0:
                if log_on_miss:
                    log.error("未能获取到游戏窗口", stacklevel=3)
                else:
                    log.debug("未能获取到游戏窗口", stacklevel=3)
                log.debug(f"枚举窗口列表: {self._enum_windows_list}")
                self._enum_windows_list.clear()
        if self._hwnd != prev_hwnd:
            self._reset_stealth_state()
        return self._hwnd

    def _enum_windows_callback(self, hwnd, _):
        """该函数于GUI线程中返回停止信号固定触发`win32gui.error`报错, 外部调用务必捕获异常, 以防崩溃"""
        class_name = win32gui.GetClassName(hwnd)
        window_text = win32gui.GetWindowText(hwnd)

        if class_name == "UnityWndClass" and window_text == "LimbusCompany":
            self._enum_windows_list.append(f"hwnd: {hwnd}, class_name: {class_name}, window_text: {window_text}")
            log.debug(f"在枚举窗口中找到匹配的窗口: {hwnd}", stacklevel=4)
            self._hwnd = hwnd
            self._enum_windows_list.clear()
            return False  # 停止枚举
        elif class_name == "UnityWndClass" or window_text == "LimbusCompany":
            self._enum_windows_list.append(f"hwnd: {hwnd}, class_name: {class_name}, window_text: {window_text}")
        return True  # 继续枚举

    @property
    def hwnd(self) -> int:
        """获取窗口句柄"""
        if self._hwnd == 0:
            if cfg.config.simulator:
                log.debug("模拟器模式下无法获取窗口句柄", stacklevel=3)
            else:
                self.init_handle()
        elif not win32gui.IsWindow(self._hwnd):
            log.warning(f"窗口句柄无效，可能窗口已关闭，重新获取, 当前句柄为 {self._hwnd}", stacklevel=3)
            self.init_handle()
            if win32gui.IsWindow(self._hwnd):
                log.info(f"重新获取窗口句柄成功, 新句柄为 {self._hwnd}", stacklevel=3)
        return self._hwnd

    @property
    def isTransparent(self) -> bool:
        """判断窗口是否透明"""
        return self._transparent

    @property
    def isStealthBackground(self) -> bool:
        """判断窗口是否处于隐身穿透后台模式"""
        return self._stealth_background

    @property
    def isOffscreenParked(self) -> bool:
        """判断窗口是否已停泊到屏幕外"""
        return self._is_offscreen_parked

    @property
    def unattended_foreground_bypass(self) -> bool:
        """无人值守下系统持续拒绝释放前台焦点时，是否允许保持隐身后台继续执行。"""
        return self._unattended_foreground_bypass

    def set_unattended_foreground_bypass(self, enabled: bool) -> None:
        self._unattended_foreground_bypass = bool(enabled)

    @property
    def isMinimized(self) -> bool:
        """判断窗口是否最小化"""
        hwnd = self.hwnd
        if hwnd == 0:
            return False
        try:
            return bool(win32gui.IsIconic(hwnd))
        except Exception as e:
            if _is_invalid_hwnd_error(e):
                self._hwnd = 0
                self._reset_stealth_state()
                return False
            raise

    @property
    def isActive(self) -> bool:
        """判断窗口是否为活动窗口"""
        hwnd = self.hwnd
        if hwnd == 0:
            return False
        return hwnd == win32gui.GetForegroundWindow()

    def rect(self, client: bool = False) -> tuple[int, int, int, int]:
        """获取窗口位置和大小

        Parameters
        ---
        client: bool
            是否获取客户区大小，默认为`False`
        """
        hwnd = self.hwnd
        if hwnd == 0:
            return (0, 0, 0, 0)
        if client:
            _, _, width, height = win32gui.GetClientRect(hwnd)
            x, y = win32gui.ClientToScreen(hwnd, (0, 0))
            return (x, y, x + width, y + height)
        return win32gui.GetWindowRect(hwnd)

    def width(self, client: bool = False) -> int:
        """获取窗口宽度

        Parameters
        ---
        client: bool
            是否获取客户区大小，默认为`False`
        """
        if self.hwnd == 0:
            return 0
        rect = self.rect(client)
        return rect[2] - rect[0]

    def height(self, client: bool = False) -> int:
        """获取窗口高度

        Parameters
        ---
        client: bool
            是否获取客户区大小，默认为`False`
        """
        if self.hwnd == 0:
            return 0
        rect = self.rect(client)
        return rect[3] - rect[1]

    @property
    def monitor_info(self) -> dict:
        """获取窗口所在显示器的信息"""
        if self.hwnd == 0:
            return {
                "Monitor": (0, 0, 0, 0),
                "Work": (0, 0, 0, 0),
                "Flags": 0,
                "Device": "Unknown",
            }
        monitor_info = win32api.GetMonitorInfo(win32api.MonitorFromWindow(self.hwnd, win32con.MONITOR_DEFAULTTONEAREST))
        return monitor_info

    def monitor_size(self, get_work: bool = False) -> tuple[int, int]:
        """获取窗口所在显示器的分辨率

        Parameters
        ---
        get_work: bool
            是否获取工作区分辨率，默认为`False`
        """
        info = self.monitor_info
        if get_work:
            rect = info["Work"]
        else:
            rect = info["Monitor"]
        width = rect[2] - rect[0]
        height = rect[3] - rect[1]
        return width, height

    def setForeground(self) -> None:
        """将窗口设为前台窗口"""
        hwnd = self.hwnd
        if hwnd == 0:
            return
        win32gui.SetForegroundWindow(hwnd)

    def setMaximized(self, value: bool = True) -> None:
        """最大化窗口"""
        hwnd = self.hwnd
        if hwnd == 0:
            return
        if value:
            win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
        else:
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)

    def switchFullScreenMode(self) -> bool:
        """切换全屏模式 (发送Alt+Enter)"""
        hwnd = self.hwnd
        if hwnd == 0:
            return False

        if self.isMinimized:
            self.restore()
            sleep(0.5)
        # 模拟按下
        win32api.PostMessage(hwnd, win32con.WM_SYSKEYDOWN, win32con.VK_RETURN, 0x00000001)
        sleep(0.05)
        win32api.PostMessage(hwnd, win32con.WM_SYSKEYUP, win32con.VK_RETURN, 0xC0000001)
        return True

    def restore(self) -> None:
        """恢复窗口"""
        hwnd = self.hwnd
        if hwnd == 0:
            return
        try:
            win32gui.ShowWindow(hwnd, win32con.SW_SHOWNOACTIVATE)
        except Exception as e:
            if _is_invalid_hwnd_error(e):
                self._hwnd = 0
                self._reset_stealth_state()
                return
            raise

    @overload
    def client_to_window(self, x: int, y: int, /) -> tuple[int, int]: ...
    @overload
    def client_to_window(
        self,
        x: int,
        y: int,
        /,
        client_rect: tuple[int, int, int, int],
        window_rect: tuple[int, int, int, int],
    ) -> tuple[int, int]: ...
    def client_to_window(
        self,
        x: int,
        y: int,
        /,
        client_rect: tuple[int, int, int, int] | None = None,
        window_rect: tuple[int, int, int, int] | None = None,
    ) -> tuple[int, int]:
        """将客户区屏幕坐标转换为窗口外框屏幕坐标"""
        if self.hwnd == 0:
            return (x, y)
        if client_rect is None or window_rect is None:
            client_rect = self.rect(True)
            window_rect = self.rect(False)

        x_diff = window_rect[0] - client_rect[0]
        y_diff = window_rect[1] - client_rect[1]
        return (x + x_diff, y + y_diff)

    def mouse_pos_to_client_mouse(self, x: int, y: int) -> tuple[int, int]:
        """将鼠标坐标转换为客户区坐标"""
        if self.hwnd == 0:
            return (x, y)
        client_rect = self.rect(True)
        return (x - client_rect[0], y - client_rect[1])

    def set_window_pos(
        self,
        x: int,
        y: int,
        *,
        no_activate: bool | None = None,
        no_redraw: bool = False,
    ) -> None:
        """将窗口移动到屏幕坐标 (x, y)"""
        hwnd = self.hwnd
        if hwnd == 0:
            return
        x = int(x)
        y = int(y)
        if no_activate is None:
            no_activate = bool(cfg.background_click)
        flags = win32con.SWP_NOSIZE | win32con.SWP_NOZORDER
        if no_activate:
            flags |= win32con.SWP_NOACTIVATE | win32con.SWP_NOSENDCHANGING
        if no_redraw:
            flags |= win32con.SWP_NOREDRAW
        try:
            win32gui.SetWindowPos(
                hwnd,
                None,
                x,
                y,
                0,
                0,
                flags,
            )
        except Exception as e:
            if _is_invalid_hwnd_error(e):
                self._hwnd = 0
                self._reset_stealth_state()
                return
            raise

    def bring_window_into_view(self, work_area: bool = False) -> None:
        """将窗口移动到屏幕可见区域"""
        if self._is_offscreen_parked or self._stealth_background:
            return
        rect = self.rect(True)
        window_rect = self.rect(False)
        monitor_info = self.monitor_info
        left, top, right, bottom = monitor_info["Work"] if work_area else monitor_info["Monitor"]
        need_x = rect[0]
        need_y = rect[1]
        if rect[2] > right:
            need_x = right - (rect[2] - rect[0])
        elif rect[0] < left:
            need_x = left

        if rect[3] > bottom:
            need_y = bottom - (rect[3] - rect[1])
        elif rect[1] < top:
            need_y = top
        elif rect[1] == top:
            if cfg.set_win_position == "free":
                if rect[3] - rect[1] != bottom - top:
                    need_y = (
                        top - self.client_to_window(0, 0, client_rect=rect, window_rect=window_rect)[1]
                    )  # 防止标题栏不在窗口内

        x, y = self.client_to_window(need_x, need_y, client_rect=rect, window_rect=window_rect)
        if need_x != rect[0] or need_y != rect[1]:
            self.set_window_pos(x, y)

    def set_window_transparent(self, transparent: bool = True) -> None:
        """设置窗口是否透明, 同时设置鼠标穿透"""
        hwnd = self.hwnd
        if hwnd == 0:
            self._transparent = False
            return
        if not cfg.background_click:
            transparent = False

        try:
            ex_style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            if not (ex_style & win32con.WS_EX_LAYERED) and transparent:
                ex_style = ex_style | win32con.WS_EX_LAYERED
                win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, ex_style)

            if transparent:
                ex_style |= win32con.WS_EX_LAYERED
                ex_style |= win32con.WS_EX_TRANSPARENT
                win32gui.SetLayeredWindowAttributes(hwnd, 0, 0, win32con.LWA_ALPHA)
            else:
                ex_style &= ~win32con.WS_EX_LAYERED
                ex_style &= ~win32con.WS_EX_TRANSPARENT
            win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, ex_style)
            self._transparent = transparent
        except Exception as e:
            if _is_invalid_hwnd_error(e):
                log.debug(f"切换窗口透明模式时窗口句柄已失效 (hwnd={hwnd})，已重置状态")
                self._hwnd = 0
                self._reset_stealth_state()
                return
            raise

    def _clamp_to_work_area(self, px: int, py: int) -> tuple[int, int]:
        work = self.monitor_info["Work"]
        win_w = max(1, self.width())
        win_h = max(1, self.height())
        min_x = work[0]
        max_x = max(min_x, work[2] - min(win_w, work[2] - work[0]))
        min_y = work[1]
        max_y = max(min_y, work[3] - min(win_h, work[3] - work[1]))
        return max(min_x, min(int(px), max_x)), max(min_y, min(int(py), max_y))

    def _is_rect_offscreen(self) -> bool:
        if self.hwnd == 0 or self.isMinimized:
            return False
        left, top, _, _ = self.rect()
        work = self.monitor_info["Work"]
        return (
            left < work[0] - 20
            or top < work[1] - 20
            or left > work[2] - 200
            or top > work[3] - 100
        )

    def is_user_dragging_window(self) -> bool:
        """判断用户是否正在拖动/缩放游戏窗口，或在前台按住鼠标左键操作。"""
        hwnd = self.hwnd
        if hwnd == 0:
            return False
        try:
            tid, _ = win32process.GetWindowThreadProcessId(hwnd)
            info = _GUITHREADINFO()
            info.cbSize = ctypes.sizeof(_GUITHREADINFO)
            if ctypes.windll.user32.GetGUIThreadInfo(tid, ctypes.byref(info)):
                if (info.flags & _GUI_INMOVESIZE) or info.hwndMoveSize:
                    return True
        except Exception:
            pass
        if self.isActive:
            try:
                if win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000:
                    return True
            except Exception:
                pass
        return False

    def sync_user_resting_pos(self) -> None:
        """当窗口正常可见且位于屏幕内时，同步记录用户拖动后的停放位置。"""
        if self.hwnd == 0 or self._stealth_background or self._is_offscreen_parked or self.isMinimized:
            return
        if not self._is_rect_offscreen():
            self._park_saved_pos = self.rect()[:2]

    def ensure_window_visible_on_screen(self) -> None:
        """若游戏窗口因异常停止或对齐停留在屏幕边缘外，强制归位到可见工作区。"""
        hwnd = self.hwnd
        if hwnd == 0 or self.isMinimized:
            return
        try:
            if self._is_offscreen_parked or self._is_rect_offscreen():
                if self._park_saved_pos is not None:
                    px, py = self._clamp_to_work_area(*self._park_saved_pos)
                else:
                    work = self.monitor_info["Work"]
                    px, py = self._clamp_to_work_area(
                        work[0] + max(0, (work[2] - work[0] - self.width()) // 2),
                        work[1] + max(0, (work[3] - work[1] - self.height()) // 2),
                    )
                win32gui.SetWindowPos(
                    hwnd,
                    None,
                    px,
                    py,
                    0,
                    0,
                    win32con.SWP_NOSIZE
                    | win32con.SWP_NOZORDER
                    | win32con.SWP_NOACTIVATE
                    | win32con.SWP_NOSENDCHANGING,
                )
                self._is_offscreen_parked = False
        except Exception as e:
            if _is_invalid_hwnd_error(e):
                log.debug(f"归位窗口时窗口句柄已失效 (hwnd={hwnd})，已重置状态")
                self._hwnd = 0
                self._reset_stealth_state()
                return
            raise

    def set_stealth_background(self, enabled: bool = True) -> None:
        """切换隐身穿透后台模式（透明、鼠标穿透、置于底层、不抢焦点）。"""
        hwnd = self.hwnd
        if hwnd == 0:
            self._reset_stealth_state()
            return
        try:
            if enabled:
                if not cfg.background_click:
                    return
                if not self._stealth_background:
                    if self._stealth_saved_ex_style is None:
                        self._stealth_saved_ex_style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
                    if not self._is_offscreen_parked and not self.isMinimized and not self._is_rect_offscreen():
                        self._park_saved_pos = self.rect()[:2]
                ex_style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
                # 加上 WS_EX_NOACTIVATE 防止最小化 AALC 或其他窗口时被 Windows 自动推到前台；
                # 同时保留 WS_EX_APPWINDOW 确保任务栏图标可见。
                ex_style |= (
                    win32con.WS_EX_LAYERED
                    | win32con.WS_EX_TRANSPARENT
                    | _WS_EX_NOACTIVATE
                    | _WS_EX_APPWINDOW
                )
                win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, ex_style)
                win32gui.SetLayeredWindowAttributes(hwnd, 0, 0, win32con.LWA_ALPHA)
                win32gui.SetWindowPos(
                    hwnd,
                    win32con.HWND_BOTTOM,
                    0,
                    0,
                    0,
                    0,
                    win32con.SWP_NOMOVE
                    | win32con.SWP_NOSIZE
                    | win32con.SWP_NOACTIVATE
                    | win32con.SWP_NOSENDCHANGING
                    | win32con.SWP_NOREDRAW,
                )
                self._transparent = True
                self._stealth_background = True
            else:
                if self._stealth_saved_ex_style is not None:
                    ex_style = self._stealth_saved_ex_style & ~(
                        win32con.WS_EX_LAYERED | win32con.WS_EX_TRANSPARENT | _WS_EX_NOACTIVATE
                    )
                else:
                    ex_style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
                    ex_style &= ~(win32con.WS_EX_LAYERED | win32con.WS_EX_TRANSPARENT | _WS_EX_NOACTIVATE)
                win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, ex_style)
                self.ensure_window_visible_on_screen()
                win32gui.SetWindowPos(
                    hwnd,
                    None,
                    0,
                    0,
                    0,
                    0,
                    win32con.SWP_NOMOVE
                    | win32con.SWP_NOSIZE
                    | win32con.SWP_NOZORDER
                    | win32con.SWP_NOACTIVATE
                    | win32con.SWP_FRAMECHANGED,
                )
                self._transparent = False
                self._stealth_background = False
                self._is_offscreen_parked = False
                self._stealth_saved_ex_style = None
                self._unattended_foreground_bypass = False
        except Exception as e:
            if _is_invalid_hwnd_error(e):
                log.warning(f"切换隐身后台模式时窗口句柄已失效 (hwnd={hwnd})，已重置状态")
                self._hwnd = 0
                self._reset_stealth_state()
                return
            raise

    def park_offscreen(self) -> tuple[int, int] | None:
        """将后台窗口停泊到显示器外侧，彻底避免物理鼠标悬停触发游戏提示框。"""
        hwnd = self.hwnd
        if hwnd == 0:
            return None
        try:
            if self._park_saved_pos is None and not self._is_offscreen_parked and not self.isMinimized:
                self._park_saved_pos = self.rect()[:2]
            # 使用虚拟桌面总边界，避免多显示器环境下停泊到副屏可见区域
            vx = win32api.GetSystemMetrics(win32con.SM_XVIRTUALSCREEN)
            vy = win32api.GetSystemMetrics(win32con.SM_YVIRTUALSCREEN)
            vw = win32api.GetSystemMetrics(win32con.SM_CXVIRTUALSCREEN)
            park_x = int(vx + vw + 200)
            park_y = int(vy)
            win32gui.SetWindowPos(
                hwnd,
                win32con.HWND_BOTTOM,
                park_x,
                park_y,
                0,
                0,
                win32con.SWP_NOSIZE
                | win32con.SWP_NOACTIVATE
                | win32con.SWP_NOSENDCHANGING
                | win32con.SWP_NOREDRAW,
            )
            self._is_offscreen_parked = True
            return (park_x, park_y)
        except Exception as e:
            if _is_invalid_hwnd_error(e):
                log.debug(f"停泊后台窗口时窗口句柄已失效 (hwnd={hwnd})，已重置状态")
                self._hwnd = 0
                self._reset_stealth_state()
                return None
            raise

    def _find_focus_targets(self, exclude_hwnd: int) -> list[int]:
        """收集可安全接管前台焦点的候选窗口：优先本进程可见主窗口，其次任务栏/桌面。"""
        targets: list[int] = []
        own_pid = os.getpid()

        def _enum_own(cand: int, _extra) -> bool:
            if cand != exclude_hwnd and win32gui.IsWindowVisible(cand):
                try:
                    _, pid = win32process.GetWindowThreadProcessId(cand)
                    if pid == own_pid and win32gui.GetWindowText(cand):
                        targets.append(cand)
                except Exception:
                    pass
            return True

        try:
            win32gui.EnumWindows(_enum_own, None)
        except Exception:
            pass
        for cls_name in ("Shell_TrayWnd", "Progman"):
            try:
                cand = win32gui.FindWindow(cls_name, None)
                if cand and cand != exclude_hwnd and cand not in targets:
                    targets.append(cand)
            except Exception:
                pass
        return targets

    def _try_focus_target(self, fg_hwnd: int, target_hwnd: int) -> tuple[bool, int]:
        """尝试将系统前台焦点转移到 target_hwnd，返回 (SetForegroundWindow 结果, Win32 错误码)。"""
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None)
        target_tid = user32.GetWindowThreadProcessId(target_hwnd, None)
        cur_tid = kernel32.GetCurrentThreadId()
        attached_tids: list[int] = []
        ok = False
        err = 0
        try:
            for tid in (fg_tid, target_tid):
                if tid and tid != cur_tid and tid not in attached_tids:
                    if user32.AttachThreadInput(tid, cur_tid, True):
                        attached_tids.append(tid)
            kernel32.SetLastError(0)
            ok = bool(user32.SetForegroundWindow(int(target_hwnd)))
            err = int(kernel32.GetLastError())
        except Exception:
            err = int(kernel32.GetLastError())
        finally:
            for tid in reversed(attached_tids):
                try:
                    user32.AttachThreadInput(tid, cur_tid, False)
                except Exception:
                    pass
        return ok, err

    def _tap_alt_for_foreground_unlock(self) -> None:
        """仅在无人值守且用户长期无操作时轻点一次 Alt，以解除 Windows ForegroundLockTimeout。"""
        user32 = ctypes.windll.user32
        vk_menu = 0x12
        keyeventf_keyup = 0x0002
        try:
            user32.keybd_event(vk_menu, 0, 0, 0)
        finally:
            try:
                user32.keybd_event(vk_menu, 0, keyeventf_keyup, 0)
            except Exception:
                pass
        sleep(0.02)
        try:
            self.last_synthetic_alt_tick = int(win32api.GetLastInputInfo())
        except Exception:
            self.last_synthetic_alt_tick = None

    def send_to_background(self, *, allow_alt_unlock: bool = False, quiet: bool = False) -> bool:
        """将刚冷启动/重启弹出前台的游戏窗口退回无抢鼠标隐身后台，释放系统前台焦点。

        避免使用 SW_HIDE，防止息盖无活跃显示器时刺激 Unity/DXGI 崩溃。
        """
        hwnd = self.hwnd
        if hwnd == 0 or not cfg.background_click:
            return False
        self.last_synthetic_alt_tick = None
        self.set_stealth_background(True)
        self.park_offscreen()
        targets: list[int] = []
        attempt_errors: list[str] = []
        if self.isActive:
            targets = self._find_focus_targets(hwnd)
            passes = (False, True) if (allow_alt_unlock and targets) else (False,)
            for use_alt in passes:
                if use_alt:
                    self._tap_alt_for_foreground_unlock()
                for target_hwnd in targets:
                    ok, err = self._try_focus_target(hwnd, target_hwnd)
                    if not ok:
                        attempt_errors.append(f"{target_hwnd}:alt={int(use_alt)}:err={err}")
                    for _ in range(6):
                        if not self.isActive:
                            break
                        sleep(0.05)
                    if not self.isActive:
                        break
                if not self.isActive:
                    break
        if self.isActive:
            try:
                win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
            except Exception as e:
                if _is_invalid_hwnd_error(e):
                    self._hwnd = 0
                    self._reset_stealth_state()
                    return False
                raise
            for _ in range(20):
                if not self.isActive:
                    break
                sleep(0.05)
            if self.hwnd == 0:
                return False
            if not self.isActive:
                self.restore()
                sleep(0.05)
                self.set_stealth_background(True)
                self.park_offscreen()
        if self.hwnd == 0:
            return False
        if self.isActive and not quiet:
            try:
                fg_after = win32gui.GetForegroundWindow()
            except Exception:
                fg_after = -1
            err_summary = ",".join(attempt_errors) if attempt_errors else "none"
            log.warning(
                f"退回后台未释放前台焦点: hwnd={hwnd}, fg={fg_after}, iconic={self.isMinimized}, "
                f"targets={targets}, errors={err_summary}"
            )
        return not self.isActive


class Screen(metaclass=SingletonMeta):
    def __init__(self, title: str, game: "Game"):
        self.title = title
        self.game = game
        self.handle = Handle()
        self._stop_callback: Callable[[], None] | None = None

    def set_stop_callback(self, callback: Callable[[], None] | None) -> None:
        self._stop_callback = callback

    def init_handle(self) -> bool:
        try:
            self.handle.init_handle(self.title, log_on_miss=False)
            if self.handle._hwnd != 0:
                return True
            log.info(f"未能获取到游戏窗口: {self.title},尝试启动游戏")
            if not self.game.check_game_alive():
                self.game.start_game()
            for _ in range(30):
                self.handle.init_handle(self.title, log_on_miss=False)
                if self.handle._hwnd != 0:
                    return True
                sleep(1)

            log.error(f"未能获取到游戏窗口: {self.title}")
            return False
        except Exception as e:
            log.error(f"未能获取到游戏窗口: {e}")
            return False

    def set_win(self) -> None:
        """设置窗口大小与位置"""

        def _set_win():
            # 如果窗口最小化或不可见，先将其恢复
            if self.handle.isMinimized or (not self.handle.isActive and not cfg.background_click):
                self.handle.restore()
            # 将窗口设为活动窗口
            if not cfg.background_click:
                self.handle.setForeground()
            self.set_win_size = cfg.set_win_size
            self.set_win_position = cfg.set_win_position
            if cfg.set_windows:
                self.check_win_size(self.set_win_size)
                self.reduce_miscontact(self.set_win_position)
                self.adjust_win_size((int(self.set_win_size * 16 / 9), self.set_win_size))
                self.adjust_win_position(self.set_win_position)

        _set_win()
        for _ in range(20):
            try:
                if self.handle.hwnd == 0:
                    log.warning("设置窗口期间游戏窗口已关闭，中止窗口尺寸重试")
                    break
                width = self.handle.width(True)
                height = self.handle.height(True)
                if width != int(cfg.set_win_size * 16 / 9) or height != cfg.set_win_size:
                    _set_win()
                    sleep(1)
                else:
                    break
            except Exception as e:
                log.error(f"设置窗口出错: {e}")
                if _is_invalid_hwnd_error(e):
                    self.handle._hwnd = 0
                    self.handle._reset_stealth_state()
                    break
                sleep(1)

    def reduce_miscontact(self, pos_style: str) -> None:
        """通过调整窗口置顶减少误触"""
        # 获取适用于win32gui与win32con的窗口句柄
        hwnd = self.handle.hwnd

        # 设置窗口始终置顶
        if not cfg.background_click:
            win32gui.SetWindowPos(
                hwnd,
                win32con.HWND_TOPMOST,
                0,
                0,
                0,
                0,
                win32con.SWP_NOMOVE | win32con.SWP_NOSIZE,
            )
        # 获取窗口的当前样式属性值
        style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
        # 移除窗口的可调整大小的边框，使得窗口大小固定
        style &= ~win32con.WS_THICKFRAME
        if pos_style != "free":
            # # 移除窗口的标题栏
            style &= ~win32con.WS_CAPTION
            # 移除窗口的单行边框
            style &= ~win32con.WS_BORDER
        # 位运算符 &= 结合按位取反操作符 ~
        # 将 win32con.WS_SIZEBOX、win32con.WS_MAXIMIZEBOX 这常量对应的位设置为 0，
        # 移除窗口大小调整框、最大化按钮
        style &= ~(win32con.WS_SIZEBOX | win32con.WS_MAXIMIZEBOX)
        # 将修改后的样式值 style 应用到窗口的样式属性上
        win32gui.SetWindowLong(hwnd, win32con.GWL_STYLE, style)
        frame_flags = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOZORDER | win32con.SWP_FRAMECHANGED
        if cfg.background_click:
            frame_flags |= win32con.SWP_NOACTIVATE
        win32gui.SetWindowPos(
            hwnd,
            None,
            0,
            0,
            0,
            0,
            frame_flags,
        )
        sleep(0.1)  # 确保样式修改生效

    def adjust_win_size(self, set_win_size: tuple[int, int] = (1920, 1080)) -> None:
        """调整窗口大小"""
        hwnd = self.handle.hwnd
        client_width, client_height = set_win_size

        # 获取当前窗口和客户区大小
        window_rect = win32gui.GetWindowRect(hwnd)
        client_rect = win32gui.GetClientRect(hwnd)
        if self.handle.client_to_window(0, 0) != (0, 0):
            # 计算边框和标题栏厚度
            window_width = window_rect[2] - window_rect[0]
            window_height = window_rect[3] - window_rect[1]
            current_client_width = client_rect[2]
            current_client_height = client_rect[3]

            width_diff = window_width - current_client_width
            height_diff = window_height - current_client_height

            # 计算需要的窗口大小
            required_window_width = client_width + width_diff
            required_window_height = client_height + height_diff
        else:
            required_window_width = client_width
            required_window_height = client_height
        # 设置窗口
        size_flags = win32con.SWP_NOZORDER | win32con.SWP_NOMOVE
        if cfg.background_click:
            size_flags |= win32con.SWP_NOACTIVATE
        win32gui.SetWindowPos(
            hwnd,
            None,
            0,
            0,
            required_window_width,
            required_window_height,
            size_flags,
        )

    def adjust_win_position(self, set_win_position: str = "free") -> None:
        """调整窗口位置"""
        if set_win_position == "free":
            return
        hwnd = self.handle.hwnd
        monitor_info = self.handle.monitor_info
        is_back: bool = cfg.background_click
        left, top, right, bottom = monitor_info["Monitor"] if is_back else monitor_info["Work"]
        width = self.handle.width(True)
        height = self.handle.height(True)
        if set_win_position == "left_top":
            pos = (left, top)
        elif set_win_position == "right_top":
            pos = (right - width, top)
        elif set_win_position == "left_bottom":
            pos = (left, bottom - height)
        elif set_win_position == "right_bottom":
            pos = (right - width, bottom - height)
        elif set_win_position == "center":
            pos = (
                left + (right - left - width) // 2,
                top + (bottom - top - height) // 2,
            )
        else:
            log.error(f"未知的窗口位置选项: {set_win_position}")
            return
        pos_flags = win32con.SWP_NOSIZE
        if cfg.background_click:
            pos_flags |= win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE
        win32gui.SetWindowPos(hwnd, None, *pos, 0, 0, pos_flags)

    def check_win_size(self, set_win_size: int) -> None:
        """检查窗口大小是否合适，若不合适则切换全屏再切换回窗口模式"""
        try:
            screen_width, screen_height = self.handle.monitor_size(
                not cfg.background_click  # 前台模式使用工作区大小
            )
            if cfg.win_input_type != "window_move":
                if screen_width < set_win_size * 16 / 9 or screen_height < set_win_size:
                    log.error("屏幕分辨率过低，请重新设定分辨率，或考虑使用后台增强模式")
                    log.debug(f"窗口所在的屏幕分辨率: {screen_width}x{screen_height}")
                    if not cfg.background_click:
                        screen_width, screen_height = self.handle.monitor_size(False)
                        if screen_width >= set_win_size * 16 / 9 and screen_height >= set_win_size:
                            log.info("当前屏幕全尺寸可考虑使用后台输入模式")
                    if self._stop_callback is not None:
                        self._stop_callback()
                    sleep(1)  # 等待结束
                    return

            # 如果全屏，则切回窗口
            width = self.handle.width()
            height = self.handle.height()
            screen_width, screen_height = self.handle.monitor_size()
            if width == screen_width and height == screen_height:
                if cfg.set_win_position == "free":
                    win_pos = self.handle.rect()[:2]
                self.handle.switchFullScreenMode()
                sleep(0.5)
                # 进行判断如果还是全屏，再执行一次操作
                width = self.handle.width()
                height = self.handle.height()
                if width == screen_width and height == screen_height:
                    self.handle.switchFullScreenMode()
                    sleep(0.5)
                if cfg.set_win_position == "free":
                    self.handle.set_window_pos(*win_pos)
                    sleep(0.1)
        except Exception as e:
            log.error(f"检查屏幕分辨率失败: {e}")

    def reset_win(self, activate: bool = True) -> bool:
        """重置窗口。

        任务结束链路会传 activate=False，只恢复窗口样式，不重新抢占前台焦点。
        """
        try:
            hwnd = self.handle.hwnd
            if hwnd == 0:
                self.handle._reset_stealth_state()
                log.debug("未检测到有效游戏窗口，跳过窗口重置")
                return False
            self.handle.set_unattended_foreground_bypass(False)
            log.debug(f"开始重置游戏窗口，activate={activate}")
            # 获取窗口的当前样式
            style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
            # 获取窗口的当前扩展样式
            ex_style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)

            # 释放可能因线程强杀残留的左键按下状态
            win32api.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, 0)

            # 恢复窗口样式：标题栏、系统菜单、大小调整框、最小化与最大化按钮
            style |= (
                win32con.WS_CAPTION
                | win32con.WS_SYSMENU
                | win32con.WS_THICKFRAME
                | win32con.WS_MINIMIZEBOX
                | win32con.WS_MAXIMIZEBOX
            )
            # 应用修改后的样式
            win32gui.SetWindowLong(hwnd, win32con.GWL_STYLE, style)

            # 取消始终置顶与隐身后台停泊状态，并确保窗口位于可见工作区
            self.handle.set_stealth_background(False)
            ex_style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            ex_style &= ~(
                win32con.WS_EX_TOPMOST
                | win32con.WS_EX_LAYERED
                | win32con.WS_EX_TRANSPARENT
                | _WS_EX_NOACTIVATE
            )
            # 应用修改后的扩展样式
            win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, ex_style)
            self.handle.set_window_transparent(False)

            # 更新窗口，使样式改变生效
            frame_flags = win32con.SWP_FRAMECHANGED | win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOZORDER
            if not activate:
                frame_flags |= win32con.SWP_NOACTIVATE
            win32gui.SetWindowPos(
                hwnd,
                None,
                0,
                0,
                0,
                0,
                frame_flags,
            )

            # 恢复窗口状态
            # 结束清理只需要恢复外观，不应该把前台再交回游戏窗口。
            show_cmd = win32con.SW_RESTORE if activate else win32con.SW_SHOWNOACTIVATE
            win32gui.ShowWindow(hwnd, show_cmd)
            position_flags = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE
            if not activate:
                position_flags |= win32con.SWP_NOACTIVATE
            win32gui.SetWindowPos(
                hwnd,
                win32con.HWND_NOTOPMOST,
                0,
                0,
                0,
                0,
                position_flags,
            )

            # 仅在窗口未最小化且无边框刚恢复出边框时补偿外框尺寸，避免重复撑大窗口
            if not self.handle.isMinimized and cfg.set_win_position != "free":
                client_width = self.handle.width(client=True)
                client_height = self.handle.height(client=True)
                window_width = self.handle.width()
                window_height = self.handle.height()
                if client_width > 0 and client_height > 0 and window_width > client_width:
                    target_w = int(cfg.set_win_size * 16 / 9) + (window_width - client_width)
                    target_h = int(cfg.set_win_size) + (window_height - client_height)
                    size_flags = win32con.SWP_NOMOVE
                    if not activate:
                        size_flags |= win32con.SWP_NOACTIVATE
                    win32gui.SetWindowPos(
                        hwnd,
                        win32con.HWND_NOTOPMOST,
                        0,
                        0,
                        target_w,
                        target_h,
                        size_flags,
                    )

            # 最终兜底：确保重置后的窗口完整落在屏幕可见区域内
            self.handle.ensure_window_visible_on_screen()
        except Exception as e:
            log.error(f"重置窗口失败: {e}")
            return False
        else:
            log.debug("重置游戏窗口完成")
            return True
