"""Regression tests for 1.0.25:
1. PublicRoomEntry handles bottom-right loading overlay on room list:
   - waits while Confirm button is covered by loading popup,
   - safely retries Confirm when initial tap was swallowed (never after matching seen).
2. Auto-refill QComboBox ('100星石') and QSpinBox ('90 火') fit completely without clipping.
3. Temp-AP status label stays single-line with constant panel height across all 5 states.
4. Faster settlement: frame_latest static fallback + post-click fresh PNG verification,
   throttled foreground checks, pre-click cached frame rejection, dim extra-page fast-skip,
   and 0-OCR CoopResultReader fast path during post-live wait.
"""
import os
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

import original_settlement
from coop_results import CoopResultReader
from convoy_return import ConvoyReturn
from device import DeviceError
from engine import Options, Runner
from public_room_entry import PublicRoomEntry
from public_room_return import PublicRoomReturn
from test_coop_settlement_and_bailout import _FakePipeProcess
from vision import Vision

ROOT = Path(__file__).resolve().parent
LEGEND = next((ROOT / '验证').rglob('room-legend-selected.png'))
VOTE = LEGEND.parent / 'nav-0006.jpg'


def _load(path):
    with Image.open(path) as im:
        return im.convert('RGB')


def _with_bottom_right_loading(image):
    """Simulate a bottom-right network loading overlay covering the Confirm button."""
    arr = np.asarray(image).copy()
    arr[610:710, 940:1265] = (32, 34, 42)
    arr[635:685, 980:1220] = (230, 232, 238)
    return Image.fromarray(arr)


class _RoomDevice:
    def __init__(self):
        self.taps = []

    def tap(self, x, y, **kwargs):
        self.taps.append((x, y, kwargs))


class _RoomHarness:
    def __init__(self, vision, frames, room='传说房间'):
        self.vision = vision
        self.device = _RoomDevice()
        self._frames = list(frames)
        self._idx = 0
        self.captures = 0
        self.logs = []
        self.o = Options(mode='协力', room=room)

    def wait(self, t=0):
        pass

    def foreground(self):
        pass

    def frame(self, fast=False):
        self.captures += 1
        img = self._frames[min(self._idx, len(self._frames) - 1)]
        self._idx += 1
        return img

    def phase(self, text):
        self.logs.append(text)

    def log(self, text):
        self.logs.append(text)


class RoomEntryLoadingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vision = Vision()
        cls.legend = _load(LEGEND)
        cls.vote = _load(VOTE)

    def test_waits_for_bottom_right_loading_overlay_to_clear_before_clicking(self):
        loading = _with_bottom_right_loading(self.legend)
        # Initial frame has bottom-right loading covering Confirm, then 1 more loading frame,
        # then clean room frame, then click() fresh room frame, then vote frame!
        h = _RoomHarness(self.vision, [loading, self.legend, self.legend, self.vote])
        entry = PublicRoomEntry(h, loading)
        result = entry.run()
        self.assertIs(result, self.vote)
        self.assertEqual(len(h.device.taps), 1)
        self.assertTrue(any('仍在加载中' in m for m in h.logs))

    def test_retries_confirm_when_initial_tap_swallowed_by_network_loading(self):
        # First click goes through on clean legend frame, then game stays on legend (tap swallowed!),
        # then after >= 1.8s retry succeeds and next frame enters vote.
        h = _RoomHarness(self.vision, [
            self.legend,  # initial click() _fresh_room
            self.legend,  # verify frame 1 (t=0.5)
            self.legend,  # verify frame 2 (t=2.0 -> triggers retry click!)
            self.legend,  # retry click() _fresh_room
            self.vote,    # verify frame after retry -> entered!
        ])
        entry = PublicRoomEntry(h, self.legend)
        entry.matching = lambda a: False
        ticks = iter([0.0, 0.0, 0.0, 0.5, 1.0, 2.0, 2.0, 2.0, 2.2, 2.3])
        with patch('public_room_entry.time.monotonic', side_effect=lambda: next(ticks)):
            result = entry.run()
        self.assertIs(result, self.vote)
        self.assertEqual(len(h.device.taps), 2)
        self.assertTrue(any('重试点击确定' in m for m in h.logs))

    def test_never_retries_confirm_once_matching_overlay_was_seen(self):
        h = _RoomHarness(self.vision, [self.legend, self.legend, self.legend, self.legend])
        entry = PublicRoomEntry(h, self.legend)
        matching_flags = iter([True, False, False, False])
        entry.matching = lambda a: next(matching_flags, False)
        ticks = iter([0.0, 1.0, 1.0, 1.0, 5.0, 10.0, 35.0, 40.0])
        with patch('public_room_entry.time.monotonic', side_effect=lambda: next(ticks)):
            with self.assertRaises(RuntimeError):
                entry.verify_room_entry('not entered', confirm_point=(1050, 650))
        self.assertEqual(h.device.taps, [])


class SettlementSpeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vision = Vision()
        cls.group_img = _load(ROOT / '验证/私人房不指定歌曲实测/private-hard-20261115T072912/nav-0073.jpg')
        cls.public_final = _load(ROOT / 'verification/1.0.1-public-result/public-replay-result-live.png')
        cls.room_img = _load(ROOT / 'verification/1.0.1-public-result/public-after-user-replay-live.png')

    def test_frame_latest_returns_cached_static_frame_and_verifies_after_click(self):
        static_img = self.group_img
        fresh_png = self.room_img

        class FakeStreamDevice:
            def __init__(self):
                self.frame_time = 100.0
                self.png_calls = 0
                self.sample = (100.0, static_img)

            def frame_fast(self, timeout=2.0):
                raise DeviceError('等待新视频帧超时')

            def latest_video_sample(self):
                return self.sample

            def frame(self):
                self.png_calls += 1
                self.frame_time = time.perf_counter()
                return fresh_png

        dev = FakeStreamDevice()
        runner = Runner(dev, Mock(), self.vision, Mock(), Options(), threading.Event(), lambda *a: None)

        # Static pre-click: returns cached immediately without calling slow PNG capture.
        img, ts, is_new = runner.frame_latest(timeout=0.02, allow_cached_after=None)
        self.assertFalse(is_new)
        self.assertEqual(ts, 100.0)
        self.assertEqual(dev.png_calls, 0)

        # Right after a click (<0.35s): returns pre-click cached sample (is_new=False).
        now = time.perf_counter()
        dev.sample = (now - 0.10, static_img)
        img2, ts2, is_new2 = runner.frame_latest(timeout=0.02, allow_cached_after=now)
        self.assertFalse(is_new2)
        self.assertLess(ts2, now)
        self.assertEqual(dev.png_calls, 0)

        # >= 0.35s after a click with still no H.264 frame: takes ONE fresh PNG!
        old_click = time.perf_counter() - 0.40
        dev.sample = (old_click - 0.10, static_img)
        img3, ts3, is_new3 = runner.frame_latest(timeout=0.02, allow_cached_after=old_click)
        self.assertTrue(is_new3)
        self.assertIs(img3, fresh_png)
        self.assertEqual(dev.png_calls, 1)

    def test_capture_settlement_throttles_foreground_and_skips_pre_click_cache(self):
        fg_calls = []

        class FakeRunner:
            def __init__(self, vision, img):
                self.vision = vision
                self.img = img
                self.stop = threading.Event()
                self.device = Mock()
                self.logs = []
                self._perf = time.perf_counter()

            def wait(self, s=0):
                pass

            def foreground(self):
                fg_calls.append(time.monotonic())

            def frame_latest(self, *, timeout=0.06, allow_cached_after=None):
                return self.img, self._perf, False

            def log(self, m):
                self.logs.append(m)

        runner = FakeRunner(self.vision, self.group_img)
        pub = PublicRoomReturn(runner, CoopResultReader(self.vision, mode='协力'))
        for _ in range(5):
            pub.capture_settlement(last_sent_perf=0.0, fg_interval=0.8)
        # Foreground ADB dumpsys should run only ONCE across 5 rapid settlement frames!
        self.assertEqual(len(fg_calls), 1)

    def test_dim_new_event_extra_page_returns_result_for_fast_corner_skip(self):
        runner = Mock()
        runner.vision = self.vision
        runner.stop = threading.Event()
        pub = PublicRoomReturn(runner, CoopResultReader(self.vision, mode='协力'))
        conv = ConvoyReturn(runner, CoopResultReader(self.vision, mode='车队'))

        # Dimmed event page where group_result is bypassed (new event layout) but event-rank matches.
        arr = np.asarray(self.public_final).copy()
        arr[200:520, 60:540] = (40, 45, 65)  # scrub left Challenge Live labels -> group_result=None
        arr[600:700, 650:1200] = (arr[600:700, 650:1200] * 0.45).astype(np.uint8)  # dim footer
        dim_extra = Image.fromarray(arr)
        px = self.vision._prepare(dim_extra)
        self.assertIsNone(pub.results.group_result(px))
        self.assertEqual(pub.original_screen(dim_extra, px, finishing=False), ('result', None))
        self.assertEqual(conv.original_screen(dim_extra, px, finishing=False), ('result', None))

    def test_coop_result_reader_allow_ocr_false_skips_rapidocr(self):
        reader = CoopResultReader(self.vision, mode='协力')
        blank = Image.new('RGB', (1280, 720), (240, 240, 240))
        with patch.object(self.vision, '_run_ocr', side_effect=AssertionError('Must not run OCR when allow_ocr=False')):
            self.assertIsNone(reader.read(blank, in_result=True, allow_ocr=False))
            # Template-matched group result STILL works with allow_ocr=False!
            res = reader.read(self.group_img, in_result=True, allow_ocr=False)
            self.assertIsNotNone(res)
            self.assertEqual(res['kind'], 'group')

    def test_original_settlement_does_not_double_click_pre_click_cached_frame(self):
        taps = []
        clicked_at_perf = [None]

        class StreamRunner:
            def __init__(self, vision, group_img, room_img):
                self.vision = vision
                self.group_img = group_img
                self.room_img = room_img
                self.stop = threading.Event()
                self.logs = []
                self.device = SimpleNamespace(tap=self._tap)
                self._pre_click_perf = time.perf_counter()

            def _tap(self, x, y, hold_seconds=0):
                taps.append((round(x * 1280), round(y * 720)))
                if clicked_at_perf[0] is None:
                    clicked_at_perf[0] = time.perf_counter()

            def wait(self, s=0):
                pass

            def foreground(self):
                pass

            def log(self, m):
                self.logs.append(m)

            def frame(self, fast=False):
                return self.group_img if clicked_at_perf[0] is None else self.room_img

            def frame_latest(self, *, timeout=0.06, allow_cached_after=None):
                if clicked_at_perf[0] is None:
                    # Static cached group page requires a verified, independent PNG.
                    return self.group_img, self._pre_click_perf, False
                elapsed = time.perf_counter() - clicked_at_perf[0]
                if elapsed < 0.35:
                    # A pre-click frame remains stale even when first delivered
                    # to this consumer after the click (is_new=True).
                    return self.group_img, self._pre_click_perf, elapsed > 0.04
                return self.room_img, time.perf_counter(), True

        runner = StreamRunner(self.vision, self.group_img, self.room_img)
        pub = PublicRoomReturn(runner, CoopResultReader(self.vision, mode='协力'))

        def fake_worker(writer, reader, stop):
            while not stop.is_set():
                time.sleep(0.05)

        t0 = time.monotonic()
        with patch.object(original_settlement.subprocess, 'Popen',
                          side_effect=lambda *a, **kw: _FakePipeProcess(fake_worker)):
            page, _ = original_settlement._run_worker(pub, Path('dummy'), 'public', False, time.monotonic() + 5.0)
        elapsed = time.monotonic() - t0
        self.assertEqual(page, 'room_search')
        self.assertEqual(len(taps), 1, f'Expected exactly 1 click on static next:group, got {taps}')
        self.assertLess(elapsed, 2.0, f'Settlement should not stall on static screen ({elapsed:.2f}s)')


class UiRefillAndTempApLayoutTests(unittest.TestCase):
    def test_refill_controls_do_not_clip_and_temp_ap_stays_single_line_constant_height(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication, QScrollArea
        from qt_session_pages import PerformPage
        from qt_style import stylesheet
        from ui.model import MODES, Phase, Store
        from ui.theme import PALETTES

        app = QApplication.instance() or QApplication([])
        app.setStyleSheet(stylesheet(PALETTES['dark'], 'dark'))
        store = Store()
        backend = SimpleNamespace(
            save_perform_options=Mock(return_value=True),
            recognize_song=Mock(),
            set_region=Mock(),
            stop=Mock(),
            log=Mock(),
            start_perform=Mock(),
            set_active_micro=Mock(return_value=True),
            set_temp_ap=Mock(),
        )
        ctx = SimpleNamespace(backend=backend, store=store, go=Mock(), assets=None, prefs={})
        page = PerformPage(ctx)
        page.resize(1060, 820)
        page.show()
        page.select_mode('coop')
        page.controls['auto_refill'].setChecked(True)
        page.controls['refill_method'].setCurrentText('100星石')
        page.controls['refill_amount'].setValue(90)
        app.processEvents()

        # 1. Refill method & amount must have sufficient text area without clipping.
        method = page.controls['refill_method']
        amount = page.controls['refill_amount']
        self.assertGreaterEqual(method.width(), method.fontMetrics().horizontalAdvance('100星石') + 40)
        self.assertGreaterEqual(amount.width(), amount.fontMetrics().horizontalAdvance('90 火') + 40)
        self.assertEqual(amount.text(), '90 火')

        # 2. Temp-AP panel MUST stay single-line and exact same height across ALL 5 states!
        self.assertFalse(page.temp_ap_status.wordWrap())
        heights = []
        states = [
            ('FC · 少量 GREAT', False, False, Phase.IDLE),
            ('FC · 少量 GREAT', True, False, Phase.WAITING),
            ('FC · 少量 GREAT', True, True, Phase.PLAYING),
            ('FC · 少量 GREAT', False, True, Phase.PLAYING),
            ('AP', False, False, Phase.IDLE),
        ]
        for judgment, on, locked, phase in states:
            page.controls['judgment'].setCurrentText(judgment)
            store.run.temp_ap = on
            store.run.temp_ap_locked = locked
            store.run.phase = phase
            page.refresh()
            app.processEvents()
            heights.append(page.temp_ap_panel.height())
            self.assertLessEqual(
                page.temp_ap_status.fontMetrics().horizontalAdvance(page.temp_ap_status.text()),
                page.temp_ap_status.width() + 2,
                f'Temp-AP status text clipped: {page.temp_ap_status.text()!r}',
            )
        self.assertEqual(len(set(heights)), 1, f'Temp-AP panel height jumped across states: {heights}')

        # 3. Still zero scrollbars across all modes at 1060x820.
        scrolls = page.findChildren(QScrollArea)
        for mode_def in MODES:
            page.select_mode(mode_def.key)
            app.processEvents()
            self.assertFalse(scrolls[0].verticalScrollBar().isVisible(), f'Scrollbar in {mode_def.key}')
        page.close()


if __name__ == '__main__':
    unittest.main()
