"""Optional Windows waitable-timer scheduling on absolute perf_counter deadlines.

with NativeWait(stop_event, enabled=True) as timer:
    if not timer.wait_until(clock.wall(t)):
        raise Cancelled()

True means deadline reached, False means cancelled. ctypes.WinDLL calls release
GIL; no Python busy loop and no system timer-period/priority changes. Windows
waitable timers take relative 100ns due-times (absolute native due-times use UTC,
not QPC), so every <=10ms segment is recalculated from the original QPC deadline.
This can reduce sleep jitter; it cannot guarantee recovery from a 95ms pause.
"""
import ctypes
import math
import sys
import threading
import time

CREATE_WAITABLE_TIMER_HIGH_RESOLUTION=0x00000002
TIMER_MODIFY_STATE=0x0002
SYNCHRONIZE=0x00100000
WAIT_OBJECT_0=0
WAIT_TIMEOUT=258
WAIT_FAILED=0xffffffff


class _WinTimer:
    def __init__(self):
        from ctypes import wintypes
        # WinDLL, never PyDLL: blocking Win32 calls release the GIL.
        self.dll=ctypes.WinDLL('kernel32.dll',use_last_error=True,winmode=0x00000800)
        self.dll.CreateWaitableTimerExW.argtypes=[ctypes.c_void_p,wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD]
        self.dll.CreateWaitableTimerExW.restype=wintypes.HANDLE
        self.dll.SetWaitableTimer.argtypes=[wintypes.HANDLE,ctypes.POINTER(ctypes.c_longlong),wintypes.LONG,ctypes.c_void_p,ctypes.c_void_p,wintypes.BOOL]
        self.dll.SetWaitableTimer.restype=wintypes.BOOL
        self.dll.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD]
        self.dll.WaitForSingleObject.restype=wintypes.DWORD
        self.dll.CancelWaitableTimer.argtypes=[wintypes.HANDLE]
        self.dll.CancelWaitableTimer.restype=wintypes.BOOL
        self.dll.CloseHandle.argtypes=[wintypes.HANDLE]
        self.dll.CloseHandle.restype=wintypes.BOOL

    @staticmethod
    def error(operation):
        return OSError(ctypes.get_last_error(),operation+' failed')

    def create(self,high_resolution):
        flags=CREATE_WAITABLE_TIMER_HIGH_RESOLUTION if high_resolution else 0
        handle=self.dll.CreateWaitableTimerExW(None,None,flags,TIMER_MODIFY_STATE|SYNCHRONIZE)
        if not handle:raise self.error('CreateWaitableTimerExW')
        return handle

    def arm(self,handle,seconds):
        # Ceiling prevents intentional early expiry through truncation. Negative
        # values are relative intervals, not UTC wall-clock deadlines.
        ticks=-max(1,math.ceil(seconds*10_000_000))
        due=ctypes.c_longlong(ticks)
        if not self.dll.SetWaitableTimer(handle,ctypes.byref(due),0,None,None,False):
            raise self.error('SetWaitableTimer')

    def wait(self,handle,timeout_ms):
        result=int(self.dll.WaitForSingleObject(handle,timeout_ms))
        if result==WAIT_FAILED:raise self.error('WaitForSingleObject')
        if result not in (WAIT_OBJECT_0,WAIT_TIMEOUT):raise OSError('Unexpected waitable-timer wait result %d'%result)
        return result

    def cancel(self,handle):
        if not self.dll.CancelWaitableTimer(handle):raise self.error('CancelWaitableTimer')

    def close(self,handle):
        if not self.dll.CloseHandle(handle):raise self.error('CloseHandle')


class NativeWait:
    """One scheduling thread; cancel/close may be requested from another thread.

    max_slice is 1..20ms (10ms default), bounding ordinary cancellation polling.
    Native scheduler stalls can exceed this; there is no hard real-time promise.
    Query diagnostics() to distinguish high-resolution, ordinary, and fallback.
    CloseHandle failure retains the handle and is exposed for retry_close().
    """
    def __init__(self,stop=None,enabled=True,max_slice=.010,warn=None,
                 _api_factory=None,_clock=None,_platform=None,_fallback=None):
        if not math.isfinite(max_slice) or not .001<=max_slice<=.020:
            raise ValueError('max_slice must be 1..20 milliseconds')
        self.stop=stop;self.enabled=bool(enabled);self.max_slice=float(max_slice)
        self.warn=warn;self._factory=_api_factory or _WinTimer
        self._clock=_clock or time.perf_counter
        self._platform=sys.platform if _platform is None else _platform
        self._fallback=_fallback
        self._cancelled=threading.Event();self._guard=threading.RLock()
        self._api=None;self._handle=None;self._entered=False;self._owner=None
        self.mode='python-event';self.reason=None;self.errors=[]
        self.native_waits=0;self.fallback_waits=0;self.close_attempts=0
        self.cancel_attempts=0;self.deadline_lateness=None

    def __enter__(self):
        with self._guard:
            if self._entered:raise RuntimeError('NativeWait context is already active')
            if self._handle is not None:
                self._release_native()
                if self._handle is not None:
                    self.reason='previous timer handle remains open; native allocation blocked'
                    self.mode='python-event';self._owner=None
                    self._entered=True;self._cancelled.clear();return self
            self._cancelled.clear();self._owner=None;self._entered=True
            self.mode='python-event';self.reason=None
            if not self.enabled:
                self.reason='native timer disabled';return self
            if self._platform!='win32':
                self.reason='non-Windows platform';return self
            try:self._api=self._factory()
            except (OSError,AttributeError) as exc:
                self._record('native timer API unavailable',exc);return self
            for high_resolution in (True,False):
                try:
                    self._handle=self._api.create(high_resolution)
                    if self._handle is None:raise OSError('Timer creation returned no handle')
                    self.mode='windows-high-resolution' if high_resolution else 'windows-standard'
                    if not high_resolution:self.reason='high-resolution flag unavailable; ordinary timer selected'
                    return self
                except (OSError,AttributeError) as exc:
                    self._record('high-resolution create' if high_resolution else 'ordinary timer create',exc)
            self.reason='native allocation failed; cancellable Event.wait fallback'
            return self

    def _record(self,label,error):
        message=label+': '+str(error)
        self.errors.append(message);self.reason=message

    def _is_cancelled(self):
        return self._cancelled.is_set() or (self.stop is not None and self.stop.is_set())

    def cancel(self):
        self._cancelled.set()

    def _release_native(self):
        if self._handle is None:return True
        handle=self._handle
        self.cancel_attempts+=1
        try:self._api.cancel(handle)
        except Exception as exc:self._record('CancelWaitableTimer cleanup',exc)
        self.close_attempts+=1
        try:self._api.close(handle)
        except Exception as exc:
            # Never forget a handle whose close failed, or allocate another
            # native handle on re-entry until this one can be reclaimed.
            self._record('CloseHandle cleanup; handle retained for retry',exc)
            return False
        self._handle=None
        return True

    def retry_close(self):
        self._cancelled.set()
        with self._guard:return self._release_native()

    def close(self):
        self._cancelled.set()
        with self._guard:
            success=self._release_native()
            self._entered=False;self._owner=None
            if not success and self.warn:
                try:self.warn('原生等待计时器句柄关闭失败，已保留供重试；请查看计时诊断。')
                except Exception:pass
            return success

    def __exit__(self,*exc):
        self.close()
        return False

    def _python_wait(self,duration):
        self.fallback_waits+=1
        if self._fallback is not None:self._fallback(duration)
        elif self.stop is not None:self.stop.wait(duration)
        else:self._cancelled.wait(duration)

    def wait_until(self,deadline,stop=None):
        """Wait on an absolute perf_counter/QPC deadline; False if cancelled.

        Optional per-call stop supplements the constructor's event. Overdue
        deadlines return immediately, but cancellation is checked first.
        """
        deadline=float(deadline)
        if not math.isfinite(deadline):raise ValueError('Finite QPC deadline required')
        with self._guard:
            if not self._entered:raise RuntimeError('Use NativeWait in a with context')
            ident=threading.get_ident()
            if self._owner is None:self._owner=ident
            elif self._owner!=ident:raise RuntimeError('One NativeWait may have only one scheduling thread')
            while True:
                if self._is_cancelled() or (stop is not None and stop.is_set()):return False
                remaining=deadline-self._clock()
                if remaining<=0:
                    self.deadline_lateness=-remaining
                    return True
                duration=min(remaining,self.max_slice)
                if self._handle is None or self.mode=='python-event':
                    self._python_wait(duration)
                    continue
                try:
                    self._api.arm(self._handle,duration)
                    self.native_waits+=1
                    # A bounded timeout permits cancellation checks even if a
                    # buggy/unsupported native timer doesn't signal as armed.
                    timeout_ms=max(1,math.ceil(duration*1000)+2)
                    result=self._api.wait(self._handle,timeout_ms)
                    if result==WAIT_TIMEOUT:
                        self._record('native timer timeout','using cancellable fallback')
                        self._release_native();self.mode='python-event'
                except (OSError,AttributeError) as exc:
                    self._record('native timer runtime failure',exc)
                    self._release_native();self.mode='python-event'

    def diagnostics(self):
        return {'enabled':self.enabled,'mode':self.mode,'reason':self.reason,
                'native_waits':self.native_waits,'fallback_waits':self.fallback_waits,
                'open_handle':self._handle is not None,'close_attempts':self.close_attempts,
                'cancel_attempts':self.cancel_attempts,'errors':list(self.errors),
                'last_lateness_ms':None if self.deadline_lateness is None else self.deadline_lateness*1000}
