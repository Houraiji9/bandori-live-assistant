"""Regression tests for 1.0.23: new-event settlement popups, event-agnostic footer, and anti-stall recovery."""
import os
import subprocess
from types import SimpleNamespace
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import original_settlement
from convoy_return import ConvoyReturn
from coop_results import CoopResultReader
from public_room_return import PublicRoomReturn
import settlement_popups
from settlement_popups import public_settlement_popup_scan
from test_coop_settlement_and_bailout import _FakePipeProcess
from vision import Vision

ROOT = Path(__file__).resolve().parent


def _settlement_process(*, side_effect):
    local_api = SimpleNamespace(PIPE=subprocess.PIPE,
                                CREATE_NO_WINDOW=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                                Popen=Mock(side_effect=side_effect))
    return patch.object(original_settlement, 'subprocess', local_api)


def _synthetic_modal_frame(*, white_fill='full', button_x=640, button_y=545, banner_color=(230, 120, 160)):
    """Build a 1280x720 frame with a centered bright white modal dialog."""
    arr = np.full((720, 1280, 3), 40, dtype=np.uint8)
    # Centered modal: x=240..1040 (w=800 => 200 in ::4), y=120..600 (h=480 => 120 in ::4)
    arr[120:600, 240:1040] = 248
    if white_fill == 'colorful_banner':
        # Paint a large colorful event banner inside the modal so white ratio ~0.46 (<0.57)
        # while keeping top/bottom modal borders bright white.
        arr[175:455, 290:990] = banner_color
    # Bright button pill at (button_x, button_y)
    arr[button_y - 18:button_y + 18, button_x - 65:button_x + 65] = (250, 90, 145)
    return arr


def _find_cn_font():
    for candidate in (
        r'C:\Windows\Fonts\msyh.ttc',
        r'C:\Windows\Fonts\msyhbd.ttc',
        r'C:\Windows\Fonts\simhei.ttf',
        r'C:\Windows\Fonts\simsun.ttc',
    ):
        if Path(candidate).is_file():
            return candidate
    return None


def _render_cn_modal(title, body_lines, buttons, *, colorful=True, banner_color=(235, 195, 210)):
    """Render a realistic 1280x720 CN modal frame with crisp Chinese text for live RapidOCR tests."""
    font_path = _find_cn_font()
    if not font_path:
        return None
    arr = np.full((720, 1280, 3), 45, dtype=np.uint8)
    arr[120:600, 240:1040] = 248
    if colorful:
        arr[195:465, 290:990] = banner_color
    img = Image.fromarray(arr)
    draw = ImageDraw.Draw(img)
    title_font = ImageFont.truetype(font_path, 34)
    body_font = ImageFont.truetype(font_path, 30)
    btn_font = ImageFont.truetype(font_path, 28)

    def draw_centered(text, cx, cy, font, fill):
        bbox = draw.textbbox((0, 0), text, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text((cx - tw // 2, cy - th // 2), text, font=font, fill=fill)

    draw_centered(title, 640, 158, title_font, (45, 45, 55))
    for i, line in enumerate(body_lines):
        draw_centered(line, 640, 265 + i * 56, body_font, (35, 35, 45))
    for label, bx, by, fill in buttons:
        draw.rounded_rectangle((bx - 88, by - 26, bx + 88, by + 26), radius=12, fill=fill)
        draw_centered(label, bx, by - 2, btn_font, (255, 255, 255))
    return np.asarray(img)


class NewEventSettlementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vision = Vision()
        cls.public_final = ROOT / 'verification/1.0.1-public-result/public-replay-result-live.png'
        cls.room_path = ROOT / 'verification/1.0.1-public-result/public-after-user-replay-live.png'
        cls.group_path = ROOT / '验证/私人房不指定歌曲实测/private-hard-20261115T072912/nav-0073.jpg'
        cls.rehearsal_path = ROOT / '验证/公开自由房双局/gate-rehearsal-1794732783693/actual-judgments.png'

    @staticmethod
    def _load(path):
        with Image.open(path) as im:
            return im.convert('RGB')

    def setUp(self):
        settlement_popups._PUBLIC_DIALOG_CACHE.clear()

    def test_event_agnostic_coop_footer_handles_new_event_layout_for_replay_and_exit(self):
        runner = Mock()
        runner.vision = self.vision
        runner.stop = threading.Event()
        pub = PublicRoomReturn(runner, CoopResultReader(self.vision, mode='协力'))

        # Mask out the old Challenge-Live left-side markers (event-basic/score/gain)
        # so group_result() returns None — simulating a brand-new event type layout!
        im = self._load(self.public_final)
        arr = np.asarray(im).copy()
        arr[160:360, 100:310] = 240
        new_event_img = Image.fromarray(arr)
        new_event_px = self.vision._prepare(new_event_img)
        self.assertIsNone(pub.results.group_result(new_event_px))

        # Continuation (finishing=False) detects 再次演出 cleanly.
        kind, pt = pub.original_screen(new_event_img, new_event_px, finishing=False)
        self.assertEqual(kind, 'choice:再次演出')
        self.assertIsNotNone(pt)
        self.assertTrue(700 < pt[0] < 920 and 605 < pt[1] < 685)

        # Finishing (finishing=True) detects 退出 (结算确定) strictly right of Replay ROI (>940).
        f_kind, f_pt = pub.original_screen(new_event_img, new_event_px, finishing=True)
        self.assertEqual(f_kind, 'choice:退出')
        self.assertIsNotNone(f_pt)
        self.assertTrue(947 <= f_pt[0] < 1180 and 605 < f_pt[1] < 685)

        # If 结算确定 is lit during continuation but 再次演出 is absent, must return non-permissive
        # ('wait:confirm_only', None) so native worker cannot tap Exit or fall through to next:coop_extra.
        with patch.object(pub, '_again_control', return_value=None):
            self.assertEqual(pub.original_screen(new_event_img, new_event_px, finishing=False), ('wait:confirm_only', None))

        # Dimmed screen (under a modal) must NOT fire choice:再次演出 or choice:退出.
        dim_img = Image.fromarray((arr.astype('float32') * 0.55).astype('uint8'))
        dim_px = self.vision._prepare(dim_img)
        self.assertEqual(pub.original_screen(dim_img, dim_px, finishing=False), ('run', None))
        self.assertEqual(pub.original_screen(dim_img, dim_px, finishing=True), ('run', None))

        # Solo rehearsal (no MULTI SCORE RANK) must still be rejected.
        reh_img = self._load(self.rehearsal_path)
        self.assertEqual(pub.original_screen(reh_img, self.vision._prepare(reh_img), finishing=False), ('run', None))

    def test_extra_new_event_next_page_detected_in_public_and_convoy(self):
        runner = Mock()
        runner.vision = self.vision
        runner.stop = threading.Event()
        pub = PublicRoomReturn(runner, CoopResultReader(self.vision, mode='协力'))
        conv = ConvoyReturn(runner, CoopResultReader(self.vision, mode='车队'))

        # Mask group-total & badge-1 on group result so group_result() returns None,
        # leaving MULTI SCORE RANK + lit 下一步 (like a new Live Goals progress page).
        arr = np.asarray(self._load(self.group_path)).copy()
        arr[90:155, 90:255] = 240
        arr[415:570, 75:1185] = 240
        extra_img = Image.fromarray(arr)
        extra_px = self.vision._prepare(extra_img)
        self.assertIsNone(pub.results.group_result(extra_px))

        p_kind, p_pt = pub.original_screen(extra_img, extra_px, finishing=False)
        c_kind, c_pt = conv.original_screen(extra_img, extra_px, finishing=False)
        self.assertEqual(p_kind, 'next:coop_extra')
        self.assertEqual(c_kind, 'next:coop_extra')
        self.assertIsNotNone(p_pt)
        self.assertIsNotNone(c_pt)

    def test_public_popup_scan_policies_rewards_denied_edge_cases_and_cache(self):
        # 1. Two-button new-event story unlock modal: [关闭] on left, [前往阅读] on right.
        arr_story = _synthetic_modal_frame(white_fill='colorful_banner', button_x=480, button_y=545)
        fake_ocr = Mock()
        fake_ocr._run_ocr.return_value = [
            ('已解锁活动剧情第1话', 0.50, 0.15, 0.96),
            ('关闭', 0.30, 0.885, 0.97),
            ('前往阅读', 0.70, 0.885, 0.95),
        ]
        res = public_settlement_popup_scan(arr_story, ocr=fake_ocr)
        self.assertIsNotNone(res)
        self.assertEqual(res[0], '通用结算关闭 · 关闭')
        self.assertTrue(465 <= res[1][0] <= 495 and 530 <= res[1][1] <= 560)

        # 2. Free Star Jewel & Live Boost drink reward modals MUST BE ALLOWED!
        for reward_words in (
            [('活动达成报酬', 0.50, 0.15, 0.95), ('星石 × 50', 0.50, 0.45, 0.96), ('OK', 0.50, 0.885, 0.96)],
            [('目标达成报酬', 0.50, 0.15, 0.95), ('小型Live Boost饮料 × 1', 0.50, 0.45, 0.94), ('确定', 0.50, 0.885, 0.96)],
        ):
            settlement_popups._PUBLIC_DIALOG_CACHE.clear()
            arr_ok = _synthetic_modal_frame(white_fill='colorful_banner', button_x=640, button_y=545)
            fake_ocr._run_ocr.return_value = reward_words
            res_ok = public_settlement_popup_scan(arr_ok, ocr=fake_ocr)
            self.assertIsNotNone(res_ok, f'Free reward should be allowed: {reward_words}')
            self.assertEqual(res_ok[1], (640, 545))

        # 3. Quantized ROI cache: subtle animated sparkle/shimmer (+2 RGB delta) hits cache!
        settlement_popups._PUBLIC_DIALOG_CACHE.clear()
        fake_ocr._run_ocr.reset_mock()
        fake_ocr._run_ocr.return_value = [('活动报酬', 0.50, 0.15, 0.95), ('OK', 0.50, 0.885, 0.96)]
        frame_a = _synthetic_modal_frame(white_fill='colorful_banner', button_x=640, button_y=545, banner_color=(226, 114, 162))
        frame_b = _synthetic_modal_frame(white_fill='colorful_banner', button_x=640, button_y=545, banner_color=(229, 118, 165))
        self.assertEqual(public_settlement_popup_scan(frame_a, ocr=fake_ocr)[1], (640, 545))
        self.assertEqual(public_settlement_popup_scan(frame_b, ocr=fake_ocr)[1], (640, 545))
        self.assertEqual(fake_ocr._run_ocr.call_count, 1)

        # 4. Denied dialogs, low-confidence warnings, lone 确定 without body, lone 是,
        #    and off-center non-关闭 button MUST ALL return None (never shadow footers!).
        for bad_words in (
            [('回复Live Boost', 0.5, 0.15, 0.95), ('关闭', 0.3, 0.885, 0.96)],
            [('Live Boost不足', 0.5, 0.15, 0.95), ('确定', 0.5, 0.885, 0.96)],
            [('通信错误，连接中断', 0.5, 0.15, 0.95), ('确定', 0.5, 0.885, 0.96)],
            [('是否再进行一次演出', 0.5, 0.15, 0.95), ('否', 0.3, 0.885, 0.96), ('是', 0.7, 0.885, 0.96)],
            [('消耗星石确认购买', 0.5, 0.15, 0.95), ('确定', 0.5, 0.885, 0.96)],
            [('消耗星石', 0.5, 0.15, 0.62), ('活动', 0.5, 0.35, 0.90), ('确定', 0.5, 0.885, 0.96)],
            [('确定', 0.5, 0.885, 0.97)],  # button-only, no readable body text
            [('是否继续', 0.5, 0.15, 0.95), ('是', 0.5, 0.885, 0.96)],  # lone 是
            [('活动内容', 0.5, 0.15, 0.95), ('是', 0.5, 0.885, 0.96)],  # lone 是 with missed 否
            [('活动内容', 0.5, 0.15, 0.95), ('否', 0.3, 0.885, 0.45), ('确定', 0.5, 0.885, 0.96)],  # low-conf 否 (<0.55)
            [('活动内容', 0.5, 0.15, 0.95), ('确定', 0.72, 0.885, 0.96)],  # off-center non-关闭
        ):
            settlement_popups._PUBLIC_DIALOG_CACHE.clear()
            arr_d = _synthetic_modal_frame(button_x=640, button_y=545)
            fake_ocr._run_ocr.return_value = bad_words
            self.assertIsNone(public_settlement_popup_scan(arr_d, ocr=fake_ocr), f'Should reject {bad_words}')
            self.assertEqual(
                public_settlement_popup_scan(arr_d, ocr=fake_ocr, block_denied=True),
                ('安全拦截弹窗', None),
                f'block_denied=True should veto worker on {bad_words}',
            )

        # 5. Disabled dark-gray button inside a bright white dialog must NOT pass _ocr_button_lit!
        arr_dim_btn = _synthetic_modal_frame(white_fill='full', button_x=640, button_y=545)
        arr_dim_btn[545 - 18:545 + 18, 640 - 65:640 + 65] = (110, 110, 115)
        self.assertFalse(settlement_popups._ocr_button_lit(arr_dim_btn, 640, 545))

        # 6. settlement_context=False (used by coop_startup_action) rejects colorful OCR-only 确定!
        settlement_popups._PUBLIC_DIALOG_CACHE.clear()
        arr_colorful = _synthetic_modal_frame(white_fill='colorful_banner', button_x=640, button_y=545)
        fake_ocr._run_ocr.return_value = [('活动公告通知', 0.50, 0.15, 0.95), ('确定', 0.50, 0.885, 0.96)]
        self.assertIsNone(public_settlement_popup_scan(arr_colorful, ocr=fake_ocr, settlement_context=False))

        # 7. Legacy unlit title match (title, None) must still fall through to OCR button check!
        settlement_popups._PUBLIC_DIALOG_CACHE.clear()
        arr_legacy = _synthetic_modal_frame(white_fill='colorful_banner', button_x=480, button_y=545)
        fake_ocr._run_ocr.return_value = [
            ('达成报酬', 0.50, 0.15, 0.95),
            ('关闭', 0.30, 0.885, 0.97),
            ('前往查看', 0.70, 0.885, 0.95),
        ]
        with patch.object(settlement_popups, 'settlement_popup_scan', return_value=('达成报酬', None)):
            res_leg = public_settlement_popup_scan(arr_legacy, ocr=fake_ocr)
        self.assertEqual(res_leg, ('通用结算关闭 · 关闭', (480, 545)))

    def test_real_rapidocr_new_event_modals_including_star_jewel_story_unlock_and_letterbox(self):
        # Exercise the REAL bundled RapidOCR engine on rendered CN modals with ZERO mocks!
        star_frame = _render_cn_modal(
            '活动达成报酬',
            ['获得以下报酬', '星石 x 50'],
            [('确定', 640, 540, (245, 90, 145))],
        )
        if star_frame is None:
            self.skipTest('Windows Chinese system font unavailable')
        res_star = public_settlement_popup_scan(star_frame, ocr=self.vision)
        self.assertIsNotNone(res_star, 'Real RapidOCR must allow free Star Jewel reward modal')
        self.assertIn('通用结算确认', res_star[0])
        self.assertIsNotNone(res_star[1])
        self.assertTrue(abs(res_star[1][0] - 640) <= 30 and abs(res_star[1][1] - 540) <= 25, res_star)

        # Two-button story unlock modal -> must click left-hand 关闭, NEVER right-hand 前往阅读!
        story_frame = _render_cn_modal(
            '新活动剧情解锁',
            ['已解锁活动剧情第1话'],
            [('关闭', 470, 540, (200, 200, 210)), ('前往阅读', 810, 540, (245, 90, 145))],
        )
        res_story = public_settlement_popup_scan(story_frame, ocr=self.vision)
        self.assertIsNotNone(res_story, 'Real RapidOCR must detect story unlock 关闭')
        self.assertEqual(res_story[0], '通用结算关闭 · 关闭')
        self.assertTrue(abs(res_story[1][0] - 470) <= 35 and abs(res_story[1][1] - 540) <= 25, res_story)

        # Non-identity letterbox content_box on Vision MUST NOT distort ROI OCR coordinates!
        settlement_popups._PUBLIC_DIALOG_CACHE.clear()
        orig_box = self.vision.content_box
        try:
            self.vision.content_box = (0.12, 0.08, 0.88, 0.92)
            res_lb = public_settlement_popup_scan(story_frame, ocr=self.vision)
        finally:
            self.vision.content_box = orig_box
        self.assertIsNotNone(res_lb)
        self.assertTrue(abs(res_lb[1][0] - 470) <= 35 and abs(res_lb[1][1] - 540) <= 25, res_lb)

        # Denied purchase modal with real RapidOCR -> MUST be rejected!
        denied_frame = _render_cn_modal(
            '购买确认',
            ['消耗星石购买道具'],
            [('确定', 640, 540, (245, 90, 145))],
        )
        self.assertIsNone(public_settlement_popup_scan(denied_frame, ocr=self.vision))

    def test_slow_ocr_animated_popups_before_replay_still_click_and_recover(self):
        # Simulate slow OCR (>200ms per frame, well past the old 150ms cutoff) PLUS
        # animated banner color changes that miss the OCR cache on every frame!
        pop_colors = [(230, 120, 160), (190, 145, 220), (160, 200, 235), (240, 175, 110)]
        pop_imgs = [
            Image.fromarray(_synthetic_modal_frame(white_fill='colorful_banner', button_x=480, button_y=545, banner_color=c))
            for c in pop_colors
        ]
        ev_arr = np.asarray(self._load(self.public_final)).copy()
        ev_arr[160:360, 100:310] = 240  # strip old event markers
        ev_img = Image.fromarray(ev_arr)
        room_img = self._load(self.room_path)

        stage = ['popup1']
        frame_idx = [0]
        taps = []
        runner = Mock()
        runner.vision = self.vision
        runner.stop = threading.Event()
        runner.wait.side_effect = lambda s=0: None
        runner.foreground.side_effect = lambda: None

        def next_frame(fast=True):
            frame_idx[0] += 1
            if stage[0] in ('popup1', 'popup2'):
                return pop_imgs[frame_idx[0] % len(pop_imgs)]
            return ev_img if stage[0] == 'event' else room_img

        runner.frame.side_effect = next_frame

        def record_tap(sx, sy, hold_seconds=0.012):
            px, py = round(sx * 1280), round(sy * 720)
            taps.append((stage[0], px, py))
            if stage[0] == 'popup1' and 440 <= px <= 520 and 520 <= py <= 570:
                stage[0] = 'popup2'
            elif stage[0] == 'popup2' and 440 <= px <= 520 and 520 <= py <= 570:
                stage[0] = 'event'
            elif stage[0] == 'event' and 700 <= px <= 920 and 605 <= py <= 685:
                stage[0] = 'room'

        runner.device.tap.side_effect = record_tap
        flow = PublicRoomReturn(runner, CoopResultReader(self.vision, mode='协力'))

        def wedged_worker(writer, reader, stop):
            while not stop.is_set():
                writer.write(b'frame\n')
                data = reader.read(1280 * 720 * 3)
                if len(data) != 1280 * 720 * 3:
                    return
                if stop.wait(0.05):
                    return

        def slow_ocr(roi):
            time.sleep(0.22)  # exceeds old 0.15s fresh_frame cutoff!
            return [
                ('已解锁新活动剧情', 0.50, 0.15, 0.96),
                ('关闭', 0.30, 0.885, 0.97),
                ('前往阅读', 0.70, 0.885, 0.95),
            ]

        with patch.object(self.vision, '_run_ocr', side_effect=slow_ocr), \
             _settlement_process(
                          side_effect=lambda *a, **kw: _FakePipeProcess(wedged_worker)):
            page, _ = original_settlement.continue_settlement(flow, Path('dummy'), 'public', finishing=False, timeout=8)

        self.assertEqual(page, 'room_search')
        self.assertEqual([s for s, _, _ in taps], ['popup1', 'popup2', 'event'])

    def test_two_button_story_unlock_blocks_native_worker_right_button_and_center_taps(self):
        # Worker aggressively tries to tap right-hand 前往阅读 (800, 545) and blind centers
        # while observer sees 2-button story unlock [关闭] (480, 545) + [前往阅读] (800, 545).
        pop_img = Image.fromarray(_synthetic_modal_frame(white_fill='colorful_banner', button_x=480, button_y=545))
        room_img = self._load(self.room_path)
        stage = ['popup']
        taps = []
        worker_replies = []

        runner = Mock()
        runner.vision = self.vision
        runner.stop = threading.Event()
        runner.wait.side_effect = lambda s=0: None
        runner.foreground.side_effect = lambda: None
        runner.frame.side_effect = lambda fast=True: pop_img if stage[0] == 'popup' else room_img

        def record_tap(sx, sy, hold_seconds=0.012):
            px, py = round(sx * 1280), round(sy * 720)
            taps.append((px, py))
            if 440 <= px <= 520 and 520 <= py <= 570:
                stage[0] = 'room'

        runner.device.tap.side_effect = record_tap
        flow = PublicRoomReturn(runner, CoopResultReader(self.vision, mode='协力'))

        def aggressive_worker(writer, reader, stop):
            for _ in range(25):
                for tx, ty in ((800, 545), (664, 520), (682, 420)):
                    if stop.is_set():
                        return
                    writer.write(f'tap {tx} {ty}\n'.encode('ascii'))
                    rep = reader.readline()
                    if not rep:
                        return
                    worker_replies.append(((tx, ty), rep.strip()))
                    if stop.wait(0.02):
                        return

        fake_words = [
            ('已解锁活动剧情第1话', 0.50, 0.15, 0.96),
            ('关闭', 0.30, 0.885, 0.97),
            ('前往阅读', 0.70, 0.885, 0.95),
        ]
        with patch.object(self.vision, '_run_ocr', return_value=fake_words), \
             _settlement_process(
                          side_effect=lambda *a, **kw: _FakePipeProcess(aggressive_worker)):
            page, _ = original_settlement.continue_settlement(flow, Path('dummy'), 'public', finishing=False, timeout=5)

        self.assertEqual(page, 'room_search')
        self.assertEqual(taps, [(480, 545)])
        self.assertTrue(worker_replies, 'Worker should have attempted taps')
        self.assertTrue(all(rep == b'skip' for _, rep in worker_replies), f'Unsafe worker tap allowed: {worker_replies}')

    def test_done_0_while_popup_up_still_clears_and_choice_not_double_tapped_within_cooldown(self):
        # Worker sends done 0 immediately while a popup is up.
        # Observer must still dismiss the popup, click 再次演出 ONCE, and NOT double-tap
        # 再次演出 while the event page lingers for 0.85s before entering room_search!
        pop_img = Image.fromarray(_synthetic_modal_frame(white_fill='colorful_banner', button_x=480, button_y=545))
        ev_arr = np.asarray(self._load(self.public_final)).copy()
        ev_arr[160:360, 100:310] = 240
        ev_img = Image.fromarray(ev_arr)
        room_img = self._load(self.room_path)

        stage = ['popup']
        event_clicked_at = [None]
        taps = []
        spawns = [0]

        runner = Mock()
        runner.vision = self.vision
        runner.stop = threading.Event()
        runner.wait.side_effect = lambda s=0: None
        runner.foreground.side_effect = lambda: None

        def next_frame(fast=True):
            if stage[0] == 'event_lingering' and time.monotonic() - event_clicked_at[0] >= 0.85:
                stage[0] = 'room'
            return {'popup': pop_img, 'event': ev_img, 'event_lingering': ev_img, 'room': room_img}[stage[0]]

        runner.frame.side_effect = next_frame

        def record_tap(sx, sy, hold_seconds=0.012):
            px, py = round(sx * 1280), round(sy * 720)
            taps.append((stage[0], px, py))
            if stage[0] == 'popup' and 440 <= px <= 520 and 520 <= py <= 570:
                stage[0] = 'event'
            elif stage[0] == 'event' and 700 <= px <= 920 and 605 <= py <= 685:
                event_clicked_at[0] = time.monotonic()
                stage[0] = 'event_lingering'

        runner.device.tap.side_effect = record_tap
        flow = PublicRoomReturn(runner, CoopResultReader(self.vision, mode='协力'))

        def failing_worker(writer, reader, stop):
            spawns[0] += 1
            time.sleep(0.05)
            writer.write(b'done 0\n')
            stop.wait(2.0)

        fake_words = [
            ('已解锁活动剧情第1话', 0.50, 0.15, 0.96),
            ('关闭', 0.30, 0.885, 0.97),
            ('前往阅读', 0.70, 0.885, 0.95),
        ]
        with patch.object(self.vision, '_run_ocr', return_value=fake_words), \
             _settlement_process(
                          side_effect=lambda *a, **kw: _FakePipeProcess(failing_worker)):
            page, _ = original_settlement.continue_settlement(flow, Path('dummy'), 'public', finishing=False, timeout=5)

        self.assertEqual(page, 'room_search')
        self.assertEqual(spawns[0], 1, 'Observer should clear popup + click choice without wasteful restart')
        replay_taps = [t for t in taps if 700 <= t[1] <= 920 and 605 <= t[2] <= 685]
        self.assertEqual(len(replay_taps), 1, f'再次演出 must be clicked once, not double-tapped: {taps}')

    def test_endless_blind_center_taps_without_progress_triggers_stall_resume(self):
        # Worker spams alternating blind center taps (682,420)/(664,520) on an unrecognized
        # dark screen ('run'). Even though last_effective_tap stays fresh, no-progress
        # watchdog (>=24s) MUST trigger resume and recover on spawn 2!
        blank = Image.new('RGB', (1280, 720), (30, 30, 30))
        room_img = self._load(self.room_path)
        spawns = [0]
        fake_offset = [0.0]
        real_monotonic = time.monotonic

        def fast_clock():
            return real_monotonic() + fake_offset[0]

        runner = Mock()
        runner.vision = self.vision
        runner.stop = threading.Event()
        runner.wait.side_effect = lambda s=0: None
        runner.foreground.side_effect = lambda: None
        runner.frame.side_effect = lambda fast=True: blank if spawns[0] == 1 else room_img
        runner.device.tap.side_effect = lambda *a, **kw: fake_offset.__setitem__(0, fake_offset[0] + 6.5)
        flow = PublicRoomReturn(runner, CoopResultReader(self.vision, mode='协力'))

        def blind_tap_worker(writer, reader, stop):
            spawns[0] += 1
            for _ in range(20):
                for x, y in ((682, 420), (664, 520)):
                    if stop.is_set():
                        return
                    writer.write(f'tap {x} {y}\n'.encode('ascii'))
                    if not reader.readline():
                        return
                    if stop.wait(0.02):
                        return

        with patch.object(original_settlement.time, 'monotonic', side_effect=fast_clock), \
             _settlement_process(
                          side_effect=lambda *a, **kw: _FakePipeProcess(blind_tap_worker)):
            page, _ = original_settlement.continue_settlement(flow, Path('dummy'), 'public', finishing=False, timeout=100)

        self.assertEqual(page, 'room_search')
        self.assertEqual(spawns[0], 2)

    def test_slow_next_page_still_clicks_and_denied_modal_vetoes_native_worker_taps(self):
        # 1) A slow next:coop_extra frame (>260ms classification time, simulating OCR
        #    before footer fallback) MUST NOT be discarded as stale!
        extra_arr = np.asarray(self._load(self.group_path)).copy()
        extra_arr[90:155, 90:255] = 240
        extra_arr[415:570, 75:1185] = 240
        extra_img = Image.fromarray(extra_arr)
        room_img = self._load(self.room_path)
        stage = ['extra_next']
        taps = []

        runner = Mock()
        runner.vision = self.vision
        runner.stop = threading.Event()
        runner.wait.side_effect = lambda s=0: None
        runner.foreground.side_effect = lambda: None
        runner.frame.side_effect = lambda fast=True: extra_img if stage[0] == 'extra_next' else room_img

        def record_next_tap(sx, sy, hold_seconds=0.012):
            px, py = round(sx * 1280), round(sy * 720)
            taps.append((px, py))
            if px > 950 and py > 600:
                stage[0] = 'room'

        runner.device.tap.side_effect = record_next_tap
        flow = PublicRoomReturn(runner, CoopResultReader(self.vision, mode='协力'))
        real_orig = flow.original_screen

        def slow_original_screen(img, px, finishing):
            if stage[0] == 'extra_next':
                time.sleep(0.28)  # exceeds old 250ms fresh_next cutoff!
            return real_orig(img, px, finishing)

        def idle_worker(writer, reader, stop):
            stop.wait(5.0)

        with patch.object(flow, 'original_screen', side_effect=slow_original_screen), \
             _settlement_process(
                          side_effect=lambda *a, **kw: _FakePipeProcess(idle_worker)):
            page, _ = original_settlement.continue_settlement(flow, Path('dummy'), 'public', finishing=False, timeout=5)

        self.assertEqual(page, 'room_search')
        self.assertTrue(any(x > 950 and y > 600 for x, y in taps), f'Slow next:coop_extra should click Next: {taps}')

        # 2) Denied spending modal MUST veto native worker taps (never hand click to worker!).
        denied_img = Image.fromarray(_synthetic_modal_frame(button_x=640, button_y=545))
        worker_replies = []
        denied_taps = []
        runner.frame.side_effect = lambda fast=True: denied_img
        runner.device.tap.side_effect = lambda sx, sy, hold_seconds=0.012: denied_taps.append((sx, sy))

        def spending_worker(writer, reader, stop):
            while not stop.is_set():
                writer.write(b'tap 640 545\n')
                rep = reader.readline()
                if not rep:
                    return
                worker_replies.append(rep.strip())
                if stop.wait(0.03):
                    return

        with patch.object(self.vision, '_run_ocr', return_value=[
            ('消耗星石确认购买', 0.5, 0.15, 0.96),
            ('确定', 0.5, 0.885, 0.97),
        ]), _settlement_process(
                         side_effect=lambda *a, **kw: _FakePipeProcess(spending_worker)):
            with self.assertRaises(TimeoutError):
                original_settlement.continue_settlement(flow, Path('dummy'), 'public', finishing=False, timeout=0.45)

        self.assertEqual(denied_taps, [], 'Neither observer nor native worker may tap a denied spending modal')
        self.assertTrue(worker_replies, 'Worker should have attempted tapping denied modal')
        self.assertTrue(all(r == b'skip' for r in worker_replies), f'Worker tap slipped through on denied modal: {worker_replies}')

        # 3) wait:confirm_only during continuation MUST veto native worker tapping 结算确定 (Exit)!
        ev_arr = np.asarray(self._load(self.public_final)).copy()
        ev_arr[160:360, 100:310] = 240
        ev_img = Image.fromarray(ev_arr)
        exit_replies = []
        exit_taps = []
        runner.frame.side_effect = lambda fast=True: ev_img
        runner.device.tap.side_effect = lambda sx, sy, hold_seconds=0.012: exit_taps.append((sx, sy))

        def exit_tapping_worker(writer, reader, stop):
            while not stop.is_set():
                writer.write(b'tap 1067 644\n')
                rep = reader.readline()
                if not rep:
                    return
                exit_replies.append(rep.strip())
                if stop.wait(0.03):
                    return

        with patch.object(flow, '_again_control', return_value=None), \
             _settlement_process(
                          side_effect=lambda *a, **kw: _FakePipeProcess(exit_tapping_worker)):
            with self.assertRaises(TimeoutError):
                original_settlement.continue_settlement(flow, Path('dummy'), 'public', finishing=False, timeout=0.4)

        self.assertEqual(exit_taps, [], 'Native worker must not tap 结算确定 during wait:confirm_only')
        self.assertTrue(exit_replies and all(r == b'skip' for r in exit_replies), exit_replies)

    def test_premature_worker_exit_resumes_and_timeout_saves_diagnostic_frame(self):
        group_img = self._load(self.group_path)
        room_img = self._load(self.room_path)
        spawns = [0]

        runner = Mock()
        runner.vision = self.vision
        runner.stop = threading.Event()
        runner.wait.side_effect = lambda s=0: None
        runner.foreground.side_effect = lambda: None
        runner.frame.side_effect = lambda fast=True: group_img if spawns[0] == 1 else room_img
        runner.device.tap.side_effect = lambda *a, **kw: None
        flow = PublicRoomReturn(runner, CoopResultReader(self.vision, mode='协力'))

        def early_exit_worker(writer, reader, stop):
            spawns[0] += 1
            if spawns[0] == 1:
                writer.write(b'done 0\n')
                stop.wait(0.5)
            else:
                stop.wait(0.5)

        with _settlement_process(
                          side_effect=lambda *a, **kw: _FakePipeProcess(early_exit_worker)):
            page, _ = original_settlement.continue_settlement(flow, Path('dummy'), 'public', finishing=False, timeout=5)
        self.assertEqual(page, 'room_search')
        self.assertEqual(spawns[0], 2)

        # Timeout saves 结算超时画面.png into run_directory.
        with tempfile.TemporaryDirectory() as tmp:
            runner.run_directory = Path(tmp)
            blank = Image.new('RGB', (1280, 720), (30, 30, 30))
            runner.frame.side_effect = lambda fast=True: blank

            def idle_worker(writer, reader, stop):
                stop.wait(2.0)

            with _settlement_process(
                              side_effect=lambda *a, **kw: _FakePipeProcess(idle_worker)):
                with self.assertRaises(TimeoutError):
                    original_settlement.continue_settlement(flow, Path('dummy'), 'public', finishing=False, timeout=0.35)
            self.assertTrue((Path(tmp) / '结算超时画面.png').is_file())


if __name__ == '__main__':
    unittest.main()
