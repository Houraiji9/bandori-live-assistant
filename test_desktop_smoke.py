"""Offline GUI construction and all-page smoke; never scans or connects devices."""
import tkinter as tk
import traceback
import unittest
from ui.app import App
from ui.sample_backend import SampleBackend


class DesktopSmokeTest(unittest.TestCase):
    def test_all_pages_both_themes_and_scenarios(self):
        root = tk.Tk()
        root.withdraw()
        errors = []
        root.report_callback_exception = lambda *exc: errors.append(''.join(traceback.format_exception(*exc)))
        backend = SampleBackend()
        try:
            app = App(root, backend, theme='light', page='ap')
            root.geometry('1280x800')
            for theme in ('light', 'dark'):
                app.set_theme(theme)
                for name in backend.scenarios():
                    app.load_scenario(name)
                    app._drain()
                    for key in app.pages:
                        app.show(key)
                        root.update_idletasks()
                        root.update()
            self.assertEqual(len(app.pages), 10)
            self.assertEqual(errors, [])
        finally:
            backend.shutdown()
            for ident in root.tk.splitlist(root.tk.call('after', 'info')):
                root.after_cancel(ident)
            app.close()


if __name__ == '__main__':
    unittest.main()
