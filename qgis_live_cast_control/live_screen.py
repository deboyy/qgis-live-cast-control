"""
QGIS Live Cast & Control
Copyright (C) 2026 deboyy
Licensed under the GNU General Public License v3.0 (GPLv3)

Note: Core implementation and cross-platform architecture were developed
with AI-assisted programming support from Google Gemini.
"""

import os
import sys
import hmac
import time
import json
import ctypes
import socket
import hashlib
import logging
import secrets
import ipaddress
import threading
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from qgis.PyQt.QtCore import (
    Qt, QObject, QBuffer, QIODevice, QThread, QTimer, QSettings, QRect, pyqtSignal
)
from qgis.PyQt.QtGui import (
    QPixmap, QImage, QIcon, QGuiApplication, QPainter, QColor, QFont, QPen, QBrush, QCursor
)
from qgis.PyQt.QtWidgets import (
    QDockWidget, QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
    QLineEdit, QLabel, QComboBox, QSpinBox, QTabWidget, QDialog,
    QMessageBox, QSizePolicy, QCheckBox
)

LOGGER = logging.getLogger("qgis_live_cast_control")

# --- QT5 (QGIS 3) & QT6 (QGIS 4) COMPATIBILITY ---
try:
    from qgis.PyQt.QtGui import QAction
except ImportError:
    from qgis.PyQt.QtWidgets import QAction


def _qt_enum(cls, group_name, attr_name):
    val = getattr(cls, attr_name, None)
    if val is not None:
        return val
    return getattr(getattr(cls, group_name), attr_name)


def _event_pos(event):
    if hasattr(event, "position"):
        return event.position().toPoint()
    return event.pos()


def _generate_pin():
    return str(secrets.randbelow(9000) + 1000)


ALIGN_CENTER = _qt_enum(Qt, "AlignmentFlag", "AlignCenter")
KEEP_ASPECT = _qt_enum(Qt, "AspectRatioMode", "KeepAspectRatio")
SMOOTH_TRANS = _qt_enum(Qt, "TransformationMode", "SmoothTransformation")
DOCK_ALL = _qt_enum(Qt, "DockWidgetArea", "AllDockWidgetAreas")
DOCK_RIGHT = _qt_enum(Qt, "DockWidgetArea", "RightDockWidgetArea")
DOCK_MOVABLE = _qt_enum(QDockWidget, "DockWidgetFeature", "DockWidgetMovable")
DOCK_FLOATABLE = _qt_enum(QDockWidget, "DockWidgetFeature", "DockWidgetFloatable")
DOCK_CLOSABLE = _qt_enum(QDockWidget, "DockWidgetFeature", "DockWidgetClosable")
IO_WRITE_ONLY = _qt_enum(QIODevice, "OpenModeFlag", "WriteOnly")
WIN_FRAMELESS = _qt_enum(Qt, "WindowType", "FramelessWindowHint")
WIN_ON_TOP = _qt_enum(Qt, "WindowType", "WindowStaysOnTopHint")
CURSOR_CROSS = _qt_enum(Qt, "CursorShape", "CrossCursor")
KEY_ESC = _qt_enum(Qt, "Key", "Key_Escape")
SIZE_IGNORED = _qt_enum(QSizePolicy, "Policy", "Ignored")
ANTIALIASING = _qt_enum(QPainter, "RenderHint", "Antialiasing")
LEFT_BUTTON = _qt_enum(Qt, "MouseButton", "LeftButton")
RIGHT_BUTTON = _qt_enum(Qt, "MouseButton", "RightButton")
MSG_YES = _qt_enum(QMessageBox, "StandardButton", "Yes")

DEFAULT_PORT = 80
FALLBACK_PORTS = [8080, 8081, 8082, 8085, 8765]
DISCOVERY_PORT = 8766
DISCOVERY_PREFIX = b"QGIS_LIVE_CAST:"
MAX_VIEWERS = 60
ALLOWED_ACTIONS = ("move", "left_down", "left_up", "right_down", "right_up", "wheel")

QUALITY_PRESETS = {
    "low": ("Low Bandwidth (1024px, Q50)", 1024, 50),
    "balanced": ("Balanced (1280px, Q70)", 1280, 70),
    "high": ("High Clarity (1920px, Q85)", 1920, 85),
}


# --- NETWORK & CROSS-PLATFORM INPUT HELPERS (ZERO EXTERNAL PACKAGES) ---
def get_all_local_ips():
    ips = []
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        primary = s.getsockname()[0]
        if primary and not primary.startswith("127."):
            ips.append(primary)
    except OSError as exc:
        LOGGER.debug("Primary IP probe failed: %s", exc)
    finally:
        s.close()

    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except OSError as exc:
        LOGGER.debug("Hostname IP lookup failed: %s", exc)

    if not ips:
        ips.append("127.0.0.1")
    return ips


def get_broadcast_targets():
    targets = {"255.255.255.255"}
    for ip in get_all_local_ips():
        parts = ip.split(".")
        if len(parts) == 4 and not ip.startswith("127."):
            targets.add(f"{parts[0]}.{parts[1]}.{parts[2]}.255")
    return list(targets)


def is_private_lan_ip(ip_str):
    try:
        addr = ipaddress.ip_address(ip_str)
        return addr.is_private or addr.is_loopback or addr.is_link_local
    except ValueError:
        return False


def list_open_windows():
    if sys.platform != "win32":
        return []
    user32 = ctypes.windll.user32
    windows = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def enum_cb(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value.strip()
                if title and title not in ("Program Manager",):
                    windows.append((int(hwnd), title))
        return True

    user32.EnumWindows(enum_cb, 0)
    return windows


def get_window_logical_rect(hwnd, dpr):
    if sys.platform != "win32" or not hwnd:
        return None
    from ctypes import wintypes
    rect = wintypes.RECT()
    if ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        scale = dpr if dpr and dpr > 0 else 1.0
        return QRect(
            int(rect.left / scale),
            int(rect.top / scale),
            int((rect.right - rect.left) / scale),
            int((rect.bottom - rect.top) / scale),
        )
    return None


class CrossPlatformInputController:
    """Zero-dependency native mouse injector for Windows, macOS, and Linux X11."""

    def __init__(self):
        self._lock = threading.Lock()
        self._cg = None
        self._cf = None
        self._x11 = None
        self._xtst = None
        self.backend = self._detect_backend()

    def _detect_backend(self):
        if sys.platform == "win32":
            return "win32"
        if sys.platform == "darwin":
            try:
                self._cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
                self._cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
                return "macos_cg"
            except OSError as exc:
                LOGGER.debug("macOS CoreGraphics backend unavailable: %s", exc)
                return None
        if sys.platform.startswith("linux"):
            for x11_name in ("libX11.so.6", "libX11.so"):
                for xtst_name in ("libXtst.so.6", "libXtst.so"):
                    try:
                        self._x11 = ctypes.CDLL(x11_name)
                        self._xtst = ctypes.CDLL(xtst_name)
                        return "linux_xtest"
                    except OSError as exc:
                        LOGGER.debug("Linux XTest (%s / %s) unavailable: %s", x11_name, xtst_name, exc)
            return None
        return None

    @property
    def is_available(self):
        return self.backend is not None

    def inject(self, lx, ly, dpr, action, delta=0):
        with self._lock:
            try:
                if self.backend == "win32":
                    self._inject_win(lx * dpr, ly * dpr, action, delta)
                elif self.backend == "macos_cg":
                    self._inject_macos(lx, ly, action, delta)
                elif self.backend == "linux_xtest":
                    self._inject_xtest(lx * dpr, ly * dpr, action, delta)
            except (OSError, ValueError, RuntimeError, ctypes.ArgumentError) as exc:
                LOGGER.debug("Remote input injection failed: %s", exc)

    def _inject_win(self, px, py, action, delta):
        user32 = ctypes.windll.user32
        user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
        user32.mouse_event.argtypes = [
            ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_size_t
        ]
        user32.SetCursorPos(int(px), int(py))
        if action == "left_down":
            user32.mouse_event(0x0002, 0, 0, 0, 0)
        elif action == "left_up":
            user32.mouse_event(0x0004, 0, 0, 0, 0)
        elif action == "right_down":
            user32.mouse_event(0x0008, 0, 0, 0, 0)
        elif action == "right_up":
            user32.mouse_event(0x0010, 0, 0, 0, 0)
        elif action == "wheel":
            user32.mouse_event(0x0800, 0, 0, ctypes.c_uint32(int(delta) & 0xFFFFFFFF).value, 0)

    def _inject_macos(self, lx, ly, action, delta):
        class CGPoint(ctypes.Structure):
            _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]

        cg = self._cg
        cf = self._cf
        cg.CGEventCreateMouseEvent.restype = ctypes.c_void_p
        cg.CGEventCreateMouseEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint32, CGPoint, ctypes.c_uint32]
        cg.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        cf.CFRelease.argtypes = [ctypes.c_void_p]

        pt = CGPoint(float(lx), float(ly))
        if action == "wheel":
            cg.CGEventCreateScrollWheelEvent.restype = ctypes.c_void_p
            cg.CGEventCreateScrollWheelEvent.argtypes = [
                ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_int32
            ]
            step = 1 if delta > 0 else (-1 if delta < 0 else 0)
            ev = cg.CGEventCreateScrollWheelEvent(None, 0, 1, step * 3)
            if ev:
                cg.CGEventPost(0, ev)
                cf.CFRelease(ev)
            return

        type_map = {
            "move": (5, 0),
            "left_down": (1, 0),
            "left_up": (2, 0),
            "right_down": (3, 1),
            "right_up": (4, 1),
        }
        if action in type_map:
            ev_type, btn = type_map[action]
            ev = cg.CGEventCreateMouseEvent(None, ev_type, pt, btn)
            if ev:
                cg.CGEventPost(0, ev)
                cf.CFRelease(ev)

    def _inject_xtest(self, px, py, action, delta):
        x11 = self._x11
        xtst = self._xtst
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        x11.XFlush.argtypes = [ctypes.c_void_p]
        xtst.XTestFakeMotionEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_ulong
        ]
        xtst.XTestFakeButtonEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong
        ]

        dpy = x11.XOpenDisplay(None)
        if not dpy:
            return
        try:
            xtst.XTestFakeMotionEvent(dpy, -1, int(px), int(py), 0)
            if action == "left_down":
                xtst.XTestFakeButtonEvent(dpy, 1, 1, 0)
            elif action == "left_up":
                xtst.XTestFakeButtonEvent(dpy, 1, 0, 0)
            elif action == "right_down":
                xtst.XTestFakeButtonEvent(dpy, 3, 1, 0)
            elif action == "right_up":
                xtst.XTestFakeButtonEvent(dpy, 3, 0, 0)
            elif action == "wheel" and delta != 0:
                btn = 4 if delta > 0 else 5
                xtst.XTestFakeButtonEvent(dpy, btn, 1, 0)
                xtst.XTestFakeButtonEvent(dpy, btn, 0, 0)
            x11.XFlush(dpy)
        finally:
            x11.XCloseDisplay(dpy)


# --- 1. FULL-SCREEN REGION SELECTOR ---
class RegionSelectorDialog(QDialog):
    def __init__(self):
        super().__init__(None)
        self.setWindowFlags(WIN_FRAMELESS | WIN_ON_TOP)
        self.setWindowOpacity(0.35)
        self.setCursor(CURSOR_CROSS)
        self._origin = None
        self._current = None
        self.selected_rect = None

    def showEvent(self, event):
        super().showEvent(event)
        screen = QGuiApplication.primaryScreen()
        if screen:
            self.setGeometry(screen.geometry())
        self.showFullScreen()

    def mousePressEvent(self, event):
        self._origin = _event_pos(event)
        self._current = self._origin
        self.update()

    def mouseMoveEvent(self, event):
        if self._origin is not None:
            self._current = _event_pos(event)
            self.update()

    def mouseReleaseEvent(self, event):
        if self._origin is not None:
            self._current = _event_pos(event)
            rect = QRect(self._origin, self._current).normalized()
            if rect.width() > 20 and rect.height() > 20:
                self.selected_rect = rect
                self.accept()
            else:
                self.reject()

    def keyPressEvent(self, event):
        if event.key() == KEY_ESC:
            self.reject()
        super().keyPressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 140))
        if self._origin and self._current:
            rect = QRect(self._origin, self._current).normalized()
            painter.fillRect(rect, QColor(255, 255, 255, 60))
            painter.setPen(QPen(QColor("#00ff88"), 2))
            painter.drawRect(rect)
        painter.end()


# --- 2. VIDEO CANVAS (WITH OPTIONAL REMOTE CONTROL INPUT) ---
class VideoCanvas(QWidget):
    double_clicked = pyqtSignal()
    remote_input = pyqtSignal(dict)

    def __init__(self, placeholder="Waiting for stream...", parent=None):
        super().__init__(parent)
        self._pixmap = None
        self._placeholder = placeholder
        self._draw_rect = QRect()
        self.control_enabled = False
        self._last_move_ts = 0.0
        self.setMinimumSize(80, 60)
        self.setSizePolicy(SIZE_IGNORED, SIZE_IGNORED)
        self.setMouseTracking(True)

    def set_image(self, image):
        self._pixmap = QPixmap.fromImage(image)
        self.update()

    def set_placeholder(self, text):
        self._pixmap = None
        self._placeholder = text
        self.update()

    def _norm_coords(self, pos):
        if self._draw_rect.isEmpty() or not self._draw_rect.contains(pos):
            return None
        nx = (pos.x() - self._draw_rect.x()) / max(1, self._draw_rect.width())
        ny = (pos.y() - self._draw_rect.y()) / max(1, self._draw_rect.height())
        return round(nx, 4), round(ny, 4)

    def mouseDoubleClickEvent(self, event):
        if not self.control_enabled:
            self.double_clicked.emit()
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):
        if self.control_enabled:
            now = time.monotonic()
            if now - self._last_move_ts >= 0.05:
                coords = self._norm_coords(_event_pos(event))
                if coords:
                    self._last_move_ts = now
                    self.remote_input.emit({"nx": coords[0], "ny": coords[1], "action": "move"})
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        if self.control_enabled:
            coords = self._norm_coords(_event_pos(event))
            if coords:
                btn = "left_down" if event.button() == LEFT_BUTTON else (
                    "right_down" if event.button() == RIGHT_BUTTON else None
                )
                if btn:
                    self.remote_input.emit({"nx": coords[0], "ny": coords[1], "action": btn})
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if self.control_enabled:
            coords = self._norm_coords(_event_pos(event))
            if coords:
                btn = "left_up" if event.button() == LEFT_BUTTON else (
                    "right_up" if event.button() == RIGHT_BUTTON else None
                )
                if btn:
                    self.remote_input.emit({"nx": coords[0], "ny": coords[1], "action": btn})
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        if self.control_enabled:
            coords = self._norm_coords(_event_pos(event))
            if coords:
                self.remote_input.emit({
                    "nx": coords[0], "ny": coords[1],
                    "action": "wheel", "delta": event.angleDelta().y()
                })
        super().wheelEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#1e1e1e"))

        if self._pixmap and not self._pixmap.isNull():
            scaled = self._pixmap.scaled(self.size(), KEEP_ASPECT, SMOOTH_TRANS)
            x = (self.width() - scaled.width()) // 2
            y = (self.height() - scaled.height()) // 2
            self._draw_rect = QRect(x, y, scaled.width(), scaled.height())
            painter.drawPixmap(x, y, scaled)
            if self.control_enabled:
                painter.setPen(QPen(QColor("#ff4444"), 2))
                painter.drawRect(self._draw_rect.adjusted(1, 1, -1, -1))
        else:
            self._draw_rect = QRect()
            painter.setPen(QColor("#aaaaaa"))
            painter.setFont(QFont("SansSerif", 10))
            painter.drawText(self.rect(), ALIGN_CENTER, self._placeholder)
        painter.end()


# --- 3. MAGNIFIER CANVAS (CURSOR ALWAYS DEAD-CENTER) ---
class MagnifierCanvas(QWidget):
    zoom_changed = pyqtSignal(float)

    def __init__(self, placeholder="Connecting magnifier...", parent=None):
        super().__init__(parent)
        self._pixmap = None
        self._placeholder = placeholder
        self.zoom_factor = 2.0
        self.setMinimumSize(140, 100)
        self.setSizePolicy(SIZE_IGNORED, SIZE_IGNORED)

    def set_image(self, image):
        self._pixmap = QPixmap.fromImage(image)
        self.update()

    def set_placeholder(self, text):
        self._pixmap = None
        self._placeholder = text
        self.update()

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta > 0:
            self.zoom_factor = min(4.0, round(self.zoom_factor + 0.25, 2))
        elif delta < 0:
            self.zoom_factor = max(1.0, round(self.zoom_factor - 0.25, 2))
        self.zoom_changed.emit(self.zoom_factor)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#1e1e1e"))

        if self._pixmap and not self._pixmap.isNull():
            pw, ph = self._pixmap.width(), self._pixmap.height()
            src_w = min(pw, max(1, int(self.width() / self.zoom_factor)))
            src_h = min(ph, max(1, int(self.height() / self.zoom_factor)))
            sx = (pw - src_w) // 2
            sy = (ph - src_h) // 2

            dst_w = int(src_w * self.zoom_factor)
            dst_h = int(src_h * self.zoom_factor)
            dx = (self.width() - dst_w) // 2
            dy = (self.height() - dst_h) // 2

            painter.setRenderHint(ANTIALIASING)
            painter.drawPixmap(QRect(dx, dy, dst_w, dst_h), self._pixmap, QRect(sx, sy, src_w, src_h))
        else:
            painter.setPen(QColor("#aaaaaa"))
            painter.setFont(QFont("SansSerif", 10))
            painter.drawText(self.rect(), ALIGN_CENTER, self._placeholder)
        painter.end()


# --- 4. POPOUT & MAGNIFIER DIALOGS ---
class PopoutViewerDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("QGIS Live Cast & Control - Expanded View (ESC or Double-Click to close)")
        self.resize(1024, 640)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.canvas = VideoCanvas("Waiting for stream...", self)
        self.canvas.double_clicked.connect(self.close)
        layout.addWidget(self.canvas)


class MagnifierDialog(QDialog):
    def __init__(self, host, port, pin="", parent=None):
        super().__init__(parent)
        self._update_title(2.0)
        self.resize(420, 280)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.canvas = MagnifierCanvas("Connecting magnifier...", self)
        self.canvas.zoom_changed.connect(self._update_title)
        layout.addWidget(self.canvas)

        self.client_thread = StreamClientThread(host, port, "/zoom", pin=pin, auto_reconnect=True)
        self.client_thread.frame_received.connect(self.canvas.set_image)
        self.client_thread.disconnected.connect(self.canvas.set_placeholder)
        self.client_thread.start()

    def _update_title(self, zoom):
        self.setWindowTitle(f"Cursor Magnifier ({zoom:.2f}x) - Resize border / Scroll to zoom")

    def closeEvent(self, event):
        if self.client_thread:
            self.client_thread.stop()
            self.client_thread = None
        super().closeEvent(event)


# --- 5. BROADCASTER: CAPTURE + SECURITY + DEDUPLICATION + REMOTE CONTROL ---
class ControlSignalBridge(QObject):
    control_requested = pyqtSignal(str)
    viewer_count_changed = pyqtSignal(int)


class ScreenCaptureManager:
    def __init__(self, main_window):
        self.main_window = main_window
        self.signals = ControlSignalBridge()
        self.input_ctrl = CrossPlatformInputController()
        self.latest_frame = None
        self.latest_zoom_frame = None
        self._last_frame_hash = None
        self._last_encode_ts = 0.0

        self.active_viewers = 0
        self.zoom_clients = 0
        self.lock = threading.Lock()

        self.mode = "screen"      # "screen", "qgis", "region", "window"
        self.region_rect = None
        self.target_hwnd = None
        self.last_capture_rect = QRect()
        self.last_dpr = 1.0

        self.show_cursor = True
        self.allow_remote_control = False
        self.lan_only = True
        self.pin_required = True
        self.session_pin = ""

        self.approved_control_ips = set()
        self.pending_control_ips = set()
        self.rejected_control_ips = set()
        self._control_rate = {}

        self.quality = 70
        self.max_width = 1280
        self.zoom_w = 700
        self.zoom_h = 500

    def reset_session_security(self, pin_required, pin_code, lan_only, allow_control):
        with self.lock:
            self.pin_required = pin_required
            self.session_pin = pin_code.strip()
            self.lan_only = lan_only
            self.allow_remote_control = allow_control
            self.approved_control_ips.clear()
            self.pending_control_ips.clear()
            self.rejected_control_ips.clear()
            self._control_rate.clear()
            self._last_frame_hash = None

    def revoke_all_remote_control(self):
        with self.lock:
            self.approved_control_ips.clear()
            self.pending_control_ips.clear()
            self.rejected_control_ips.clear()
            self._control_rate.clear()

    def approve_control_ip(self, ip):
        with self.lock:
            self.pending_control_ips.discard(ip)
            self.rejected_control_ips.discard(ip)
            self.approved_control_ips.add(ip)

    def reject_control_ip(self, ip):
        with self.lock:
            self.pending_control_ips.discard(ip)
            self.approved_control_ips.discard(ip)
            self.rejected_control_ips.add(ip)

    def check_request_auth(self, client_ip, provided_pin):
        if self.lan_only and not is_private_lan_ip(client_ip):
            return 403
        if self.pin_required and self.session_pin:
            candidate = (provided_pin or "").strip()
            if not hmac.compare_digest(candidate, self.session_pin):
                return 401
        return 200

    def register_viewer(self, is_zoom):
        with self.lock:
            if not is_zoom and self.active_viewers >= MAX_VIEWERS:
                return False
            if is_zoom:
                self.zoom_clients += 1
            else:
                self.active_viewers += 1
                count = self.active_viewers
        if not is_zoom:
            self.signals.viewer_count_changed.emit(count)
        return True

    def unregister_viewer(self, is_zoom):
        with self.lock:
            if is_zoom:
                self.zoom_clients = max(0, self.zoom_clients - 1)
            else:
                self.active_viewers = max(0, self.active_viewers - 1)
                count = self.active_viewers
        if not is_zoom:
            self.signals.viewer_count_changed.emit(count)

    def _get_window_screen(self):
        center = self.main_window.frameGeometry().center()
        screen = QGuiApplication.screenAt(center)
        return screen if screen else QGuiApplication.primaryScreen()

    def _draw_cursor_marker(self, pixmap, pos):
        dpr = pixmap.devicePixelRatio() or 1.0
        lw = pixmap.width() / dpr
        lh = pixmap.height() / dpr
        if not (0 <= pos.x() <= lw and 0 <= pos.y() <= lh):
            return

        painter = QPainter(pixmap)
        painter.setRenderHint(ANTIALIASING)
        painter.setPen(QPen(QColor(255, 60, 0, 220), 2.5))
        painter.setBrush(QBrush(QColor(255, 230, 0, 85)))
        painter.drawEllipse(pos, 18, 18)
        painter.setPen(QPen(QColor(255, 255, 255, 230), 1.5))
        painter.setBrush(QBrush(QColor(220, 20, 20, 240)))
        painter.drawEllipse(pos, 4, 4)
        painter.end()

    def _encode_jpg(self, pixmap, quality):
        buf = QBuffer()
        buf.open(IO_WRITE_ONLY)
        pixmap.save(buf, "JPG", quality)
        return bytes(buf.data())

    def handle_remote_control(self, client_ip, payload):
        if not self.allow_remote_control or not self.input_ctrl.is_available:
            return 403
        if not isinstance(payload, dict):
            return 400

        action = payload.get("action", "")
        if action not in ALLOWED_ACTIONS:
            return 400

        should_prompt = False
        approved = False
        rect = QRect()
        dpr = 1.0

        with self.lock:
            if client_ip in self.rejected_control_ips:
                return 403
            if client_ip not in self.approved_control_ips:
                if client_ip not in self.pending_control_ips:
                    self.pending_control_ips.add(client_ip)
                    should_prompt = True
            else:
                approved = True
                # Never rate-limit release events so mouse buttons do not stick down
                if action not in ("left_up", "right_up"):
                    now = time.monotonic()
                    win_start, cnt = self._control_rate.get(client_ip, (now, 0))
                    if now - win_start >= 1.0:
                        self._control_rate[client_ip] = (now, 1)
                    else:
                        if cnt >= 60:
                            return 429
                        self._control_rate[client_ip] = (win_start, cnt + 1)
                rect = QRect(self.last_capture_rect)
                dpr = self.last_dpr

        if should_prompt:
            self.signals.control_requested.emit(client_ip)
            return 403
        if not approved:
            return 403

        if rect.isEmpty():
            return 400
        try:
            nx = max(0.0, min(1.0, float(payload.get("nx", 0.5))))
            ny = max(0.0, min(1.0, float(payload.get("ny", 0.5))))
            delta = int(payload.get("delta", 0))
        except (TypeError, ValueError):
            return 400

        lx = rect.x() + nx * rect.width()
        ly = rect.y() + ny * rect.height()
        self.input_ctrl.inject(lx, ly, dpr, action, delta)
        return 200

    def capture(self):
        pixmap = None
        global_pos = QCursor.pos()
        cursor_pos = global_pos
        screen = QGuiApplication.primaryScreen()
        screen_dpr = screen.devicePixelRatio() if screen else 1.0
        capture_rect = QRect()
        capture_dpr = screen_dpr or 1.0

        if self.mode == "qgis":
            qgis_screen = self._get_window_screen()
            fg = self.main_window.frameGeometry()
            if qgis_screen:
                sg = qgis_screen.geometry()
                capture_dpr = qgis_screen.devicePixelRatio() or capture_dpr
                pixmap = qgis_screen.grabWindow(0, fg.x() - sg.x(), fg.y() - sg.y(), fg.width(), fg.height())
                cursor_pos = global_pos - fg.topLeft()
                capture_rect = fg
        elif self.mode == "region" and screen and self.region_rect:
            r = self.region_rect
            reg_screen = QGuiApplication.screenAt(r.center()) or screen
            capture_dpr = reg_screen.devicePixelRatio() or capture_dpr
            pixmap = screen.grabWindow(0, r.x(), r.y(), r.width(), r.height())
            cursor_pos = global_pos - r.topLeft()
            capture_rect = r
        elif self.mode == "window" and screen and self.target_hwnd:
            pixmap = screen.grabWindow(self.target_hwnd)
            wrect = get_window_logical_rect(self.target_hwnd, screen_dpr)
            if wrect is not None:
                cursor_pos = global_pos - wrect.topLeft()
                capture_rect = wrect
        elif self.mode == "screen" and screen:
            pixmap = screen.grabWindow(0)
            sg = screen.geometry()
            cursor_pos = global_pos - sg.topLeft()
            capture_rect = sg

        if pixmap is None or pixmap.isNull():
            pixmap = self.main_window.grab()
            cursor_pos = self.main_window.mapFromGlobal(global_pos)
            capture_rect = self.main_window.frameGeometry()

        if pixmap.isNull():
            return

        effective_dpr = pixmap.devicePixelRatio() or capture_dpr or 1.0
        if abs(effective_dpr - 1.0) < 0.01 and capture_rect.width() > 0:
            ratio = pixmap.width() / float(capture_rect.width())
            if ratio > 1.05:
                effective_dpr = ratio

        with self.lock:
            self.last_capture_rect = capture_rect
            self.last_dpr = effective_dpr

        if self.show_cursor:
            self._draw_cursor_marker(pixmap, cursor_pos)

        # Frame Deduplication (heartbeat every 2.0s)
        now = time.monotonic()
        thumb = pixmap.scaledToWidth(160)
        qimg = thumb.toImage()
        ptr = qimg.constBits()
        if hasattr(ptr, "asarray"):
            raw_sample = bytes(ptr.asarray(qimg.sizeInBytes()))
        else:
            raw_sample = qimg.bits().asstring(qimg.byteCount())
        frame_hash = hashlib.blake2b(raw_sample, digest_size=12).digest()

        if frame_hash == self._last_frame_hash and (now - self._last_encode_ts) < 2.0 and self.zoom_clients == 0:
            return

        self._last_frame_hash = frame_hash
        self._last_encode_ts = now

        zoom_bytes = None
        if self.zoom_clients > 0:
            zoom_dpr = pixmap.devicePixelRatio() or screen_dpr or 1.0
            cw = int(self.zoom_w * zoom_dpr)
            ch = int(self.zoom_h * zoom_dpr)
            cx = int(cursor_pos.x() * zoom_dpr)
            cy = int(cursor_pos.y() * zoom_dpr)

            zoom_pix = QPixmap(cw, ch)
            zoom_pix.fill(QColor("#1e1e1e"))
            p = QPainter(zoom_pix)
            p.drawPixmap(cw // 2 - cx, ch // 2 - cy, pixmap)
            p.end()
            zoom_bytes = self._encode_jpg(zoom_pix, 88)

        main_pix = pixmap
        if main_pix.width() > self.max_width:
            main_pix = main_pix.scaledToWidth(self.max_width, SMOOTH_TRANS)
        main_bytes = self._encode_jpg(main_pix, self.quality)

        with self.lock:
            self.latest_frame = main_bytes
            if zoom_bytes is not None:
                self.latest_zoom_frame = zoom_bytes


class LabHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address, handler_cls, capture_manager, stop_event, fps):
        super().__init__(server_address, handler_cls)
        self.capture_manager = capture_manager
        self.stop_event = stop_event
        self.frame_interval = max(0.04, 1.0 / max(1, fps))


class MJPEGHandler(BaseHTTPRequestHandler):
    def _send_empty(self, status):
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _authorize(self):
        client_ip = self.client_address[0]
        pin = self.headers.get("X-Cast-Pin", "")
        status = self.server.capture_manager.check_request_auth(client_ip, pin)
        if status != 200:
            self._send_empty(status)
            return False
        return True

    def do_GET(self):
        if self.path not in ("/stream", "/zoom"):
            self._send_empty(404)
            return

        if not self._authorize():
            return

        is_zoom = (self.path == "/zoom")
        mgr = self.server.capture_manager
        stop_evt = self.server.stop_event
        interval = self.server.frame_interval

        if not mgr.register_viewer(is_zoom):
            self._send_empty(503)
            return

        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=--jpgboundary")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()

        last_sent_id = None
        last_sent_ts = 0.0

        try:
            while not stop_evt.is_set():
                with mgr.lock:
                    frame = mgr.latest_zoom_frame if is_zoom else mgr.latest_frame

                now = time.monotonic()
                if frame and (id(frame) != last_sent_id or (now - last_sent_ts) >= 1.5):
                    self.wfile.write(b"--jpgboundary\r\n")
                    self.wfile.write(b"Content-Type: image/jpeg\r\n")
                    self.wfile.write(f"Content-Length: {len(frame)}\r\n\r\n".encode("ascii"))
                    self.wfile.write(frame)
                    self.wfile.write(b"\r\n")
                    self.wfile.flush()
                    last_sent_id = id(frame)
                    last_sent_ts = now

                stop_evt.wait(interval)
        except (BrokenPipeError, ConnectionResetError, OSError) as exc:
            LOGGER.debug("Stream client disconnected: %s", exc)
        finally:
            mgr.unregister_viewer(is_zoom)

    def do_POST(self):
        if self.path != "/control":
            self._send_empty(404)
            return

        if not self._authorize():
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 1024:
                self._send_empty(400)
                return
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            status = self.server.capture_manager.handle_remote_control(self.client_address[0], data)
            self._send_empty(status)
        except (ValueError, KeyError, UnicodeDecodeError, OSError) as exc:
            LOGGER.debug("Invalid remote control payload: %s", exc)
            self._send_empty(400)

    def log_message(self, format, *args):
        return


# --- 6. LAN AUTO-DISCOVERY (MULTI-SUBNET UDP BROADCAST) ---
class HostBroadcasterThread(threading.Thread):
    def __init__(self, port, pin_required, stop_event):
        super().__init__(daemon=True)
        self.port = port
        self.pin_required = pin_required
        self.stop_event = stop_event

    def run(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            flag = "1" if self.pin_required else "0"
            payload = f"QGIS_LIVE_CAST:{self.port}:{flag}".encode("ascii")
            targets = get_broadcast_targets()
            while not self.stop_event.is_set():
                for target in targets:
                    try:
                        sock.sendto(payload, (target, DISCOVERY_PORT))
                    except OSError as exc:
                        LOGGER.debug("UDP discovery broadcast failed for %s: %s", target, exc)
                self.stop_event.wait(2.0)
        finally:
            sock.close()


class HostDiscoveryThread(QThread):
    host_found = pyqtSignal(str, int, bool)

    def __init__(self):
        super().__init__()
        self.running = True

    def run(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
                except OSError as exc:
                    LOGGER.debug("SO_REUSEPORT unavailable: %s", exc)
            sock.bind(("", DISCOVERY_PORT))
            sock.settimeout(1.0)
            while self.running:
                try:
                    data, addr = sock.recvfrom(128)
                    if data.startswith(DISCOVERY_PREFIX):
                        parts = data[len(DISCOVERY_PREFIX):].decode("ascii").split(":")
                        port = int(parts[0])
                        pin_req = (parts[1] == "1") if len(parts) > 1 else False
                        self.host_found.emit(addr[0], port, pin_req)
                except socket.timeout:
                    continue
                except (ValueError, OSError) as exc:
                    LOGGER.debug("Discovery packet ignored: %s", exc)
        except OSError as exc:
            LOGGER.debug("Discovery listener bind failed: %s", exc)
        finally:
            sock.close()

    def stop(self):
        self.running = False
        self.wait(1500)


# --- 7. VIEWER: MJPEG STREAM CLIENT (HTTP-ONLY WITH PIN & AUTO-RECONNECT) ---
class StreamClientThread(QThread):
    frame_received = pyqtSignal(QImage)
    status_changed = pyqtSignal(str)
    disconnected = pyqtSignal(str)

    def __init__(self, host, port, path="/stream", pin="", auto_reconnect=True):
        super().__init__()
        self.host = host
        self.port = int(port)
        self.path = path
        self.pin = pin
        self.auto_reconnect = auto_reconnect
        self.running = True
        self._conn = None

    def run(self):
        while self.running:
            conn = None
            try:
                self.status_changed.emit("Connecting...")
                conn = http.client.HTTPConnection(self.host, self.port, timeout=3)
                self._conn = conn
                headers = {"X-Cast-Pin": self.pin} if self.pin else {}
                conn.request("GET", self.path, headers=headers)
                resp = conn.getresponse()

                if resp.status == 401:
                    self.disconnected.emit("Authentication failed: Invalid Session PIN (401).")
                    return
                if resp.status == 403:
                    self.disconnected.emit("Access denied: LAN-only restriction (403).")
                    return
                if resp.status == 503:
                    self.disconnected.emit("Broadcast full: Max viewers reached (503).")
                    return
                if resp.status != 200:
                    if not self.auto_reconnect:
                        self.disconnected.emit(f"HTTP Error {resp.status}")
                        return
                    raise OSError(f"HTTP Error {resp.status}")

                self.status_changed.emit("Live stream active (Double-click to expand)")
                buf = b""
                while self.running:
                    chunk = resp.read1(8192) if hasattr(resp, "read1") else resp.read(8192)
                    if not chunk:
                        break
                    buf += chunk
                    if len(buf) > 5_000_000:
                        buf = b""
                        continue
                    while True:
                        start = buf.find(b"\xff\xd8")
                        if start == -1:
                            buf = buf[-2:]
                            break
                        end = buf.find(b"\xff\xd9", start + 2)
                        if end == -1:
                            if start > 0:
                                buf = buf[start:]
                            break
                        jpg = buf[start:end + 2]
                        buf = buf[end + 2:]
                        img = QImage.fromData(jpg, "JPG")
                        if not img.isNull():
                            self.frame_received.emit(img)
            except (http.client.HTTPException, OSError) as exc:
                if not self.running:
                    return
                if not self.auto_reconnect:
                    self.disconnected.emit(f"Disconnected: {exc}")
                    return
                LOGGER.debug("Stream connection interrupted: %s", exc)
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except OSError as exc:
                        LOGGER.debug("Error closing HTTP connection: %s", exc)
                self._conn = None

            if not self.running:
                return
            self.status_changed.emit("Connection lost. Reconnecting in 2s...")
            for _ in range(20):
                if not self.running:
                    return
                time.sleep(0.1)

    def stop(self):
        self.running = False
        if self._conn is not None:
            try:
                self._conn.close()
            except OSError as exc:
                LOGGER.debug("Error stopping stream client: %s", exc)
            self._conn = None
        self.wait(2000)


# --- 8. MAIN DOCK WIDGET ---
class LiveScreenDockWidget(QDockWidget):
    remote_status = pyqtSignal(str)

    def __init__(self, main_window):
        super().__init__("QGIS Live Cast & Control", main_window)
        self.main_window = main_window
        self.setAllowedAreas(DOCK_ALL)
        self.setFeatures(DOCK_MOVABLE | DOCK_FLOATABLE | DOCK_CLOSABLE)

        self.settings = QSettings()
        self.capture_manager = ScreenCaptureManager(main_window)
        self.capture_manager.signals.control_requested.connect(self._on_control_requested)
        self.capture_manager.signals.viewer_count_changed.connect(self._on_viewer_count_changed)
        self.remote_status.connect(self._on_remote_status)
        self._last_remote_state = None

        self.server = None
        self.stop_event = None
        self.capture_timer = None
        self.client_thread = None
        self.popout_dialog = None
        self.magnifier_dialog = None

        self._setup_ui()

        self.discovery_thread = HostDiscoveryThread()
        self.discovery_thread.host_found.connect(self._on_host_discovered)
        self.discovery_thread.start()

    def _setup_ui(self):
        root = QWidget()
        root.setMinimumSize(150, 130)
        main_layout = QVBoxLayout(root)
        main_layout.setContentsMargins(4, 4, 4, 4)

        self.tabs = QTabWidget()

        # -- TAB 1: VIEWER --
        viewer_tab = QWidget()
        v_layout = QVBoxLayout(viewer_tab)
        v_layout.setContentsMargins(4, 4, 4, 4)

        conn_row = QHBoxLayout()
        self.ip_combo = QComboBox()
        self.ip_combo.setEditable(True)
        self.ip_combo.lineEdit().setPlaceholderText("Host IP (auto-discovering...)")
        history = self.settings.value("qgis_live_cast/ip_history", [], type=list)
        if history:
            self.ip_combo.addItems(history)
        last_ip = self.settings.value("qgis_live_cast/last_ip", "", type=str)
        if last_ip:
            self.ip_combo.setCurrentText(last_ip)

        self.port_viewer = QSpinBox()
        self.port_viewer.setRange(80, 65535)
        self.port_viewer.setValue(self.settings.value("qgis_live_cast/port", DEFAULT_PORT, type=int))
        self.port_viewer.setFixedWidth(62)

        self.pin_viewer = QLineEdit()
        self.pin_viewer.setPlaceholderText("PIN")
        self.pin_viewer.setMaxLength(8)
        self.pin_viewer.setFixedWidth(54)
        self.pin_viewer.setText(self.settings.value("qgis_live_cast/last_pin", "", type=str))

        self.btn_connect = QPushButton("Connect")
        self.btn_connect.clicked.connect(self.toggle_client)

        conn_row.addWidget(self.ip_combo, stretch=1)
        conn_row.addWidget(self.port_viewer)
        conn_row.addWidget(self.pin_viewer)
        conn_row.addWidget(self.btn_connect)
        v_layout.addLayout(conn_row)

        tools_row = QHBoxLayout()
        self.btn_magnifier = QPushButton("Magnifier")
        self.btn_magnifier.setToolTip("Open cursor-tracking zoom window")
        self.btn_magnifier.clicked.connect(self.open_magnifier)

        self.btn_remote = QPushButton("Remote Control: OFF")
        self.btn_remote.setCheckable(True)
        self.btn_remote.setToolTip("Send mouse clicks and scroll to the broadcaster (requires host approval)")
        self.btn_remote.toggled.connect(self._on_remote_toggled)

        tools_row.addWidget(self.btn_magnifier)
        tools_row.addWidget(self.btn_remote)
        v_layout.addLayout(tools_row)

        self.lbl_viewer_status = QLabel("Status: Idle")
        v_layout.addWidget(self.lbl_viewer_status)

        self.video_canvas = VideoCanvas("Waiting for stream...\nDouble-click to expand.")
        self.video_canvas.double_clicked.connect(self.open_popout)
        self.video_canvas.remote_input.connect(self._send_remote_input)
        v_layout.addWidget(self.video_canvas, stretch=1)

        self.tabs.addTab(viewer_tab, "Viewer")

        # -- TAB 2: BROADCASTER --
        host_tab = QWidget()
        h_layout = QVBoxLayout(host_tab)
        h_layout.setContentsMargins(4, 4, 4, 4)

        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("Source:"))
        self.combo_mode = QComboBox()
        self.combo_mode.addItem("Full Screen", "screen")
        self.combo_mode.addItem("QGIS Window Only", "qgis")
        self.combo_mode.addItem("Custom Region", "region")
        if sys.platform == "win32":
            self.combo_mode.addItem("Application Window", "window")
        self.combo_mode.currentIndexChanged.connect(self._on_mode_changed)
        mode_row.addWidget(self.combo_mode, stretch=1)
        h_layout.addLayout(mode_row)

        self.region_widget = QWidget()
        reg_layout = QHBoxLayout(self.region_widget)
        reg_layout.setContentsMargins(0, 0, 0, 0)
        self.btn_select_region = QPushButton("Select Region")
        self.btn_select_region.clicked.connect(self._select_region)
        self.lbl_region_info = QLabel("Not selected")
        reg_layout.addWidget(self.btn_select_region)
        reg_layout.addWidget(self.lbl_region_info, stretch=1)
        self.region_widget.setVisible(False)
        h_layout.addWidget(self.region_widget)

        self.window_widget = QWidget()
        win_layout = QHBoxLayout(self.window_widget)
        win_layout.setContentsMargins(0, 0, 0, 0)
        self.combo_windows = QComboBox()
        self.combo_windows.currentIndexChanged.connect(self._on_window_selected)
        self.btn_refresh_windows = QPushButton("Refresh")
        self.btn_refresh_windows.setFixedWidth(64)
        self.btn_refresh_windows.clicked.connect(self._refresh_windows)
        win_layout.addWidget(self.combo_windows, stretch=1)
        win_layout.addWidget(self.btn_refresh_windows)
        self.window_widget.setVisible(False)
        h_layout.addWidget(self.window_widget)

        qual_row = QHBoxLayout()
        qual_row.addWidget(QLabel("Quality:"))
        self.combo_quality = QComboBox()
        for key, (label, _, _) in QUALITY_PRESETS.items():
            self.combo_quality.addItem(label, key)
        self.combo_quality.setCurrentIndex(1)  # Balanced
        self.combo_quality.currentIndexChanged.connect(self._on_quality_changed)
        qual_row.addWidget(self.combo_quality, stretch=1)
        h_layout.addLayout(qual_row)

        sec_row = QHBoxLayout()
        self.chk_pin = QCheckBox("PIN:")
        self.chk_pin.setChecked(True)
        self.pin_host = QLineEdit()
        self.pin_host.setMaxLength(8)
        self.pin_host.setFixedWidth(62)
        self.pin_host.setText(_generate_pin())

        self.btn_new_pin = QPushButton("New")
        self.btn_new_pin.setFixedWidth(44)
        self.btn_new_pin.clicked.connect(lambda: self.pin_host.setText(_generate_pin()))

        self.chk_lan_only = QCheckBox("LAN Only")
        self.chk_lan_only.setChecked(True)
        self.chk_lan_only.setToolTip("Block non-private / external IP addresses")

        sec_row.addWidget(self.chk_pin)
        sec_row.addWidget(self.pin_host)
        sec_row.addWidget(self.btn_new_pin)
        sec_row.addWidget(self.chk_lan_only)
        sec_row.addStretch(1)
        h_layout.addLayout(sec_row)

        self.chk_cursor = QCheckBox("Highlight cursor (Yellow Ring)")
        self.chk_cursor.setChecked(True)
        self.chk_cursor.toggled.connect(self._on_cursor_toggled)
        h_layout.addWidget(self.chk_cursor)

        ctrl_row = QHBoxLayout()
        ctrl_available = self.capture_manager.input_ctrl.is_available
        self.chk_remote_allow = QCheckBox("Allow Remote Control")
        self.chk_remote_allow.setChecked(False)
        self.chk_remote_allow.setEnabled(ctrl_available)
        if not ctrl_available:
            self.chk_remote_allow.setToolTip("Remote input backend unavailable (requires X11 libXtst on Linux)")
        self.chk_remote_allow.toggled.connect(self._on_remote_allow_toggled)

        self.btn_revoke_ctrl = QPushButton("Revoke")
        self.btn_revoke_ctrl.setFixedWidth(60)
        self.btn_revoke_ctrl.setToolTip("Revoke all approved remote control sessions immediately")
        self.btn_revoke_ctrl.clicked.connect(self._revoke_control)

        ctrl_row.addWidget(self.chk_remote_allow, stretch=1)
        ctrl_row.addWidget(self.btn_revoke_ctrl)
        h_layout.addLayout(ctrl_row)

        perf_row = QHBoxLayout()
        perf_row.addWidget(QLabel("Port:"))
        self.port_host = QSpinBox()
        self.port_host.setRange(80, 65535)
        self.port_host.setValue(self.settings.value("qgis_live_cast/port", DEFAULT_PORT, type=int))
        perf_row.addWidget(self.port_host)

        perf_row.addWidget(QLabel("FPS:"))
        self.spin_fps = QSpinBox()
        self.spin_fps.setRange(2, 20)
        self.spin_fps.setValue(12)
        perf_row.addWidget(self.spin_fps)
        h_layout.addLayout(perf_row)

        ip_row = QHBoxLayout()
        self.combo_host_ip = QComboBox()
        self.combo_host_ip.addItems(get_all_local_ips())
        self.btn_copy_info = QPushButton("Copy Info")
        self.btn_copy_info.setFixedWidth(74)
        self.btn_copy_info.clicked.connect(self._copy_connection_info)
        ip_row.addWidget(self.combo_host_ip, stretch=1)
        ip_row.addWidget(self.btn_copy_info)
        h_layout.addLayout(ip_row)

        self.btn_host = QPushButton("Start Broadcast")
        self.btn_host.clicked.connect(self.toggle_server)
        h_layout.addWidget(self.btn_host)

        self.lbl_host_info = QLabel("Broadcast offline.  |  Viewers: 0")
        self.lbl_host_info.setAlignment(ALIGN_CENTER)
        self.lbl_host_info.setStyleSheet("padding: 6px; border: 1px solid #555;")
        h_layout.addWidget(self.lbl_host_info)
        h_layout.addStretch(1)

        self.tabs.addTab(host_tab, "Broadcaster")

        main_layout.addWidget(self.tabs)
        self.setWidget(root)

    def _on_quality_changed(self):
        key = self.combo_quality.currentData()
        _, max_w, qual = QUALITY_PRESETS.get(key, QUALITY_PRESETS["balanced"])
        self.capture_manager.max_width = max_w
        self.capture_manager.quality = qual
        self.capture_manager._last_frame_hash = None

    def _on_cursor_toggled(self, checked):
        self.capture_manager.show_cursor = checked
        self.capture_manager._last_frame_hash = None

    def _on_remote_allow_toggled(self, checked):
        self.capture_manager.allow_remote_control = checked
        if not checked:
            self.capture_manager.revoke_all_remote_control()

    def _revoke_control(self):
        self.capture_manager.revoke_all_remote_control()
        QMessageBox.information(self, "Remote Control", "All remote control permissions revoked.")

    def _on_control_requested(self, client_ip):
        reply = QMessageBox.question(
            self,
            "Remote Control Request",
            f"Viewer ({client_ip}) is requesting mouse control of your screen.\nAllow control?",
        )
        if reply == MSG_YES:
            self.capture_manager.approve_control_ip(client_ip)
        else:
            self.capture_manager.reject_control_ip(client_ip)

    def _on_viewer_count_changed(self, count):
        if self.server is not None:
            ip = self.combo_host_ip.currentText()
            port = self.port_host.value()
            pin_txt = f" | PIN: {self.pin_host.text()}" if self.chk_pin.isChecked() else ""
            self.lbl_host_info.setText(f"LIVE: {ip}:{port}{pin_txt}\nConnected Viewers: {count}")
        else:
            self.lbl_host_info.setText(f"Broadcast offline.  |  Viewers: {count}")

    def _copy_connection_info(self):
        ip = self.combo_host_ip.currentText()
        port = self.port_host.value()
        pin = self.pin_host.text().strip()
        text = f"IP: {ip} | Port: {port}" + (f" | PIN: {pin}" if self.chk_pin.isChecked() and pin else "")
        QGuiApplication.clipboard().setText(text)
        self.lbl_host_info.setText(f"Copied to clipboard:\n{text}")

    def _on_remote_toggled(self, checked):
        self._last_remote_state = None
        self.video_canvas.control_enabled = checked
        if self.popout_dialog:
            self.popout_dialog.canvas.control_enabled = checked
            self.popout_dialog.canvas.update()
        self.btn_remote.setText("Remote Control: ON" if checked else "Remote Control: OFF")
        self.video_canvas.update()

    def _on_remote_status(self, message):
        if message != self._last_remote_state:
            self._last_remote_state = message
            self.lbl_viewer_status.setText(message)

    def _send_remote_input(self, payload):
        ip = self.ip_combo.currentText().strip()
        port = self.port_viewer.value()
        pin = self.pin_viewer.text().strip()
        if not ip:
            return
        body = json.dumps(payload).encode("utf-8")

        def _post():
            conn = None
            try:
                headers = {"Content-Type": "application/json"}
                if pin:
                    headers["X-Cast-Pin"] = pin
                conn = http.client.HTTPConnection(ip, port, timeout=1)
                conn.request("POST", "/control", body=body, headers=headers)
                resp = conn.getresponse()
                resp.read()
                if resp.status == 200:
                    self.remote_status.emit("Remote control active")
                elif resp.status == 401:
                    self.remote_status.emit("Remote control failed: Invalid PIN (401)")
                elif resp.status == 403:
                    self.remote_status.emit("Remote control waiting for approval / disabled (403)")
                elif resp.status == 429:
                    self.remote_status.emit("Remote control throttled (429)")
            except (http.client.HTTPException, OSError) as exc:
                LOGGER.debug("Remote input POST failed: %s", exc)
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except OSError as exc:
                        LOGGER.debug("Error closing control HTTP connection: %s", exc)

        threading.Thread(target=_post, daemon=True).start()

    def _on_mode_changed(self):
        mode = self.combo_mode.currentData()
        self.capture_manager.mode = mode
        self.capture_manager._last_frame_hash = None
        self.region_widget.setVisible(mode == "region")
        self.window_widget.setVisible(mode == "window")
        if mode == "window":
            self._refresh_windows()

    def _select_region(self):
        dlg = RegionSelectorDialog()
        if dlg.exec() and dlg.selected_rect:
            r = dlg.selected_rect
            self.capture_manager.region_rect = r
            self.capture_manager._last_frame_hash = None
            self.lbl_region_info.setText(f"{r.width()}x{r.height()} ({r.x()},{r.y()})")

    def _refresh_windows(self):
        self.combo_windows.blockSignals(True)
        self.combo_windows.clear()
        for hwnd, title in list_open_windows():
            short_title = title[:42] + "..." if len(title) > 42 else title
            self.combo_windows.addItem(short_title, hwnd)
        self.combo_windows.blockSignals(False)
        self._on_window_selected()

    def _on_window_selected(self):
        self.capture_manager.target_hwnd = self.combo_windows.currentData()
        self.capture_manager._last_frame_hash = None

    def _on_host_discovered(self, ip, port, pin_req):
        if self.server is not None:
            return
        if not self.ip_combo.currentText().strip():
            self.ip_combo.setCurrentText(ip)
            self.port_viewer.setValue(port)
            pin_note = " (PIN required)" if pin_req else ""
            self.lbl_viewer_status.setText(f"Host discovered: {ip}:{port}{pin_note}")

    def _bind_server_auto_port(self, bind_ip, preferred_port, fps):
        candidates = [preferred_port] + [p for p in FALLBACK_PORTS if p != preferred_port]
        last_err = None
        for p in candidates:
            try:
                srv = LabHTTPServer(
                    (bind_ip, p), MJPEGHandler,
                    self.capture_manager, self.stop_event, fps
                )
                return srv, p
            except OSError as exc:
                last_err = exc
        raise last_err

    def toggle_server(self):
        if self.server is None:
            mode = self.combo_mode.currentData()
            if mode == "region" and self.capture_manager.region_rect is None:
                QMessageBox.warning(self, "No Region", "Please click 'Select Region' first.")
                return
            if mode == "window" and not self.capture_manager.target_hwnd:
                QMessageBox.warning(self, "No Window", "Please select an application window.")
                return

            bind_ip = self.combo_host_ip.currentText().strip() or "127.0.0.1"
            preferred_port = self.port_host.value()
            fps = self.spin_fps.value()
            self.capture_manager.mode = mode
            self.capture_manager.show_cursor = self.chk_cursor.isChecked()
            self._on_quality_changed()
            self.capture_manager.reset_session_security(
                self.chk_pin.isChecked(),
                self.pin_host.text(),
                self.chk_lan_only.isChecked(),
                self.chk_remote_allow.isChecked(),
            )

            try:
                self.stop_event = threading.Event()
                self.server, actual_port = self._bind_server_auto_port(bind_ip, preferred_port, fps)
                self.port_host.setValue(actual_port)

                threading.Thread(target=self.server.serve_forever, daemon=True).start()
                HostBroadcasterThread(actual_port, self.chk_pin.isChecked(), self.stop_event).start()

                self.capture_timer = QTimer(self)
                self.capture_timer.timeout.connect(self.capture_manager.capture)
                self.capture_timer.start(int(1000 / fps))

                self.settings.setValue("qgis_live_cast/port", actual_port)
                self.btn_host.setText("Stop Broadcast")
                self.combo_host_ip.setEnabled(False)
                self.port_host.setEnabled(False)
                self.spin_fps.setEnabled(False)
                self.chk_pin.setEnabled(False)
                self.pin_host.setEnabled(False)
                self.btn_new_pin.setEnabled(False)
                self.chk_lan_only.setEnabled(False)

                self._on_viewer_count_changed(0)
            except OSError as exc:
                self._stop_server_internals()
                QMessageBox.critical(self, "Server Error", f"Failed to start broadcast:\n{exc}")
        else:
            self._stop_server_internals()
            self.btn_host.setText("Start Broadcast")
            self.combo_host_ip.setEnabled(True)
            self.port_host.setEnabled(True)
            self.spin_fps.setEnabled(True)
            self.chk_pin.setEnabled(True)
            self.pin_host.setEnabled(True)
            self.btn_new_pin.setEnabled(True)
            self.chk_lan_only.setEnabled(True)
            self.lbl_host_info.setText("Broadcast stopped.")

    def _stop_server_internals(self):
        if self.capture_timer:
            self.capture_timer.stop()
            self.capture_timer = None
        if self.stop_event:
            self.stop_event.set()
        if self.server:
            try:
                self.server.shutdown()
                self.server.server_close()
            except OSError as exc:
                LOGGER.debug("Server shutdown error: %s", exc)
            self.server = None

    def _save_ip_history(self, ip):
        history = self.settings.value("qgis_live_cast/ip_history", [], type=list)
        if ip in history:
            history.remove(ip)
        history.insert(0, ip)
        history = history[:10]
        self.settings.setValue("qgis_live_cast/ip_history", history)
        self.ip_combo.blockSignals(True)
        self.ip_combo.clear()
        self.ip_combo.addItems(history)
        self.ip_combo.setCurrentText(ip)
        self.ip_combo.blockSignals(False)

    def toggle_client(self):
        if self.client_thread is None:
            ip = self.ip_combo.currentText().strip()
            port = self.port_viewer.value()
            pin = self.pin_viewer.text().strip()
            if not ip:
                QMessageBox.warning(self, "Missing IP", "Please enter the broadcaster IP address.")
                return

            self.settings.setValue("qgis_live_cast/last_ip", ip)
            self.settings.setValue("qgis_live_cast/port", port)
            self.settings.setValue("qgis_live_cast/last_pin", pin)
            self._save_ip_history(ip)

            self._last_remote_state = None
            self.client_thread = StreamClientThread(ip, port, "/stream", pin=pin, auto_reconnect=True)
            self.client_thread.frame_received.connect(self._on_frame)
            self.client_thread.status_changed.connect(self.lbl_viewer_status.setText)
            self.client_thread.disconnected.connect(self._on_disconnected)
            self.client_thread.start()

            self.btn_connect.setText("Disconnect")
            self.ip_combo.setEnabled(False)
            self.port_viewer.setEnabled(False)
            self.pin_viewer.setEnabled(False)
        else:
            self._stop_client_internals("Disconnected.")

    def _stop_client_internals(self, status_text):
        if self.client_thread:
            self.client_thread.stop()
            self.client_thread = None
        self.btn_connect.setText("Connect")
        self.ip_combo.setEnabled(True)
        self.port_viewer.setEnabled(True)
        self.pin_viewer.setEnabled(True)
        self.lbl_viewer_status.setText(status_text)
        self.video_canvas.set_placeholder(status_text)

    def _on_frame(self, image):
        self.video_canvas.set_image(image)
        if self.popout_dialog and self.popout_dialog.isVisible():
            self.popout_dialog.canvas.set_image(image)

    def _on_disconnected(self, msg):
        self._stop_client_internals(msg)

    def open_popout(self):
        if self.popout_dialog is None:
            self.popout_dialog = PopoutViewerDialog(self.main_window)
            self.popout_dialog.canvas.remote_input.connect(self._send_remote_input)
        self.popout_dialog.canvas.control_enabled = self.btn_remote.isChecked()
        self.popout_dialog.show()
        self.popout_dialog.raise_()

    def open_magnifier(self):
        ip = self.ip_combo.currentText().strip()
        port = self.port_viewer.value()
        pin = self.pin_viewer.text().strip()
        if not ip:
            QMessageBox.warning(self, "Missing IP", "Please enter the broadcaster IP address first.")
            return
        if self.magnifier_dialog is not None:
            self.magnifier_dialog.close()
        self.magnifier_dialog = MagnifierDialog(ip, port, pin=pin, parent=self.main_window)
        self.magnifier_dialog.show()
        self.magnifier_dialog.raise_()

    def cleanup(self):
        if self.discovery_thread:
            self.discovery_thread.stop()
            self.discovery_thread = None
        self._stop_server_internals()
        self._stop_client_internals("Closed.")
        if self.popout_dialog:
            self.popout_dialog.close()
            self.popout_dialog = None
        if self.magnifier_dialog:
            self.magnifier_dialog.close()
            self.magnifier_dialog = None

    def closeEvent(self, event):
        self.cleanup()
        super().closeEvent(event)


# --- 9. QGIS PLUGIN ENTRY POINT ---
class QgisLiveScreenPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.dock = None
        self.action = None

    def initGui(self):
        icon_path = os.path.join(os.path.dirname(__file__), "icon.svg")
        icon = QIcon(icon_path) if os.path.exists(icon_path) else QIcon()

        self.action = QAction(icon, "QGIS Live Cast & Control", self.iface.mainWindow())
        self.action.triggered.connect(self.toggle_dock)
        self.iface.addToolBarIcon(self.action)
        self.iface.addPluginToMenu("&QGIS Live Cast & Control", self.action)

        self.dock = LiveScreenDockWidget(self.iface.mainWindow())
        self.iface.addDockWidget(DOCK_RIGHT, self.dock)

    def toggle_dock(self):
        if self.dock.isVisible():
            self.dock.hide()
        else:
            self.dock.show()

    def unload(self):
        if self.dock:
            self.dock.cleanup()
            self.iface.removeDockWidget(self.dock)
            self.dock = None
        if self.action:
            self.iface.removeToolBarIcon(self.action)
            self.iface.removePluginMenu("&QGIS Live Cast & Control", self.action)
            self.action = None