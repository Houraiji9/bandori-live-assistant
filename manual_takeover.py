"""Explicit Ctrl+Alt+F12 stop only; no ordinary input/window monitoring."""
import ctypes
from ctypes import wintypes as W
import sys
import threading

HOTKEY_LABEL = 'Ctrl+Alt+F12'
HOTKEY_ID = 0x6842
HOTKEY_MODIFIERS = 3
HOTKEY_KEY = 0x7B
WM_HOTKEY = 0x312

class TakeoverError(RuntimeError):
    pass

class ManualTakeoverGuard:
    def __init__(self, stop_event, *, backend=None, fallback_reason=''):
        self.stop_event, self.backend = stop_event, backend
        self.mode, self.reason = 'hotkey_only', None
        self.fallback_reason = fallback_reason
        self.hotkey_available = False
        self._ready, self._closing = threading.Event(), threading.Event()
        self._thread = None

    @property
    def capabilities(self):
        return dict(mode=self.mode, bound_window=False, physical_input=False,
                    global_stop_hotkey=self.hotkey_available,
                    hotkey=HOTKEY_LABEL if self.hotkey_available else None)

    def listener_ready(self, physical_available=False, hotkey_available=False):
        self.hotkey_available = bool(hotkey_available)
        if not self.hotkey_available:
            self.fallback_reason = '停止热键不可用，请使用窗口停止按钮'
        self._ready.set()

    def accept_message(self, message, identifier, parameters):
        if (self._closing.is_set() or not self.hotkey_available or message != WM_HOTKEY
                or identifier != HOTKEY_ID or parameters != (HOTKEY_KEY << 16 | HOTKEY_MODIFIERS)):
            return False
        self.reason = 'manual_stop_hotkey'
        self.stop_event.set()
        return True

    def start(self):
        if self._thread is not None:
            raise TakeoverError('停止热键监听已经启动')
        def run():
            try:
                if self.backend is not None:
                    self.backend.run(self)
            except Exception:
                self.fallback_reason = '停止热键监听不可用，请使用窗口停止按钮'
            finally:
                self.hotkey_available = False
                self._ready.set()
        self._thread = threading.Thread(target=run, name='explicit-stop-hotkey', daemon=True)
        self._thread.start()
        if not self._ready.wait(3):
            self.fallback_reason = '停止热键监听启动超时，请使用窗口停止按钮'
            self.close()
        return self

    def close(self):
        self._closing.set()
        self.hotkey_available = False
        if self.backend is not None:
            try:
                self.backend.request_close()
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(2)

    def __enter__(self):
        return self.start()

    def __exit__(self, *args):
        self.close()

def make_manual_takeover_guard(serial, stop_event, *, backend=None, **unused):
    # Legacy manager arguments cause no discovery, subprocesses or device IO.
    fallback = ''
    if backend is None:
        try:
            backend = WindowsBackend()
        except Exception:
            fallback = '停止热键监听不可用，请使用窗口停止按钮'
    return ManualTakeoverGuard(stop_event, backend=backend, fallback_reason=fallback)

class WindowsBackend:
    def __init__(self):
        if sys.platform != 'win32':
            raise TakeoverError('停止热键仅支持Windows')
        self.user = ctypes.WinDLL('user32', use_last_error=True)
        self.kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        self.thread_id = 0
        for name, args, result in (
            ('RegisterHotKey', [W.HWND, ctypes.c_int, W.UINT, W.UINT], W.BOOL),
            ('UnregisterHotKey', [W.HWND, ctypes.c_int], W.BOOL),
            ('PostThreadMessageW', [W.DWORD, W.UINT, W.WPARAM, W.LPARAM], W.BOOL),
            ('PeekMessageW', [ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT, W.UINT], W.BOOL),
            ('GetMessageW', [ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT], ctypes.c_int)):
            fn = getattr(self.user, name)
            fn.argtypes, fn.restype = args, result
        self.kernel.GetCurrentThreadId.argtypes = []
        self.kernel.GetCurrentThreadId.restype = W.DWORD

    def request_close(self):
        if self.thread_id:
            self.user.PostThreadMessageW(self.thread_id, 0x12, 0, 0)

    def run(self, guard):
        message = W.MSG()
        self.user.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)
        self.thread_id = self.kernel.GetCurrentThreadId()
        registered = False
        try:
            if guard._closing.is_set():
                return
            registered = bool(self.user.RegisterHotKey(None, HOTKEY_ID,
                              HOTKEY_MODIFIERS | 0x4000, HOTKEY_KEY))
            guard.listener_ready(hotkey_available=registered)
            if not registered:
                return
            while not guard._closing.is_set():
                status = self.user.GetMessageW(ctypes.byref(message), None, 0, 0)
                if status <= 0:
                    break
                guard.accept_message(message.message, message.wParam, message.lParam)
        finally:
            if registered:
                self.user.UnregisterHotKey(None, HOTKEY_ID)
            guard.hotkey_available = False
            self.thread_id = 0
