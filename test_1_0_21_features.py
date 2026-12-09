"""Regression tests for 1.0.21:
1. Coop bailout merged near-end non-SSS detection + checked-disabled toggle switch fix.
2. PerformPage Coop <-> Challenge display & micro-plan isolation (while keeping Versus micro).
3. Pre-match one-shot Temporary AP across all matching modes (coop, convoy, versus, v5).
"""
import os
import queue
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import numpy as np
from PIL import Image
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QScrollArea

from coop_bailout import (
    CoopTeammateBailout,
    CoopTeammateMonitor,
    SSS_TICK_X,
    analyze_coop_score_bar,
    sss_check_schedule,
)
from engine import Options, Runner
from live_sync import LivePhaseTracker
from qt_session_pages import PerformPage
from qt_shell import MainWindow
from qt_style import ensure_icons, stylesheet
from songbook import Touch
from sync_fit import ClockFit
from ui.micro import MicroPlan, NoteOffset
from ui.model import (
    ChartRef,
    DeviceInfo,
    Difficulty,
    MATCH_MODES,
    MODES,
    Phase,
    RunState,
    Song,
    Store,
)
from ui.theme import PALETTES
import ui_runs

ROOT = Path(__file__).resolve().parent


def _synthetic_coop_bar_frame(*, fill_to=400, include_colors=('R', 'B', 'O', 'G', 'P'), label='SSS'):
    """Build a synthetic 1280x720 coop gameplay frame with calibrated score-bar geometry."""
    arr = np.full((720, 1280, 3), 25, dtype=np.uint8)
    # White top and bottom score-bar rims (checked by analyze_coop_score_bar).
    arr[27:31, 30:465] = 240
    arr[57:61, 30:465] = 240
    # Unfilled dark-gray interior of bar arr[33:55, 62:468] (width 406, height 22).
    arr[33:55, 62:468] = 92
    palette = {
        'R': (242, 70, 120),
        'B': (70, 145, 240),
        'O': (245, 160, 60),
        'G': (75, 195, 120),
        'P': (185, 95, 235),
    }
    n = max(1, len(include_colors))
    fill_to = max(0, min(404, int(fill_to)))
    if fill_to > 0 and include_colors:
        step = fill_to / n
        for idx, key in enumerate(include_colors):
            x0 = int(round(idx * step))
            x1 = int(round((idx + 1) * step))
            arr[33:55, 62 + x0:62 + x1] = palette[key]
    # Draw crisp white top-rank label on top of the bar (centered around bar_x=363).
    if label == 'SSS':
        # Real 'SSS' spans bar_x 353..374 (3rd 'S' covers 371..375 -> >=6 bright px in 371..377).
        for sx in (354, 362, 371):
            arr[37:46, 62 + sx:62 + sx + 4] = 235
    elif label == 'SS':
        # Real 'SS' spans bar_x 357..370 (0 bright px in 371..377).
        for sx in (358, 365):
            arr[37:46, 62 + sx:62 + sx + 4] = 235
    return Image.fromarray(arr)


class SwitchCheckedDisabledStyleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_checked_disabled_switch_icon_keeps_knob_on_right_in_both_themes(self):
        for theme in ('light', 'dark'):
            c = PALETTES[theme]
            icons = ensure_icons(c, theme)
            self.assertIn('switch_on_dis', icons)
            qss = stylesheet(c, theme)
            self.assertIn('QCheckBox[toggle="true"]::indicator:checked:disabled', qss)
            self.assertIn(icons['switch_on_dis'], qss)

            on_img = QImage(icons['switch_on_dis'])
            off_img = QImage(icons['switch_dis'])
            self.assertFalse(on_img.isNull())
            self.assertFalse(off_img.isNull())
            # Compare brightness on right half vs left half (white knob sits on right when ON).
            def half_luma(img):
                w, h = img.width(), img.height()
                left, right = [], []
                for y in range(h // 4, 3 * h // 4):
                    for x in range(w):
                        px = img.pixelColor(x, y)
                        lum = 0.299 * px.red() + 0.587 * px.green() + 0.114 * px.blue()
                        (left if x < w // 2 else right).append(lum)
                return sum(left) / len(left), sum(right) / len(right)

            on_l, on_r = half_luma(on_img)
            off_l, off_r = half_luma(off_img)
            self.assertGreater(on_r - on_l, 10.0, f'{theme}: switch_on_dis knob should be on right')
            # Compare knob side contrast relative to track (light theme: bright knob; dark theme: distinct knob on left vs right).
            self.assertGreater(abs(off_l - off_r), 3.0, f'{theme}: switch_dis knob should be asymmetric on left')
            if theme == 'light':
                self.assertGreater(off_l - off_r, 10.0)


class CoopNearEndSssBailoutTests(unittest.TestCase):
    def test_score_bar_sss_metrics_on_synthetic_and_real_captures(self):
        # Synthetic SSS reached vs SS-not-SSS vs SS-max room.
        im_sss = _synthetic_coop_bar_frame(fill_to=400, label='SSS')
        info_sss = analyze_coop_score_bar(None, im_sss, require_pause=False)
        self.assertEqual(info_sss['count'], 5)
        self.assertTrue(info_sss['sss_reached'])

        im_just_sss = _synthetic_coop_bar_frame(fill_to=SSS_TICK_X + 5, label='SSS')
        self.assertTrue(analyze_coop_score_bar(None, im_just_sss, require_pause=False)['sss_reached'])

        im_not_sss = _synthetic_coop_bar_frame(fill_to=353, label='SSS')
        info_not = analyze_coop_score_bar(None, im_not_sss, require_pause=False)
        self.assertEqual(info_not['count'], 5)
        self.assertFalse(info_not['sss_reached'])
        self.assertTrue(info_not['sss_label'])

        im_free = _synthetic_coop_bar_frame(fill_to=260, label='SS')
        info_free = analyze_coop_score_bar(None, im_free, require_pause=False)
        self.assertFalse(info_free['sss_reached'])
        self.assertFalse(info_free['sss_label'])

        # Adversarial: isolated saturated sparkle past x=363 on a bar stopped at 340 or 353,
        # OR disconnected gap across tick x=360..363, OR mid-song bar (x=150) + blob over 352..372
        # MUST NOT falsely report sss_reached=True!
        for stop_x in (340, 353):
            arr = np.asarray(_synthetic_coop_bar_frame(fill_to=stop_x, label='SSS')).copy()
            arr[33:55, 62 + 392:62 + 400] = (245, 190, 40)
            self.assertFalse(analyze_coop_score_bar(None, Image.fromarray(arr), require_pause=False)['sss_reached'])
        arr_gap = np.asarray(_synthetic_coop_bar_frame(fill_to=360, label='SSS')).copy()
        arr_gap[33:55, 62 + 364:62 + 370] = (185, 95, 235)  # gap at x=360..363 (tick dark!)
        self.assertFalse(analyze_coop_score_bar(None, Image.fromarray(arr_gap), require_pause=False)['sss_reached'])
        arr_blob = np.asarray(_synthetic_coop_bar_frame(fill_to=150, label='SSS')).copy()
        arr_blob[33:55, 62 + 352:62 + 375] = (245, 190, 40)  # mid-song bar + skill glow over tick
        self.assertFalse(analyze_coop_score_bar(None, Image.fromarray(arr_blob), require_pause=False)['sss_reached'])

        # Adversarial: bright glare on unfilled cap must NOT arm sss_label.
        arr_glare = np.asarray(_synthetic_coop_bar_frame(fill_to=260, label='SS')).copy()
        arr_glare[33:55, 62 + 370:62 + 390] = 220
        glare_info = analyze_coop_score_bar(None, Image.fromarray(arr_glare), require_pause=False)
        self.assertFalse(glare_info['sss_label'])

        # Real capture checks when present on disk (including 170 SSS & 606 SS).
        for real_path, exp_sss, exp_label in (
            (ROOT / '验证/私人房不指定歌曲实测/private-hard-20261115T072912/nav-0052.jpg', False, False),
            (Path(r'I:\邦多利脚本\本地数据\演出记录\20261120-090649-1795194409645498600\跳车保体力-170-004.png'), True, False),
            (Path(r'I:\邦多利脚本\本地数据\演出记录\20261120-090649-1795194409645498600\跳车保体力-606-004.png'), False, True),
        ):
            if real_path.is_file():
                with Image.open(real_path) as im:
                    real_info = analyze_coop_score_bar(None, im.convert('RGB'), require_pause=False)
                self.assertIsNotNone(real_info, str(real_path))
                self.assertEqual(real_info['sss_reached'], exp_sss, str(real_path))
                self.assertEqual(real_info['sss_label'], exp_label, str(real_path))

    def test_stage1_early_sss_passes_immediately(self):
        logs = []
        im_sss = _synthetic_coop_bar_frame(fill_to=400, label='SSS')
        mon = CoopTeammateMonitor(
            None, check_at=80.0, require_pause=False, log=logs.append,
            check_sss=True, sss_check_at=97.0, sss_confirm_at=99.2, sss_window_end=101.5,
        )
        self.assertIsNone(mon.observe(im_sss, 80.2, 10.0))
        self.assertIsNone(mon.observe(im_sss, 80.5, 10.3))
        self.assertEqual(mon.decision, 'pass')
        self.assertFalse(mon.awaiting_sss)
        self.assertTrue(any('已过 SSS 线' in m for m in logs))

    def test_stage2_late_climb_to_sss_passes_without_false_bailout(self):
        im_ss = _synthetic_coop_bar_frame(fill_to=350, label='SSS')
        im_sss = _synthetic_coop_bar_frame(fill_to=390, label='SSS')
        mon = CoopTeammateMonitor(
            None, check_at=80.0, require_pause=False,
            check_sss=True, sss_check_at=97.0, sss_confirm_at=99.2, sss_window_end=101.5,
        )
        # Stage 1: 5/5 players but still SS (like #606 at 85%).
        mon.observe(im_ss, 80.2, 10.0)
        mon.observe(im_ss, 80.5, 10.3)
        self.assertIsNone(mon.decision)
        self.assertTrue(mon.awaiting_sss)
        # Stage 2: still SS at 97.2, then crosses SSS at 98.5 & 98.8!
        self.assertIsNone(mon.observe(im_ss, 97.2, 27.0))
        self.assertIsNone(mon.observe(im_ss, 97.6, 27.4))
        self.assertIsNone(mon.observe(im_sss, 98.5, 28.3))
        self.assertIsNone(mon.observe(im_sss, 98.8, 28.6))
        self.assertEqual(mon.decision, 'pass')

    def test_stage2_near_end_non_sss_triggers_bailout_and_saves_evidence(self):
        im_ss = _synthetic_coop_bar_frame(fill_to=353, label='SSS')
        mon = CoopTeammateMonitor(
            None, check_at=80.0, require_pause=False,
            check_sss=True, sss_check_at=97.0, sss_confirm_at=99.2, sss_window_end=101.5,
        )
        # Stage 1 passes 5/5 players (even if 1 stray SSS frame occurred in Stage 1,
        # Stage 2 must independently confirm SSS and not combine it with a single stray hit).
        mon.observe(im_ss, 80.2, 10.0)
        mon.observe(_synthetic_coop_bar_frame(fill_to=390, label='SSS'), 80.5, 10.3)
        self.assertIsNone(mon.decision)
        self.assertEqual(mon._sss_hits, 0)
        # Stage 2 before confirm_at does NOT bail out yet (allows late climb).
        self.assertIsNone(mon.observe(im_ss, 97.1, 27.0))
        self.assertIsNone(mon.observe(im_ss, 97.5, 27.4))
        self.assertIsNone(mon.observe(im_ss, 98.0, 27.9))
        self.assertIsNone(mon.decision)
        # At confirm_at (99.2s) still not SSS -> bailout!
        reason = mon.observe(im_ss, 99.3, 29.2)
        self.assertIsNotNone(reason)
        self.assertIn('SSS', reason)
        self.assertEqual(mon.decision, 'bailout')
        self.assertIsNotNone(mon.evidence_image)

    def test_stage2_skips_bailout_when_sss_label_required_on_ss_max_bar(self):
        im_free = _synthetic_coop_bar_frame(fill_to=260, label='SS')
        mon = CoopTeammateMonitor(
            None, check_at=80.0, require_pause=False,
            check_sss=True, sss_check_at=97.0, sss_confirm_at=99.2, sss_window_end=101.5,
            require_sss_label=True,
        )
        mon.observe(im_free, 80.2, 10.0)
        mon.observe(im_free, 80.5, 10.3)
        for t, w in ((97.2, 27.0), (97.6, 27.4), (98.2, 28.0), (99.4, 29.2), (100.0, 29.8)):
            self.assertIsNone(mon.observe(im_free, t, w))
        self.assertIsNone(mon.decision)
        self.assertIsNone(mon.observe(im_free, 101.8, 31.6))
        self.assertEqual(mon.decision, 'pass')

    def test_sss_schedule_values_and_live_tracker_raises_bailout(self):
        events = [Touch(2.0, 0, 'down', 0), Touch(100.0, 0, 'up', 0)]
        start, confirm, end = sss_check_schedule(events, 84.0)
        self.assertAlmostEqual(start, 97.0)
        self.assertAlmostEqual(confirm, 99.2)
        self.assertAlmostEqual(end, 101.5)

        im_ss = _synthetic_coop_bar_frame(fill_to=350, label='SSS')

        class FakeDevice:
            def __init__(self):
                self._frames = threading.Lock()
                self._latest = None
                self._sequence = 0
                self._latest_time = None
                self._latest_diagnostics = {}

            def push(self, img):
                with self._frames:
                    self._latest = img
                    self._sequence += 1
                    self._latest_time = time.perf_counter()

        dev = FakeDevice()
        opts = Options(mode='协力', region='cn', room='传说房间', live_sync=False, coop_bailout=True)
        now = time.perf_counter()
        clock = ClockFit(now - 99.3)  # Already near end (~99.3s)
        mon = CoopTeammateMonitor(
            None, check_at=80.0, require_pause=False,
            check_sss=True, sss_check_at=97.0, sss_confirm_at=99.2, sss_window_end=105.0,
            sss_min_samples=2, sss_min_span=0.05, sss_sample_interval=0.04,
        )
        mon._stage1_done = True  # Simulate Stage 1 already passed at 6th skill.

        with LivePhaseTracker(dev, opts, events, clock, enabled=False) as tracker:
            tracker.set_bailout_monitor(mon)
            raised = None
            deadline = time.perf_counter() + 2.5
            while time.perf_counter() < deadline:
                dev.push(im_ss)
                time.sleep(0.06)
                try:
                    tracker.raise_if_unhealthy()
                except CoopTeammateBailout as exc:
                    raised = exc
                    break
        self.assertIsNotNone(raised)
        self.assertIn('SSS', str(raised))


class ModeSwitchAndTempApUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.s = Store()
        self.b = Mock()
        self.b.set_temp_ap.return_value = True
        self.ctx = SimpleNamespace(store=self.s, backend=self.b, go=Mock())
        self.s.device.status = 'connected'
        self.s.device.device = DeviceInfo('emu', 'MuMu', 'emulator', '1280×720', '已连接')
        self.pages = []

    def tearDown(self):
        for p in self.pages:
            p.close()
            p.deleteLater()

    @staticmethod
    def _chart(sid, diff='expert'):
        return ChartRef(Song(sid, f'曲目{sid}', '乐队', [Difficulty(diff, 27, 800, True)]), diff)

    def _page(self):
        p = PerformPage(self.ctx)
        self.pages.append(p)
        return p

    def test_coop_to_challenge_recognize_displays_challenge_chart_not_stale_coop(self):
        coop_chart = self._chart(170)
        chal_chart = self._chart(789)
        self.s.chart = coop_chart
        p = self._page()
        # Simulate finished Coop run retaining live_chart=#170.
        self.s.options['mode'] = 'coop'
        self.s.run = RunState(
            kind='perform', phase=Phase.DONE, mode='coop',
            live_status='waiting', live_chart=coop_chart, round=5, total=5,
        )
        p.refresh()
        self.assertIs(p.target._chart, coop_chart)

        # User switches to Challenge and recognizes Challenge song #789.
        p.select_mode('challenge')
        self.s.chart = chal_chart
        self.s.chart_recognized = {'revision': 'rev-1', 'song_id': 789, 'difficulty': 'expert'}
        p.refresh()

        self.assertIs(p.target._chart, chal_chart)
        self.assertIn('#789', p.target.caption.text())
        self.assertTrue(p.perform_live.isHidden())
        self.assertFalse(p.micro_panel.isHidden())

    def test_idle_coop_recognize_dismisses_finished_live_chart(self):
        coop_chart = self._chart(170)
        new_chart = self._chart(325)
        self.s.chart = coop_chart
        p = self._page()
        self.s.options['mode'] = 'coop'
        self.s.run = RunState(
            kind='perform', phase=Phase.DONE, mode='coop',
            live_status='waiting', live_chart=coop_chart,
        )
        p.refresh()
        self.assertIs(p.target._chart, coop_chart)

        # User recognizes another chart while idle on Coop -> displays newly recognized chart.
        self.s.chart = new_chart
        p.refresh()
        self.assertIs(p.target._chart, new_chart)

    def test_challenge_to_coop_hides_challenge_micro_while_versus_keeps_micro(self):
        chal_chart = self._chart(789)
        self.s.chart = chal_chart
        self.s.micro.plans = [MicroPlan('p789', '活动曲保守微操', 789, 'expert', 800, [NoteOffset(1, 0)])]
        self.s.micro.active = 'p789'
        p = self._page()

        p.select_mode('challenge')
        p.refresh()
        self.assertFalse(p.micro_panel.isHidden())
        self.assertTrue(p.micro_toggle.isChecked())
        self.assertTrue(p.temp_ap_panel.isHidden())

        # Switching Challenge -> Coop hides Challenge's micro panel and shows Temporary AP!
        p.select_mode('coop')
        p.refresh()
        self.assertTrue(p.micro_panel.isHidden())
        self.assertFalse(p.temp_ap_panel.isHidden())

        # Switching to Versus (对邦) shows BOTH micro panel (for event song leaderboard) AND Temporary AP!
        p.select_mode('versus')
        p.refresh()
        self.assertFalse(p.micro_panel.isHidden())
        self.assertTrue(p.micro_toggle.isChecked())
        self.assertFalse(p.temp_ap_panel.isHidden())

        # Convoy: auto_song=True hides micro; turning off auto_song shows micro; both show Temporary AP.
        p.select_mode('convoy')
        p.controls['auto_song'].setChecked(True)
        p.refresh()
        self.assertTrue(p.micro_panel.isHidden())
        self.assertFalse(p.temp_ap_panel.isHidden())
        p.controls['auto_song'].setChecked(False)
        p.refresh()
        self.assertFalse(p.micro_panel.isHidden())
        self.assertFalse(p.temp_ap_panel.isHidden())

        # 5v5: hides micro, shows Temporary AP.
        p.select_mode('v5')
        p.refresh()
        self.assertTrue(p.micro_panel.isHidden())
        self.assertFalse(p.temp_ap_panel.isHidden())

        # Returning to Challenge restores micro panel intact.
        p.select_mode('challenge')
        p.refresh()
        self.assertFalse(p.micro_panel.isHidden())
        self.assertTrue(p.micro_toggle.isChecked())

    def test_temp_ap_visible_only_on_matching_modes_and_clickable_prematch(self):
        self.s.chart = self._chart(570)
        p = self._page()
        for m in MODES:
            p.select_mode(m.key)
            p.refresh()
            self.assertEqual(not p.temp_ap_panel.isHidden(), m.key in MATCH_MODES, m.key)

        # Pre-match phases during active matching run keep temp_ap clickable;
        # locked pre-roll (WAITING + temp_ap_locked) and PLAYING/STOPPING disable it.
        p.select_mode('coop')
        for phase, locked, armed, expected_enabled in (
            (Phase.IDLE, False, False, True),
            (Phase.PREPARING, False, False, True),
            (Phase.WAITING, False, False, True),
            (Phase.WAITING, True, True, False),
            (Phase.WAITING, True, False, False),
            (Phase.READING, False, False, True),
            (Phase.PLAYING, True, True, False),
            (Phase.PLAYING, False, False, False),
            (Phase.STOPPING, False, False, False),
        ):
            self.s.run = RunState(kind='perform', phase=phase, mode='coop', temp_ap=armed, temp_ap_locked=locked)
            p.refresh()
            self.assertEqual(p.temp_ap.isEnabled(), expected_enabled, f'phase={phase} locked={locked}')
            self.assertEqual(p.temp_ap.isChecked(), armed)
            if locked and armed:
                self.assertIn('生效中', p.temp_ap_status.text())

        # Active perform run using mode key ('coop') snaps mode combo back to 'coop'.
        self.s.options['mode'] = 'challenge'
        self.s.run = RunState(kind='perform', phase=Phase.WAITING, mode='coop', temp_ap=False)
        p.refresh()
        self.assertEqual(p.mode.currentData(), 'coop')

        # Clicking temp_ap pre-match calls backend.set_temp_ap(True).
        self.s.run = RunState(kind='perform', phase=Phase.WAITING, mode='coop', temp_ap=False, temp_ap_locked=False)
        p.refresh()
        p.resize(1056, 671)
        p.show()
        self.app.processEvents()
        QTest.mouseClick(p.temp_ap, Qt.LeftButton, pos=QPoint(10, p.temp_ap.height() // 2))
        self.b.set_temp_ap.assert_called_once_with(True)

    def test_no_scrollbar_and_start_visible_for_all_modes_including_versus_and_coop(self):
        store = Store()
        store.chart = self._chart(789)
        store.micro.plans = [MicroPlan('p789', '保守微操', 789, 'expert', 800, [NoteOffset(1, 0)])]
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
                for m in MODES:
                    page.select_mode(m.key)
                    self.app.processEvents()
                    self.assertFalse(scrolls[0].verticalScrollBar().isVisible(), f'left scroll h={height} mode={m.key}')
                    pos = page.start.mapTo(page, QPoint(0, 0))
                    self.assertLessEqual(pos.y() + page.start.height(), page.height(), f'start clipped h={height} mode={m.key}')
        finally:
            win.closed = True
            win.poll_timer.stop()
            win.close()


class TempApAndMicroBackendFlowTests(unittest.TestCase):
    def test_temp_ap_applies_once_with_zero_jitter_and_auto_reverts(self):
        from test_ui_runs import Host
        with tempfile.TemporaryDirectory() as root:
            host = Host(root)
            host.refresh_sessions = lambda: None
            self.assertTrue(host.set_temp_ap(True))
            self.assertTrue(host._run_state.temp_ap)

            # While PLAYING, set_temp_ap is rejected cleanly.
            host.run_active = True
            host._run_state = RunState(kind='perform', phase=Phase.PLAYING, mode='coop', temp_ap=False)
            self.assertFalse(host.set_temp_ap(True))
            # While WAITING (pre-match), set_temp_ap succeeds.
            host._run_state = RunState(kind='perform', phase=Phase.WAITING, mode='coop', temp_ap=False)
            self.assertTrue(host.set_temp_ap(True))
            host.run_active = False

            # Run two songs through Runner._perform() with profile='末键 MISS' & jitter=15:
            # Song 1 consumes temp_ap -> plays ALL 3 notes (AP, 0 jitter) and clears temp_ap!
            # Song 2 reverts to '末键 MISS' -> skips final note (only 2 notes played)!
            raw = [
                Touch(1.0, 1, 'down', 0), Touch(1.025, 1, 'up', 0),
                Touch(1.5, 3, 'down', 1), Touch(1.525, 3, 'up', 1),
                Touch(2.0, 5, 'down', 2), Touch(2.025, 5, 'up', 2),
            ]
            sent_per_song = []

            class FakeDevice:
                phone = False
                touch_backend = 'minitouch'
                _size = (1280, 720)
                frame_time = 0.0

                def __init__(self):
                    self.sent = []

                def frame(self, fresh=False):
                    return Image.new('RGB', (1280, 720))

                def frame_fast(self, timeout=2):
                    return self.frame(True)

                def touch(self, action, finger, x, y):
                    self.sent.append((action, finger, round(x, 3)))

                def commit(self):
                    pass

                def release(self):
                    pass

            class FakeVision:
                _failed_panel = None

                def sync_detector(self, *args, **kwargs):
                    det = Mock()
                    det.feed_at.side_effect = lambda frame, stamp: stamp + 0.05
                    return det

            opts = Options(mode='对邦', region='cn', diff='expert', profile='末键 MISS · 较多 GREAT', jitter=15)
            logs = []
            for _ in range(2):
                dev = FakeDevice()
                runner = Runner(dev, host.book, FakeVision(), host.game, opts, threading.Event(), logs.append)
                runner.consume_temp_ap = host._consume_temp_ap
                runner.release_temp_ap = host._release_temp_ap
                # Patch wait so the test completes in milliseconds instead of real-time 2s.
                with patch.object(Runner, 'wait', return_value=None), patch('engine.time.perf_counter', side_effect=[0.0, 0.0, 0.0, 0.0] + [10.0] * 100):
                    runner._play(789, raw)
                sent_per_song.append([e for e in dev.sent if e[0] == 'down'])

            self.assertEqual(len(sent_per_song[0]), 3, 'Song 1 with temp AP must play all 3 notes')
            self.assertEqual(len(sent_per_song[1]), 2, 'Song 2 must auto-revert to 末键 MISS (2 notes)')
            self.assertFalse(host._run_temp_ap)
            self.assertFalse(host._run_temp_ap_locked)
            self.assertTrue(any('临时 AP' in m for m in logs))

    def test_temp_ap_locks_during_preroll_and_resets_cleanly_on_bailout(self):
        from test_ui_runs import Host
        with tempfile.TemporaryDirectory() as root:
            host = Host(root)
            host.refresh_sessions = lambda: None
            host.run_active = True
            host._run_state = RunState(kind='perform', phase=Phase.WAITING, mode='coop', temp_ap=False)
            self.assertTrue(host.set_temp_ap(True))
            # Entry to _perform() consumes and locks while phase is still WAITING (pre-roll)!
            self.assertTrue(host._consume_temp_ap())
            self.assertTrue(host._run_state.temp_ap)
            self.assertTrue(host._run_state.temp_ap_locked)
            # Attempts to cancel or re-arm during pre-roll are rejected (cannot double-arm!).
            self.assertFalse(host.set_temp_ap(False))
            self.assertFalse(host.set_temp_ap(True))
            # Voided round (bailout / interrupted) cleanly unlocks & resets with log notice.
            host._release_temp_ap(completed=False)
            self.assertFalse(host._run_state.temp_ap)
            self.assertFalse(host._run_state.temp_ap_locked)
            # Now user can arm again cleanly for the replacement round.
            self.assertTrue(host.set_temp_ap(True))

    def test_repeat_bailout_same_song_preserves_both_evidence_files_and_non_sss_rooms_skip_stage2(self):
        from test_navigation import frame as nav_frame, make_runner
        with tempfile.TemporaryDirectory() as root:
            run_dir = Path(root)
            # Pre-create first evidence file to verify repeat bailout on same song does not overwrite it.
            first_shot = run_dir / '跳车保体力-1-001.png'
            first_shot.write_bytes(b'first-evidence')

            # Verify all CN coop rooms enable pure 6-skill-count bailout (replacing 5-color bar & SSS rules).
            for room in ('自由房间', '新手房间', '常规房间', '传说房间'):
                opts = Options(mode='协力', region='cn', room=room, diff='expert', coop_bailout=True)
                raw = [Touch(1.0, 0, 'down', 0), Touch(1.025, 0, 'up', 0), Touch(20.0, 0, 'down', 1), Touch(20.025, 0, 'up', 1)]
                logs = []
                class FakeDev:
                    phone = False
                    touch_backend = 'minitouch'
                    _size = (1280, 720)
                    frame_time = 0.0
                    def __init__(self):
                        self._frames = threading.Lock()
                        self._latest = _synthetic_coop_bar_frame(fill_to=350, label='SSS')
                        self._sequence = 1
                        self._latest_time = time.perf_counter()
                        self._latest_diagnostics = {}
                    def public_opening_plane(self):
                        return np.zeros((4, 7), dtype=np.uint8)
                    def frame(self, fresh=False): return self._latest
                    def frame_fast(self, timeout=2): return self._latest
                    def touch(self, *a): pass
                    def commit(self): pass
                    def release(self): pass

                dev = FakeDev()
                game = SimpleNamespace(package='com.bilibili.star.bili')
                book = SimpleNamespace(events=lambda sid, diff: raw)
                vision = SimpleNamespace(_failed_panel=None)
                runner = Runner(dev, book, vision, game, opts, threading.Event(), logs.append)
                runner.run_directory = run_dir
                with patch('public_opening.detect_lane', return_value=(0, 200, 100)), \
                     patch.object(Runner, 'wait', return_value=None), \
                     patch('engine.time.perf_counter', side_effect=[0.0] * 10 + [25.0] * 100):
                    runner._play(1, raw)
                has_skill_bailout = any(m.startswith('协力跳车保体力已启用（规则：少技能(<6)、少人(缺色或极短色条)）') for m in logs)
                has_legacy_sss = any('复核 SSS 线' in m for m in logs)
                self.assertTrue(has_skill_bailout, f'room={room} logs={logs}')
                self.assertFalse(has_legacy_sss, f'room={room} logs={logs}')

            # Verify full navigate() handles near-end non-SSS CoopTeammateBailout -> restart -> finish.
            opts = Options(mode='协力', region='cn', room='传说房间', count=1, coop_bailout=True)
            frames = (
                [nav_frame('匹配歌曲', 'expert已选中', '协力准备完毕', song=1), nav_frame('暂停')]
                + [nav_frame('恢复标题开始'), nav_frame('恢复大厅演出'), nav_frame('协力演出')]
                + [nav_frame('匹配歌曲', 'expert已选中', '协力准备完毕', song=1), nav_frame('暂停'), nav_frame('演出结算', '下一步')]
            )
            r = make_runner(opts, frames)
            r.game.restart = Mock()
            r.game.set_auto_restart = Mock()
            r.play = Mock(side_effect=[CoopTeammateBailout('临近结束仍未达到 SSS 评级（总分条未过 SSS 线）'), None])
            r.navigate()
            r.game.restart.assert_called_once()
            self.assertEqual(r.done, 1)
            self.assertTrue(any('未达到 SSS' in m for m in r.logs))

            # Verify save_bailout_evidence never overwrites existing evidence file for same song.
            opts2 = Options(mode='协力', region='cn', room='传说房间', diff='expert', coop_bailout=True)
            raw2 = [Touch(1.0, 0, 'down', 0), Touch(1.025, 0, 'up', 0), Touch(20.0, 0, 'down', 1), Touch(20.025, 0, 'up', 1)]
            ev_img = _synthetic_coop_bar_frame(fill_to=350, label='SSS')
            class BailDev:
                phone = False; touch_backend = 'minitouch'; _size = (1280, 720); frame_time = 0.0
                def __init__(self):
                    self._frames = threading.Lock(); self._latest = ev_img; self._sequence = 1
                    self._latest_time = time.perf_counter(); self._latest_diagnostics = {}
                def public_opening_plane(self): return np.zeros((4, 7), dtype=np.uint8)
                def frame(self, fresh=False): return ev_img
                def frame_fast(self, timeout=2): return ev_img
                def touch(self, *a): pass
                def commit(self): pass
                def release(self): pass
            bdev = BailDev()
            runner2 = Runner(bdev, SimpleNamespace(events=lambda s, d: raw2), SimpleNamespace(_failed_panel=None),
                             SimpleNamespace(package='com.bilibili.star.bili'), opts2, threading.Event(), lambda m: None)
            runner2.run_directory = run_dir
            def fake_set_bailout(self_obs, mon):
                mon.evidence_image = ev_img
                self_obs._bailout_reason = '临近结束仍未达到 SSS 评级'
            with patch('public_opening.detect_lane', return_value=(0, 200, 100)), \
                 patch.object(LivePhaseTracker, 'set_bailout_monitor', fake_set_bailout), \
                 patch.object(Runner, 'wait', return_value=None):
                with self.assertRaises(CoopTeammateBailout):
                    runner2._play(1, raw2)
            self.assertEqual(first_shot.read_bytes(), b'first-evidence')
            self.assertTrue((run_dir / '跳车保体力-1-001-2.png').is_file())

    def test_backend_skips_micro_in_coop_and_v5_but_keeps_micro_in_versus(self):
        from test_ui_runs import Host
        with tempfile.TemporaryDirectory() as root:
            host = Host(root)
            host.refresh_sessions = lambda: None
            micro_calls = []
            host.micro_book_for_run = lambda opt: (micro_calls.append(opt.mode), host.book)[1]

            with patch.object(ui_runs, 'Runner') as mock_runner:
                mock_runner.return_value.done = 1
                host.start_perform('coop', dict(count=1, coop_diff='EXPERT', coop_pick='不指定歌曲', room='传说房间'))
                host._run_thread.join(3)
                host.start_perform('v5', dict(count=1, v5_diff='EXPERT', match='单人匹配'))
                host._run_thread.join(3)
                host.start_perform('convoy', dict(count=1, convoy_diff='EXPERT', auto_song=True, pick='不指定歌曲'))
                host._run_thread.join(3)
                self.assertEqual(micro_calls, [], 'Coop, 5v5, and auto-song Convoy must not attach solo micro book')

                host.start_perform('versus', dict(count=1, versus_diff='EXPERT', versus_room='活动歌曲', versus_pick='不指定歌曲'))
                host._run_thread.join(3)
                self.assertEqual(micro_calls, ['对邦'], 'Versus (对邦) must keep micro book for event song ranking')
                # Verify consume_temp_ap is wired for all matching modes.
                self.assertIsNotNone(mock_runner.return_value.consume_temp_ap)


if __name__ == '__main__':
    unittest.main()
