"""Regression tests for 1.0.39 features:
1. Cross-page CN network-error [重试] modal auto-retry (settlement, convoy, navigate, original_modes).
2. Coop voting: built-in 随机选曲 + one-shot 当前谱面 auto-switching to 直接确认（当前选曲）.
3. Random judgment strategy (AP / FC · 少量 GREAT / 末键 MISS · 少量 GREAT).
"""
import io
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
from PIL import Image, ImageDraw, ImageEnhance, ImageFont

from convoy_return import ConvoyReturn
from coop_results import CoopResultReader
from engine import (
    JUDGMENTS as ENGINE_JUDGMENTS,
    RANDOM_JUDGMENT_LABEL,
    RANDOM_JUDGMENT_POOL,
    Options,
    playing_events,
)
from public_room_return import PublicRoomReturn
from public_vote_page import (
    COOP_VOTE_CHOICES,
    DIRECT_CONFIRM_LABEL,
    RANDOM_SONG_LABEL,
    public_vote_action,
    vote_engine_pick,
)
from settlement_popups import _NETWORK_RETRY_CACHE, network_retry_popup_scan
from songbook import Touch
from ui.model import JUDGMENTS as UI_JUDGMENTS, MODES, Store
from vision import Vision

ROOT = Path(__file__).resolve().parent


def _cn_font(size):
    for p in ('C:/Windows/Fonts/msyh.ttc', 'C:/Windows/Fonts/simhei.ttf'):
        if Path(p).is_file():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def _synthetic_retry_modal(title='错误', body='连接失败。', left_btn='取消', right_btn='重试', *, right_lit=True):
    arr = np.full((720, 1280, 3), (48, 44, 58), dtype=np.uint8)
    # Centered white modal box matching real CN layout (x=330..950, y=130..585)
    arr[130:585, 330:950] = (252, 252, 252)
    arr[192:196, 384:916] = (240, 62, 114)
    # Left white button [取消]
    if left_btn:
        arr[492:558, 390:625] = (242, 242, 244)
    # Right button [重试] (pink when lit, dark gray when dimmed)
    if right_btn:
        arr[492:558, 652:888] = (248, 56, 108) if right_lit else (115, 115, 120)
    im = Image.fromarray(arr)
    d = ImageDraw.Draw(im)
    d.text((396, 152), title, font=_cn_font(28), fill=(72, 72, 72))
    d.text((575, 340), body, font=_cn_font(26), fill=(62, 62, 62))
    if left_btn:
        d.text((480, 508), left_btn, font=_cn_font(28), fill=(70, 70, 70))
    if right_btn:
        d.text((740, 508), right_btn, font=_cn_font(28), fill=(255, 255, 255) if right_lit else (160, 160, 160))
    return im


class _FakePipeProcess:
    def __init__(self, script):
        r_out, w_out = os.pipe()
        r_in, w_in = os.pipe()
        self.stdout = os.fdopen(r_out, 'rb', buffering=0)
        self.stdin = os.fdopen(w_in, 'wb', buffering=0)
        self._w_out = os.fdopen(w_out, 'wb', buffering=0)
        self._r_in = os.fdopen(r_in, 'rb', buffering=0)
        self._stop = threading.Event()
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(script,), daemon=True)
        self._thread.start()

    def _run(self, script):
        try:
            script(self._w_out, self._r_in, self._stop)
        except OSError:
            pass
        finally:
            try:
                self._w_out.close()
            except OSError:
                pass
            try:
                self._r_in.close()
            except OSError:
                pass
            self._done.set()

    def poll(self):
        return 0 if self._done.is_set() else None

    def kill(self):
        self._stop.set()
        try:
            self._w_out.close()
        except OSError:
            pass

    def wait(self):
        self._done.wait(2.0)
        return 0


class CrossPageNetworkRetryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vision = Vision()
        cls.reward_path = ROOT / 'verification/1.0.2-public-anomaly/current-result.png'
        cls.room_path = ROOT / 'verification/1.0.1-public-result/public-after-user-replay-live.png'

    def setUp(self):
        _NETWORK_RETRY_CACHE.clear()

    def test_network_retry_popup_scan_matches_retry_and_rejects_spend_or_disband(self):
        retry_img = _synthetic_retry_modal()
        px = self.vision._prepare(retry_img)
        hit = network_retry_popup_scan(px, ocr=self.vision)
        self.assertIsNotNone(hit)
        self.assertEqual(hit[0], '网络错误重试')
        self.assertIsNotNone(hit[1])
        self.assertTrue(650 <= hit[1][0] <= 890 and 490 <= hit[1][1] <= 560, hit)

        # Dimmed [重试] button must return ('网络错误重试', None) so callers wait without clicking.
        dim_retry = _synthetic_retry_modal(right_lit=False)
        dim_hit = network_retry_popup_scan(self.vision._prepare(dim_retry), ocr=self.vision)
        self.assertIsNotNone(dim_hit)
        self.assertEqual(dim_hit, ('网络错误重试', None))

        # Spending dialog must NEVER match even if it says 重试.
        spend_img = _synthetic_retry_modal(title='星石购买', body='消耗星石恢复体力连接失败', right_btn='重试')
        self.assertIsNone(network_retry_popup_scan(self.vision._prepare(spend_img), ocr=self.vision))

        # Single-button room disband [确定] must NOT match network_retry_popup_scan.
        disband_img = _synthetic_retry_modal(title='错误', body='连接失败将返回房间', left_btn='', right_btn='确定')
        self.assertIsNone(network_retry_popup_scan(self.vision._prepare(disband_img), ocr=self.vision))

    def test_public_and_convoy_settlement_retry_repeated_connection_failure_modals(self):
        import original_settlement

        retry_img = _synthetic_retry_modal()
        with Image.open(self.reward_path) as im:
            reward_img = im.convert('RGB')
        with Image.open(self.room_path) as im:
            room_img = im.convert('RGB')

        runner = Mock()
        runner.vision = self.vision
        runner.stop = threading.Event()
        runner.result_recorder = None
        pub = PublicRoomReturn(runner, CoopResultReader(self.vision, mode='协力'))
        conv = ConvoyReturn(runner, CoopResultReader(self.vision, mode='车队'))

        # Both PublicRoomReturn and ConvoyReturn classify retry modal as extra:网络错误重试
        # (and ConvoyReturn must NOT raise RuntimeError even if connect_failed_body were visible!).
        px = self.vision._prepare(retry_img)
        p_kind, p_pt = pub.original_screen(retry_img, px, finishing=False)
        self.assertEqual(p_kind, 'extra:网络错误重试')
        self.assertIsNotNone(p_pt)
        with patch.object(conv, 'visible', side_effect=lambda p, name: name == 'connect_failed_body'):
            c_kind, c_pt = conv.original_screen(retry_img, px, finishing=False)
        self.assertEqual(c_kind, 'extra:网络错误重试')
        self.assertIsNotNone(c_pt)

        # Full settlement loop: retry modal appears 3 consecutive times before reward -> room_search.
        stage = ['retry1']
        taps = []
        runner.wait.side_effect = lambda s=0: None
        runner.foreground.side_effect = lambda: None
        runner.frame.side_effect = lambda fast=True: {
            'retry1': retry_img,
            'retry2': retry_img,
            'retry3': retry_img,
            'reward': reward_img,
            'room': room_img,
        }[stage[0]]

        def record_tap(sx, sy, hold_seconds=0.012):
            px_t, py_t = round(sx * 1280), round(sy * 720)
            taps.append((stage[0], px_t, py_t))
            if stage[0] == 'retry1' and 650 <= px_t <= 890 and 490 <= py_t <= 560:
                stage[0] = 'retry2'
            elif stage[0] == 'retry2' and 650 <= px_t <= 890 and 490 <= py_t <= 560:
                stage[0] = 'retry3'
            elif stage[0] == 'retry3' and 650 <= px_t <= 890 and 490 <= py_t <= 560:
                stage[0] = 'reward'
            elif stage[0] == 'reward' and px_t > 950 and py_t > 600:
                stage[0] = 'room'

        runner.device.tap.side_effect = record_tap

        def blind_worker(writer, reader, stop):
            for _ in range(40):
                for x, y in ((682, 420), (664, 520), (500, 525)):
                    if stop.is_set():
                        return
                    writer.write(f'tap {x} {y}\n'.encode('ascii'))
                    if not reader.readline():
                        return
                    if stop.wait(0.03):
                        return
            stop.wait(5.0)

        # Fast-forward retry_gap clock slightly by patching monotonic offset? Real 0.70s x 2 = ~1.5s, fast enough!
        with patch.object(original_settlement.subprocess, 'Popen',
                          side_effect=lambda *a, **kw: _FakePipeProcess(blind_worker)):
            page, _ = original_settlement.continue_settlement(pub, Path('dummy'), 'public', finishing=False, timeout=8)

        self.assertEqual(page, 'room_search')
        # Must tap [重试] on all 3 occurrences and NEVER tap [取消] (x=390..625) or blind center while retry modal is up!
        for st, x, y in taps:
            if st.startswith('retry'):
                self.assertTrue(650 <= x <= 890 and 490 <= y <= 560, f'Unsafe tap during {st}: {(x, y)}')
        self.assertEqual([st for st, _, _ in taps if st.startswith('retry')], ['retry1', 'retry2', 'retry3'])

    def test_runner_navigate_retries_connection_failure_in_played_state_without_wiping_state(self):
        from test_navigation import EndScenario, frame as nav_frame, make_runner, prepare

        retry_img = _synthetic_retry_modal()
        # Simulate: song plays -> enters state='played' -> 2 consecutive connection-failure retry modals -> result!
        # Wrap Vision._prepare / _to_screen onto test runner's fake vision so real OCR sees the retry modal.
        frames = prepare(2) + [retry_img, retry_img, retry_img, retry_img, nav_frame('演出结算')]
        r = make_runner(Options(mode='清 CP', song=2, count=1, region='cn'), frames)
        real_v = self.vision
        orig_button = r.vision.button
        r.vision._prepare = real_v._prepare
        r.vision._to_screen = lambda x, y: (x, y)
        r.vision._run_ocr_roi = real_v._run_ocr_roi
        r.vision.button = lambda f, names, **kw: None if isinstance(f, Image.Image) else orig_button(f, names, **kw)
        raw_taps = []
        r.device.tap = Mock(side_effect=lambda x, y, **kw: raw_taps.append((round(x * 1280), round(y * 720))))

        # Advance monotonic clock by 1.0s per wait(.45) so 0.85s cooldown allows consecutive retries immediately.
        clk = [100.0]
        def fake_wait(s=0):
            clk[0] += max(0.5, float(s or 0) * 2.5)
        r.wait = fake_wait
        with patch('engine.time.monotonic', side_effect=lambda: clk[0]):
            r.navigate()

        self.assertEqual(r.done, 1)
        self.assertEqual(r.played, [2])
        self.assertGreaterEqual(len(raw_taps), 2, f'Expected repeated [重试] taps in played state, got {raw_taps}')
        for tx, ty in raw_taps:
            self.assertTrue(650 <= tx <= 890 and 490 <= ty <= 560, f'Expected [重试] coord, got {(tx, ty)}')


class CoopVoteRandomAndOneShotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vision = Vision()
        cls.vote_dir = next((ROOT / '验证').rglob('legend-exist-20261115063136'))

    def _img(self, name):
        with Image.open(self.vote_dir / name) as im:
            return im.convert('RGB')

    def test_random_song_vote_action_matches_without_ocr_and_rejects_overlays(self):
        self.assertIn(RANDOM_SONG_LABEL, COOP_VOTE_CHOICES)
        self.assertEqual(vote_engine_pick(RANDOM_SONG_LABEL), RANDOM_SONG_LABEL)
        with patch.object(self.vision, '_run_ocr', side_effect=AssertionError('OCR forbidden')):
            for name in ('nav-0006.jpg', 'nav-0031.jpg'):
                hit = public_vote_action(self.vision, self._img(name), RANDOM_SONG_LABEL)
                self.assertIsNotNone(hit, f'Expected 随机选曲 hit on {name}')
                self.assertEqual(hit[0], '协力随机选曲')
                self.assertTrue(680 <= hit[1] * 1280 <= 875 and 525 <= hit[2] * 720 <= 605, hit)
            # Dimmed, modal-overlaid, or non-vote frames must be rejected.
            im = self._img('nav-0006.jpg')
            self.assertIsNone(public_vote_action(self.vision, ImageEnhance.Brightness(im).enhance(0.55), RANDOM_SONG_LABEL))
            modal = im.copy()
            modal.paste('white', (400, 250, 880, 480))
            self.assertIsNone(public_vote_action(self.vision, modal, RANDOM_SONG_LABEL))
            self.assertIsNone(public_vote_action(self.vision, self._img('nav-0019.jpg'), RANDOM_SONG_LABEL))

    def test_one_shot_current_chart_switches_to_direct_confirm_and_notifies_ui(self):
        from test_navigation import frame as nav_frame, make_runner, prepare

        images = []
        for actual in (3, 2):
            images += [nav_frame('房间列表', '传说房间') for _ in range(3)]
            images += [
                nav_frame('房间列表', '传说房间已选中', '进入房间'),
                nav_frame('选歌界面', '歌曲1'),
                nav_frame('选歌界面', '选中歌曲1', '选曲确定'),
                nav_frame('匹配中'),
            ]
            images += prepare(actual, '准备完毕', '匹配歌曲')
            images += [nav_frame('演出结算', '返回房间'), nav_frame(), nav_frame(),
                       nav_frame('房间列表'), nav_frame('房间列表')]
        r = make_runner(Options(mode='协力', song=1, pick='指定歌曲', count=2), images)
        notified = []
        r.on_coop_pick_change = notified.append
        r.navigate()
        self.assertEqual(r.done, 2)
        self.assertEqual(r.o.pick, '直接点确定')
        self.assertEqual(r.presses.count('歌曲1'), 1, 'Should only select target song ONCE on round 1')
        self.assertEqual(r.presses.count('选曲确定'), 2, 'Should submit confirm on both rounds')
        self.assertEqual(notified, [DIRECT_CONFIRM_LABEL])

    def test_host_accepts_random_song_without_chart_and_persists_one_shot_switch(self):
        from test_ui_runs import Host
        from test_navigation import frame as nav_frame, make_runner, prepare
        from selection import SelectionOptions, Selector, mode_buttons
        with tempfile.TemporaryDirectory() as tmp:
            host = Host(tmp)
            host.selected_chart = None
            host._launch = Mock()
            host.start_perform('coop', dict(count=1, coop_diff='EXPERT', coop_pick=RANDOM_SONG_LABEL))
            self.assertEqual(host._launch.call_args.args[4]['pick'], RANDOM_SONG_LABEL)

        # SelectionOptions & Selector must validate and run 随机选曲 without requiring song=1 chart.
        sel_opts = SelectionOptions(mode='协力', region='cn', song=999999, diff='expert', pick=RANDOM_SONG_LABEL)
        sel_opts.validate()
        self.assertEqual(mode_buttons(sel_opts)['pick'], ('协力随机选曲', '随机选曲'))
        dummy_book = SimpleNamespace(search=lambda q='', include_unavailable=False: [], difficulties=lambda sid: ())
        Selector(sel_opts, dummy_book)

        # End-to-end Runner.navigate() with pick='随机选曲' completes a round cleanly.
        images = [
            nav_frame('房间列表', '传说房间已选中', '进入房间'),
            nav_frame('选歌界面', '协力随机选曲'),
            nav_frame('匹配中'),
        ] + prepare(2, '准备完毕', '匹配歌曲') + [
            nav_frame('演出结算', '返回房间'), nav_frame(), nav_frame(),
        ]
        r = make_runner(Options(mode='协力', song=1, pick=RANDOM_SONG_LABEL, count=1), images)
        r.navigate()
        self.assertEqual(r.done, 1)
        self.assertIn('协力随机选曲', r.presses)

    def test_one_shot_current_chart_stays_specified_if_disbanded_before_voting(self):
        from test_navigation import EndScenario, frame as nav_frame, make_runner

        # Room disbands right after voting before draw/match -> must NOT switch to 直接点确定 yet!
        images = [
            nav_frame('选歌界面', '歌曲1'),
            nav_frame('选歌界面', '选中歌曲1', '选曲确定'),
            nav_frame('房间列表'),
        ]
        r = make_runner(Options(mode='协力', song=1, pick='指定歌曲', count=1), images)
        notified = []
        r.on_coop_pick_change = notified.append
        with self.assertRaises(EndScenario):
            r.navigate()
        self.assertEqual(r.o.pick, '指定歌曲')
        self.assertEqual(notified, [])


class RandomJudgmentStrategyTests(unittest.TestCase):
    def test_random_judgment_in_models_validates_and_samples_exact_three_modes(self):
        self.assertIn(RANDOM_JUDGMENT_LABEL, ENGINE_JUDGMENTS)
        self.assertIn(RANDOM_JUDGMENT_LABEL, UI_JUDGMENTS)
        self.assertEqual(RANDOM_JUDGMENT_POOL, ('AP', 'FC · 少量 GREAT', '末键 MISS · 少量 GREAT'))
        Options(mode='协力', profile=RANDOM_JUDGMENT_LABEL).validate()

        # Build 40 clean isolated taps spaced 0.5s apart.
        base = []
        for i in range(40):
            t = 1.0 + i * 0.5
            lane = i % 7
            base.append(Touch(t, lane, 'down', 0))
            base.append(Touch(t + 0.025, lane, 'up', 0))

        rng = random.Random(20261128)
        seen_ap = seen_low_gr = seen_miss_low_gr = 0
        for _ in range(90):
            out = playing_events(base, RANDOM_JUDGMENT_LABEL, 0, rng=rng)
            downs = [e for e in out if e.action == 'down']
            dropped_last = len(downs) == 39
            base_times = [1.0 + i * 0.5 for i in range(len(downs))]
            shifted = [abs(d.t - bt) for d, bt in zip(downs, base_times) if abs(d.t - bt) > 0.01]
            if not dropped_last and len(shifted) == 0:
                seen_ap += 1
            elif not dropped_last and 3 <= len(shifted) <= 7:
                seen_low_gr += 1
                for dt in shifted:
                    self.assertTrue(0.055 <= dt <= 0.067, dt)
            elif dropped_last and 3 <= len(shifted) <= 7:
                seen_miss_low_gr += 1
                for dt in shifted:
                    self.assertTrue(0.055 <= dt <= 0.067, dt)
            else:
                self.fail(f'Unexpected random judgment outcome: dropped_last={dropped_last}, shifted={len(shifted)}')
        self.assertGreater(seen_ap, 10)
        self.assertGreater(seen_low_gr, 10)
        self.assertGreater(seen_miss_low_gr, 10)

    def test_ui_perform_page_shows_random_vote_and_random_judgment_without_scrollbars(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication, QScrollArea
        from qt_session_pages import PerformPage
        from qt_style import stylesheet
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
        page.controls['coop_pick'].setCurrentText(RANDOM_SONG_LABEL)
        page.controls['judgment'].setCurrentText(RANDOM_JUDGMENT_LABEL)
        app.processEvents()
        self.assertEqual(page.controls['coop_pick'].currentText(), RANDOM_SONG_LABEL)
        self.assertEqual(page.controls['judgment'].currentText(), RANDOM_JUDGMENT_LABEL)
        scrolls = page.findChildren(QScrollArea)
        for mode_def in MODES:
            page.select_mode(mode_def.key)
            app.processEvents()
            self.assertFalse(scrolls[0].verticalScrollBar().isVisible(), f'Scrollbar in {mode_def.key}')
        page.close()


if __name__ == '__main__':
    unittest.main()
