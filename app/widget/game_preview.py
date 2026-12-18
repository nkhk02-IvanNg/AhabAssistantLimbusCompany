"""可自由拖动缩放的后台游戏实时预览小窗（基于 PrintWindow，0 闪烁、0 抢鼠标）。"""

from __future__ import annotations

from ctypes import windll

import win32con
import win32gui
import win32ui
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from module.game_and_screen import screen

_PW_CLIENTONLY_RENDERFULLCONTENT = 3


class GamePreviewWindow(QWidget):
    """独立实时预览小窗：游戏保持后台隐身零抢鼠标挂机，小窗自由拖放缩放观看进度。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle("AALC 实时预览（后台零抢鼠标）")
        self.resize(640, 396)
        self.setMinimumSize(320, 210)
        self._pinned = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self._status_label = QLabel("等待游戏画面...")
        self._pin_button = QPushButton("窗口置顶: 关")
        self._pin_button.setCheckable(True)
        self._pin_button.clicked.connect(self._toggle_pin)
        self._bring_game_button = QPushButton("点开游戏（暂停操作）")
        self._bring_game_button.clicked.connect(self._bring_game_to_front)

        bar.addWidget(self._status_label, 1)
        bar.addWidget(self._pin_button)
        bar.addWidget(self._bring_game_button)
        layout.addLayout(bar)

        self._canvas = QLabel("未检测到 LimbusCompany 窗口")
        self._canvas.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._canvas.setMinimumSize(300, 168)
        layout.addWidget(self._canvas, 1)

        self._timer = QTimer(self)
        self._timer.setInterval(80)  # ~12.5 FPS，流畅且极低 CPU 占用
        self._timer.timeout.connect(self._refresh_frame)

    def _toggle_pin(self, checked: bool) -> None:
        self._pinned = checked
        self._pin_button.setText("窗口置顶: 开" if checked else "窗口置顶: 关")
        geom = self.geometry()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, checked)
        self.setGeometry(geom)
        self.show()

    def _bring_game_to_front(self) -> None:
        hwnd = screen.handle.hwnd
        if hwnd == 0:
            self._status_label.setText("未找到游戏窗口")
            return
        if screen.handle.isStealthBackground or screen.handle.isOffscreenParked:
            screen.handle.set_stealth_background(False)
        if screen.handle.isMinimized:
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass

    def _capture_qimage(self, hwnd: int) -> QImage | None:
        hwnd_dc = None
        mfc_dc = None
        save_dc = None
        save_bitmap = None
        old_obj = None
        try:
            _, _, width, height = win32gui.GetClientRect(hwnd)
            if width <= 0 or height <= 0:
                return None
            hwnd_dc = win32gui.GetWindowDC(hwnd)
            mfc_dc = win32ui.CreateDCFromHandle(hwnd_dc)
            save_dc = mfc_dc.CreateCompatibleDC()
            save_bitmap = win32ui.CreateBitmap()
            save_bitmap.CreateCompatibleBitmap(mfc_dc, width, height)
            old_obj = save_dc.SelectObject(save_bitmap)
            ok = windll.user32.PrintWindow(hwnd, save_dc.GetSafeHdc(), _PW_CLIENTONLY_RENDERFULLCONTENT)
            if not ok:
                return None
            bmp_info = save_bitmap.GetInfo()
            bmp_bytes = save_bitmap.GetBitmapBits(True)
            img = QImage(
                bmp_bytes,
                bmp_info["bmWidth"],
                bmp_info["bmHeight"],
                bmp_info["bmWidth"] * 4,
                QImage.Format.Format_RGB32,
            )
            return img.copy()
        except Exception:
            return None
        finally:
            if save_dc is not None and old_obj is not None:
                try:
                    save_dc.SelectObject(old_obj)
                except Exception:
                    pass
            if save_bitmap is not None:
                try:
                    win32gui.DeleteObject(save_bitmap.GetHandle())
                except Exception:
                    pass
            if save_dc is not None:
                try:
                    save_dc.DeleteDC()
                except Exception:
                    pass
            if hwnd_dc and hwnd:
                try:
                    win32gui.ReleaseDC(hwnd, hwnd_dc)
                except Exception:
                    pass

    def _refresh_frame(self) -> None:
        hwnd = screen.handle.hwnd
        if hwnd == 0 or not win32gui.IsWindow(hwnd):
            self._status_label.setText("等待游戏启动...")
            return
        if screen.handle.isMinimized:
            self._status_label.setText("游戏窗口最小化中...")
            return
        img = self._capture_qimage(hwnd)
        if img is None:
            return
        if screen.handle.isActive:
            self._status_label.setText("游戏在前台（挂机已自动暂停）")
        else:
            self._status_label.setText("后台零抢鼠标运行中")
        pixmap = QPixmap.fromImage(img).scaled(
            self._canvas.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self._canvas.setPixmap(pixmap)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._refresh_frame()
        if not self._timer.isActive():
            self._timer.start()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        self._timer.stop()
        super().closeEvent(event)
