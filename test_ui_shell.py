"""Isolated Tk shell checks; no device operations or external window access."""
import copy
import time
import os
import ctypes
from ctypes import wintypes
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from ui.app import App
from ui.sample_backend import SampleBackend
from ui.widgets import Tooltip, Table


class ShellTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.backend = SampleBackend()
        self.app = App(self.root, self.backend)
        self.root.geometry('1280x800')
        self.root.update_idletasks()

    def tearDown(self):
        self.app.close()

    def test_hidden_pages_defer_refresh_until_selected(self):
        hidden = self.app.pages['perform']
        self.app.store.apply('run', copy.copy(self.app.store.run))
        self.assertTrue(hidden._page_dirty)
        self.app.show('perform')
        self.assertFalse(hidden._page_dirty)
        self.assertTrue(hidden._page_visible)
        self.assertFalse(self.app.pages['device']._page_visible)
        self.assertEqual(self.app.pages['device'].winfo_manager(), 'place')

    def test_icon_and_all_pages_at_minimum_size(self):
        self.assertEqual(self.root._app_icon.width(), 32)
        self.root.attributes('-alpha', 0)
        self.root.deiconify()
        self.root.update()
        self.root.geometry('1100x700')
        for key in self.app.pages:
            self.app.show(key)
            self.root.update_idletasks()
            page = self.app.pages[key]
            self.assertLessEqual(page.winfo_width(), 1100)
            self.assertGreater(page.winfo_width(), 300)

    def test_unmap_hides_tooltips_and_cancels_pending_show(self):
        tip = Tooltip(self.app.host, self.app.theme, 'isolated test')
        tip.tip = tk.Toplevel(self.root)
        child = tip.tip
        tip._schedule()
        self.app._unmap(SimpleNamespace(widget=self.root))
        self.assertIsNone(tip.tip)
        self.assertIsNone(tip.job)
        self.assertFalse(child.winfo_exists())

    def test_wheel_from_other_window_is_ignored(self):
        other = tk.Toplevel(self.root)
        try:
            with patch.object(self.root, 'winfo_containing', return_value=other):
                self.assertIsNone(self.app._wheel(SimpleNamespace(x_root=0, y_root=0, delta=120)))
        finally:
            other.destroy()

    def test_real_isolated_minimize_removes_tooltip(self):
        self.root.attributes('-alpha', 0)
        self.root.deiconify()
        self.root.update()
        tip = Tooltip(self.app.host, self.app.theme, 'minimize test')
        tip._show()
        self.root.update_idletasks()
        self.assertIsNotNone(tip.tip)
        self.root.iconify()
        self.root.update()
        self.assertEqual(self.root.state(), 'iconic')
        self.assertIsNone(tip.tip)

    @unittest.skipUnless(os.name == 'nt', 'Win32 HWND ownership')
    def test_minimize_leaves_no_visible_noniconic_hwnd_in_own_pid(self):
        user = ctypes.windll.user32
        rows = []
        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def capture(hwnd, _):
            pid = wintypes.DWORD()
            user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == os.getpid() and user.IsWindowVisible(hwnd):
                rect = wintypes.RECT()
                user.GetWindowRect(hwnd, ctypes.byref(rect))
                rows.append((hwnd, bool(user.IsIconic(hwnd)), rect.right-rect.left, rect.bottom-rect.top))
            return True
        self.root.attributes('-alpha', 0)
        self.root.deiconify()
        self.root.update()
        tip = Tooltip(self.app.host, self.app.theme, 'waiting for pause icon')
        tip._show()
        self.root.update()
        user.EnumWindows(capture, 0)
        self.assertGreaterEqual(len(rows), 2)
        before = list(rows)
        rows.clear()
        self.root.iconify()
        self.root.update()
        user.EnumWindows(capture, 0)
        print('Own PID visible HWND before minimize:', before, 'after:', rows)
        self.assertFalse([row for row in rows if not row[1]])

    @unittest.skipUnless(os.name == 'nt', 'Win32 taskbar icon')
    def test_native_window_has_big_and_small_icons(self):
        user = ctypes.windll.user32
        self.root.attributes('-alpha', 0)
        self.root.deiconify()
        self.root.update()
        user.GetParent.restype = wintypes.HWND
        user.SendMessageW.restype = wintypes.LPARAM
        hwnd = user.GetParent(self.root.winfo_id())
        self.assertTrue(user.SendMessageW(hwnd, 0x7f, 1, 0))
        self.assertTrue(user.SendMessageW(hwnd, 0x7f, 0, 0))

    def test_poll_limits_one_burst_before_next_ui_turn(self):
        for _ in range(10):
            self.backend.emit('run', copy.copy(self.app.store.run))
        with patch('ui.app.time.perf_counter', side_effect=[0, .010]):
            self.app._drain(budget_ms=8)
        self.assertFalse(self.backend.events.empty())

    def test_identical_table_data_does_not_redraw(self):
        table = Table(self.app.host, self.app.theme, [('n', 'Count', 100, 'w', True)])
        table.set_rows([('1', ['value'], '')])
        with patch.object(table, 'draw') as draw:
            table.set_rows([('1', ['value'], '')])
            draw.assert_not_called()

    def test_controlled_state_update_timing(self):
        def measure():
            start = time.perf_counter()
            for _ in range(50):
                self.app.store.apply('run', copy.copy(self.app.store.run))
                self.root.update_idletasks()
            return (time.perf_counter() - start) * 1000
        for page in self.app.pages.values():
            page._page_ready = False
            page.place(x=0, y=0, relwidth=1, relheight=1)
        eager = measure()
        for page in self.app.pages.values():
            page._page_ready = True
            if not page._page_visible:
                page.place_forget()
        deferred = measure()
        print('50 real Tk state updates: eager %.1f ms, visible-only %.1f ms' % (eager, deferred))
        self.assertLess(deferred, eager)


if __name__ == '__main__':
    unittest.main()
