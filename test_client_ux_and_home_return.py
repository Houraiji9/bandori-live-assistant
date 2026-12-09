"""Regressions for Results auto-follow, full history cleanup, PerformPage stability, and Home exit detection."""
import json
import os
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PIL import Image
from PySide6.QtWidgets import QApplication, QScrollArea

from coop_results import CoopResultReader
from public_room_return import PublicRoomReturn
from qt_screenshot_cleanup import ScreenshotCleanupDialog
from qt_session_pages import ResultsPage
from qt_shell import MainWindow
from screenshot_cleanup import preview_records, clean_records
from ui.model import Store, Session, RoundResult, RunState, Phase, MODES, ChartRef, Song, Difficulty
from vision import Vision

ROOT = Path(__file__).parent


def _round(n, title='Song'):
    return RoundResult(n, '12:00:00', '演出', 325, title, 'expert', 25, 100,
                       perfect=100, great=0, good=0, bad=0, miss=0, max_combo=100, ap=True)


class ClientUxAndHomeReturnTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.vision = Vision()

    def _make_store_and_results_page(self):
        store = Store()
        backend = MagicMock()
        backend.is_preview = True
        backend.events = queue.Queue()
        backend.asset_dirs.return_value = {}
        backend.output_root = '.'
        ctx = MagicMock(backend=backend, b=backend, store=store, s=store, assets=None, prefs=None)
        page = ResultsPage(ctx)
        return store, backend, page

    def test_results_page_auto_follows_active_run_and_new_latest_session(self):
        store, _, page = self._make_store_and_results_page()
        s1 = Session('20261118-080000', '11-18 08:00 · 协力 · 1 局', 'perform', 'p1', Phase.DONE, rounds=[_round(1, 'Old')])
        store.sessions = [s1]
        page.refresh()
        self.assertEqual(page.sessions.currentData(), '20261118-080000')
        self.assertEqual(page.records.currentRow(), 0)

        # Starting a run switches to 当前记录 and follows incoming rounds.
        store.run = RunState(kind='perform', phase=Phase.PLAYING, mode='coop', started_at=100.0)
        store.rounds = [_round(1, 'Live1')]
        page.refresh()
        self.assertIsNone(page.sessions.currentData())
        self.assertEqual(page.records.currentRow(), 0)

        store.rounds = [_round(1, 'Live1'), _round(2, 'Live2')]
        page.refresh()
        self.assertEqual(page.records.currentRow(), 1)

        # Completing the run adds a new top session -> auto-jumps to the new session!
        store.run = RunState(kind='perform', phase=Phase.DONE, mode='coop', started_at=100.0)
        s2 = Session('20261119-083000', '11-19 08:30 · 协力 · 2 局', 'perform', 'p2', Phase.DONE,
                     rounds=[_round(1, 'Live1'), _round(2, 'Live2')])
        store.sessions = [s2, s1]
        page.refresh()
        self.assertEqual(page.sessions.currentData(), '20261119-083000')
        self.assertEqual(page.records.currentRow(), 1)

        # User manually picks older s1 -> stays on s1 when nothing new arrives.
        page.sessions.setCurrentIndex(2)
        self.assertEqual(page.sessions.currentData(), '20261118-080000')
        page.refresh()
        self.assertEqual(page.sessions.currentData(), '20261118-080000')

        # Deleting s1 via cleanup falls back to latest remaining session s2.
        store.sessions = [s2]
        page.refresh()
        self.assertEqual(page.sessions.currentData(), '20261119-083000')

    def test_full_history_cleanup_removes_all_records_and_protects_user_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Non-record user files must NEVER be touched.
            (root / 'settings.json').write_text('{}', encoding='utf8')
            (root / '微操方案.json').write_text('{}', encoding='utf8')
            (root / '游戏资源' / 'keep').mkdir(parents=True)
            (root / '游戏资源' / 'keep' / 'summary.json').write_text('{"status":"done"}', encoding='utf8')

            # Record sessions: done, error (like old coop bug), cancelled 0-round, activity.
            for idx, (cat, name, status, rounds) in enumerate([
                ('演出记录', '20261118-080000-1', 'error', 8),
                ('演出记录', '20261118-090000-2', 'cancelled', 0),
                ('活动演出', '20261119-080000-3', 'done', 2),
            ]):
                d = root / cat / name
                d.mkdir(parents=True)
                (d / 'summary.json').write_text(json.dumps({'status': status, 'rounds': rounds}), encoding='utf8')
                (d / 'run.log').write_text('log', encoding='utf8')
                if rounds:
                    (d / 'round-0001-result.png').write_bytes(b'pngdata')
                os.utime(d / 'summary.json', (1700000000 + idx * 100, 1700000000 + idx * 100))

            # keep_recent=1 keeps only the newest session.
            plan_keep = preview_records(root, keep_recent=1)
            self.assertEqual(len(plan_keep['sessions']), 2)

            # Default preview_records(root) selects ALL 3 sessions (including error & 0-round).
            plan_all = preview_records(root)
            self.assertEqual(len(plan_all['sessions']), 3)
            self.assertEqual(plan_all['images'], 2)

            # Dialog defaults to cleaning all records.
            backend = MagicMock()
            backend.history_cleanup_preview.side_effect = lambda s, d, k: preview_records(root, s, d, k)
            dlg = ScreenshotCleanupDialog(backend)
            import time
            timeout = time.monotonic() + 8
            while dlg.plan is None and time.monotonic() < timeout:
                self.app.processEvents()
                time.sleep(.01)
            self.assertEqual(dlg.table.rowCount(), 3)
            self.assertTrue(dlg.remove.isEnabled())
            dlg.close()

            # Execute clean_records -> all 3 removed, user data intact.
            result = clean_records(root, plan_all)
            self.assertEqual(result['deleted_sessions'], 3)
            self.assertEqual(result['errors'], [])
            self.assertEqual(preview_records(root)['sessions'], [])
            self.assertTrue((root / 'settings.json').is_file())
            self.assertTrue((root / '微操方案.json').is_file())
            self.assertTrue((root / '游戏资源' / 'keep' / 'summary.json').is_file())

    def test_perform_page_has_no_scrollbar_or_width_jump_across_all_modes(self):
        store = Store()
        store.chart = ChartRef(Song(570, '第ゼロ感', '10-FEET', [Difficulty('expert', 25, 637, True)]), 'expert', '本地')
        backend = MagicMock()
        backend.is_preview = True
        backend.events = queue.Queue()
        backend.asset_dirs.return_value = {}
        backend.output_root = '.'
        win = MainWindow(backend, page='perform', store=store)
        try:
            for height in (800, 880):
                win.resize(1280, height)
                win.show()
                self.app.processEvents()
                page = win.pages['perform']
                scrolls = page.findChildren(QScrollArea)
                widths = set()
                for m in MODES:
                    page.select_mode(m.key)
                    self.app.processEvents()
                    self.assertFalse(scrolls[0].verticalScrollBar().isVisible(), f'height={height} mode={m.key}')
                    widths.add(scrolls[0].viewport().width())
                self.assertEqual(len(widths), 1, f'Left column width jumped at height={height}: {widths}')
        finally:
            win.closed = True
            win.poll_timer.stop()
            win.close()

    def test_home_destination_survives_different_map_background_and_missing_new_badge(self):
        runner = Mock()
        runner.vision = self.vision
        runner.stop = threading.Event()
        flow = PublicRoomReturn(runner, CoopResultReader(self.vision, mode='协力'))

        # Compose a realistic CN Home frame using a DIFFERENT wooden-floor home_nav
        # and remove the transient pink NEW star badge from 故事!
        frame = Image.new('RGB', (1280, 720), (80, 60, 45))
        with Image.open(ROOT / 'presets/cn/challenge_789/loss/home_live.png') as hl:
            frame.paste(hl.convert('RGB'), (1100, 595))
        with Image.open(ROOT / 'presets/cn/challenge_789/loss/home_nav.png') as hn:
            nav = hn.convert('RGB').copy()
            # Erase the NEW badge corner on the 故事 button.
            nav.paste((246, 246, 246), (390, 0, nav.width, 32))
            frame.paste(nav, (20, 625))

        pixels = self.vision._prepare(frame)
        # Verify old home_marker fails on this different floor/no-NEW home screen...
        self.assertIsNone(flow.find(pixels, 'home_marker', (0, 0, 1280, 720), .82))
        # ...while the updated destination() cleanly identifies 'home'!
        self.assertEqual(flow.destination(frame, pixels, ('room_search', 'live_entry')), 'home')

        # Removing home_live or either home nav button must reject.
        no_live = frame.copy()
        no_live.paste((80, 60, 45), (1080, 580, 1280, 720))
        self.assertIsNone(flow.destination(no_live, self.vision._prepare(no_live), ('room_search', 'live_entry')))

        no_story = frame.copy()
        no_story.paste((80, 60, 45), (300, 620, 480, 720))
        self.assertIsNone(flow.destination(no_story, self.vision._prepare(no_story), ('room_search', 'live_entry')))


if __name__ == '__main__':
    unittest.main()
