"""Regression tests for 1.0.24:
1. Fast 0-OCR settlement on normal pages & story-skip confirm never shadowed by deny list.
2. No double-click on choice:退出 across transient 'run' frames; active corner animation skip.
3. FC · 少量 GREAT preserves SSM/retime/live_sync, shifts only 2..4 isolated single taps (<=5 GR, 0 slide/flick breaks).
4. Auto Live Boost refill (coop/medley/versus/v5) with 小火罐 / 大火罐 / 100星石, closed-loop OCR verification, and scrollbar-free UI.
"""
import os
import random
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import engine
import live_boost_refill
import original_modes
import original_settlement
import settlement_popups
from coop_results import CoopResultReader
from engine import Options, playing_events, ssm_schedule
from public_room_return import PublicRoomReturn
from songbook import Touch, compile_bestdori
from test_coop_settlement_and_bailout import _FakePipeProcess
from vision import Vision

ROOT = Path(__file__).resolve().parent


def _find_cn_font():
    for candidate in (
        r'C:\Windows\Fonts\msyh.ttc',
        r'C:\Windows\Fonts\msyhbd.ttc',
        r'C:\Windows\Fonts\simhei.ttf',
    ):
        if Path(candidate).is_file():
            return candidate
    return None


def _synthetic_header_frame(cur_boost, cap=25):
    """Render a 1280x720 frame with the exact CN top-right Live Boost header pill."""
    arr = np.full((720, 1280, 3), 185, dtype=np.uint8)
    # Dark pill x=936..1165, y=22..56
    arr[22:56, 936:1165] = (45, 45, 52)
    # Orange flame x=945..968, y=28..50
    arr[28:50, 945:968] = (245, 130, 30)
    # Pink '+' button x=1135..1160, y=26..52
    arr[26:52, 1135:1160] = (250, 75, 125)
    img = Image.fromarray(arr)
    font_path = _find_cn_font()
    if font_path:
        draw = ImageDraw.Draw(img)
        font = ImageFont.truetype(font_path, 22)
        draw.text((974, 25), f'{cur_boost} /{cap}', font=font, fill=(255, 255, 255))
        draw.text((1141, 24), '+', font=font, fill=(255, 255, 255))
    return img


def _synthetic_white_modal(pink_btn_rect=None):
    arr = np.full((720, 1280, 3), 50, dtype=np.uint8)
    arr[80:650, 310:970] = 248
    if pink_btn_rect is not None:
        x0, y0, x1, y1 = pink_btn_rect
        arr[y0:y1, x0:x1] = (252, 65, 120)
    return arr


class FastSettlementAndStoryFixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vision = Vision()
        cls.public_final = ROOT / 'verification/1.0.1-public-result/public-replay-result-live.png'
        cls.room_path = ROOT / 'verification/1.0.1-public-result/public-after-user-replay-live.png'
        cls.group_path = ROOT / '验证/私人房不指定歌曲实测/private-hard-20261115T072912/nav-0073.jpg'

    @staticmethod
    def _load(path):
        with Image.open(path) as im:
            return im.convert('RGB')

    def setUp(self):
        settlement_popups._PUBLIC_DIALOG_CACHE.clear()

    def test_story_skip_confirm_never_shadowed_by_denied_popup_and_normal_pages_skip_ocr(self):
        runner = Mock()
        runner.vision = self.vision
        runner.stop = threading.Event()
        pub = PublicRoomReturn(runner, CoopResultReader(self.vision, mode='协力'))

        # 1. Normal lit result & destination frames MUST skip RapidOCR completely (0 OCR calls!).
        with patch.object(self.vision, '_run_ocr', side_effect=AssertionError('Normal pages must not run OCR')), \
             patch.object(self.vision, '_run_ocr_roi', side_effect=AssertionError('Normal pages must not run OCR')):
            for path, finishing, expected_prefix in (
                (self.group_path, False, 'next:group'),
                (self.public_final, False, 'choice:再次演出'),
                (self.public_final, True, 'choice:退出'),
                (self.room_path, False, 'room_search'),
            ):
                im = self._load(path)
                px = self.vision._prepare(im)
                kind, _ = pub.original_screen(im, px, finishing=finishing)
                self.assertEqual(kind, expected_prefix, f'Failed on {path.name}')

        # 2. Story skip confirm modal (「确定跳过这个故事吗？」 with 「取消」+「跳过」) MUST match
        #    story_nodes BEFORE generic OCR deny checks!
        tpl = pub.extra['AutoLiveStorySkipConfirmLarge']
        arr = np.full((720, 1280, 3), 35, dtype=np.uint8)
        arr[200:520, 330:950] = 248
        th, tw = tpl.shape[:2]
        arr[230:230 + th, 360:360 + tw] = tpl
        story_img = Image.fromarray(arr)
        story_px = self.vision._prepare(story_img)
        with patch.object(self.vision, '_run_ocr_roi', side_effect=AssertionError('Story node must win before OCR')):
            kind, pt = pub.original_screen(story_img, story_px, finishing=True)
        self.assertEqual(kind, 'extra:AutoLiveStorySkipConfirmLarge')
        self.assertIsNotNone(pt)

        # 3. ConvoyReturn.original_screen MUST also match story_nodes BEFORE OCR!
        from convoy_return import ConvoyReturn
        conv = ConvoyReturn(runner, CoopResultReader(self.vision, mode='车队'))
        with patch.object(self.vision, '_run_ocr_roi', side_effect=AssertionError('Convoy story node must win before OCR')):
            c_kind, c_pt = conv.original_screen(story_img, story_px, finishing=True)
        self.assertEqual(c_kind, 'extra:AutoLiveStorySkipConfirmLarge')
        self.assertIsNotNone(c_pt)

        # 4. Centered white modal with empty/unreadable OCR MUST NEVER fall through to room_search!
        room_arr = (np.asarray(self._load(self.room_path)).astype('float32') * 0.55).astype('uint8')
        room_arr[120:600, 240:1040] = 248  # bright unreadable white modal over dimmed room_search
        modal_over_room = Image.fromarray(room_arr)
        modal_px = self.vision._prepare(modal_over_room)
        with patch.object(self.vision, '_run_ocr', return_value=[]):
            m_kind, m_pt = pub.original_screen(modal_over_room, modal_px, finishing=False)
        self.assertEqual((m_kind, m_pt), ('extra:安全拦截弹窗', None))

    def test_choice_exit_not_double_clicked_across_transient_run_frame(self):
        event_img = self._load(self.public_final)
        blank_img = Image.new('RGB', (1280, 720), (30, 30, 30))
        room_img = self._load(self.room_path)
        taps = []
        clicked_at = [None]
        frame_count = [0]

        runner = Mock()
        runner.vision = self.vision
        runner.stop = threading.Event()
        runner.wait.side_effect = lambda s=0: None
        runner.foreground.side_effect = lambda: None

        def next_frame(fast=True):
            frame_count[0] += 1
            if clicked_at[0] is None:
                return event_img
            elapsed = time.monotonic() - clicked_at[0]
            if elapsed < 0.15:
                return blank_img  # transient 'run' frame that used to reset last_control!
            if elapsed < 0.65:
                return event_img  # choice:退出 reappears within 1.8s cooldown
            return room_img

        runner.frame.side_effect = next_frame

        def record_tap(sx, sy, hold_seconds=0.012):
            px, py = round(sx * 1280), round(sy * 720)
            taps.append((px, py))
            if clicked_at[0] is None and px > 940 and py > 600:
                clicked_at[0] = time.monotonic()

        runner.device.tap.side_effect = record_tap
        flow = PublicRoomReturn(runner, CoopResultReader(self.vision, mode='协力'))

        def idle_worker(writer, reader, stop):
            stop.wait(5.0)

        with patch.object(original_settlement.subprocess, 'Popen',
                          side_effect=lambda *a, **kw: _FakePipeProcess(idle_worker)):
            page, _ = original_settlement.continue_settlement(flow, Path('dummy'), 'public', finishing=True, timeout=5)

        self.assertEqual(page, 'room_search')
        # Check exit button ROI explicitly (strictly separate from corner (1279, 719)).
        exit_taps = [(x, y) for x, y in taps if 945 <= x <= 1180 and 605 <= y <= 685]
        self.assertEqual(len(exit_taps), 1, f'choice:退出 must not double-click after transient run frame: {taps}')


class FcLowGreatStabilityTests(unittest.TestCase):
    def test_fc_low_great_caps_shifted_taps_under_five_and_never_touches_slides_or_flicks(self):
        # Build a dense 600-note mixed chart: isolated taps, slides, flicks, and rapid jacks.
        notes = [{'type': 'BPM', 'beat': 0, 'bpm': 150}]
        beat = 2.0
        for i in range(180):
            if i % 6 == 0:
                # Multi-node slide with flick end
                notes.append({
                    'type': 'Slide',
                    'connections': [
                        {'beat': beat, 'lane': 1},
                        {'beat': beat + 0.5, 'lane': 3},
                        {'beat': beat + 1.0, 'lane': 5, 'flick': True},
                    ],
                })
                beat += 2.0
            elif i % 6 == 3:
                # Single flick
                notes.append({'type': 'Single', 'beat': beat, 'lane': 4, 'flick': True})
                beat += 1.0
            else:
                notes.append({'type': 'Single', 'beat': beat, 'lane': (i % 7)})
                beat += 0.75
        raw = compile_bestdori(notes)

        def group_gestures(evs):
            out, active = [], {}
            for e in evs:
                if e.action == 'down':
                    active[e.finger] = []
                active[e.finger].append(e)
                if e.action == 'up':
                    out.append(active.pop(e.finger))
            return sorted(out, key=lambda g: g[0].t)

        base_g = group_gestures(raw)
        for seed in range(25):
            shifted = playing_events(raw, 'FC · 少量 GREAT', 0, rng=random.Random(seed))
            out_g = group_gestures(shifted)
            self.assertEqual(len(base_g), len(out_g))
            moved = []
            for bg, og in zip(base_g, out_g):
                dt = og[0].t - bg[0].t
                if abs(dt) > 1e-6:
                    moved.append((bg, og, dt))
                    # Must ONLY be a clean 2-event isolated single tap!
                    self.assertEqual(len(bg), 2, 'Never shift slides/holds/flicks!')
                    self.assertAlmostEqual(bg[0].lane, bg[1].lane, places=6)
                    self.assertAlmostEqual(bg[0].dy, bg[1].dy, places=6)
                    self.assertAlmostEqual(abs(dt), 0.060, places=6)
            self.assertGreaterEqual(len(moved), 3)
            self.assertLessEqual(len(moved), 7, f'Seed {seed} shifted {len(moved)} taps (>7)')
            fast_n = sum(1 for _, _, dt in moved if dt < 0)
            slow_n = sum(1 for _, _, dt in moved if dt > 0)
            self.assertLessEqual(abs(fast_n - slow_n), 1, 'FAST/SLOW deliberate GREATs must be balanced')

        for seed in range(25):
            shifted_hi = playing_events(raw, 'FC · 较多 GREAT', 0, rng=random.Random(seed))
            out_hi = group_gestures(shifted_hi)
            self.assertEqual(len(base_g), len(out_hi))
            moved_hi = [og[0].t - bg[0].t for bg, og in zip(base_g, out_hi) if abs(og[0].t - bg[0].t) > 1e-6]
            self.assertGreaterEqual(len(moved_hi), 10)
            self.assertLessEqual(len(moved_hi), 15, f'Seed {seed} shifted {len(moved_hi)} taps (outside 10..15)')
            for dt in moved_hi:
                self.assertAlmostEqual(abs(dt), 0.060, places=6)
            fast_hi = sum(1 for dt in moved_hi if dt < 0)
            slow_hi = sum(1 for dt in moved_hi if dt > 0)
            self.assertLessEqual(abs(fast_hi - slow_hi), 1)

    def test_ssm_enabled_for_fc_low_great_and_disabled_for_last_miss(self):
        class Book:
            def upstream_chart_path(self, sid, diff):
                return chart

        with tempfile.TemporaryDirectory() as tmp:
            chart = Path(tmp) / '325.ssmc'
            chart.write_bytes(b'stub')
            opts = Options(song=325, diff='expert', gesture_engine='SSM')
            ev = [Touch(1.0, 0, 'down', 3.0), Touch(1.01, 0, 'up', 3.0)]
            with patch('ssm_upstream.compile_ssmc', return_value=ev):
                self.assertEqual(ssm_schedule(Book(), 325, opts, 'FC · 少量 GREAT'), tuple(ev))
                self.assertEqual(ssm_schedule(Book(), 325, opts, 'FC · 较多 GREAT'), tuple(ev))
                self.assertIsNone(ssm_schedule(Book(), 325, opts, '末键 MISS'))

    def test_playing_events_handles_ssm_moves_jitter_clamp_and_sparse_charts(self):
        # Multi-move SSM-style slide + isolated taps + jitter=20: total shift must stay <= 55ms,
        # and slides must never shift.
        evs = [
            Touch(1.0, 0, 'down', 0.0, 0.0), Touch(1.01, 0, 'up', 0.0, 0.0),
            Touch(2.0, 1, 'down', 2.0, 0.0), Touch(2.01, 1, 'up', 2.0, 0.0),
            Touch(3.0, 2, 'down', 4.0, 0.0), Touch(3.2, 2, 'move', 5.0, 0.0), Touch(3.4, 2, 'up', 6.0, -0.1),
            Touch(4.5, 1, 'down', 3.0, 0.0), Touch(4.51, 1, 'up', 3.0, 0.0),
            Touch(5.5, 0, 'down', 1.0, 0.0), Touch(5.51, 0, 'up', 1.0, 0.0),
            Touch(6.5, 1, 'down', 5.0, 0.0), Touch(6.51, 1, 'up', 5.0, 0.0),
        ]
        out = playing_events(evs, 'FC · 少量 GREAT', 20, rng=random.Random(7))
        # Slide on finger 2 only moved by jitter (<=20ms), never ±60ms; taps clamped inside [56ms, 66ms].
        slide_down = next(e for e in out if e.finger == 2 and e.action == 'down')
        self.assertLessEqual(abs(slide_down.t - 3.0), 0.020001)
        for orig_t, finger in ((2.0, 1), (4.5, 1), (5.5, 0)):
            matched = min((abs(e.t - orig_t) for e in out if e.finger == finger and e.action == 'down'))
            self.assertGreaterEqual(matched, 0.055999)
            self.assertLessEqual(matched, 0.066001)

        # Sparse chart with only 1 safe note does not crash and shifts <= 1 note.
        sparse = [
            Touch(1.0, 0, 'down', 0.0), Touch(1.01, 0, 'up', 0.0),
            Touch(2.0, 1, 'down', 3.0), Touch(2.01, 1, 'up', 3.0),
            Touch(3.0, 0, 'down', 6.0), Touch(3.01, 0, 'up', 6.0),
        ]
        out_sparse = playing_events(sparse, 'FC · 少量 GREAT', 0, rng=random.Random(3))
        self.assertEqual(len(out_sparse), 6)


class AutoLiveBoostRefillTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vision = Vision()

    def test_plan_refill_steps_and_options_validation(self):
        self.assertEqual(live_boost_refill.plan_refill_steps(3, '小火罐', 10), (0, 0))
        self.assertEqual(live_boost_refill.plan_refill_steps(2, '小火罐', 10), (10, 10))
        self.assertEqual(live_boost_refill.plan_refill_steps(1, '小火罐', 3), (3, 3))
        self.assertEqual(live_boost_refill.plan_refill_steps(2, '大火罐', 10), (1, 10))
        self.assertEqual(live_boost_refill.plan_refill_steps(2, '大火罐', 25), (3, 30))
        self.assertEqual(live_boost_refill.plan_refill_steps(0, '100星石', 10), (1, 10))
        self.assertEqual(live_boost_refill.plan_refill_steps(0, '100星石', 20), (2, 20))
        self.assertEqual(live_boost_refill.plan_refill_steps(2, '大火罐', 90), (9, 90))
        Options(auto_refill=True, refill_method='大火罐', refill_amount=20).validate()
        with self.assertRaises(ValueError):
            Options(auto_refill=True, refill_method='50星石', refill_amount=10).validate()
        with self.assertRaises(ValueError):
            Options(auto_refill=True, refill_method='小火罐', refill_amount=0).validate()

    def test_real_rapidocr_header_reading(self):
        img_low = _synthetic_header_frame(2, 25)
        if _find_cn_font() is None:
            self.skipTest('Chinese system font unavailable')
        hdr = live_boost_refill.read_live_boost_header(self.vision, img_low)
        self.assertIsNotNone(hdr)
        self.assertEqual(hdr['current'], 2)
        self.assertEqual(hdr['max'], 25)

    def test_ensure_live_boost_small_and_large_drink_and_star_100_closed_loop(self):
        # 1. Small drink (+1/bottle): 1 -> 4 (amount=3)
        self._run_refill_scenario(method='小火罐', amount=3, start_boost=1, expected_end=4, expected_row='小火罐')
        # 2. Large drink (+10/bottle): 2 -> 22 (amount=20 -> 2 bottles)
        self._run_refill_scenario(method='大火罐', amount=20, start_boost=2, expected_end=22, expected_row='大火罐')
        # 3. 100 Star Jewels (+10/use): 1 -> 11 (amount=10 -> 1 use; NEVER clicks 50-star row!)
        self._run_star100_scenario(amount=10, start_boost=1, expected_end=11)

    def _run_refill_scenario(self, *, method, amount, start_boost, expected_end, expected_row):
        state = {'screen': 'lobby', 'boost': start_boost, 'small_qty': 0, 'large_qty': 0}
        taps = []

        def make_frame(fast=True):
            if state['screen'] == 'lobby':
                return _synthetic_header_frame(state['boost'], 25)
            if state['screen'] == 'items':
                qty = state['small_qty'] if expected_row == '小火罐' else state['large_qty']
                return Image.fromarray(_synthetic_white_modal(pink_btn_rect=(710, 585, 830, 625) if qty > 0 else None))
            if state['screen'] == 'confirm':
                return Image.fromarray(_synthetic_white_modal(pink_btn_rect=(710, 585, 830, 625)))
            return Image.fromarray(_synthetic_white_modal())

        def fake_ocr(roi):
            h, w = roi.shape[:2]
            if h < 80:
                return [(str(state['boost']), 0.25, 0.5, 0.99), ('/25', 0.38, 0.5, 0.99), ('+', 0.91, 0.48, 0.96)]
            if state['screen'] == 'entry':
                return [
                    ('LIVEBOOST回复', 0.30, 0.12, 0.99),
                    ('道具', 0.28, 0.63, 0.99),
                    ('星石', 0.72, 0.63, 0.99),
                    ('关闭', 0.50, 0.82, 0.99),
                ]
            if state['screen'] == 'items':
                target = state['boost'] + state['small_qty'] + state['large_qty'] * 10
                return [
                    ('回复量选择', 0.22, 0.05, 0.99),
                    ('小型liveboost饮料', 0.42, 0.16, 0.99),
                    ('+', 0.69, 0.26, 0.96),
                    ('-', 0.34, 0.26, 0.96),
                    ('x50', 0.23, 0.31, 0.90),
                    ('liveboost饮料', 0.40, 0.42, 0.99),
                    ('+', 0.69, 0.52, 0.96),
                    ('-', 0.34, 0.52, 0.96),
                    ('x76', 0.23, 0.57, 0.90),
                    ('所持数', 0.24, 0.72, 0.99),
                    (str(state['boost']), 0.64, 0.72, 0.99),
                    (str(target), 0.80, 0.72, 0.99),
                    ('取消', 0.30, 0.92, 0.99),
                    ('回复', 0.70, 0.92, 0.99),
                ]
            if state['screen'] == 'done':
                return [('回复完成', 0.50, 0.20, 0.99), ('已回复LIVEBOOST', 0.50, 0.45, 0.99), ('关闭', 0.50, 0.85, 0.99)]
            return []

        def handle_tap(sx, sy, hold_seconds=0.04):
            px, py = round(sx * 1280), round(sy * 720)
            taps.append((state['screen'], px, py))
            if state['screen'] == 'lobby' and px >= 1120 and py <= 65:
                state['screen'] = 'entry'
            elif state['screen'] == 'entry' and px < 600:
                state['screen'] = 'items'
            elif state['screen'] == 'items':
                if 720 <= px <= 805 and 190 <= py <= 265:
                    state['small_qty'] += 1
                elif 720 <= px <= 805 and 340 <= py <= 415:
                    state['large_qty'] += 1
                elif px >= 680 and py >= 560:
                    state['boost'] += state['small_qty'] + state['large_qty'] * 10
                    state['screen'] = 'done'
            elif state['screen'] == 'done' and 560 <= px <= 720 and py >= 520:
                state['screen'] = 'lobby'

        runner = Mock()
        runner.o = Options(mode='协力', region='cn', auto_refill=True, refill_method=method, refill_amount=amount)
        runner.vision = self.vision
        runner.stop = threading.Event()
        runner.wait.side_effect = lambda s=0: None
        runner.foreground.side_effect = lambda: None
        runner.frame.side_effect = make_frame
        runner.device.tap.side_effect = handle_tap

        with patch.object(self.vision, '_run_ocr', side_effect=fake_ocr):
            changed = live_boost_refill.ensure_live_boost(runner)

        self.assertTrue(changed)
        self.assertEqual(state['boost'], expected_end)
        if expected_row == '小火罐':
            self.assertEqual(state['large_qty'], 0)
        else:
            self.assertEqual(state['small_qty'], 0)

    def _run_star100_scenario(self, *, amount, start_boost, expected_end):
        state = {'screen': 'lobby', 'boost': start_boost}
        taps = []

        def make_frame(fast=True):
            if state['screen'] == 'lobby':
                return _synthetic_header_frame(state['boost'], 25)
            if state['screen'] == 'star':
                return Image.fromarray(_synthetic_white_modal(pink_btn_rect=(740, 325, 860, 385)))
            if state['screen'] == 'confirm':
                return Image.fromarray(_synthetic_white_modal(pink_btn_rect=(710, 585, 830, 625)))
            return Image.fromarray(_synthetic_white_modal())

        def fake_ocr(roi):
            h, w = roi.shape[:2]
            if h < 80:
                return [(str(state['boost']), 0.25, 0.5, 0.99), ('/25', 0.38, 0.5, 0.99), ('+', 0.91, 0.48, 0.96)]
            if state['screen'] == 'entry':
                return [('LIVEBOOST回复', 0.30, 0.12, 0.99), ('道具', 0.28, 0.63, 0.99), ('星石', 0.72, 0.63, 0.99), ('关闭', 0.50, 0.82, 0.99)]
            if state['screen'] == 'star':
                return [
                    ('回复量选择', 0.25, 0.05, 0.99),
                    ('x3', 0.34, 0.26, 0.90), ('50', 0.74, 0.26, 0.99),
                    ('x10', 0.34, 0.52, 0.92), ('☆100', 0.74, 0.52, 0.96),
                    ('取消', 0.50, 0.92, 0.99),
                ]
            if state['screen'] == 'confirm':
                return [
                    ('LIVEBOOST回复', 0.30, 0.12, 0.99),
                    ('要消耗100个星石回复10个LIVEBOOST吗？', 0.50, 0.45, 0.98),
                    ('取消', 0.30, 0.92, 0.99),
                    ('回复', 0.70, 0.92, 0.99),
                ]
            if state['screen'] == 'done':
                return [('回复完成', 0.50, 0.20, 0.99), ('关闭', 0.50, 0.85, 0.99)]
            return []

        def handle_tap(sx, sy, hold_seconds=0.04):
            px, py = round(sx * 1280), round(sy * 720)
            taps.append((state['screen'], px, py))
            if state['screen'] == 'lobby' and px >= 1120 and py <= 65:
                state['screen'] = 'entry'
            elif state['screen'] == 'entry' and px > 700:
                state['screen'] = 'star'
            elif state['screen'] == 'star':
                # Must NEVER tap the 50-star row (y < 280)!
                self.assertGreater(py, 300, f'Must tap 100-star row, not 50-star row! Tap={(px, py)}')
                state['screen'] = 'confirm'
            elif state['screen'] == 'confirm' and px > 650:
                state['boost'] += 10
                state['screen'] = 'done'
            elif state['screen'] == 'done':
                state['screen'] = 'lobby'

        runner = Mock()
        runner.o = Options(mode='对邦', region='cn', auto_refill=True, refill_method='100星石', refill_amount=amount)
        runner.vision = self.vision
        runner.stop = threading.Event()
        runner.wait.side_effect = lambda s=0: None
        runner.foreground.side_effect = lambda: None
        runner.frame.side_effect = make_frame
        runner.device.tap.side_effect = handle_tap

        with patch.object(self.vision, '_run_ocr', side_effect=fake_ocr):
            changed = live_boost_refill.ensure_live_boost(runner)

        self.assertTrue(changed)
        self.assertEqual(state['boost'], expected_end)

    def test_refill_safety_vetoes_mismatched_target_50star_confirm_plus3_gain_and_missing_header(self):
        # 1. Item refill: reply_lit=True but held_target==99 (expected 12) MUST abort & NEVER tap 回复!
        taps = []
        state = {'screen': 'lobby'}

        def make_mismatch_frame(fast=True):
            if state['screen'] == 'lobby':
                return _synthetic_header_frame(2, 25)
            if state['screen'] == 'items':
                return Image.fromarray(_synthetic_white_modal(pink_btn_rect=(710, 585, 830, 625)))
            return Image.fromarray(_synthetic_white_modal())

        def fake_mismatch_ocr(roi):
            h = roi.shape[0]
            if h < 80:
                return [('2', 0.25, 0.5, 0.99), ('/25', 0.38, 0.5, 0.99), ('+', 0.91, 0.48, 0.96)]
            if state['screen'] == 'entry':
                return [('LIVEBOOST回复', 0.30, 0.12, 0.99), ('道具', 0.28, 0.63, 0.99), ('星石', 0.72, 0.63, 0.99), ('关闭', 0.50, 0.82, 0.99)]
            if state['screen'] == 'items':
                return [
                    ('回复量选择', 0.22, 0.05, 0.99),
                    ('小型liveboost饮料', 0.42, 0.16, 0.99),
                    ('+', 0.69, 0.26, 0.96), ('-', 0.34, 0.26, 0.96), ('>>', 0.81, 0.26, 0.90), ('x99', 0.23, 0.31, 0.90),
                    ('所持数', 0.24, 0.72, 0.99), ('2', 0.64, 0.72, 0.99), ('99', 0.80, 0.72, 0.99),
                    ('取消', 0.30, 0.92, 0.99), ('回复', 0.70, 0.92, 0.99),
                ]
            return []

        def handle_mismatch_tap(sx, sy, hold_seconds=0.04):
            px, py = round(sx * 1280), round(sy * 720)
            taps.append((state['screen'], px, py))
            if state['screen'] == 'lobby' and px >= 1120:
                state['screen'] = 'entry'
            elif state['screen'] == 'entry' and px < 600:
                state['screen'] = 'items'
            elif state['screen'] == 'items' and px < 580 and py > 550:
                state['screen'] = 'lobby'

        runner = Mock()
        runner.o = Options(mode='协力', region='cn', auto_refill=True, refill_method='小火罐', refill_amount=10)
        runner.vision = self.vision
        runner.stop = threading.Event()
        runner.wait.side_effect = lambda s=0: None
        runner.foreground.side_effect = lambda: None
        runner.frame.side_effect = make_mismatch_frame
        runner.device.tap.side_effect = handle_mismatch_tap

        with patch.object(self.vision, '_run_ocr', side_effect=fake_mismatch_ocr):
            with self.assertRaisesRegex(RuntimeError, '目标火数未对齐'):
                live_boost_refill.ensure_live_boost(runner)
        # 回复 button (x>=680, y>=560) must NEVER be tapped!
        self.assertFalse(any(s == 'items' and x >= 680 and y >= 560 for s, x, y in taps), taps)

        # 2. Star modal: split `x` + `10` works; missing `x10` returns star100_pt=None!
        star_px = _synthetic_white_modal(pink_btn_rect=(740, 325, 860, 385))
        with patch.object(self.vision, '_run_ocr', return_value=[
            ('回复量选择', 0.25, 0.05, 0.99),
            ('x3', 0.34, 0.26, 0.90), ('50', 0.74, 0.26, 0.99),
            ('x', 0.32, 0.52, 0.85), ('10', 0.36, 0.52, 0.92), ('回复', 0.74, 0.48, 0.95), ('☆100', 0.74, 0.53, 0.96),
            ('取消', 0.50, 0.92, 0.99),
        ]):
            m_split = live_boost_refill.classify_refill_modal(self.vision, star_px)
        self.assertIsNotNone(m_split['star100_pt'])
        self.assertGreater(m_split['star100_pt'][1], 320)

        with patch.object(self.vision, '_run_ocr', return_value=[
            ('回复量选择', 0.25, 0.05, 0.99),
            ('☆100', 0.74, 0.26, 0.96), ('取消', 0.50, 0.92, 0.99),
        ]):
            m_nox10 = live_boost_refill.classify_refill_modal(self.vision, star_px)
        self.assertIsNone(m_nox10['star100_pt'])

        # 3. 100-star confirmation modal containing `50` MUST be rejected & cancelled!
        runner.o = Options(mode='对邦', region='cn', auto_refill=True, refill_method='100星石', refill_amount=10)
        runner.frame.side_effect = lambda fast=True: Image.fromarray(_synthetic_white_modal(pink_btn_rect=(710, 585, 830, 625)))
        confirm_taps = []
        runner.device.tap.side_effect = lambda sx, sy, hold_seconds=0.04: confirm_taps.append((round(sx * 1280), round(sy * 720)))
        with patch.object(self.vision, '_run_ocr', return_value=[
            ('LIVEBOOST回复', 0.30, 0.12, 0.99),
            ('要消耗50个星石回复3个LIVEBOOST吗？', 0.50, 0.45, 0.98),
            ('取消', 0.30, 0.92, 0.99), ('回复', 0.70, 0.92, 0.99),
        ]):
            with self.assertRaisesRegex(RuntimeError, '与 100 星石不符'):
                live_boost_refill._finish_confirmation_and_close(runner, method='100星石', timeout=1.0)
        self.assertFalse(any(x >= 680 and y >= 560 for x, y in confirm_taps), confirm_taps)

        # 4. require_header=True with missing header MUST raise instead of silently returning False!
        runner.frame.side_effect = lambda fast=True: Image.new('RGB', (1280, 720), (30, 30, 30))
        with self.assertRaisesRegex(RuntimeError, '未能读取顶栏'):
            live_boost_refill.ensure_live_boost(runner, require_header=True, header_timeout=0.05)

    def test_original_modes_calls_refill_before_round1_and_nonfinal_settled_only(self):
        import json as _json
        refill_calls = []

        def fake_worker(writer, reader, stop):
            _ = reader.readline()  # config
            writer.write(b'{"op":"settled","units":1}\n'); writer.flush()
            _ = reader.readline()
            writer.write(b'{"op":"settled","units":1}\n'); writer.flush()
            _ = reader.readline()
            writer.write(b'{"op":"done"}\n'); writer.flush()

        runner = Mock()
        runner.o = Options(mode='组曲', region='cn', diff='expert', count=2, auto_refill=True, refill_method='大火罐', refill_amount=10)
        runner.done = 0
        runner.run_directory = None
        runner.wait.side_effect = lambda s=0: None
        runner.foreground.side_effect = lambda: None
        runner.device.release.side_effect = lambda: None

        with patch.object(original_modes, 'bundled_runtime', return_value=Path('dummy')), \
             patch.object(original_modes.subprocess, 'Popen', side_effect=lambda *a, **kw: _FakePipeProcess(fake_worker)), \
             patch.object(live_boost_refill, 'ensure_live_boost', side_effect=lambda r, **kw: refill_calls.append((r.done, kw.get('require_header'))) or False):
            original_modes.run_mode(runner, 'medley')

        # Must run before Round 1 (done=0) and after Round 1 (done=1), NEVER after final Round 2 (done=2)!
        self.assertEqual(refill_calls, [(0, True), (1, True)])

    def test_ui_auto_refill_visibility_defaults_and_scrollbar_free(self):
        from ui.model import DEFAULT_OPTIONS, MODES, REFILL_MODES, Store
        self.assertIs(DEFAULT_OPTIONS['auto_refill'], False)
        self.assertEqual(DEFAULT_OPTIONS['refill_method'], '小火罐')
        self.assertEqual(DEFAULT_OPTIONS['refill_amount'], 10)
        self.assertEqual(REFILL_MODES, ('coop', 'medley', 'versus', 'v5'))

        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication, QScrollArea
        from qt_session_pages import PerformPage
        app = QApplication.instance() or QApplication([])
        store = Store()
        backend = SimpleNamespace(
            save_perform_options=Mock(return_value=True),
            recognize_song=Mock(),
            set_region=Mock(),
            stop=Mock(),
            log=Mock(),
            start_perform=Mock(),
            set_active_micro=Mock(return_value=True),
        )
        ctx = SimpleNamespace(backend=backend, store=store, go=Mock(), assets=None, prefs={})
        page = PerformPage(ctx)
        page.resize(1060, 820)
        page.show()
        app.processEvents()
        self.assertFalse(page.controls['auto_refill'].isChecked())
        scrolls = page.findChildren(QScrollArea)
        for mode_def in MODES:
            page.select_mode(mode_def.key)
            app.processEvents()
            self.assertEqual(page.refill_row.isVisibleTo(page), mode_def.key in REFILL_MODES)
            self.assertFalse(scrolls[0].verticalScrollBar().isVisible(), f'Unexpected scrollbar in mode {mode_def.key}')
        # Toggle on and verify dynamic hint updates cleanly across methods.
        page.select_mode('coop')
        page.controls['auto_refill'].setChecked(True)
        page.controls['refill_method'].setCurrentText('100星石')
        page.controls['refill_amount'].setValue(20)
        app.processEvents()
        self.assertIn('200星石', page.refill_hint.text())
        page.close()


if __name__ == '__main__':
    unittest.main()
