"""Regression tests for 1.0.41 features:
1. Coop score HUD OCR works during skill golden glow and ignores '+xxxx' floating bonus.
2. Random GREAT placement strictly avoids 8-second skill windows [s, s + 8.0] (with shift margin).
3. One-shot difficulty switching during song selection / pre-ready (including SPECIAL fallback).
"""
import os
import random
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
from PIL import Image

from coop_bailout import CoopSkillBailoutMonitor, read_coop_score
from coop_skill_count import SkillSchedule
from engine import (
    Options,
    RANDOM_GREAT_SKILL_DURATION,
    RANDOM_GREAT_SKILL_MARGIN,
    Runner,
    _safe_great_tap_indices,
    playing_events,
)
from songbook import Touch
from ui.model import MATCH_MODES, MODES, Phase, RunState, Store
from ui_runs import RunsMixin


def _make_hud_image(*, golden_glow=False, bonus_right=False, crimson_edge_left=False, crimson_edge_right=False):
    """Build a synthetic 1280x720 image with valid top-left white HUD rims and crimson digits."""
    arr = np.full((720, 1280, 3), 24, dtype=np.uint8)
    # _extract_hud_bar crops (20, 20, 470, 110) -> 450x90.
    bar = np.full((90, 450, 3), 245, dtype=np.uint8)
    # White rims at y=7..10 and y=37..40.
    bar[7:11, 10:445] = (250, 250, 250)
    bar[37:41, 10:445] = (250, 250, 250)
    # Score pill interior white background.
    bar[47:82, 42:190] = (252, 252, 252)
    # Simulated crimson score digits inside x=62..172 (well inside 42..190).
    bar[54:76, 62:172] = (232, 62, 102)
    if golden_glow:
        # Realistic golden skill glow on top/bottom/right borders of the HUD bar.
        gold = (242, 214, 58)  # red-blue=184 (>=45), red-green=28 (<45)
        bar[1:6, 34:425] = gold
        bar[42:47, 16:430] = gold
        bar[83:89, 25:220] = gold
        bar[42:82, 191:224] = gold
    if bonus_right:
        # Floating '+9085' crimson/bright popup right of x=191.
        bar[50:78, 195:222] = (235, 70, 100)
    if crimson_edge_left:
        bar[54:76, 42:46] = (232, 62, 102)
    if crimson_edge_right:
        bar[54:76, 186:190] = (232, 62, 102)
    arr[20:110, 20:470] = bar
    return Image.fromarray(arr)


class ScoreBailoutGoldenGlowTests(unittest.TestCase):
    def test_read_coop_score_succeeds_during_golden_glow_and_floating_bonus(self):
        img = _make_hud_image(golden_glow=True, bonus_right=True)
        seen_shapes = []

        def fake_ocr(crop, use_det=False, use_cls=False):
            seen_shapes.append(crop.shape)
            return ([('13000000', 0.998)], 0.01)

        reading = read_coop_score(img, ocr=fake_ocr)
        self.assertEqual(reading, (13000000, 0.998))
        self.assertEqual(seen_shapes, [(35, 148, 3)])

    def test_read_coop_score_still_rejects_true_crimson_edge_clipping(self):
        fake_ocr = Mock(return_value=([('1300000', 0.998)], 0.01))
        self.assertIsNone(read_coop_score(_make_hud_image(crimson_edge_left=True), ocr=fake_ocr))
        self.assertIsNone(read_coop_score(_make_hud_image(crimson_edge_right=True), ocr=fake_ocr))
        fake_ocr.assert_not_called()

    def test_monitor_bails_out_on_1300w_below_1400w_during_encore_golden_glow(self):
        # Exact round-6 (#240) timing: encore=109.286s, tail=117.3s -> entire score window
        # (112.8..115.8s) falls inside the 8s Encore golden-glow period!
        skill_counter = SimpleNamespace(
            schedule=SimpleNamespace(starts=(17.143, 34.286, 60.0, 77.143, 94.286, 109.286)),
            samples=[],
            observe=lambda *a, **kw: None,
        )
        logs = []
        ocr = lambda crop, use_det=False, use_cls=False: ([('13004210', 0.999)], 0.01)
        mon = CoopSkillBailoutMonitor(
            skill_counter,
            last_note_t=117.3,
            log=logs.append,
            check_skill=False,
            check_short=False,
            check_score=True,
            min_score=14_000_000,
            score_ocr=ocr,
        )
        glow_frame = _make_hud_image(golden_glow=True, bonus_right=True)
        hit = None
        for t in (112.9, 113.5, 114.2, 115.0, 115.9):
            hit = mon.observe(glow_frame, t, t)
            if hit is not None:
                break
        self.assertEqual(mon.decision, 'bailout')
        self.assertIsNotNone(hit)
        self.assertIn('13,004,210', hit)
        self.assertIn('14,000,000', hit)

    def test_monitor_passes_when_score_meets_threshold_during_golden_glow(self):
        skill_counter = SimpleNamespace(
            schedule=SimpleNamespace(starts=(17.143, 34.286, 60.0, 77.143, 94.286, 109.286)),
            samples=[],
            observe=lambda *a, **kw: None,
        )
        logs = []
        ocr = lambda crop, use_det=False, use_cls=False: ([('14520000', 0.999)], 0.01)
        mon = CoopSkillBailoutMonitor(
            skill_counter,
            last_note_t=117.3,
            log=logs.append,
            check_skill=False,
            check_short=False,
            check_score=True,
            min_score=14_000_000,
            score_ocr=ocr,
        )
        glow_frame = _make_hud_image(golden_glow=True, bonus_right=True)
        for t in (112.9, 113.5, 114.2):
            self.assertIsNone(mon.observe(glow_frame, t, t))
        self.assertEqual(mon.decision, 'pass')
        self.assertTrue(any('分数核对通过' in m for m in logs))


class RandomGreatNonSkillWindowTests(unittest.TestCase):
    @staticmethod
    def _dense_taps(times):
        events = []
        for idx, t in enumerate(times):
            lane = float((idx * 2) % 7)
            finger = idx % 6
            events.append(Touch(t=float(t), finger=finger, action='down', lane=lane))
            events.append(Touch(t=float(t) + 0.045, finger=finger, action='up', lane=lane))
        return events

    def test_random_greats_never_fall_inside_8s_skill_windows_or_boundary_margin(self):
        # Place taps every 0.4s from 1.0s to 96.0s, plus tricky notes right next to
        # skill boundaries (s - 0.05, s, s + 8.0, s + 8.05) that could shift inside!
        skill_starts = (10.0, 25.0, 40.0, 55.0, 70.0, 82.0)
        base_times = [round(1.0 + i * 0.4, 3) for i in range(238)]
        boundary_times = []
        for s in skill_starts:
            boundary_times.extend([s - 0.05, s + 0.02, s + 7.98, s + 8.05])
        # Keep adjacent notes >=0.30s apart while preserving exact boundary probes.
        times = []
        for t in sorted(set(base_times + boundary_times)):
            if not times or t - times[-1] >= 0.30:
                times.append(t)
        raw = self._dense_taps(times)
        raw_downs = {i: e.t for i, e in enumerate(e for e in raw if e.action == 'down')}

        for profile, lo_n, hi_n in (
            ('FC · 少量 GREAT', 3, 7),
            ('FC · 较多 GREAT', 10, 15),
            ('末键 MISS · 少量 GREAT', 3, 7),
            ('末键 MISS · 较多 GREAT', 10, 15),
        ):
            for seed in range(20):
                out = playing_events(raw, profile, 0, rng=random.Random(seed), skill_starts=skill_starts)
                out_downs = [e.t for e in out if e.action == 'down']
                expected_downs = list(raw_downs.values())
                if '末键' in profile:
                    expected_downs = expected_downs[:-1]
                self.assertEqual(len(out_downs), len(expected_downs))
                shifted = []
                for orig_t, new_t in zip(sorted(expected_downs), sorted(out_downs)):
                    diff = new_t - orig_t
                    if abs(diff) > 1e-4:
                        shifted.append((orig_t, new_t, diff))
                        for s in skill_starts:
                            # Neither original note time nor shifted touch time may enter [s, s + 8.0].
                            self.assertFalse(
                                s <= orig_t <= s + RANDOM_GREAT_SKILL_DURATION,
                                f'{profile} seed={seed}: orig_t={orig_t} inside skill [{s}, {s+8.0}]',
                            )
                            self.assertFalse(
                                s <= new_t <= s + RANDOM_GREAT_SKILL_DURATION,
                                f'{profile} seed={seed}: shifted new_t={new_t} inside skill [{s}, {s+8.0}]',
                            )
                            self.assertFalse(
                                s - RANDOM_GREAT_SKILL_MARGIN <= orig_t <= s + RANDOM_GREAT_SKILL_DURATION + RANDOM_GREAT_SKILL_MARGIN,
                                f'{profile} seed={seed}: orig_t={orig_t} inside guarded skill margin',
                            )
                self.assertGreaterEqual(len(shifted), lo_n)
                self.assertLessEqual(len(shifted), hi_n)

    def test_zero_greats_injected_when_all_safe_taps_lie_inside_skill_windows(self):
        raw = self._dense_taps([1.0, 10.5, 11.2, 12.0, 13.0, 14.5, 16.0, 17.5, 25.0])
        skill_starts = (10.0,)  # Covers 10.0..18.0 -> every middle tap is inside!
        out = playing_events(raw, 'FC · 少量 GREAT', 0, rng=random.Random(1), skill_starts=skill_starts)
        self.assertEqual([round(e.t, 4) for e in out], [round(e.t, 4) for e in raw])

    def test_tap_whose_release_tail_overlaps_skill_window_is_excluded(self):
        # A tap starting at 9.85 with 0.10s hold ends at 9.95 -> within 0.10s margin of skill at 10.0!
        events = [
            Touch(1.0, 0, 'down', 0.0), Touch(1.045, 0, 'up', 0.0),
            Touch(9.85, 1, 'down', 2.0), Touch(9.95, 1, 'up', 2.0),
            Touch(25.0, 2, 'down', 4.0), Touch(25.045, 2, 'up', 4.0),
        ]
        out = playing_events(events, 'FC · 少量 GREAT', 0, rng=random.Random(1), skill_starts=(10.0,))
        self.assertEqual([round(e.t, 4) for e in out], [round(e.t, 4) for e in events])

    def test_skill_schedule_wait_ready_honors_cache_and_stop(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cache = root / '缓存' / '协力技能时刻' / '170' / 'expert.json'
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text('[10.0, 20.0, 30.0, 40.0, 50.0, 60.0]', encoding='utf-8')
            book = SimpleNamespace(overlay=root / '曲库')
            sched = SkillSchedule(book, np.int64(170), 'expert')
            self.assertEqual(sched.wait_ready(0.5), (10.0, 20.0, 30.0, 40.0, 50.0, 60.0))
            self.assertTrue(sched._done.is_set())

        # Unresolved schedule honors stop event without blocking full timeout.
        sched2 = SkillSchedule(SimpleNamespace(), 170, 'expert')
        sched2._done.clear()
        stop = threading.Event()
        stop.set()
        t0 = time.monotonic()
        self.assertEqual(sched2.wait_ready(2.0, stop=stop), ())
        self.assertLess(time.monotonic() - t0, 0.2)

    def test_runner_perform_passes_skill_starts_to_playing_events(self):
        from unittest.mock import patch
        captured = []
        raw = self._dense_taps([1.0 + i * 0.5 for i in range(40)])
        book = SimpleNamespace(events=lambda sid, diff: raw)
        opts = Options(mode='单曲 / 排练', region='cn', song=170, diff='expert', profile='FC · 少量 GREAT', jitter=0)
        logs = []
        runner = Runner(
            SimpleNamespace(phone=True, release=Mock()),
            book,
            SimpleNamespace(),
            SimpleNamespace(),
            opts,
            threading.Event(),
            logs.append,
        )
        fake_sched = SimpleNamespace(key=(170, 'expert'), starts=(5.0, 12.0), wait_ready=lambda *a, **kw: (5.0, 12.0))
        runner._skill_schedule = lambda b, s: fake_sched

        class _AbortAfterSchedule(RuntimeError):
            pass

        def spy_playing(events, profile, jitter, rng=None, skill_starts=()):
            captured.append((profile, tuple(skill_starts)))
            raise _AbortAfterSchedule('done')

        with patch('engine.playing_events', side_effect=spy_playing):
            with self.assertRaises(_AbortAfterSchedule):
                runner._play(170, events=raw)
        self.assertEqual(captured, [('FC · 少量 GREAT', (5.0, 12.0))])
        self.assertTrue(any('仅在非技能期间投放' in m for m in logs))


class _DummyHost(RunsMixin):
    def __init__(self):
        self.output_root = Path(tempfile.mkdtemp())
        self.settings = {'perform_options': {}}
        self.selected_chart = None
        self.region = 'cn'
        self.source = 'MuMu 模拟器'
        self.device = SimpleNamespace(phone=False, serial='127.0.0.1:16384', release=Mock())
        self.book = SimpleNamespace()
        self.vision = SimpleNamespace()
        self.game = SimpleNamespace()
        self.published = []
        self.logs = []
        self.init_runs()

    def _publish(self, topic, value):
        self.published.append((topic, value))

    def _run_log(self, text, level='info'):
        self.logs.append((level, text))

    def _error(self, exc):
        raise exc


class OneShotTempDifficultyTests(unittest.TestCase):
    def test_host_temp_diff_lifecycle_validation_locking_and_release(self):
        host = _DummyHost()
        self.assertTrue(host.set_temp_diff('HARD'))
        self.assertEqual(host._peek_temp_diff(), 'hard')
        self.assertEqual(host._run_state.temp_diff, 'hard')
        self.assertFalse(host._run_state.temp_diff_locked)

        # Invalid difficulty is ignored cleanly.
        self.assertFalse(host.set_temp_diff('ultra'))
        self.assertEqual(host._peek_temp_diff(), 'hard')

        # Lock on Ready click -> prevents mid-round edits.
        host.run_active = True
        host._run_state = RunState(kind='perform', phase=Phase.WAITING, mode='coop', temp_diff='hard')
        self.assertEqual(host._lock_temp_diff('hard'), 'hard')
        self.assertTrue(host._run_state.temp_diff_locked)
        self.assertEqual(host._run_state.temp_diff, 'hard')
        self.assertEqual(host._peek_temp_diff(), 'hard')
        self.assertFalse(host.set_temp_diff('special'))
        self.assertFalse(host.set_temp_diff(''))

        # Release on round completion -> resets to default & unlocks.
        host._release_temp_diff(completed=True)
        self.assertEqual(host._peek_temp_diff(), '')
        self.assertEqual(host._run_state.temp_diff, '')
        self.assertFalse(host._run_state.temp_diff_locked)
        self.assertTrue(any('自动恢复为默认难度' in msg for _, msg in host.logs))

        # Re-selectable immediately during next round voting.
        self.assertTrue(host.set_temp_diff('special'))
        self.assertEqual(host._peek_temp_diff(), 'special')
        # Clear via 'default' or ''.
        self.assertTrue(host.set_temp_diff('default'))
        self.assertEqual(host._peek_temp_diff(), '')

    def test_runner_one_shot_diff_switches_for_one_round_then_restores_default(self):
        """End-to-end Runner._navigate_body: vote-time HARD switch -> play HARD -> auto-revert EXPERT."""
        host = _DummyHost()
        # Simulate user switching to HARD during Round 1 voting.
        host.set_temp_diff('hard')

        played_diffs = []
        clicked_buttons = []
        # Two-round scripted sequence:
        # Round 1: vote -> prep(screen=expert) -> prep(screen=hard) -> pause -> play(HARD) -> result -> room
        # Round 2: prep(screen=hard, remembered by game!) -> prep(screen=expert) -> pause -> play(EXPERT) -> result -> done
        stage = {'step': 0}

        class FakeBook:
            public_downloads = False
            def search(self, q='', include_unavailable=False):
                return [SimpleNamespace(id=170, title="Jumpin'")]
            def difficulties(self, sid):
                return ('easy', 'normal', 'hard', 'expert', 'special')
            def events(self, sid, diff):
                return [Touch(0.5, 0, 'down', 3.0), Touch(0.54, 0, 'up', 3.0)]

        class FakeVision:
            region = 'cn'
            _catalog = {'170': {'difficulty': {'0': {}, '1': {}, '2': {}, '3': {}, '4': {}}}}
            def __init__(self):
                self.screen_diff = 'expert'
                self.ready = False
            def button(self, frame, names, ocr=True):
                kind = frame['kind']
                if kind == 'vote':
                    for n in ('选歌界面', '不指定歌曲'):
                        if n in names:
                            return (n, 0.5, 0.5, 0.99)
                if kind == 'prep':
                    if '协力难度界面' in names:
                        return ('协力难度界面', 0.5, 0.5, 0.99)
                    if self.ready and '协力本方已准备' in names:
                        return ('协力本方已准备', 0.88, 0.86, 0.99)
                    if not self.ready:
                        for n in ('协力准备完毕', '准备完毕'):
                            if n in names:
                                return (n, 0.88, 0.86, 0.99)
                    for d in ('EASY', 'NORMAL', 'HARD', 'EXPERT', 'SPECIAL'):
                        if ('协力' + d) in names:
                            return ('协力' + d, 0.6, 0.78, 0.99)
                if kind == 'pause':
                    for n in ('协力暂停', '暂停'):
                        if n in names:
                            return (n, 0.95, 0.08, 0.99)
                if kind == 'result':
                    for n in ('演出结果', '下一步'):
                        if n in names:
                            return (n, 0.85, 0.90, 0.99)
                if kind == 'room':
                    for n in ('房间列表', '选择房间'):
                        if n in names:
                            return (n, 0.5, 0.5, 0.99)
                return None
            def coop_personal_difficulty(self, frame):
                return self.screen_diff if frame['kind'] == 'prep' else None
            def recognize_coop_preparation(self, frame):
                if frame['kind'] == 'prep':
                    return {'song_id': 170, 'score': 0.99, 'difficulty': self.screen_diff}
                return None

        vision = FakeVision()

        class FakeDevice:
            phone = False
            def __init__(self):
                self.room_polls = 0
            def tap(self, x, y, hold_seconds=0.045):
                pass
            def release(self):
                pass
            def frame(self):
                s = stage['step']
                if s == 0:
                    return {'kind': 'vote'}
                if s in (1, 2):
                    return {'kind': 'prep'}
                if s == 3:
                    return {'kind': 'pause'}
                if s in (4, 5):
                    return {'kind': 'result'}
                if s == 6:
                    self.room_polls += 1
                    if self.room_polls >= 3:
                        stage['step'] = 7
                        return {'kind': 'prep'}
                    return {'kind': 'room'}
                if s in (7, 8):
                    return {'kind': 'prep'}
                if s == 9:
                    return {'kind': 'pause'}
                return {'kind': 'result'}

        opts = Options(mode='协力', region='cn', song=170, diff='expert', count=2, pick='不指定歌曲', settle=0.0)
        stop = threading.Event()
        logs = []
        runner = Runner(FakeDevice(), FakeBook(), vision, SimpleNamespace(foreground=lambda: True), opts, stop, logs.append)
        runner.foreground = lambda: None
        runner.wait = lambda s=0: None
        runner.peek_temp_diff = host._peek_temp_diff
        runner.lock_temp_diff = host._lock_temp_diff
        runner.release_temp_diff = host._release_temp_diff

        def fake_press(hit):
            clicked_buttons.append(hit[0])
            if hit[0] == '不指定歌曲':
                stage['step'] = 1
            elif hit[0] == '协力HARD':
                vision.screen_diff = 'hard'
                stage['step'] = 2
            elif hit[0] == '协力EXPERT':
                vision.screen_diff = 'expert'
                stage['step'] = 8
            elif hit[0] in ('协力准备完毕', '准备完毕'):
                stage['step'] = 3 if stage['step'] < 4 else 9
            elif hit[0] == '下一步':
                stage['step'] = 6 if stage['step'] < 6 else 10
        runner.press = fake_press

        def fake_play(sid, events=None, *, resume_from=None):
            played_diffs.append((sid, runner.o.diff))
            stage['step'] = 4 if len(played_diffs) == 1 else 10
        runner.play = fake_play

        runner.navigate()
        self.assertEqual(played_diffs, [(170, 'hard'), (170, 'expert')])
        self.assertIn('协力HARD', clicked_buttons)
        self.assertIn('协力EXPERT', clicked_buttons)
        self.assertEqual(runner.o.diff, 'expert')
        self.assertEqual(host._peek_temp_diff(), '')
        self.assertFalse(host._run_state.temp_diff_locked)

    def test_runner_special_fallback_when_drawn_song_has_no_special(self):
        host = _DummyHost()
        host.set_temp_diff('special')
        played_diffs = []
        stage = {'step': 0}

        class FakeBook:
            public_downloads = False
            def search(self, q='', include_unavailable=False):
                return [SimpleNamespace(id=240, title='Dream')]
            def difficulties(self, sid):
                return ('easy', 'normal', 'hard', 'expert')  # NO special!
            def events(self, sid, diff):
                return [Touch(0.5, 0, 'down', 3.0), Touch(0.54, 0, 'up', 3.0)]

        class FakeVision:
            region = 'cn'
            _catalog = {'240': {'difficulty': {'0': {}, '1': {}, '2': {}, '3': {}}}}
            def button(self, frame, names, ocr=True):
                kind = frame['kind']
                if kind == 'prep':
                    if '协力难度界面' in names:
                        return ('协力难度界面', 0.5, 0.5, 0.99)
                    for n in ('协力准备完毕', '准备完毕'):
                        if n in names:
                            return (n, 0.88, 0.86, 0.99)
                    if '协力EXPERT' in names:
                        return ('协力EXPERT', 0.67, 0.78, 0.99)
                if kind == 'pause':
                    for n in ('协力暂停', '暂停'):
                        if n in names:
                            return (n, 0.95, 0.08, 0.99)
                if kind == 'result':
                    for n in ('演出结果', '下一步'):
                        if n in names:
                            return (n, 0.85, 0.90, 0.99)
                if kind == 'room':
                    for n in ('房间列表', '选择房间'):
                        if n in names:
                            return (n, 0.5, 0.5, 0.99)
                return None
            def coop_personal_difficulty(self, frame):
                return 'expert' if frame['kind'] == 'prep' else None
            def recognize_coop_preparation(self, frame):
                if frame['kind'] == 'prep':
                    return {'song_id': 240, 'score': 0.99, 'difficulty': 'expert'}
                return None

        class FakeDevice:
            phone = False
            def tap(self, *a, **kw): pass
            def release(self): pass
            def frame(self):
                return {'kind': ('prep', 'pause', 'result')[min(stage['step'], 2)]}

        opts = Options(mode='协力', region='cn', song=240, diff='expert', count=1, pick='不指定歌曲', settle=0.0)
        logs = []
        runner = Runner(FakeDevice(), FakeBook(), FakeVision(), SimpleNamespace(foreground=lambda: True), opts, threading.Event(), logs.append)
        runner.foreground = lambda: None
        runner.wait = lambda s=0: None
        runner.peek_temp_diff = host._peek_temp_diff
        runner.lock_temp_diff = host._lock_temp_diff
        runner.release_temp_diff = host._release_temp_diff
        runner.press = lambda hit: stage.__setitem__('step', 1 if hit[0] in ('协力准备完毕', '准备完毕') else 2)
        def fake_play(sid, events=None, *, resume_from=None):
            played_diffs.append((sid, runner.o.diff))
            stage['step'] = 2
        runner.play = fake_play

        runner.navigate()
        self.assertEqual(played_diffs, [(240, 'expert')])
        self.assertTrue(any('无 SPECIAL 难度' in m and '自动回退为默认难度 EXPERT' in m for m in logs))
        self.assertEqual(host._peek_temp_diff(), '')

    def test_public_live_one_shot_special_then_reverts_to_expert_next_round(self):
        """Exercise the real CN public_live=True path: vote-time SPECIAL -> play SPECIAL -> Round 2 clicks EXPERT back."""
        from unittest.mock import patch
        host = _DummyHost()
        host.set_temp_diff('special')
        played_diffs = []
        clicked_diffs = []
        stage = {'step': 0}
        blank_img = Image.new('RGB', (1280, 720), (16, 16, 16))

        class FakeBook:
            public_downloads = False
            def search(self, q='', include_unavailable=False):
                return [SimpleNamespace(id=170, title="Jumpin'")]
            def difficulties(self, sid):
                return ('easy', 'normal', 'hard', 'expert', 'special')
            def events(self, sid, diff):
                return [Touch(0.5, 0, 'down', 3.0), Touch(0.54, 0, 'up', 3.0)]

        class FakeVision:
            region = 'cn'
            _catalog = {'170': {'difficulty': {'0': {}, '1': {}, '2': {}, '3': {}, '4': {}}}}
            def __init__(self):
                self.screen_diff = 'expert'
            def _prepare(self, im):
                return np.asarray(im)
            def _to_screen(self, x, y):
                return (x, y)
            def reset_public_draw(self):
                pass
            def coop_fast_page(self, frame):
                # 0:vote, 1:prep(expert), 2:prep(special), 3:pause, 4:result, 5:prep(special), 6:prep(expert), 7:pause, 8:result
                return ('vote', 'difficulty', 'difficulty', 'pause', 'coop_result', 'difficulty', 'difficulty', 'pause', 'coop_result')[min(stage['step'], 8)]
            def recognize_public_draw(self, frame):
                if stage['step'] in (1, 2, 5, 6):
                    return {'song_id': 170, 'score': 0.99, 'difficulty': self.screen_diff}
                return None
            def coop_personal_difficulty(self, frame):
                return self.screen_diff
            def cooperative_pause(self, frame):
                return ('协力暂停', 0.95, 0.08, 0.99) if stage['step'] in (3, 7) else None
            def button(self, frame, names, ocr=True):
                s = stage['step']
                if s == 0 and '不指定歌曲' in names:
                    return ('不指定歌曲', 0.5, 0.9, 0.99)
                if s in (1, 2, 5, 6):
                    if '协力难度界面' in names:
                        return ('协力难度界面', 0.5, 0.5, 0.99)
                    if '3doff' in names:
                        return ('3doff', 0.2, 0.2, 0.99)
                    if '协力准备完毕' in names or '准备完毕' in names:
                        return ('协力准备完毕', 0.88, 0.86, 0.99)
                    for d in ('EASY', 'NORMAL', 'HARD', 'EXPERT', 'SPECIAL'):
                        if ('协力' + d) in names:
                            return ('协力' + d, 0.74, 0.78, 0.99)
                return None

        vision = FakeVision()

        class FakeDevice:
            phone = False
            frame_time = time.perf_counter()
            def check_public_opening_stream(self): pass
            def frame_fast(self, timeout=2):
                self.frame_time = time.perf_counter()
                return blank_img
            def frame(self):
                return blank_img
            def frame_latest(self, timeout=0.10):
                self.frame_time = time.perf_counter()
                return blank_img, self.frame_time
            def tap(self, *a, **kw): pass
            def release(self): pass

        opts = Options(mode='协力', region='cn', song=170, diff='expert', count=2, pick='不指定歌曲', settle=0.0)
        logs = []
        runner = Runner(FakeDevice(), FakeBook(), vision, SimpleNamespace(foreground=lambda: True), opts, threading.Event(), logs.append)
        runner.foreground = lambda: None
        iters = [0]
        def bounded_wait(s=0):
            iters[0] += 1
            if iters[0] > 80:
                raise RuntimeError('Exceeded test wait budget at step=%d phase=%s' % (stage['step'], runner.last_phase))
        runner.wait = bounded_wait
        runner.peek_temp_diff = host._peek_temp_diff
        runner.lock_temp_diff = host._lock_temp_diff
        runner.release_temp_diff = host._release_temp_diff

        def fake_press_public(context, sid):
            if context == 'pick':
                stage['step'] = 1
                return True
            if context == 'start':
                stage['step'] = 3 if stage['step'] < 4 else 7
                return True
            return False

        def fake_press_coop(before, hit, context):
            clicked_diffs.append(hit[0])
            if hit[0] == '协力SPECIAL':
                vision.screen_diff = 'special'
                stage['step'] = 2
            elif hit[0] == '协力EXPERT':
                vision.screen_diff = 'expert'
                stage['step'] = 6
            return True

        runner.press_public_control = fake_press_public
        runner.press_coop = fake_press_coop

        def fake_play(sid, events=None, *, resume_from=None):
            played_diffs.append((sid, runner.o.diff))
            stage['step'] = 4 if len(played_diffs) == 1 else 8

        runner.play = fake_play

        class FakeReturn:
            def __init__(self, r, reader): pass
            def can_resume_reward(self, px): return False
            def return_to_room_selection(self):
                # Game still remembers SPECIAL from Round 1 when Round 2 enters prep!
                stage['step'] = 5
                return blank_img
            def finish_run(self):
                return 'home'

        def fake_read(self_r, frame, in_result=False, allow_ocr=True):
            if stage['step'] in (4, 8):
                return {'kind': 'group', 'confirmed': True, 'startup_safe': False, 'signature': 'g', 'hit': None}
            return None

        with patch('coop_results.CoopResultReader.read', fake_read), \
                patch('public_room_return.PublicRoomReturn', FakeReturn), \
                patch('settlement_popups.public_settlement_popup_scan', return_value=None):
            runner.navigate()

        # Verify Round 1 switched to SPECIAL, locked, played SPECIAL, reverted to EXPERT,
        # and Round 2 actively clicked 协力EXPERT back and played EXPERT!
        self.assertEqual(played_diffs, [(170, 'special'), (170, 'expert')])
        self.assertIn('协力SPECIAL', clicked_diffs)
        self.assertIn('协力EXPERT', clicked_diffs)
        self.assertEqual(runner.o.diff, 'expert')
        self.assertEqual(host._peek_temp_diff(), '')
        self.assertFalse(host._run_state.temp_diff_locked)


class TempDiffUiTests(unittest.TestCase):
    def test_temp_diff_panel_layout_visibility_clicking_and_constant_height(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication, QScrollArea
        from qt_session_pages import PerformPage
        from qt_style import stylesheet
        from ui.theme import PALETTES

        app = QApplication.instance() or QApplication([])
        app.setStyleSheet(stylesheet(PALETTES['dark'], 'dark'))
        store = Store()
        store.options.update(mode='coop', coop_diff='EXPERT')
        backend = SimpleNamespace(
            save_perform_options=Mock(return_value=True),
            recognize_song=Mock(),
            set_region=Mock(),
            stop=Mock(),
            log=Mock(),
            start_perform=Mock(),
            set_active_micro=Mock(return_value=True),
            set_temp_ap=Mock(return_value=True),
            set_temp_diff=Mock(return_value=True),
        )
        ctx = SimpleNamespace(backend=backend, store=store, go=Mock(), assets=None, prefs={})
        page = PerformPage(ctx)
        page.resize(1060, 820)
        page.show()
        page.select_mode('coop')
        app.processEvents()

        # Visible in match modes, hidden in non-match modes.
        for mode_def in MODES:
            page.select_mode(mode_def.key)
            app.processEvents()
            self.assertEqual(page.temp_diff_panel.isVisible(), mode_def.key in MATCH_MODES)

        page.select_mode('coop')
        page.controls['coop_diff'].setCurrentText('EXPERT')
        app.processEvents()

        # Clicking current default EX when nothing is armed is a no-op (no cancel log spam).
        backend.set_temp_diff.reset_mock()
        store.run.temp_diff = ''
        page.refresh()
        page.temp_diff_buttons['expert'].click()
        backend.set_temp_diff.assert_not_called()

        # Clicking SP calls set_temp_diff('special').
        page.temp_diff_buttons['special'].click()
        backend.set_temp_diff.assert_called_with('special')

        # Clicking current default EX clears override to ''.
        store.run.temp_diff = 'special'
        page.refresh()
        page.temp_diff_buttons['expert'].click()
        backend.set_temp_diff.assert_called_with('')

        # Clicking active pill again toggles it off to ''.
        store.run.temp_diff = 'hard'
        page.refresh()
        page.temp_diff_buttons['hard'].click()
        backend.set_temp_diff.assert_called_with('')

        # Single-line constant height & zero clipping across all states!
        self.assertFalse(page.temp_diff_status.wordWrap())
        heights = []
        for kind, val, locked, phase in (
            ('none', '', False, Phase.IDLE),
            ('perform', 'special', False, Phase.WAITING),
            ('perform', 'hard', False, Phase.WAITING),
            ('perform', 'special', True, Phase.PLAYING),
            ('perform', '', True, Phase.PLAYING),
        ):
            store.run.kind = kind
            store.run.temp_diff = val
            store.run.temp_diff_locked = locked
            store.run.phase = phase
            page.refresh()
            app.processEvents()
            heights.append(page.temp_diff_panel.height())
            self.assertLessEqual(
                page.temp_diff_status.fontMetrics().horizontalAdvance(page.temp_diff_status.text()),
                page.temp_diff_status.width() + 2,
                f'Temp-diff status text clipped: {page.temp_diff_status.text()!r}',
            )
            self.assertEqual(
                page.temp_diff_buttons['special'].isEnabled(),
                not locked and phase not in (Phase.PLAYING, Phase.STOPPING),
            )
        self.assertEqual(len(set(heights)), 1, f'Temp-diff panel height jumped: {heights}')

        scrolls = page.findChildren(QScrollArea)
        self.assertFalse(scrolls[0].verticalScrollBar().isVisible())
        page.close()


if __name__ == '__main__':
    unittest.main()
