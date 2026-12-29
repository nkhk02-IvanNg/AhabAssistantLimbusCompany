import random
from time import monotonic, perf_counter, sleep, time
from typing import overload

import pyautogui
import pyperclip

from module.config import cfg
from utils.os_flags import IS_WINDOWS
from utils.singletonmeta import SingletonMeta

from ...game_and_screen import screen
from ...logger import log
from . import AbstractInput
from .scroll_swipe import build_windows_scroll_swipe_plan

if IS_WINDOWS:
    import win32api
    import win32con
    import win32gui
    from pywintypes import error as PyWinTypesError

    key_list = {
        "a": 0x41,
        "b": 0x42,
        "c": 0x43,
        "d": 0x44,
        "e": 0x45,
        "f": 0x46,
        "g": 0x47,
        "h": 0x48,
        "i": 0x49,
        "j": 0x4A,
        "k": 0x4B,
        "l": 0x4C,
        "m": 0x4D,
        "n": 0x4E,
        "o": 0x4F,
        "p": 0x50,
        "q": 0x51,
        "r": 0x52,
        "s": 0x53,
        "t": 0x54,
        "u": 0x55,
        "v": 0x56,
        "w": 0x57,
        "x": 0x58,
        "y": 0x59,
        "z": 0x5A,
        "0": 0x30,
        "1": 0x31,
        "2": 0x32,
        "3": 0x33,
        "4": 0x34,
        "5": 0x35,
        "6": 0x36,
        "7": 0x37,
        "8": 0x38,
        "9": 0x39,
        "enter": win32con.VK_RETURN,
        "esc": win32con.VK_ESCAPE,
        "space": win32con.VK_SPACE,
        "tab": win32con.VK_TAB,
        "shift": win32con.VK_SHIFT,
        "ctrl": win32con.VK_CONTROL,
        "alt": win32con.VK_MENU,
        "up": win32con.VK_UP,
        "down": win32con.VK_DOWN,
        "left": win32con.VK_LEFT,
        "right": win32con.VK_RIGHT,
    }

    EXTENDED_KEY_VKS = frozenset(
        {
            win32con.VK_UP,
            win32con.VK_DOWN,
            win32con.VK_LEFT,
            win32con.VK_RIGHT,
            win32con.VK_HOME,
            win32con.VK_END,
            win32con.VK_PRIOR,
            win32con.VK_NEXT,
            win32con.VK_INSERT,
            win32con.VK_DELETE,
            win32con.VK_RCONTROL,
            win32con.VK_RMENU,
            win32con.VK_LWIN,
            win32con.VK_RWIN,
        }
    )

    MESSAGE_KEY_WPARAMS = {
        win32con.VK_LCONTROL: win32con.VK_CONTROL,
        win32con.VK_RCONTROL: win32con.VK_CONTROL,
        win32con.VK_LMENU: win32con.VK_MENU,
        win32con.VK_RMENU: win32con.VK_MENU,
    }


class WinAbstractInput(AbstractInput):
    """输入接口类，定义输入方法的抽象接口
    专用于 Windows 系统, 提供了一些额外的通用方法

    Tips: 有特殊需求写在对应方法描述中
    """

    def __init__(self) -> None:
        super().__init__()
        self.use_post_message = cfg.config.use_post_message

    def get_mouse_position(self) -> tuple[int, int]:
        """获取鼠标当前位置

        Returns:
            tuple: 当前鼠标位置的元组 (x, y)，锁屏时返回 (0, 0)
        """
        try:
            return win32api.GetCursorPos()
        except PyWinTypesError:
            log.debug("获取鼠标位置失败（可能锁屏），返回 (0, 0)")
            return (0, 0)

    @staticmethod
    def _make_key_lparam(vk: int, key_up: bool = False) -> int:
        """构造 WM_KEYDOWN/UP 的正确 lParam。

        Unity 6+ 会校验 scan code 和 extended flag，
        固定 0x00000001 / 0xC0000001 的消息会被忽略。
        """
        scan = win32api.MapVirtualKey(vk, 0) & 0xFF
        extended = vk in EXTENDED_KEY_VKS
        lparam = 1 | (scan << 16)
        if extended:
            lparam |= 1 << 24
        if key_up:
            lparam |= (1 << 30) | (1 << 31)
        return lparam

    @staticmethod
    def _make_key_wparam(vk: int) -> int:
        return MESSAGE_KEY_WPARAMS.get(vk, vk)


class Input(WinAbstractInput, metaclass=SingletonMeta):
    """基于 `pyautogui` 的输入类, 仅支持前台操作"""

    # 禁用pyautogui的失败安全特性，防止意外中断
    pyautogui.FAILSAFE = False

    @overload
    def pos_offset(self, x: int, y: int) -> tuple[int, int]: ...
    @overload
    def pos_offset(self, pos: tuple[int, int]) -> tuple[int, int]: ...

    def pos_offset(self, *args) -> tuple[int, int]:  # type: ignore
        """根据当前窗口位置偏移点击位置"""
        if len(args) == 2:
            x, y = args
        elif isinstance(args[0], tuple):
            x, y = args[0]
        else:
            raise ValueError("pos_offset 接受两个整数参数或一个包含两个整数的元组")
        real_x, real_y, _, _ = screen.handle.rect(True)
        return x + real_x, y + real_y

    def mouse_click(self, x, y, times=1, move_back=False) -> bool:
        if move_back:
            current_mouse_position = self.get_mouse_position()

        msg = f"点击位置:({x},{y})"
        log.debug(msg, stacklevel=2)
        x, y = self.pos_offset(x, y)
        for i in range(times):
            pyautogui.click(x, y)
            # 多次点击执行很快所以暂停放到循环外

        if move_back and current_mouse_position:
            self.mouse_move(current_mouse_position)

        self.wait_pause()

        return True

    def mouse_drag_down(self, x, y, reverse=1, move_back=True) -> None:
        if move_back:
            current_mouse_position = self.get_mouse_position()

        scale = cfg.set_win_size / 1080
        x, y = self.pos_offset(x, y)
        pyautogui.moveTo(x, y)
        pyautogui.mouseDown()
        pyautogui.dragTo(x, y + int(300 * scale * reverse), duration=0.4)
        pyautogui.mouseUp()

        if move_back and current_mouse_position:
            self.mouse_move(current_mouse_position)

    def mouse_drag(self, x, y, drag_time=0.1, dx=0, dy=0, move_back=True) -> None:
        if move_back:
            current_mouse_position = self.get_mouse_position()
        x, y = self.pos_offset(x, y)
        pyautogui.moveTo(x, y)
        pyautogui.mouseDown()
        pyautogui.moveTo(x + dx, y + dy, duration=drag_time)
        if drag_time * 0.3 > 0.5:
            sleep(drag_time * 0.3)
        else:
            sleep(0.5)
        pyautogui.mouseUp()

        if move_back and current_mouse_position:
            self.mouse_move(current_mouse_position)

    def mouse_swipe_for_scroll(self, x, y, duration=0.3, dx=0, dy=0, move_back=True) -> None:
        if move_back:
            current_mouse_position = self.get_mouse_position()

        raw_plan, settle_duration = build_windows_scroll_swipe_plan(
            x, y, dx, dy, duration
        )
        plan = [
            (self.pos_offset(*point), move_duration)
            for point, move_duration in raw_plan
        ]
        pyautogui.moveTo(*plan[0][0])
        pyautogui.mouseDown()
        for point, move_duration in plan[1:]:
            pyautogui.moveTo(*point, duration=move_duration)
        if settle_duration:
            sleep(settle_duration)
        pyautogui.mouseUp()

        if move_back and current_mouse_position:
            self.mouse_move(current_mouse_position)

    def mouse_scroll(self, direction: int = -3) -> bool:
        if direction <= 0:
            msg = "鼠标滚动滚轮，远离界面"
        else:
            msg = "鼠标滚动滚轮，拉近界面"
        log.debug(msg, stacklevel=2)
        pyautogui.scroll(direction)
        return True

    def mouse_click_blank(self, coordinate=(1, 1), times=1, move_back=False) -> bool:
        if move_back:
            current_mouse_position = self.get_mouse_position()

        msg = "点击（1，1）空白位置"
        log.debug(msg, stacklevel=2)
        x = coordinate[0] + random.randint(0, 10)
        y = coordinate[1] + random.randint(0, 10)
        x, y = self.pos_offset(x, y)
        for i in range(times):
            pyautogui.click(x, y)

        if move_back and current_mouse_position:
            self.mouse_move(current_mouse_position)

        self.wait_pause()
        return True

    def mouse_to_blank(self, coordinate=(1, 1), move_back=False) -> None:
        if move_back:
            current_mouse_position = self.get_mouse_position()

        msg = "鼠标移动到空白，避免遮挡"
        log.debug(msg, stacklevel=2)
        pyautogui.moveTo(coordinate[0], coordinate[1])

        if move_back and current_mouse_position:
            self.mouse_move(current_mouse_position)
        self.wait_pause()

    def mouse_move(self, coordinate=(1, 1)) -> None:
        """鼠标移动到指定坐标

        Args:
            coordinate (tuple): 坐标元组 (x, y)
        """
        pyautogui.moveTo(coordinate[0], coordinate[1])
        self.wait_pause()

    def mouse_drag_link(self, position: list, drag_time=0.1, move_back=False) -> None:
        if move_back:
            current_mouse_position = self.get_mouse_position()

        x, y = self.pos_offset(position[0][0], position[0][1])
        pyautogui.moveTo(x, y)
        pyautogui.mouseDown()
        for pos in position:
            x, y = self.pos_offset(pos[0], pos[1])
            pyautogui.moveTo(x, y, duration=drag_time)
        pyautogui.mouseUp()

        if move_back and current_mouse_position:
            self.mouse_move(current_mouse_position)

    def key_press(self, key):
        return pyautogui.press(key)

    def input_text(self, text: str):
        """将 `text` 粘贴到前台窗口。仅用于前台操作，内部使用 `pyperclip.copy` + Ctrl+V，
        在 `pyperclip.copy` 失败时回退到直接打字。"""
        if not text:
            log.warning("未提供要粘贴的文本")
            return
        try:
            pyperclip.copy(text)
        except Exception:
            try:
                pyautogui.typewrite(text)
                return
            except Exception:
                log.error("pyautogui 直接输入失败")
                return
        pyautogui.hotkey("ctrl", "v")


class BackgroundInput(WinAbstractInput, metaclass=SingletonMeta):
    """基于 `pywin32` 的输入类, 支持后台操作
    \n 除了不支持滚轮事件, 其余同 `Input` 类
    """

    def mouse_to_blank(self, coordinate=(1, 1), move_back=True) -> None:
        """鼠标移动到空白位置，避免遮挡（然而为了避免影响用户操作，这个暂时没用）
        Args:
            coordinate (tuple): 坐标元组 (x, y)
            move_back (bool): 是否在移动后将鼠标移动回原位置
        """
        # FIXME：既不能影响用户操作，也要避免遮挡，似乎没有好办法
        # FIXME：目前是不在游戏窗口内不移动鼠标, 但是我觉得应该把这个功能集成在截图里 - 233 25.10.4
        if move_back:
            current_mouse_position = self.get_mouse_position()
            rect = screen.handle.rect(True)
            if current_mouse_position[0] > rect[2] or current_mouse_position[1] > rect[3]:
                # 在窗口右下角外
                log.debug("当前鼠标位置不在游戏窗口内，取消移动到空白", stacklevel=2)
                return
            elif current_mouse_position[0] < rect[0] or current_mouse_position[1] < rect[1]:
                # 在窗口左上角外
                log.debug("当前鼠标位置不在游戏窗口内，取消移动到空白", stacklevel=2)
                return
        self._mouse_move_to(coordinate[0], coordinate[1])

        log.debug("鼠标移动到空白，避免遮挡", stacklevel=2)

        self.wait_pause()

    def mouse_click(self, x, y, times=1, move_back=True) -> bool:
        """在指定坐标上执行点击操作

        Args:
            x (int): x坐标
            y (int): y坐标
            times (int): 点击次数
            move_back (bool): 是否在点击后将鼠标移动回原位置
        Returns:
            bool (True) : 总是返回True表示操作执行完毕
        """
        if move_back:
            current_mouse_position = self.get_mouse_position()

        msg = f"点击位置:({x},{y})"
        log.debug(msg, stacklevel=2)
        for i in range(times):
            self.set_mouse_pos(x, y)
            self.set_active()
            self.mouse_down(x, y)
            sleep(0.03)
            self.mouse_up(x, y)
            # 多次点击执行很快所以暂停放到循环外

        if move_back and current_mouse_position:
            self.mouse_move(current_mouse_position)

        self.wait_pause()

        return True

    def mouse_drag_down(self, x, y, reverse=1, move_back=True) -> None:
        """鼠标从指定位置向下拖动

        Args:
            x (int): x坐标
            y (int): y坐标
            reverse (int): 拖动方向，1表示向下，-1表示向上
            move_back (bool): 是否在拖动后将鼠标移动回原位置
        """
        if move_back:
            current_mouse_position = self.get_mouse_position()

        scale = cfg.set_win_size / 1080
        self.set_active()
        self.set_mouse_pos(x, y)
        self.mouse_down(x, y)
        end_y = y + int(300 * scale * reverse)
        self.set_mouse_pos(x, end_y, duration=0.4)
        self.mouse_up(x, end_y)

        if move_back and current_mouse_position:
            self.mouse_move(current_mouse_position)

    def mouse_drag(self, x, y, drag_time=0.1, dx=0, dy=0, move_back=True) -> None:
        """鼠标从指定位置拖动到另一个位置
        Args:
            x (int): 起始x坐标
            y (int): 起始y坐标
            drag_time (float): 拖动时间
            dx (int): x方向拖动距离
            dy (int): y方向拖动距离
            move_back (bool): 是否在拖动后将鼠标移动回原位置
        """
        if move_back:
            current_mouse_position = self.get_mouse_position()
        self.set_mouse_pos(x, y)
        self.set_active()
        self.mouse_down(x, y)
        self.set_mouse_pos(x + dx, y + dy, duration=drag_time)
        if drag_time * 0.3 > 0.5:
            sleep(drag_time * 0.3)
        else:
            sleep(0.5)
        self.mouse_up(x + dx, y + dy)

        if move_back and current_mouse_position:
            self.mouse_move(current_mouse_position)

    def mouse_swipe_for_scroll(self, x, y, duration=0.3, dx=0, dy=0, move_back=True) -> None:
        if move_back:
            current_mouse_position = self.get_mouse_position()

        plan, settle_duration = build_windows_scroll_swipe_plan(
            x, y, dx, dy, duration
        )
        self.set_mouse_pos(*plan[0][0])
        self.set_active()
        self.mouse_down(*plan[0][0])
        for point, move_duration in plan[1:]:
            self.set_mouse_pos(*point, duration=move_duration)
        if settle_duration:
            sleep(settle_duration)
        self.mouse_up(*plan[-1][0])

        if move_back and current_mouse_position:
            self.mouse_move(current_mouse_position)

    def mouse_scroll(self, direction: int = -3) -> bool:
        """
        不支持的方法\n
        进行鼠标滚动操作
        Args:
            direction (int): 滚动方向，正值表示拉近，负值表示缩小
        Returns:
            bool (False) : 表示是否支持该操作
        """
        # 不支持的方法
        return False

    def mouse_click_blank(self, coordinate=(1, 1), times=1, move_back=True) -> bool:
        """在空白位置点击鼠标
        Args:
            coordinate (tuple): 坐标元组 (x, y)
            times (int): 点击次数
            move_back (bool): 是否在点击后将鼠标移动回原位置
        Returns:
            bool (True) : 总是返回True表示操作执行完毕
        """
        if move_back:
            current_mouse_position = self.get_mouse_position()

        msg = "点击（1，1）空白位置"
        log.debug(msg, stacklevel=2)
        x = coordinate[0] + random.randint(0, 10)
        y = coordinate[1] + random.randint(0, 10)
        for i in range(times):
            self.set_mouse_pos(x, y)
            self.set_active()
            self.mouse_down(x, y)
            sleep(0.03)
            self.mouse_up(x, y)

        if move_back and current_mouse_position:
            self.mouse_move(current_mouse_position)

        self.wait_pause()
        return True

    def mouse_drag_link(self, position: list, drag_time=0.1, move_back=True) -> None:
        """鼠标从指定位置拖动到指定位置
        Args:
            x (int): 起始x坐标
            y (int): 起始y坐标
            position (list): 目标位置列表
            drag_time (float): 拖动时间
        """
        if move_back:
            current_mouse_position = self.get_mouse_position()

        self.set_mouse_pos(position[0][0], position[0][1])
        self.set_active()
        self.mouse_down(position[0][0], position[0][1])
        for pos in position:
            self.set_mouse_pos(pos[0], pos[1], duration=drag_time)
        self.mouse_up(position[-1][0], position[-1][1])

        if move_back and current_mouse_position:
            self.mouse_move(current_mouse_position)

    def set_active(self):
        """将游戏窗口设置为输入焦点以让 Unity 接受输入事件"""
        hwnd = screen.handle.hwnd
        if hwnd:
            # 如果最小化则显示
            if screen.handle.isMinimized:
                screen.handle.set_window_transparent()
                screen.handle.restore()
                sleep(0.5)

            # 发送激活消息（但不改变Z序）
            if self.use_post_message:
                win32api.PostMessage(hwnd, win32con.WM_ACTIVATE, win32con.WA_ACTIVE, 0)
            else:
                win32gui.SendMessage(hwnd, win32con.WM_ACTIVATE, win32con.WA_ACTIVE, 0)
        else:
            log.error("未初始化hwnd")

    def mouse_down(self, x, y):
        """鼠标左键按下
        Args:
            x (number): 相对于窗口左上角的 x 轴坐标
            y (number): 相对于窗口左上角的 y 轴坐标
        """
        x = int(x)
        y = int(y)
        hwnd = screen.handle.hwnd
        long_positon = win32api.MAKELONG(x, y)
        if self.use_post_message:
            win32api.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, 0, long_positon)
            sleep(0.02 + cfg.config.mouse_down_duration)
        else:
            win32api.SendMessage(hwnd, win32con.WM_LBUTTONDOWN, 0, long_positon)
            sleep(0.01)

    def mouse_up(self, x, y):
        """鼠标左键抬起
        Args:
            x (number): 相对于窗口左上角的 x 轴坐标
            y (number): 相对于窗口左上角的 y 轴坐标
        """
        x = int(x)
        y = int(y)
        hwnd = screen.handle.hwnd
        long_positon = win32api.MAKELONG(x, y)
        if self.use_post_message:
            win32api.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, long_positon)
            sleep(0.02)
        else:
            win32api.SendMessage(hwnd, win32con.WM_LBUTTONUP, 0, long_positon)
            sleep(0.01)

    def set_mouse_pos(self, x, y, duration: float = 0):
        """移动光标位置
        Args:
            x (number): 相对于窗口左上角的 x 轴坐标
            y (number): 相对于窗口左上角的 y 轴坐标
        """
        x = int(x)
        y = int(y)
        rect = screen.handle.rect(True)
        if duration <= 0:
            self._mouse_move_to(rect[0] + x, rect[1] + y)
        else:
            self._mouse_move_to(rect[0] + x, rect[1] + y, duration=duration)

    def key_down(self, key: str):
        """键盘按键按下
        Args:
            key (str): 按键名称
        """
        hwnd = screen.handle.hwnd
        vk = key_list[key.lower()]
        wparam = self._make_key_wparam(vk)
        lparam = self._make_key_lparam(vk, key_up=False)
        if self.use_post_message:
            win32api.PostMessage(hwnd, win32con.WM_KEYDOWN, wparam, lparam)
        else:
            win32api.SendMessage(hwnd, win32con.WM_KEYDOWN, wparam, lparam)

    def key_up(self, key: str):
        """键盘按键抬起
        Args:
            key (str): 按键名称
        """
        hwnd = screen.handle.hwnd
        vk = key_list[key.lower()]
        wparam = self._make_key_wparam(vk)
        lparam = self._make_key_lparam(vk, key_up=True)
        if self.use_post_message:
            win32api.PostMessage(hwnd, win32con.WM_KEYUP, wparam, lparam)
        else:
            win32api.SendMessage(hwnd, win32con.WM_KEYUP, wparam, lparam)

    def key_press(self, key):
        """一次键盘按键操作
        Args:
            key (str): 按键名称
        """
        self.set_active()
        self.key_down(key)
        self.key_up(key)

    def input_text(self, text: str):
        """将 `text` 通过 WM_CHAR 消息逐字符输入目标窗口（后台模式）。

        使用 WM_CHAR 消息而非 WM_SETTEXT，因为游戏窗口通常不处理 WM_SETTEXT。
        对每个字符发送单独的 WM_CHAR 消息。
        """
        if not text:
            log.warning("未提供要粘贴的文本")
            return
        hwnd = screen.handle.hwnd
        if not hwnd:
            log.warning("未获取窗口句柄")
            return
        try:
            # 对每个字符发送 WM_CHAR 消息
            for char in text:
                char_code = ord(char)
                # wParam: 字符代码（Unicode）
                # lParam: 重复计数和标志（为简化起见设为 0）
                if self.use_post_message:
                    win32api.PostMessage(hwnd, win32con.WM_CHAR, char_code, 0)
                else:
                    win32api.SendMessage(hwnd, win32con.WM_CHAR, char_code, 0)
                sleep(0.01)  # 字符之间的延迟，防止字符丢失
        except Exception as e:
            log.debug(f"通过 WM_CHAR 输入文本失败: {e}")

    def mouse_move(self, coordinate=(1, 1)) -> None:
        """鼠标移动到指定坐标

        Args:
            coordinate (tuple): 坐标元组 (x, y)
        """
        self._mouse_move_to(coordinate[0], coordinate[1])
        self.wait_pause()

    def _mouse_move_to(self, x, y, duration: float = 0):
        """将鼠标移动到指定位置（绝对于屏幕坐标）

        Args:
            x (int): x坐标
            y (int): y坐标
        """
        x = int(x)
        y = int(y)
        if duration <= 0:
            self._set_mouse_pos(x, y)
        else:
            start_x, start_y = self.get_mouse_position()
            steps = int(duration / 0.01)
            for i in range(steps):
                new_x = int(start_x + (x - start_x) * (i + 1) / steps)
                new_y = int(start_y + (y - start_y) * (i + 1) / steps)
                self._set_mouse_pos(new_x, new_y)
                sleep(0.01)

    def _set_mouse_pos(self, x: int, y: int):
        """将鼠标移动到指定位置（绝对于屏幕坐标）

        Args:
            x (int): x坐标
            y (int): y坐标
        """
        try:
            win32api.SetCursorPos((x, y))
        except PyWinTypesError as e:
            # 奇怪的权限冲突 (183:当文件已存在时，无法创建该文件。)
            # 偶尔出现不影响使用

            log.debug(f"鼠标移动失败: {e}")
            try:
                pyautogui.moveTo(x, y)
            except Exception as e:
                log.error(f"鼠标移动失败: {type(e)}: {e}")


class WindowMoveInput(WinAbstractInput, metaclass=SingletonMeta):
    """基于隐身穿透窗口对齐的后台输入方式：不移动物理鼠标、不抢前台焦点、不闪烁遮挡。"""

    _border_offset_cache: tuple[int, tuple[int, int]] | None = None
    _auto_launch_grace_until: float = 0.0
    _unattended_mode: bool = False
    _unattended_fg_bypass: bool = False
    _last_fg_bypass_retry: float = 0.0
    _last_demote_log_at: float = 0.0
    _synthetic_input_state: tuple[int, float, float] | None = None

    def mark_auto_launch_grace(self, duration: float = 45.0) -> None:
        """标记游戏刚由脚本自动冷启动/重启，短期内允许自动退回后台以免无人值守死等。"""
        self._auto_launch_grace_until = monotonic() + max(0.0, float(duration))

    def _set_handle_fg_bypass(self, enabled: bool) -> None:
        self._unattended_fg_bypass = bool(enabled)
        if hasattr(screen.handle, "set_unattended_foreground_bypass"):
            screen.handle.set_unattended_foreground_bypass(bool(enabled))

    def set_unattended_mode(self, enabled: bool) -> None:
        """标记当前是否由定时/命令行无人值守启动。"""
        self._unattended_mode = bool(enabled)
        if not self._unattended_mode:
            self._set_handle_fg_bypass(False)
            self._synthetic_input_state = None
            self._last_demote_log_at = 0.0
            self._last_fg_bypass_retry = 0.0

    def _send_to_background_tracked(
        self,
        *,
        idle_before: float,
        allow_alt_unlock: bool,
        quiet: bool = False,
    ) -> bool:
        ok = bool(screen.handle.send_to_background(allow_alt_unlock=allow_alt_unlock, quiet=quiet))
        syn_tick = getattr(screen.handle, "last_synthetic_alt_tick", None)
        if isinstance(syn_tick, int):
            self._synthetic_input_state = (syn_tick, idle_before, monotonic())
        return ok

    def _should_retry_auto_background(self, pause_started_at: float) -> bool:
        if self.is_pause:
            return False
        if screen.handle.hwnd == 0 or not screen.handle.isActive:
            return False
        if screen.handle.is_user_dragging_window():
            return False
        idle_s = self._get_user_idle_seconds()
        if monotonic() <= self._auto_launch_grace_until and idle_s >= 1.5:
            return True
        if self._unattended_mode and idle_s >= 10.0 and (monotonic() - pause_started_at) >= 10.0:
            return True
        return False

    def _get_user_idle_seconds(self) -> float:
        """返回距离用户最后一次物理键鼠操作的秒数（排除脚本自身发送的 Alt 解锁输入）。"""
        try:
            # 先读 GetLastInputInfo 再读 GetTickCount，避免用户刚好在两次调用间隙操作导致 tick < last 绕回 49.7 天。
            last = win32api.GetLastInputInfo()
            tick = win32api.GetTickCount()
            syn = self._synthetic_input_state
            if syn is not None:
                syn_tick, syn_idle_base, syn_recorded_at = syn
                if int(last) == syn_tick:
                    return syn_idle_base + max(0.0, monotonic() - syn_recorded_at)
                self._synthetic_input_state = None
            diff_ms = (tick - last) & 0xFFFFFFFF
            if diff_ms >= 0x80000000:
                return 0.0
            return diff_ms / 1000.0
        except Exception:
            return 0.0

    def _should_ignore_foreground(self) -> bool:
        """无人值守且系统持续拒绝释放前台焦点时，允许保持隐身后台继续执行。"""
        if not self._unattended_fg_bypass:
            return False
        if not self._unattended_mode or screen.handle.hwnd == 0 or not screen.handle.isActive:
            return False
        if screen.handle.is_user_dragging_window():
            return False
        return self._get_user_idle_seconds() >= 1.5

    def _refresh_unattended_fg_bypass(self) -> bool:
        """检查并维护无人值守前景绕过状态；若检测到用户操作或已释放前台则立即退出绕过。"""
        if not self._unattended_fg_bypass:
            return False
        if not screen.handle.isActive:
            self._set_handle_fg_bypass(False)
            self._border_offset_cache = None
            log.info("游戏已切回后台，退出无人值守前景绕过")
            return False
        if not self._unattended_mode or screen.handle.is_user_dragging_window() or self._get_user_idle_seconds() < 1.5:
            self._set_handle_fg_bypass(False)
            log.info("检测到用户操作或已退出无人值守模式，已恢复前台并暂停")
            return False
        return True

    def _demote_auto_launched_foreground_if_needed(self) -> bool:
        """在自动冷启动/重启宽限期内，若无人操作却弹出前台，则自动退回后台。"""
        if (
            screen.handle.hwnd != 0
            and screen.handle.isActive
            and monotonic() <= self._auto_launch_grace_until
            and not screen.handle.is_user_dragging_window()
        ):
            idle_s = self._get_user_idle_seconds()
            if idle_s >= 1.5:
                allow_alt = self._unattended_mode and idle_s >= 10.0
                ok = self._send_to_background_tracked(idle_before=idle_s, allow_alt_unlock=allow_alt)
                self._border_offset_cache = None
                if ok:
                    log.info("检测到刚冷启动/重启的游戏窗口自动弹出前台，已自动退回无抢鼠标后台模式")
                else:
                    log.warning("检测到刚冷启动/重启的游戏窗口自动弹出前台，但暂未成功释放前台焦点")
                return ok
        return False

    def _get_border_offset(self, hwnd: int) -> tuple[int, int]:
        cached = self._border_offset_cache
        if cached is not None and cached[0] == hwnd:
            return cached[1]
        offset = screen.handle.client_to_window(0, 0)
        self._border_offset_cache = (hwnd, offset)
        return offset

    def set_pause(self) -> None:
        super().set_pause()
        if self.is_pause:
            self._set_handle_fg_bypass(False)
            if screen.handle.isStealthBackground or screen.handle.isOffscreenParked:
                screen.handle.set_stealth_background(False)

    def _ensure_stealth(self) -> None:
        if screen.handle.hwnd == 0:
            return
        if screen.handle.isMinimized:
            screen.handle.set_stealth_background(True)
            screen.handle.restore()
            sleep(0.2)
        else:
            screen.handle.set_stealth_background(True)

    def _wait_until_background(self) -> None:
        """若用户主动将游戏点开到前台，则自动暂停一切输入（不抢鼠标、不闪现、不触发卡死重启），
        待用户切回其他软件或最小化游戏后自动恢复无抢鼠标后台挂机。

        无人值守模式下若长期无操作且系统持续拒绝释放前台焦点，则保持隐身穿透停泊状态继续执行，
        避免定时任务空等数小时；一旦检测到用户键鼠操作立即退出绕过并恢复前台暂停。
        """
        if self._refresh_unattended_fg_bypass():
            now = monotonic()
            if now - self._last_fg_bypass_retry >= 30.0:
                self._last_fg_bypass_retry = now
                idle_s = self._get_user_idle_seconds()
                ok = self._send_to_background_tracked(idle_before=idle_s, allow_alt_unlock=True, quiet=True)
                if ok or not screen.handle.isActive:
                    self._set_handle_fg_bypass(False)
                    self._border_offset_cache = None
                    log.info("游戏已切回后台，退出无人值守前景绕过")
            return

        self._demote_auto_launched_foreground_if_needed()
        announced = False
        pause_started_at = monotonic()
        last_demote_attempt = pause_started_at
        failed_attempts = 0
        while screen.handle.hwnd != 0 and (screen.handle.isActive or screen.handle.is_user_dragging_window()):
            now = monotonic()
            idle_s = self._get_user_idle_seconds()
            unattended_idle = (
                not self.is_pause
                and self._unattended_mode
                and idle_s >= 10.0
                and not screen.handle.is_user_dragging_window()
            )
            if now - last_demote_attempt >= 3.0 and self._should_retry_auto_background(pause_started_at):
                last_demote_attempt = now
                should_log = failed_attempts == 0 or (now - self._last_demote_log_at) >= 60.0
                if should_log:
                    self._last_demote_log_at = now
                    log.info("无人操作且处于自动启动/定时运行模式，重试将游戏窗口退回无抢鼠标后台")
                ok = self._send_to_background_tracked(
                    idle_before=idle_s,
                    allow_alt_unlock=unattended_idle,
                    quiet=not should_log,
                )
                self._border_offset_cache = None
                if ok or not screen.handle.isActive:
                    break
                failed_attempts += 1
                if unattended_idle and failed_attempts >= 2 and not screen.handle.isMinimized:
                    self._set_handle_fg_bypass(True)
                    self._last_fg_bypass_retry = monotonic()
                    self._ensure_stealth()
                    screen.handle.park_offscreen()
                    log.warning(
                        "无人值守模式下系统持续未释放前台焦点，保持隐身后台并继续执行（检测到键鼠操作时自动恢复前台并暂停）"
                    )
                    return
            # 无人值守且无人操作时不要反复撤掉隐身把游戏拉回屏幕，避免每 3 秒闪烁一次。
            if not unattended_idle and (screen.handle.isStealthBackground or screen.handle.isOffscreenParked):
                screen.handle.set_stealth_background(False)
            if not unattended_idle:
                screen.handle.sync_user_resting_pos()
            if not announced:
                log.info("游戏窗口位于前台，已自动暂停操作（切回其他软件或最小化游戏后自动继续）")
                announced = True
            self.restore_time = time()
            sleep(0.1)
        if announced:
            self._border_offset_cache = None
            if screen.handle.hwnd != 0:
                if not screen.handle.isMinimized:
                    screen.handle.sync_user_resting_pos()
                self.restore_time = time()
                log.info("游戏已切回后台，自动恢复无抢鼠标后台挂机")

    def _park_window(self) -> None:
        if screen.handle.hwnd == 0:
            return
        if screen.handle.isActive and not self._should_ignore_foreground():
            screen.handle.set_stealth_background(False)
        else:
            screen.handle.park_offscreen()

    def _send_mouse_move(self, x: int, y: int, buttons: int = 0) -> None:
        hwnd = screen.handle.hwnd
        if not hwnd:
            return
        long_position = win32api.MAKELONG(int(x), int(y))
        try:
            if self.use_post_message:
                win32api.PostMessage(hwnd, win32con.WM_MOUSEMOVE, buttons, long_position)
            else:
                win32gui.SendMessage(hwnd, win32con.WM_MOUSEMOVE, buttons, long_position)
        except PyWinTypesError as e:
            if getattr(e, "winerror", None) == 1400 or (e.args and e.args[0] == 1400):
                log.debug(f"发送鼠标移动消息时窗口句柄已失效: {e}")
                return
            raise

    def _hold_aligned(self, x: int, y: int, duration: float, *, abort_on_active: bool = False) -> bool:
        if screen.handle.hwnd == 0:
            return False
        if duration <= 0:
            return not (abort_on_active and screen.handle.isActive)
        end_time = perf_counter() + duration
        last_cursor = self.get_mouse_position()
        while perf_counter() < end_time:
            if screen.handle.hwnd == 0:
                return False
            if abort_on_active and screen.handle.isActive:
                return False
            cur_cursor = self.get_mouse_position()
            if cur_cursor != last_cursor:
                self._set_window_pos(x, y)
                last_cursor = cur_cursor
            sleep(0.005)
        return True

    def mouse_to_blank(self, coordinate=(1, 1), move_back=False) -> None:
        """绝不移动物理鼠标：后台时停泊到屏幕外；用户点开前台时自动保持可见且不打扰。"""
        if screen.handle.hwnd == 0:
            self.wait_pause()
            return
        self._refresh_unattended_fg_bypass()
        self._demote_auto_launched_foreground_if_needed()
        if screen.handle.hwnd == 0:
            self.wait_pause()
            return
        if screen.handle.isActive and not self._should_ignore_foreground():
            if screen.handle.isStealthBackground or screen.handle.isOffscreenParked:
                screen.handle.set_stealth_background(False)
            screen.handle.sync_user_resting_pos()
            self.wait_pause()
            return
        self._ensure_stealth()
        self._park_window()
        self._send_mouse_move(int(coordinate[0]), int(coordinate[1]), 0)
        log.debug("后台隐身模式：窗口已停泊至屏幕外，无需移动物理鼠标", stacklevel=2)
        self.wait_pause()

    def mouse_scroll(self, direction: int = -3) -> bool:
        """通过 WM_MOUSEWHEEL 在后台执行滚轮缩放（前台时自动暂停等待）。"""
        if not screen.handle.hwnd:
            return False
        if direction <= 0:
            log.debug("鼠标滚动滚轮，远离界面", stacklevel=2)
        else:
            log.debug("鼠标滚动滚轮，拉近界面", stacklevel=2)
        self._wait_until_background()
        hwnd = screen.handle.hwnd
        if not hwnd:
            return False
        ignore_fg = self._should_ignore_foreground()
        cx = max(1, screen.handle.width(True) // 2)
        cy = max(1, screen.handle.height(True) // 2)
        wheel_delta = (int(direction) * 120) & 0xFFFF
        wparam = wheel_delta << 16
        self._ensure_stealth()
        try:
            self._set_window_pos(cx, cy)
            self.set_active()
            self._send_mouse_move(cx, cy, 0)
            if not self._hold_aligned(cx, cy, 0.02, abort_on_active=not ignore_fg):
                return False
            mx, my = self.get_mouse_position()
            lparam = win32api.MAKELONG(int(mx), int(my))
            try:
                if self.use_post_message:
                    win32api.PostMessage(hwnd, win32con.WM_MOUSEWHEEL, wparam, lparam)
                else:
                    win32gui.SendMessage(hwnd, win32con.WM_MOUSEWHEEL, wparam, lparam)
            except PyWinTypesError as e:
                if getattr(e, "winerror", None) == 1400 or (e.args and e.args[0] == 1400):
                    log.debug(f"发送滚轮消息时窗口句柄已失效: {e}")
                    return False
                raise
            self._hold_aligned(cx, cy, 0.05, abort_on_active=not ignore_fg)
        finally:
            self._park_window()
        self.wait_pause()
        return True

    def mouse_drag(self, x, y, drag_time=0.1, dx=0, dy=0, move_back=True) -> None:
        x, y, dx, dy = int(x), int(y), int(dx), int(dy)
        end_x, end_y = x + dx, y + dy
        settle = drag_time * 0.3 if drag_time * 0.3 > 0.5 else 0.5
        self._wait_until_background()
        if screen.handle.hwnd == 0:
            return
        ignore_fg = self._should_ignore_foreground()
        self._ensure_stealth()
        pressed = False
        release_pos = (x, y)
        try:
            self._set_window_pos(x, y)
            self.set_active()
            self._send_mouse_move(x, y, 0)
            if not self._hold_aligned(x, y, 0.02, abort_on_active=not ignore_fg):
                return
            self._set_window_pos(x, y)
            self.mouse_down(x, y)
            pressed = True
            if self._hold_aligned(x, y, 0.02, abort_on_active=not ignore_fg):
                release_pos = self._window_move_between(
                    x, y, end_x, end_y, duration=drag_time, dragging=True, abort_on_active=not ignore_fg
                )
                self._hold_aligned(release_pos[0], release_pos[1], settle, abort_on_active=not ignore_fg)
            if ignore_fg or not screen.handle.isActive:
                self._set_window_pos(*release_pos)
            self.mouse_up(*release_pos)
            pressed = False
            self._hold_aligned(release_pos[0], release_pos[1], 0.04, abort_on_active=not ignore_fg)
        finally:
            if pressed:
                self.mouse_up(*release_pos)
            self._park_window()

    def mouse_swipe_for_scroll(self, x, y, duration=0.3, dx=0, dy=0, move_back=True) -> None:
        plan, settle_duration = build_windows_scroll_swipe_plan(x, y, dx, dy, duration)
        start_x, start_y = int(plan[0][0][0]), int(plan[0][0][1])
        self._wait_until_background()
        if screen.handle.hwnd == 0:
            return
        ignore_fg = self._should_ignore_foreground()
        self._ensure_stealth()
        pressed = False
        prev_x, prev_y = start_x, start_y
        try:
            self._set_window_pos(start_x, start_y)
            self.set_active()
            self._send_mouse_move(start_x, start_y, 0)
            if not self._hold_aligned(start_x, start_y, 0.02, abort_on_active=not ignore_fg):
                return
            self._set_window_pos(start_x, start_y)
            self.mouse_down(start_x, start_y)
            pressed = True
            for point, move_duration in plan[1:]:
                nx, ny = int(point[0]), int(point[1])
                prev_x, prev_y = self._window_move_between(
                    prev_x, prev_y, nx, ny, duration=move_duration, dragging=True, abort_on_active=not ignore_fg
                )
                if screen.handle.hwnd == 0 or (not ignore_fg and screen.handle.isActive):
                    break
            if settle_duration:
                self._hold_aligned(prev_x, prev_y, settle_duration, abort_on_active=not ignore_fg)
            if ignore_fg or not screen.handle.isActive:
                self._set_window_pos(prev_x, prev_y)
            self.mouse_up(prev_x, prev_y)
            pressed = False
            self._hold_aligned(prev_x, prev_y, 0.04, abort_on_active=not ignore_fg)
        finally:
            if pressed:
                self.mouse_up(prev_x, prev_y)
            self._park_window()

    def mouse_drag_down(self, x, y, reverse=1, move_back=True) -> None:
        scale = cfg.set_win_size / 1080
        x, y = int(x), int(y)
        self._wait_until_background()
        if screen.handle.hwnd == 0:
            return
        client_h = screen.handle.height(True) or int(cfg.set_win_size)
        end_y = max(20, min(client_h - 30, y + int(500 * scale * reverse)))
        ignore_fg = self._should_ignore_foreground()
        self._ensure_stealth()
        pressed = False
        release_pos = (x, y)
        try:
            self._set_window_pos(x, y)
            self.set_active()
            self._send_mouse_move(x, y, 0)
            if not self._hold_aligned(x, y, 0.02, abort_on_active=not ignore_fg):
                return
            self._set_window_pos(x, y)
            self.mouse_down(x, y)
            pressed = True
            release_pos = self._window_move_between(
                x, y, x, end_y, duration=0.6, dragging=True, abort_on_active=not ignore_fg
            )
            self._hold_aligned(release_pos[0], release_pos[1], 0.05, abort_on_active=not ignore_fg)
            if ignore_fg or not screen.handle.isActive:
                self._set_window_pos(*release_pos)
            self.mouse_up(*release_pos)
            pressed = False
            self._hold_aligned(release_pos[0], release_pos[1], 0.04, abort_on_active=not ignore_fg)
        finally:
            if pressed:
                self.mouse_up(*release_pos)
            self._park_window()

    def mouse_drag_link(self, position: list, drag_time=0.1, move_back=False) -> None:
        if not position:
            return
        start_x, start_y = int(position[0][0]), int(position[0][1])
        self._wait_until_background()
        if screen.handle.hwnd == 0:
            return
        ignore_fg = self._should_ignore_foreground()
        self._ensure_stealth()
        pressed = False
        prev_x, prev_y = start_x, start_y
        try:
            self._set_window_pos(start_x, start_y)
            self.set_active()
            self._send_mouse_move(start_x, start_y, 0)
            if not self._hold_aligned(start_x, start_y, 0.02, abort_on_active=not ignore_fg):
                return
            self._set_window_pos(start_x, start_y)
            self.mouse_down(start_x, start_y)
            pressed = True
            for pos in position[1:]:
                nx, ny = int(pos[0]), int(pos[1])
                prev_x, prev_y = self._window_move_between(
                    prev_x, prev_y, nx, ny, duration=drag_time, dragging=True, abort_on_active=not ignore_fg
                )
                if screen.handle.hwnd == 0 or (not ignore_fg and screen.handle.isActive):
                    break
            self._hold_aligned(prev_x, prev_y, 0.03, abort_on_active=not ignore_fg)
            if ignore_fg or not screen.handle.isActive:
                self._set_window_pos(prev_x, prev_y)
            self.mouse_up(prev_x, prev_y)
            pressed = False
            self._hold_aligned(prev_x, prev_y, 0.04, abort_on_active=not ignore_fg)
        finally:
            if pressed:
                self.mouse_up(prev_x, prev_y)
            self._park_window()

    def mouse_click_blank(self, coordinate=(1, 1), times=1, move_back=False) -> bool:
        msg = "点击（1，1）空白位置"
        log.debug(msg, stacklevel=2)
        x = coordinate[0] + random.randint(0, 10)
        y = coordinate[1] + random.randint(0, 10)
        return self.mouse_click(x, y, times=times)

    def _window_move_between(
        self,
        start_x: int,
        start_y: int,
        target_x: int,
        target_y: int,
        duration: float = 0,
        *,
        dragging: bool = False,
        abort_on_active: bool = False,
    ) -> tuple[int, int]:
        buttons = win32con.MK_LBUTTON if dragging else 0
        if screen.handle.hwnd == 0 or (abort_on_active and screen.handle.isActive):
            return (start_x, start_y)
        if duration <= 0.02:
            self._set_window_pos(target_x, target_y)
            self._send_mouse_move(target_x, target_y, buttons)
            return (target_x, target_y)
        step_interval = 0.02
        steps = max(2, int(duration / step_interval))
        last_pos = (start_x, start_y)
        for index in range(1, steps + 1):
            if screen.handle.hwnd == 0 or (abort_on_active and screen.handle.isActive):
                return last_pos
            step_start = perf_counter()
            ratio = index / steps
            ix = int(start_x + (target_x - start_x) * ratio)
            iy = int(start_y + (target_y - start_y) * ratio)
            self._set_window_pos(ix, iy)
            self._send_mouse_move(ix, iy, buttons)
            last_pos = (ix, iy)
            remaining = step_interval - (perf_counter() - step_start)
            if remaining > 0.002:
                sleep(remaining)
        return last_pos

    @overload
    def _set_window_pos(self, x_or_pos: int, y: int) -> tuple[int, int]: ...
    @overload
    def _set_window_pos(self, x_or_pos: tuple[int, int]) -> tuple[int, int]: ...
    def _set_window_pos(
        self,
        x_or_pos: int | tuple[int, int],
        y: int = -32000,
    ) -> tuple[int, int]:
        """将窗口基于客户区左上角的指定位置无激活地对齐到当前物理鼠标下方。"""
        hwnd = screen.handle.hwnd
        if not hwnd:
            return (0, 0)
        if isinstance(x_or_pos, tuple):
            x, y = x_or_pos
        else:
            x = x_or_pos
        mouse_pos = self.get_mouse_position()
        x = int(x)
        y = int(y)
        dx, dy = self._get_border_offset(hwnd)
        try:
            win32gui.SetWindowPos(
                hwnd,
                win32con.HWND_BOTTOM,
                mouse_pos[0] - x + dx,
                mouse_pos[1] - y + dy,
                0,
                0,
                win32con.SWP_NOSIZE
                | win32con.SWP_NOACTIVATE
                | win32con.SWP_NOSENDCHANGING
                | win32con.SWP_NOREDRAW,
            )
        except Exception as e:
            log.error(f"窗口移动点击时移动窗口失败: {e}")

        return (0, 0)

    def set_active(self):
        """将游戏窗口设置为逻辑输入焦点以让 Unity 接受输入事件（不抢占系统前台焦点）。"""
        hwnd = screen.handle.hwnd
        if hwnd:
            if screen.handle.isMinimized:
                screen.handle.set_stealth_background(True)
                screen.handle.restore()
                sleep(0.2)

            try:
                if self.use_post_message:
                    win32api.PostMessage(hwnd, win32con.WM_ACTIVATE, win32con.WA_ACTIVE, 0)
                else:
                    win32gui.SendMessage(hwnd, win32con.WM_ACTIVATE, win32con.WA_ACTIVE, 0)
            except PyWinTypesError as e:
                if getattr(e, "winerror", None) == 1400 or (e.args and e.args[0] == 1400):
                    log.debug(f"发送激活消息时窗口句柄已失效: {e}")
                    return
                raise
        else:
            log.error("未初始化hwnd")

    def key_down(self, key: str):
        """键盘按键按下"""
        hwnd = screen.handle.hwnd
        if not hwnd:
            return
        vk = key_list[key.lower()]
        wparam = self._make_key_wparam(vk)
        lparam = self._make_key_lparam(vk, key_up=False)
        try:
            if self.use_post_message:
                win32api.PostMessage(hwnd, win32con.WM_KEYDOWN, wparam, lparam)
            else:
                win32api.SendMessage(hwnd, win32con.WM_KEYDOWN, wparam, lparam)
        except PyWinTypesError as e:
            if getattr(e, "winerror", None) == 1400 or (e.args and e.args[0] == 1400):
                log.debug(f"发送按键按下消息时窗口句柄已失效: {e}")
                return
            raise

    def key_up(self, key: str):
        """键盘按键抬起"""
        hwnd = screen.handle.hwnd
        if not hwnd:
            return
        vk = key_list[key.lower()]
        wparam = self._make_key_wparam(vk)
        lparam = self._make_key_lparam(vk, key_up=True)
        try:
            if self.use_post_message:
                win32api.PostMessage(hwnd, win32con.WM_KEYUP, wparam, lparam)
            else:
                win32api.SendMessage(hwnd, win32con.WM_KEYUP, wparam, lparam)
        except PyWinTypesError as e:
            if getattr(e, "winerror", None) == 1400 or (e.args and e.args[0] == 1400):
                log.debug(f"发送按键抬起消息时窗口句柄已失效: {e}")
                return
            raise

    def key_press(self, key):
        """一次键盘按键操作"""
        self._wait_until_background()
        if screen.handle.hwnd == 0:
            return
        self.set_active()
        self.key_down(key)
        sleep(0.02)
        self.key_up(key)

    def input_text(self, text: str):
        """将 `text` 通过 WM_CHAR 消息逐字符输入窗口。"""
        if not text:
            log.warning("未提供要粘贴的文本")
            return
        self._wait_until_background()
        hwnd = screen.handle.hwnd
        if not hwnd:
            log.warning("未获取窗口句柄")
            return
        try:
            for char in text:
                char_code = ord(char)
                if self.use_post_message:
                    win32api.PostMessage(hwnd, win32con.WM_CHAR, char_code, 0)
                else:
                    win32api.SendMessage(hwnd, win32con.WM_CHAR, char_code, 0)
                sleep(0.01)
        except Exception as e:
            log.debug(f"通过 WM_CHAR 输入文本失败: {e}")

    def mouse_down(self, x, y):
        """鼠标左键按下"""
        hwnd = screen.handle.hwnd
        if not hwnd:
            return
        x = int(x)
        y = int(y)
        long_position = win32api.MAKELONG(x, y)
        try:
            if self.use_post_message:
                win32api.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, long_position)
            else:
                win32gui.SendMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, long_position)
        except PyWinTypesError as e:
            if getattr(e, "winerror", None) == 1400 or (e.args and e.args[0] == 1400):
                log.debug(f"发送鼠标按下消息时窗口句柄已失效: {e}")
                return
            raise

    def mouse_up(self, x, y):
        """鼠标左键抬起"""
        hwnd = screen.handle.hwnd
        if not hwnd:
            return
        x = int(x)
        y = int(y)
        long_position = win32api.MAKELONG(x, y)
        try:
            if self.use_post_message:
                win32api.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, long_position)
            else:
                win32gui.SendMessage(hwnd, win32con.WM_LBUTTONUP, 0, long_position)
        except PyWinTypesError as e:
            if getattr(e, "winerror", None) == 1400 or (e.args and e.args[0] == 1400):
                log.debug(f"发送鼠标抬起消息时窗口句柄已失效: {e}")
                return
            raise

    def mouse_click(self, x, y, times=1, move_back=False) -> bool:
        x, y = int(x), int(y)
        msg = f"点击位置:({x},{y})"
        log.debug(msg, stacklevel=2)
        hold_duration = max(0.04, float(cfg.config.mouse_down_duration or 0.045))
        self._wait_until_background()
        if screen.handle.hwnd == 0:
            self.wait_pause()
            return False
        ignore_fg = self._should_ignore_foreground()
        self._ensure_stealth()
        if screen.handle.hwnd == 0:
            self.wait_pause()
            return False
        pressed = False
        try:
            self.set_active()
            for i in range(times):
                if screen.handle.hwnd == 0 or (screen.handle.isActive and not ignore_fg):
                    break
                self._set_window_pos(x, y)
                self._send_mouse_move(x, y, 0)
                if not self._hold_aligned(x, y, 0.015 if i == 0 else 0.01, abort_on_active=not ignore_fg):
                    break
                self._set_window_pos(x, y)
                self.mouse_down(x, y)
                pressed = True
                aborted = not self._hold_aligned(x, y, hold_duration, abort_on_active=not ignore_fg)
                if not aborted and (ignore_fg or not screen.handle.isActive):
                    self._set_window_pos(x, y)
                self.mouse_up(x, y)
                pressed = False
                if aborted:
                    break
                if not self._hold_aligned(x, y, 0.02, abort_on_active=not ignore_fg):
                    break
        finally:
            if pressed:
                self.mouse_up(x, y)
            self._park_window()
        self.wait_pause()
        return True
