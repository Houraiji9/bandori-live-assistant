"""Production Runner entry regression; no hooks, real keys or devices."""
import threading
import unittest
from unittest.mock import Mock, patch
from manual_takeover import (ManualTakeoverGuard, make_manual_takeover_guard,
                             WindowsBackend, HOTKEY_ID, HOTKEY_KEY, HOTKEY_MODIFIERS, WM_HOTKEY)
from engine import Runner, Options, Cancelled
from test_navigation import make_runner, prepare, frame

PARAMETERS = HOTKEY_KEY << 16 | HOTKEY_MODIFIERS

class FakeBackend:
    def __init__(self, available=True, error=False):
        self.available, self.error = available, error
        self.quit = threading.Event()
    def run(self, guard):
        if self.error:
            raise OSError('listener unavailable')
        guard.listener_ready(hotkey_available=self.available)
        self.quit.wait(3)
    def request_close(self):
        self.quit.set()

class ExplicitStopTests(unittest.TestCase):
    def test_windows_loop_ignores_unrelated_messages_and_unregisters(self):
        backend = WindowsBackend.__new__(WindowsBackend)
        backend.user, backend.kernel, backend.thread_id = Mock(), Mock(), 0
        backend.kernel.GetCurrentThreadId.return_value = 12
        backend.user.RegisterHotKey.return_value = True
        messages = iter([(0x201, HOTKEY_ID, PARAMETERS),
                         (WM_HOTKEY, HOTKEY_ID+1, PARAMETERS),
                         (WM_HOTKEY, HOTKEY_ID, PARAMETERS), None])
        def get_message(pointer, *args):
            item = next(messages)
            if item is None:
                return 0
            pointer._obj.message, pointer._obj.wParam, pointer._obj.lParam = item
            return 1
        backend.user.GetMessageW.side_effect = get_message
        guard = ManualTakeoverGuard(threading.Event(), backend=backend)
        backend.run(guard)
        self.assertTrue(guard.stop_event.is_set())
        backend.user.RegisterHotKey.assert_called_once_with(None, HOTKEY_ID, 0x4003, HOTKEY_KEY)
        backend.user.UnregisterHotKey.assert_called_once_with(None, HOTKEY_ID)
        self.assertFalse(guard.hotkey_available)

    def test_listener_loss_after_ready_does_not_stop(self):
        class LostBackend(FakeBackend):
            def run(self, guard):
                guard.listener_ready(hotkey_available=True)
                raise OSError('listener lost')
        event = threading.Event()
        guard = ManualTakeoverGuard(event, backend=LostBackend())
        with guard:
            guard._thread.join(1)
            self.assertFalse(event.is_set())
            self.assertIsNone(guard.reason)
            self.assertFalse(guard.hotkey_available)

    def test_only_exact_registered_hotkey_message_stops(self):
        event = threading.Event()
        guard = ManualTakeoverGuard(event, backend=FakeBackend())
        with guard:
            for message, identifier, parameters in (
                (0x201, HOTKEY_ID, PARAMETERS), (0x20A, HOTKEY_ID, PARAMETERS),
                (0x100, HOTKEY_ID, PARAMETERS), (0x8, HOTKEY_ID, PARAMETERS),
                (0x113, HOTKEY_ID, PARAMETERS), (WM_HOTKEY, HOTKEY_ID+1, PARAMETERS),
                (WM_HOTKEY, HOTKEY_ID, PARAMETERS+1),
                (WM_HOTKEY, HOTKEY_ID, (HOTKEY_KEY+1)<<16 | HOTKEY_MODIFIERS)):
                self.assertFalse(guard.accept_message(message, identifier, parameters))
            self.assertFalse(event.is_set())
            self.assertTrue(guard.accept_message(WM_HOTKEY, HOTKEY_ID, PARAMETERS))
            self.assertTrue(event.is_set())
            self.assertEqual(guard.reason, 'manual_stop_hotkey')

    def test_listener_failure_and_collision_never_signal_user_stop(self):
        for backend in (FakeBackend(False), FakeBackend(error=True)):
            event = threading.Event()
            with ManualTakeoverGuard(event, backend=backend) as guard:
                self.assertFalse(guard.hotkey_available)
                self.assertIsNone(guard.reason)
                self.assertFalse(event.is_set())
                self.assertFalse(guard.accept_message(WM_HOTKEY, HOTKEY_ID, PARAMETERS))

    def test_factory_never_reads_manager_or_binds_window(self):
        manager = Mock(side_effect=AssertionError('manager must not run'))
        guard = make_manual_takeover_guard('not-even-a-serial', threading.Event(),
                    backend=FakeBackend(), run_manager=manager, manager_path='invalid')
        with guard:
            self.assertFalse(guard.capabilities['physical_input'])
            self.assertFalse(guard.capabilities['bound_window'])
        manager.assert_not_called()

    def runner(self):
        r = make_runner(Options(mode='协力', song=1),
                        prepare(3, '准备完毕', '匹配歌曲') + [frame('演出结算')])
        r.stop = threading.Event()
        r.device.serial = '127.0.0.1:16384'
        r.device.release = Mock()
        r.foreground = Mock()
        return r

    def test_production_run_enters_play_despite_normal_messages_or_hotkey_failure(self):
        for backend in (FakeBackend(), FakeBackend(False), FakeBackend(error=True)):
            r = self.runner()
            guard = ManualTakeoverGuard(r.stop, backend=backend)
            original_frame = r.frame
            def capture():
                for message in (0x100, 0x201, 0x20A, 0x8, 0x113):
                    guard.accept_message(message, HOTKEY_ID, PARAMETERS)
                if r.stop.is_set():
                    raise Cancelled()
                return original_frame()
            r.frame = capture
            with patch('engine.sys.platform', 'win32'), patch(
                    'manual_takeover.make_manual_takeover_guard', return_value=guard):
                Runner.run(r)
            self.assertEqual(r.played, [3])
            self.assertFalse(r.stop.is_set())
            r.device.release.assert_called_once()
            r.foreground.assert_called()

    def test_production_run_active_hotkey_stops_and_releases(self):
        r = self.runner()
        guard = ManualTakeoverGuard(r.stop, backend=FakeBackend())
        def capture():
            guard.accept_message(WM_HOTKEY, HOTKEY_ID, PARAMETERS)
            if r.stop.is_set():
                raise Cancelled()
        r.frame = capture
        with patch('engine.sys.platform', 'win32'), patch(
                'manual_takeover.make_manual_takeover_guard', return_value=guard):
            with self.assertRaisesRegex(Cancelled, '主动停止热键'):
                Runner.run(r)
        self.assertEqual(r.played, [])
        r.device.release.assert_called_once()

if __name__ == '__main__':
    unittest.main()
