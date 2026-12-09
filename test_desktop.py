"""Check production data on the real Tk entry point without starting a game."""
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from ui.app import App
from ui_backend import DesktopBackend


class DesktopWindowTests(unittest.TestCase):
    def test_open_and_browse_all_pages_without_device_or_spending(self):
        root = tk.Tk()
        root.withdraw()
        errors = []
        root.report_callback_exception = lambda kind, exc, tb: errors.append(str(exc))
        backend = DesktopBackend(root)
        # This case exercises offline browsing regardless of the user’s saved MuMu.
        backend.settings['auto_connect_emulator'] = False
        try:
            with patch.object(backend, '_save'), patch.object(backend, 'connect', side_effect=AssertionError('unexpected connect')):
                app = App(root, backend, page='ap')
                backend.select_chart(789, 'expert')
                app._drain()
                chart = app.store.chart
                self.assertEqual((chart.song.id, chart.notes, chart.difficulty.level), (789, 880, 28))
                self.assertFalse(backend.is_preview)
                self.assertFalse(backend.run_active)
                self.assertIsNone(backend.device)
                self.assertEqual(len(app.pages), 10)
                for key in app.pages:
                    app.show(key)
                    root.update_idletasks()
                until = time.monotonic() + 8
                while not app.store.sessions and time.monotonic() < until:
                    app._drain()
                    root.update_idletasks()
                    time.sleep(.02)
                if list(backend.output_root.glob('挑战演出/*/summary.json')):
                    self.assertTrue(app.store.sessions)
                self.assertEqual(errors, [])
        finally:
            if 'app' in locals():
                app.close()
            else:
                root.destroy()


if __name__ == '__main__':
    unittest.main()
