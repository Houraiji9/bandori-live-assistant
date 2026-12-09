"""Regression checks for interrupted sessions and asynchronous cleanup previews."""
import json
from pathlib import Path
import os
import tempfile
import threading
import time
import unittest

from ui_runs import RunsMixin


class HistoryReviewTests(unittest.TestCase):
    def test_old_unsettled_round_changes_display_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            data = {'status':'cancelled', 'rounds':2}
            record = path / 'round-0002-result.json'
            record.write_text(json.dumps({'round':2, 'status':'awaiting_result', 'result_verified':False}))
            read = RunsMixin()._performance_history_summary
            self.assertEqual(read(path, data, {'mode':'coop'})['rounds'], 1)
            self.assertEqual(data['rounds'], 2)
            self.assertEqual(read(path, dict(data, completed_rounds=2), {'mode':'coop'})['rounds'], 2)
            self.assertEqual(read(path, data, {'mode':'practice'})['rounds'], 2)

    def test_newest_preview_wins_without_blocking_dialog(self):
        os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
        from PySide6.QtWidgets import QApplication
        from qt_screenshot_cleanup import ScreenshotCleanupDialog
        app = QApplication.instance() or QApplication([])
        gate = threading.Event()
        calls = []
        owner = threading.get_ident()

        class Backend:
            def history_cleanup_preview(self, session, days, keep):
                calls.append((threading.get_ident(), keep))
                if len(calls) == 1:
                    gate.wait(2)
                return dict(sessions=[], total_bytes=keep, bytes=0, images=0, files=0)

        dialog = ScreenshotCleanupDialog(Backend())
        try:
            dialog.age.setCurrentIndex(1)
            dialog.age.setCurrentIndex(2)
            self.assertFalse(dialog.remove.isEnabled())
            self.assertIsNone(dialog.plan)
            gate.set()
            deadline = time.monotonic()+3
            while not dialog.plan and time.monotonic()<deadline:
                app.processEvents()
                time.sleep(.005)
            self.assertEqual(dialog.plan['total_bytes'], 20)
            self.assertEqual([count for _,count in calls], [0,20])
            self.assertTrue(all(thread != owner for thread,_ in calls))
        finally:
            gate.set()
            dialog.close()
