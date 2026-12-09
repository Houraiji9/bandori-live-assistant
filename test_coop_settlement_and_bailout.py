"""Regression tests for 1.0.16: faster multiplayer settlement & coop 6th-skill bailout."""
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

from coop_bailout import (
    CoopTeammateBailout,
    CoopTeammateMonitor,
    analyze_coop_score_bar,
    skill6_check_time,
)
from coop_results import CoopResultReader
from convoy_return import ConvoyReturn
from engine import Options
from live_sync import LivePhaseTracker
from public_room_return import PublicRoomReturn
from songbook import Touch
from sync_fit import ClockFit
from test_navigation import EndScenario, frame as nav_frame, make_runner, prepare
from vision import Vision


ROOT = Path(__file__).resolve().parent


class _FakePipeProcess:
    """In-memory subprocess mock for original_settlement._run_worker."""

    def __init__(self, script):
        self._out_r, self._out_w = os.pipe()
        self._in_r, self._in_w = os.pipe()
        self.stdout = os.fdopen(self._out_r, 'rb', buffering=0)
        self.stdin = os.fdopen(self._in_w, 'wb', buffering=0)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(script,), daemon=True)
        self._thread.start()

    def _run(self, script):
        writer = os.fdopen(self._out_w, 'wb', buffering=0)
        reader = os.fdopen(self._in_r, 'rb', buffering=0)
        try:
            script(writer, reader, self._stop)
        except OSError:
            pass
        finally:
            try:
                writer.close()
            except OSError:
                pass
            try:
                reader.close()
            except OSError:
                pass

    def poll(self):
        return 0 if self._stop.is_set() else None

    def kill(self):
        self._stop.set()
        try:
            self.stdin.close()
        except OSError:
            pass

    def wait(self):
        self._stop.set()
        self._thread.join(timeout=1.5)
        return 0


class FasterMultiplayerSettlementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vision = Vision()
        cls.group_path = ROOT / '验证/私人房不指定歌曲实测/private-hard-20261115T072912/nav-0073.jpg'
        cls.reward_path = ROOT / 'verification/1.0.2-public-anomaly/current-result.png'
        cls.public_final_path = ROOT / 'verification/1.0.1-public-result/public-replay-result-live.png'
        cls.room_path = ROOT / 'verification/1.0.1-public-result/public-after-user-replay-live.png'
        cls.milestone_path = ROOT / 'verification/1.0.4-result-popups/event-milestone.png'
        cls.convoy_repeat_path = ROOT / '验证/车队不指定歌曲实测/convoy-hard-resume-1794728278218/after-event.png'

    @staticmethod
    def _load(path):
        with Image.open(path) as im:
            return im.convert('RGB')

    def test_public_and_convoy_original_screen_expose_lit_next_points(self):
        runner = Mock()
        runner.vision = self.vision
        runner.stop = threading.Event()
        pub = PublicRoomReturn(runner, CoopResultReader(self.vision, mode='协力'))
        conv = ConvoyReturn(runner, CoopResultReader(self.vision, mode='车队'))

        group_img = self._load(self.group_path)
        group_px = self.vision._prepare(group_img)
        pub_kind, pub_pt = pub.original_screen(group_img, group_px, finishing=False)
        conv_kind, conv_pt = conv.original_screen(group_img, group_px, finishing=False)
        self.assertEqual(pub_kind, 'next:group')
        self.assertEqual(conv_kind, 'next:group')
        self.assertIsNotNone(pub_pt)
        self.assertIsNotNone(conv_pt)
        self.assertTrue(950 < pub_pt[0] < 1180 and 600 < pub_pt[1] < 700)

        # Dimmed Next button must NOT be exposed as fast-click 'next:*' (preserves _finish brightness gate).
        dim_group = group_img.copy()
        dim_arr = np.asarray(dim_group).copy()
        dim_arr[600:700, 950:1180] = (dim_arr[600:700, 950:1180] * 0.55).astype(np.uint8)
        dim_img = Image.fromarray(dim_arr)
        d_kind, d_pt = pub.original_screen(dim_img, self.vision._prepare(dim_img), finishing=False)
        self.assertEqual((d_kind, d_pt), ('result', None))

        reward_img = self._load(self.reward_path)
        reward_px = self.vision._prepare(reward_img)
        r_kind, r_pt = pub.original_screen(reward_img, reward_px, finishing=False)
        self.assertEqual(r_kind, 'next:reward')
        self.assertIsNotNone(r_pt)

        repeat_img = self._load(self.convoy_repeat_path)
        repeat_px = self.vision._prepare(repeat_img)
        c_kind, c_pt = conv.original_screen(repeat_img, repeat_px, finishing=False)
        self.assertEqual(c_kind, 'choice:同房续演')
        self.assertIsNotNone(c_pt)
        c_leave_kind, c_leave_pt = conv.original_screen(repeat_img, repeat_px, finishing=True)
        self.assertEqual(c_leave_kind, 'choice:离开原房')
        self.assertIsNotNone(c_leave_pt)

    def test_original_settlement_interleaves_popup_taps_with_fast_next_and_again(self):
        import original_settlement

        group_img = self._load(self.group_path)
        event_img = self._load(self.public_final_path)
        room_img = self._load(self.room_path)
        stage = ['group']
        taps = []

        runner = Mock()
        runner.vision = self.vision
        runner.stop = threading.Event()
        runner.wait.side_effect = lambda s=0: None
        runner.foreground.side_effect = lambda: None
        runner.frame.side_effect = lambda fast=True: {
            'group': group_img,
            'event': event_img,
            'room': room_img,
        }[stage[0]]

        def record_tap(sx, sy, hold_seconds=0.012):
            px, py = round(sx * 1280), round(sy * 720)
            taps.append((stage[0], px, py))
            if stage[0] == 'group' and px > 950 and py > 600:
                stage[0] = 'event'
            elif stage[0] == 'event' and 680 < px < 940 and py > 600:
                stage[0] = 'room'

        runner.device.tap.side_effect = record_tap
        flow = PublicRoomReturn(runner, CoopResultReader(self.vision, mode='协力'))

        def native_script(writer, reader, stop):
            # Simulate a slow native worker that ONLY sends center-screen popup clicks
            # and never finds Next/Again on its own.
            for _ in range(30):
                for x, y in ((682, 420), (664, 520)):
                    if stop.is_set():
                        return
                    writer.write(f'tap {x} {y}\n'.encode('ascii'))
                    line = reader.readline()
                    if not line:
                        return
                    if stop.wait(0.025):
                        return

        started = time.monotonic()
        with patch.object(original_settlement.subprocess, 'Popen',
                          side_effect=lambda *a, **kw: _FakePipeProcess(native_script)):
            page, _ = original_settlement.continue_settlement(flow, Path('dummy'), 'public', finishing=False, timeout=5)
        elapsed = time.monotonic() - started

        self.assertEqual(page, 'room_search')
        # Fast Next + fast Replay should finish well under 1.0s even when worker never matches Next.
        self.assertLess(elapsed, 1.0)
        self.assertTrue(any(s == 'group' and x > 950 and y > 600 for s, x, y in taps), f'Expected fast Next tap, got {taps}')
        self.assertTrue(any(s == 'event' and 680 < x < 940 and y > 600 for s, x, y in taps), f'Expected fast Replay tap, got {taps}')
        self.assertTrue(any((x, y) in ((640, 543), (682, 420), (664, 520)) for _, x, y in taps), 'Popup skip taps should still interleave')

    def test_original_settlement_finishing_never_taps_again_and_respects_popups(self):
        import original_settlement

        popup_img = self._load(self.milestone_path)
        event_img = self._load(self.public_final_path)
        room_img = self._load(self.room_path)
        stage = ['popup']
        taps = []

        runner = Mock()
        runner.vision = self.vision
        runner.stop = threading.Event()
        runner.wait.side_effect = lambda s=0: None
        runner.foreground.side_effect = lambda: None
        runner.frame.side_effect = lambda fast=True: {
            'popup': popup_img,
            'event': event_img,
            'room': room_img,
        }[stage[0]]

        def record_tap(sx, sy, hold_seconds=0.012):
            px, py = round(sx * 1280), round(sy * 720)
            taps.append((stage[0], px, py))
            if stage[0] == 'popup' and 600 < px < 680 and 520 < py < 565:
                stage[0] = 'event'
            elif stage[0] == 'event' and px > 950 and py > 600:
                stage[0] = 'room'

        runner.device.tap.side_effect = record_tap
        flow = PublicRoomReturn(runner, CoopResultReader(self.vision, mode='协力'))

        def native_script(writer, reader, stop):
            # Native worker tries to tap Replay (820, 645) and center popups.
            for _ in range(25):
                if stop.is_set():
                    return
                writer.write(b'tap 820 645\n')
                if not reader.readline():
                    return
                if stop.is_set():
                    return
                writer.write(b'tap 682 420\n')
                if not reader.readline():
                    return
                if stop.wait(0.025):
                    return

        with patch.object(original_settlement.subprocess, 'Popen',
                          side_effect=lambda *a, **kw: _FakePipeProcess(native_script)):
            page, _ = original_settlement.continue_settlement(flow, Path('dummy'), 'public', finishing=True, timeout=5)

        self.assertEqual(page, 'room_search')
        # Must NEVER click the public Replay ROI (695..940, 604..683) when finishing=True.
        self.assertFalse(any(695 <= x <= 940 and 604 <= y <= 683 for _, x, y in taps), f'Unexpected Replay tap: {taps}')
        self.assertTrue(any(s == 'event' and x > 950 and y > 600 for s, x, y in taps))

    def test_original_mode_worker_fast_settle_interleaves_next_and_excludes_confirm(self):
        # Verify the worker bridge logic without touching any compiled .pyc files.
        source = (ROOT / 'packaging/original-mode-worker.py').read_text(encoding='utf-8')
        self.assertIn("('奖励确定.png', '关闭.png', 'ok.png')", source)
        self.assertNotIn("'确定.png'", source.split('_SETTLE_POPUP_TPLS')[1].splitlines()[0])
        self.assertIn('install_fast_settlement()', source)
        staged = ROOT / 'packaging/generated/personal-modes/mode_worker.py'
        if staged.is_file():
            self.assertEqual(staged.read_text(encoding='utf-8'), source)

        # Execute the real Device._interleave_fast_settlement behavior in the bundled worker runtime
        # (if present) using mocked nav._match_any and ask().
        runtime_py = ROOT / 'packaging/generated/personal-modes/runtime/python.exe'
        if runtime_py.is_file() and staged.is_file():
            import subprocess as sp
            probe = (
                "import importlib.util, sys, time\n"
                "spec = importlib.util.spec_from_file_location('mw', r'" + str(staged) + "')\n"
                "mw = importlib.util.module_from_spec(spec)\n"
                "spec.loader.exec_module(mw)\n"
                "import numpy as np\n"
                "events = []\n"
                "mw.ask = lambda op, **kw: (events.append((op, kw.get('x'), kw.get('y'))) or True)\n"
                "# Verify install_fast_settlement wraps nav.run_settlement and sets _fast_settle_mode\n"
                "orig_called = []\n"
                "mw.nav.run_settlement = lambda dm, *a, **kw: (orig_called.append(dm._fast_settle_mode), dm.click(682, 420), True)[-1]\n"
                "mw.install_fast_settlement()\n"
                "dm = mw.Device()\n"
                "dm._last_img = np.zeros((720, 1280, 3), np.uint8)\n"
                "dm._last_img_at = time.monotonic()\n"
                "mw.nav._match_any = lambda img, tpls, th: ('下一步.png', (1060, 650, 0.98)) if '下一步.png' in tpls else None\n"
                "mw.nav.run_settlement(dm, None, lambda: False)\n"
                "assert orig_called == ['public'] and dm._fast_settle_mode is None, (orig_called, dm._fast_settle_mode)\n"
                "assert events == [('tap', 682, 420), ('tap', 1060, 650)], events\n"
                "# Popup takes priority over Next\n"
                "events.clear(); dm._fast_settle_at = 0.0; dm._fast_settle_mode = 'public'\n"
                "mw.nav._match_any = lambda img, tpls, th: ('奖励确定.png', (640, 540, 0.99)) if '奖励确定.png' in tpls else ('下一步.png', (1060, 650, 0.98))\n"
                "dm.click(664, 520)\n"
                "assert events == [('tap', 664, 520), ('tap', 640, 540)], events\n"
                "# Terminal finishing gate blocks interleaved taps when terminal control is visible\n"
                "events.clear(); dm._fast_settle_at = 0.0; dm.terminal = '再次演出.png'\n"
                "mw.nav._match_one = lambda img, name, th: (820, 645, 0.99) if name == '再次演出.png' else None\n"
                "dm.click(682, 420)\n"
                "assert events == [('tap', 682, 420), ('terminal_choice', None, None)], events\n"
                "sys.stderr.write('WORKER_FAST_SETTLE_OK\\n')\n"
            )
            res = sp.run([str(runtime_py), '-I', '-B', '-c', probe], capture_output=True, text=True, timeout=15)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn('WORKER_FAST_SETTLE_OK', res.stderr)

    def test_dual_point_alternates_next_and_reward_on_animating_and_lit_result(self):
        import original_settlement

        group_img = self._load(self.group_path)
        dim_arr = np.asarray(group_img).copy()
        dim_arr[600:700, 950:1180] = (dim_arr[600:700, 950:1180] * 0.55).astype(np.uint8)
        dim_group_img = Image.fromarray(dim_arr)
        reward_img = self._load(self.reward_path)
        room_img = self._load(self.room_path)

        # 1) On dimmed group ('result'), safe_next hint is exposed without changing ('result', None).
        runner = Mock()
        runner.vision = self.vision
        runner.stop = threading.Event()
        runner.result_recorder = None
        pub = PublicRoomReturn(runner, CoopResultReader(self.vision, mode='协力'))
        d_kind, d_pt = pub.original_screen(dim_group_img, self.vision._prepare(dim_group_img), finishing=False)
        self.assertEqual((d_kind, d_pt), ('result', None))
        self.assertEqual(pub._last_safe_next_point, (1072, 650))
        self.assertTrue(pub._last_result_reward_skip)

        # 2) Host + worker alternate BOTH Next (>950, >600) AND Reward (664, 520) on animating group,
        #    and worker's (682, 420)/(664, 520) taps on lit reward also alternate Reward <-> Next!
        stage = ['dim_group']
        taps = []
        dim_next_hits = [0]
        dim_reward_hits = [0]

        runner.wait.side_effect = lambda s=0: None
        runner.foreground.side_effect = lambda: None
        runner.frame.side_effect = lambda fast=True: {
            'dim_group': dim_group_img,
            'reward': reward_img,
            'room': room_img,
        }[stage[0]]

        def record_tap(sx, sy, hold_seconds=0.012):
            px, py = round(sx * 1280), round(sy * 720)
            taps.append((stage[0], px, py))
            if stage[0] == 'dim_group':
                if px > 950 and py > 600:
                    dim_next_hits[0] += 1
                elif (px, py) == (640, 543):
                    dim_reward_hits[0] += 1
                if dim_next_hits[0] >= 1 and dim_reward_hits[0] >= 1:
                    stage[0] = 'reward'
            elif stage[0] == 'reward' and px > 950 and py > 600:
                stage[0] = 'room'

        runner.device.tap.side_effect = record_tap

        def center_only_worker(writer, reader, stop):
            for _ in range(40):
                for x, y in ((682, 420), (664, 520)):
                    if stop.is_set():
                        return
                    writer.write(f'tap {x} {y}\n'.encode('ascii'))
                    if not reader.readline():
                        return
                    if stop.wait(0.02):
                        return

        with patch.object(original_settlement.subprocess, 'Popen',
                          side_effect=lambda *a, **kw: _FakePipeProcess(center_only_worker)):
            page, _ = original_settlement.continue_settlement(pub, Path('dummy'), 'public', finishing=False, timeout=5)

        self.assertEqual(page, 'room_search')
        self.assertGreaterEqual(dim_next_hits[0], 1, f'Animating group should tap Next: {taps}')
        self.assertGreaterEqual(dim_reward_hits[0], 1, f'Animating group should alternate Reward (664,520): {taps}')
        self.assertTrue(any(s == 'reward' and x > 950 and y > 600 for s, x, y in taps),
                        f'Lit reward should advance via Next: {taps}')
        # Worker's useless upper-center (682, 420) must be remapped to Reward/Next on safe Next pages.
        self.assertFalse(any(s in ('dim_group', 'reward') and (x, y) == (682, 420) for s, x, y in taps),
                         f'Expected (682,420) to be remapped on safe Next pages: {taps}')

    def test_dimmed_event_and_unverified_personal_never_pre_tap_next_or_exit(self):
        import original_settlement

        event_img = self._load(self.public_final_path)
        dim_ev_arr = np.asarray(event_img).copy()
        dim_ev_arr[600:700, 680:1200] = (dim_ev_arr[600:700, 680:1200] * 0.45).astype(np.uint8)
        dim_event_img = Image.fromarray(dim_ev_arr)
        room_img = self._load(self.room_path)

        runner = Mock()
        runner.vision = self.vision
        runner.stop = threading.Event()
        runner.result_recorder = None
        pub = PublicRoomReturn(runner, CoopResultReader(self.vision, mode='协力'))
        conv = ConvoyReturn(runner, CoopResultReader(self.vision, mode='车队'))

        # 1) Dimmed final event page must NEVER expose _last_safe_next_point or _last_result_reward_skip!
        ev_px = self.vision._prepare(dim_event_img)
        self.assertEqual(pub.original_screen(dim_event_img, ev_px, finishing=False), ('result', None))
        self.assertIsNone(pub._last_safe_next_point)
        self.assertFalse(pub._last_result_reward_skip)
        self.assertEqual(conv.original_screen(dim_event_img, ev_px, finishing=False), ('result', None))
        self.assertIsNone(conv._last_safe_next_point)
        self.assertFalse(conv._last_result_reward_skip)

        # 2) Unverified personal result must NOT pre-tap Next while dimmed; once verified it may.
        fake_res = {'kind': 'personal', 'hit': None}
        runner.result_recorder = Mock(current={'result_verified': False})
        with patch.object(pub.results, 'group_result', return_value=fake_res), \
             patch.object(pub.results, '_has_rank_text', return_value=False), \
             patch.object(pub.results, '_match', return_value=None):
            self.assertEqual(pub.original_screen(dim_event_img, ev_px, finishing=False), ('result', None))
            self.assertIsNone(pub._last_safe_next_point)
            self.assertTrue(pub._last_result_reward_skip)
            runner.result_recorder.current['result_verified'] = True
            self.assertEqual(pub.original_screen(dim_event_img, ev_px, finishing=False), ('result', None))
            self.assertEqual(pub._last_safe_next_point, (1072, 650))

        # 3) Dimmed experience (right before event) must NOT pre-tap (1072, 650) before Next lights up!
        with patch.object(pub.results, 'group_result', return_value={'kind': 'experience', 'hit': None}), \
             patch.object(pub.results, '_has_rank_text', return_value=False), \
             patch.object(pub.results, '_match', return_value=None):
            self.assertEqual(pub.original_screen(dim_event_img, ev_px, finishing=False), ('result', None))
            self.assertIsNone(pub._last_safe_next_point)
            self.assertTrue(pub._last_result_reward_skip)

        # 4) Running settlement on dimmed event -> lit event (finishing=False) must NEVER touch Exit ROI!
        stage = ['dim_event']
        taps = []
        dim_taps = [0]
        runner.result_recorder = None
        runner.wait.side_effect = lambda s=0: None
        runner.foreground.side_effect = lambda: None
        runner.frame.side_effect = lambda fast=True: {
            'dim_event': dim_event_img,
            'event': event_img,
            'room': room_img,
        }[stage[0]]

        def record_tap(sx, sy, hold_seconds=0.012):
            px, py = round(sx * 1280), round(sy * 720)
            taps.append((stage[0], px, py))
            if stage[0] == 'dim_event':
                dim_taps[0] += 1
                if dim_taps[0] >= 2:
                    stage[0] = 'event'
            elif stage[0] == 'event' and 695 <= px <= 940 and 604 <= py <= 683:
                stage[0] = 'room'

        runner.device.tap.side_effect = record_tap

        def idle_worker(writer, reader, stop):
            stop.wait(5.0)

        with patch.object(original_settlement.subprocess, 'Popen',
                          side_effect=lambda *a, **kw: _FakePipeProcess(idle_worker)):
            page, _ = original_settlement.continue_settlement(pub, Path('dummy'), 'public', finishing=False, timeout=5)

        self.assertEqual(page, 'room_search')
        self.assertFalse(any(945 <= x <= 1200 and 600 <= y <= 705 for _, x, y in taps),
                         f'Final event page must NEVER tap Exit/Next ROI when finishing=False: {taps}')
        self.assertTrue(any(s == 'dim_event' and (x, y) == (1279, 719) for s, x, y in taps),
                        f'Dimmed event should skip via safe corner (1279,719): {taps}')

    def test_stacked_reward_popups_clear_fast_then_immediately_tap_next(self):
        import original_settlement

        popup_img = self._load(self.milestone_path)
        reward_img = self._load(self.reward_path)
        room_img = self._load(self.room_path)
        stage = ['popup1']
        taps = []

        runner = Mock()
        runner.vision = self.vision
        runner.stop = threading.Event()
        runner.result_recorder = None
        runner.wait.side_effect = lambda s=0: None
        runner.foreground.side_effect = lambda: None
        runner.frame.side_effect = lambda fast=True: {
            'popup1': popup_img,
            'popup2': popup_img,
            'reward': reward_img,
            'room': room_img,
        }[stage[0]]

        def record_tap(sx, sy, hold_seconds=0.012):
            px, py = round(sx * 1280), round(sy * 720)
            taps.append((stage[0], px, py))
            if stage[0] == 'popup1' and 600 < px < 680 and 520 < py < 565:
                stage[0] = 'popup2'
            elif stage[0] == 'popup2' and 600 < px < 680 and 520 < py < 565:
                stage[0] = 'reward'
            elif stage[0] == 'reward' and px > 950 and py > 600:
                stage[0] = 'room'

        runner.device.tap.side_effect = record_tap
        pub = PublicRoomReturn(runner, CoopResultReader(self.vision, mode='协力'))

        def center_worker(writer, reader, stop):
            for _ in range(40):
                for x, y in ((682, 420), (664, 520)):
                    if stop.is_set():
                        return
                    writer.write(f'tap {x} {y}\n'.encode('ascii'))
                    if not reader.readline():
                        return
                    if stop.wait(0.02):
                        return
            stop.wait(5.0)

        t0 = time.monotonic()
        with patch.object(original_settlement.subprocess, 'Popen',
                          side_effect=lambda *a, **kw: _FakePipeProcess(center_worker)):
            page, _ = original_settlement.continue_settlement(pub, Path('dummy'), 'public', finishing=False, timeout=5)
        elapsed = time.monotonic() - t0

        self.assertEqual(page, 'room_search')
        # Stacked popups + immediate Next must clear well under 0.75s (old 0.40s gap + 2-frame next was much slower).
        self.assertLess(elapsed, 0.75, f'Stacked popups + Next took too long: {elapsed:.2f}s, taps={taps}')
        # Must NEVER leak blind Next/center taps while popup1/popup2 are open!
        for st, x, y in taps:
            if st in ('popup1', 'popup2'):
                self.assertTrue(600 < x < 680 and 520 < y < 565, f'Unsafe tap during {st}: {(x, y)}')
        self.assertTrue(any(st == 'reward' and x > 950 and y > 600 for st, x, y in taps), taps)

    def test_grok_hardening_exit_roi_veto_and_done_0_on_blocked_modal(self):
        import original_settlement

        # 1) On 'run' (unknown dark screen, safe_next=None) during continuation (finishing=False),
        #    worker attempting to tap shared bottom-right Exit/Next ROI (1072, 650) MUST be vetoed!
        blank = Image.new('RGB', (1280, 720), (30, 30, 30))
        taps = []
        replies = []

        runner = Mock()
        runner.vision = self.vision
        runner.stop = threading.Event()
        runner.result_recorder = None
        runner.wait.side_effect = lambda s=0: None
        runner.foreground.side_effect = lambda: None
        runner.frame.side_effect = lambda fast=True: blank
        runner.device.tap.side_effect = lambda sx, sy, hold_seconds=0.012: taps.append((round(sx * 1280), round(sy * 720)))
        pub = PublicRoomReturn(runner, CoopResultReader(self.vision, mode='协力'))

        def exit_roi_worker(writer, reader, stop):
            while not stop.is_set():
                writer.write(b'tap 1072 650\n')
                rep = reader.readline()
                if not rep:
                    return
                replies.append(rep.strip())
                if stop.wait(0.025):
                    return

        with patch.object(original_settlement.subprocess, 'Popen',
                          side_effect=lambda *a, **kw: _FakePipeProcess(exit_roi_worker)):
            with self.assertRaises(TimeoutError):
                original_settlement.continue_settlement(pub, Path('dummy'), 'public', finishing=False, timeout=0.35)

        self.assertEqual(taps, [], f'Worker Exit-ROI tap slipped through on run: {taps}')
        self.assertTrue(replies and all(r == b'skip' for r in replies), replies)

        # 2) Worker sending 'done 0' while on point-less 'extra:安全拦截弹窗' must NOT restart worker!
        spawns = [0]
        blocked_taps = []
        runner.device.tap.side_effect = lambda sx, sy, hold_seconds=0.012: blocked_taps.append((sx, sy))

        def done0_worker(writer, reader, stop):
            spawns[0] += 1
            time.sleep(0.08)
            writer.write(b'done 0\n')
            stop.wait(2.0)

        with patch.object(pub, 'original_screen', return_value=('extra:安全拦截弹窗', None)), \
             patch.object(original_settlement.subprocess, 'Popen',
                          side_effect=lambda *a, **kw: _FakePipeProcess(done0_worker)):
            with self.assertRaises(TimeoutError):
                original_settlement.continue_settlement(pub, Path('dummy'), 'public', finishing=False, timeout=0.4)

        self.assertEqual(spawns[0], 1, 'done 0 on extra:安全拦截弹窗 must not restart worker')
        self.assertEqual(blocked_taps, [])

    def test_dimmed_reward_recognized_and_continuous_dual_pulse_without_stall(self):
        import original_settlement

        reward_img = self._load(self.reward_path)
        dim_arr = np.asarray(reward_img).copy()
        # Dim the bottom-right [下一步] button AND tint/alter the group-rank rim so
        # only white MULTI SCORE RANK lettering (_has_rank_text) + group-total + reward-label match!
        dim_arr[600:700, 945:1200] = (dim_arr[600:700, 945:1200] * 0.45).astype(np.uint8)
        dim_arr[30:52, 80:460, 0] = np.clip(dim_arr[30:52, 80:460, 0].astype(np.int16) - 25, 0, 255).astype(np.uint8)
        dim_reward_img = Image.fromarray(dim_arr)
        room_img = self._load(self.room_path)

        runner = Mock()
        runner.vision = self.vision
        runner.stop = threading.Event()
        runner.result_recorder = None
        reader = CoopResultReader(self.vision, mode='协力')
        pub = PublicRoomReturn(runner, reader)
        px = self.vision._prepare(dim_reward_img)
        res = reader.group_result(px)
        self.assertIsNotNone(res, 'Dimmed reward page must still be recognized via _has_rank_text')
        self.assertEqual(res['kind'], 'reward')
        self.assertIsNone(res['hit'])
        self.assertEqual(pub.original_screen(dim_reward_img, px, finishing=False), ('result', None))
        self.assertEqual(pub._last_safe_next_point, (1072, 650))

        # A white central modal sitting on top of dimmed reward MUST NOT be classified as reward!
        modal_reward_arr = dim_arr.copy()
        modal_reward_arr[180:540, 320:960] = (250, 250, 250)
        self.assertIsNone(reader.group_result(self.vision._prepare(Image.fromarray(modal_reward_arr))))

        # Continuous dual pulse must fire BOTH (1072,650) and (640,543) rapidly even with an idle worker
        # and slow capture frames (driven via queue.Empty ticks without 0.35s stalls).
        stage = ['dim_reward']
        taps = []
        next_cnt = [0]
        rew_cnt = [0]
        runner.wait.side_effect = lambda s=0: None
        runner.foreground.side_effect = lambda: None
        runner.frame.side_effect = lambda fast=True: dim_reward_img if stage[0] == 'dim_reward' else room_img

        def record_tap(sx, sy, hold_seconds=0.012):
            px_t, py_t = round(sx * 1280), round(sy * 720)
            taps.append((px_t, py_t))
            if stage[0] == 'dim_reward':
                if px_t > 950 and py_t > 600:
                    next_cnt[0] += 1
                elif (px_t, py_t) == (640, 543):
                    rew_cnt[0] += 1
                if next_cnt[0] >= 2 and rew_cnt[0] >= 2:
                    stage[0] = 'room'

        runner.device.tap.side_effect = record_tap

        def idle_worker(writer, reader_pipe, stop):
            stop.wait(5.0)

        t0 = time.monotonic()
        with patch.object(original_settlement.subprocess, 'Popen',
                          side_effect=lambda *a, **kw: _FakePipeProcess(idle_worker)):
            page, _ = original_settlement.continue_settlement(pub, Path('dummy'), 'public', finishing=False, timeout=5)
        elapsed = time.monotonic() - t0
        self.assertEqual(page, 'room_search')
        self.assertGreaterEqual(next_cnt[0], 2, taps)
        self.assertGreaterEqual(rew_cnt[0], 2, taps)
        self.assertLess(elapsed, 0.85, f'Continuous dual pulse was too slow ({elapsed:.2f}s): {taps}')

    def test_bailout_room_slide_in_with_fast_page_room_waits_instead_of_crashing(self):
        # Reproduce exact 1.0.39 bailout crash: after clicking 协力演出, coop_fast_page returns
        # 'room' on a sliding-in room card while fixed ROOM_ROI recognize_public_room is None.
        # Engine must wait smoothly for the settled room frame instead of crashing inside PublicRoomEntry!
        from engine import Options
        from test_navigation import EndScenario, make_runner
        import public_room_entry

        room_img = self._load(self.room_path)
        slide_img = Image.new('RGB', (1280, 720), (200, 180, 220))
        frames = [slide_img, room_img]
        r = make_runner(Options(mode='协力', region='cn', room='传说房间', count=1), frames)
        r.vision._prepare = self.vision._prepare
        r.vision._to_screen = lambda x, y: (x, y)
        r.vision.coop_fast_page = lambda img: 'room'
        r.vision.button = lambda img, names, **kw: None

        entered_with = []
        class FakeEntry:
            def __init__(self, runner, initial):
                entered_with.append(initial)
                self.interrupted = False
            def run(self):
                raise EndScenario()

        with patch.object(public_room_entry, 'recognize_public_room',
                          side_effect=lambda v, img: None if img is slide_img else '传说房间'), \
             patch.object(public_room_entry, 'PublicRoomEntry', FakeEntry):
            with self.assertRaises(EndScenario):
                r.navigate()

        self.assertEqual(len(entered_with), 1)
        self.assertIs(entered_with[0], room_img, 'Must wait for settled room_img, never call PublicRoomEntry on slide_img')


class CoopSixthSkillBailoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vision = Vision()
        cls.five_player_frames = [
            ROOT / 'verification/live-106-1794836463496/frames/1794838020192.jpg',
            ROOT / 'verification/original-modules-20261116/live-1.0.9/frames/1794843380833.jpg',
            ROOT / 'verification/original-modules-20261116/live-1.0.7/frames/1794841807421.jpg',
            ROOT / 'tests/fixtures/coop-bailout-20261120/跳车保体力-170-004.png',
            ROOT / 'tests/fixtures/coop-bailout-20261120/跳车保体力-606-004.png',
        ]
        cls.two_player_frames = [
            ROOT / '验证/车队不指定歌曲实测/convoy-pair-1794728976594/nav-0141.jpg',
            ROOT / '验证/私人房不指定歌曲实测/private-hard-20261115T072912/nav-0055.jpg',
        ]
        cls.ready_frame = ROOT / 'verification/original-modules-20261116/live-1.0.7/frames/1794841702273.jpg'
        cls.opening_frame = ROOT / '验证/传说房不指定歌曲实测/legend-hard-20261115T072220/nav-0021.jpg'

    @staticmethod
    def _load(path):
        with Image.open(path) as im:
            return im.convert('RGB')

    @staticmethod
    def _mask_out_segment(img, x0, x1):
        arr = np.asarray(img).copy()
        arr[33:55, x0:x1] = (88, 88, 88)
        return Image.fromarray(arr)

    def test_analyze_coop_score_bar_distinguishes_5p_4p_2p_and_non_hud(self):
        for path in self.five_player_frames:
            with self.subTest(five_p=path.name):
                info = analyze_coop_score_bar(self.vision, self._load(path))
                self.assertIsNotNone(info)
                self.assertEqual(info['count'], 5)
                self.assertEqual(info['present'], ('R', 'B', 'O', 'G', 'P'))
                self.assertEqual(info['missing'], ())

        for path in self.two_player_frames:
            with self.subTest(two_p=path.name):
                info = analyze_coop_score_bar(self.vision, self._load(path))
                self.assertIsNotNone(info)
                self.assertEqual(info['count'], 2)
                self.assertEqual(info['present'], ('R', 'B'))
                self.assertEqual(info['missing'], ('O', 'G', 'P'))

        # Simulate each single player disconnecting on a real FEVER 5-player frame -> 4/5 colors.
        five_img = self._load(self.five_player_frames[0])
        for missing_key, (x0, x1) in (
            ('R', (62, 128)),
            ('B', (128, 236)),
            ('O', (236, 356)),
            ('G', (356, 434)),
            ('P', (434, 468)),
        ):
            with self.subTest(dropped=missing_key):
                four_img = self._mask_out_segment(five_img, x0, x1)
                info4 = analyze_coop_score_bar(self.vision, four_img)
                self.assertIsNotNone(info4)
                self.assertEqual(info4['count'], 4)
                self.assertEqual(info4['missing'], (missing_key,))

        # Also test dropping each single player on the real 170/606 salmon-orange captures.
        for fixture_name, ranges in (
            ('跳车保体力-170-004.png', (('R', (62, 150)), ('B', (149, 231)), ('O', (230, 310)), ('G', (320, 388)), ('P', (386, 468)))),
            ('跳车保体力-606-004.png', (('R', (62, 132)), ('B', (131, 184)), ('O', (183, 272)), ('G', (271, 352)), ('P', (351, 420)))),
        ):
            img = self._load(ROOT / 'tests/fixtures/coop-bailout-20261120' / fixture_name)
            for missing_key, (x0, x1) in ranges:
                with self.subTest(fixture=fixture_name, dropped=missing_key):
                    info4 = analyze_coop_score_bar(self.vision, self._mask_out_segment(img, x0, x1))
                    self.assertIsNotNone(info4)
                    self.assertEqual(info4['count'], 4)
                    self.assertEqual(info4['missing'], (missing_key,))

        # Blended mixed-hue columns (half pink, half yellow-green in the same column)
        # must be rejected by circular concentration rather than averaged into phantom Orange.
        mixed_arr = np.asarray(five_img).copy()
        mixed_arr[33:44, 236:356] = (240, 50, 170)   # vivid pink/magenta (~H=160)
        mixed_arr[44:55, 236:356] = (140, 230, 50)   # vivid yellow-green (~H=45)
        info_mixed = analyze_coop_score_bar(self.vision, Image.fromarray(mixed_arr))
        self.assertIsNotNone(info_mixed)
        self.assertEqual(info_mixed['count'], 4)
        self.assertEqual(info_mixed['missing'], ('O',))

        # Ready screen, 0-score opening screen, and black screen must return None.
        self.assertIsNone(analyze_coop_score_bar(self.vision, self._load(self.ready_frame)))
        self.assertIsNone(analyze_coop_score_bar(self.vision, self._load(self.opening_frame)))
        self.assertIsNone(analyze_coop_score_bar(self.vision, Image.new('RGB', (1280, 720), (0, 0, 0))))

    def test_skill6_check_time_uses_local_json_or_85_percent_fallback(self):
        events = [Touch(2.0, 0, 'down', 3), Touch(102.0, 0, 'up', 3)]
        no_json_book = SimpleNamespace(official_chart_path=lambda sid, diff: None)
        t_fallback, src_fallback = skill6_check_time(no_json_book, 325, 'expert', events)
        self.assertEqual(src_fallback, 'ratio85')
        self.assertAlmostEqual(t_fallback, 2.0 + 100.0 * 0.85, places=3)

        # With a local Bestdori JSON containing 6 skill notes (120 BPM => 0.5s/beat):
        chart = [{'type': 'BPM', 'beat': 0, 'bpm': 120}]
        for beat in (10, 40, 70, 100, 130, 172):
            chart.append({'type': 'Single', 'beat': beat, 'lane': 3, 'skill': True})
        chart.append({'type': 'Single', 'beat': 204, 'lane': 3})
        with tempfile.TemporaryDirectory() as tmp:
            json_path = Path(tmp) / 'expert.json'
            json_path.write_text(json.dumps(chart), encoding='utf-8')
            json_book = SimpleNamespace(official_chart_path=lambda sid, diff: json_path)
            t_skill6, src_skill6 = skill6_check_time(json_book, 448, 'expert', events)
        self.assertEqual(src_skill6, 'skill6')
        self.assertAlmostEqual(t_skill6, 86.0 + 0.5, places=3)

        # If 6th skill is too close to the end, clamp at least 6.5s before last note.
        late_chart = [{'type': 'BPM', 'beat': 0, 'bpm': 120}]
        for beat in (10, 40, 70, 100, 130, 200):
            late_chart.append({'type': 'Single', 'beat': beat, 'lane': 3, 'skill': True})
        with tempfile.TemporaryDirectory() as tmp:
            json_path = Path(tmp) / 'expert.json'
            json_path.write_text(json.dumps(late_chart), encoding='utf-8')
            json_book = SimpleNamespace(official_chart_path=lambda sid, diff: json_path)
            t_clamped, _ = skill6_check_time(json_book, 448, 'expert', events)
        self.assertAlmostEqual(t_clamped, 102.0 - 6.5, places=3)

    def test_monitor_passes_on_transient_glitch_and_bails_on_sustained_4p(self):
        five_img = self._load(self.five_player_frames[0])
        four_img = self._mask_out_segment(five_img, 236, 356)

        # Transient 4-color frame followed by TWO 5-color frames => PASS, no bailout.
        mon_ok = CoopTeammateMonitor(self.vision, check_at=80.0)
        self.assertIsNone(mon_ok.observe(four_img, 79.5, 10.0))  # Before check_at
        self.assertIsNone(mon_ok.observe(four_img, 80.1, 10.2))
        self.assertIsNone(mon_ok.observe(five_img, 80.4, 10.5))
        self.assertIsNone(mon_ok.decision)  # 1 frame alone does not permanently lock pass
        self.assertIsNone(mon_ok.observe(five_img, 80.7, 10.8))
        self.assertEqual(mon_ok.decision, 'pass')

        # Single phantom 5-color frame followed by sustained 4-color frames STILL bails out!
        mon_phantom = CoopTeammateMonitor(self.vision, check_at=80.0)
        self.assertIsNone(mon_phantom.observe(five_img, 80.0, 10.0))
        self.assertIsNone(mon_phantom.observe(four_img, 80.25, 10.25))
        self.assertIsNone(mon_phantom.observe(four_img, 80.50, 10.50))
        res_p = mon_phantom.observe(four_img, 80.75, 10.75)
        self.assertIsNotNone(res_p)
        self.assertIn('4/5', res_p)
        self.assertIn('3P橙', res_p)

        # Sustained 4 frames over >=0.65s missing 3P Orange => BAILOUT.
        mon_bail = CoopTeammateMonitor(self.vision, check_at=80.0)
        for i, wall in enumerate((10.0, 10.25, 10.50, 10.75)):
            res = mon_bail.observe(four_img, 80.0 + i * 0.25, wall)
            if i < 3:
                self.assertIsNone(res)
            else:
                self.assertIsNotNone(res)
                self.assertIn('4/5', res)
                self.assertIn('3P橙', res)
        self.assertEqual(mon_bail.decision, 'bailout')
        self.assertIsNotNone(mon_bail.evidence_image)

    def test_live_phase_tracker_raises_coop_bailout_from_background_observer(self):
        five_img = self._load(self.five_player_frames[0])
        four_img = self._mask_out_segment(five_img, 236, 356)

        class FakeDevice:
            def __init__(self):
                self._frames = threading.Condition()
                self._latest = four_img
                self._sequence = 0
                self._latest_time = time.perf_counter()
                self._latest_diagnostics = {}

            def push(self, img):
                with self._frames:
                    self._latest = img
                    self._sequence += 1
                    self._latest_time = time.perf_counter()

        dev = FakeDevice()
        opts = Options(mode='协力', region='cn', live_sync=False, coop_bailout=True)
        raw = [Touch(1.0, 0, 'down', 3), Touch(100.0, 0, 'up', 3)]
        now = time.perf_counter()
        clock = ClockFit(now - 85.0)  # Current chart time ~85s
        mon = CoopTeammateMonitor(self.vision, check_at=84.0, min_samples=2, min_span=0.05, sample_interval=0.05)

        with LivePhaseTracker(dev, opts, raw, clock, enabled=False) as tracker:
            tracker.set_bailout_monitor(mon)
            raised = None
            deadline = time.perf_counter() + 2.5
            while time.perf_counter() < deadline:
                dev.push(four_img)
                time.sleep(0.08)
                try:
                    tracker.raise_if_unhealthy()
                except CoopTeammateBailout as exc:
                    raised = exc
                    break
        self.assertIsNotNone(raised)
        self.assertIn('4/5', str(raised))

    def test_coop_bailout_restarts_voids_round_recovers_and_finishes_count(self):
        opts = Options(mode='协力', region='cn', count=2, coop_bailout=True, auto_restart=False)
        frames = (
            [nav_frame('匹配歌曲', 'expert已选中', '协力准备完毕', song=1), nav_frame('暂停')]
            + [nav_frame('恢复标题开始'), nav_frame('恢复登录下一步'), nav_frame('恢复大厅演出'), nav_frame('协力演出')]
            + [nav_frame('匹配歌曲', 'expert已选中', '协力准备完毕', song=1), nav_frame('暂停'), nav_frame('演出结算', '下一步'), nav_frame('房间列表'), nav_frame('房间列表')]
            + [nav_frame('匹配歌曲', 'expert已选中', '协力准备完毕', song=2), nav_frame('暂停'), nav_frame('演出结算', '下一步')]
        )
        r = make_runner(opts, frames)
        r.game.restart = Mock()
        r.game.set_auto_restart = Mock()
        r.play = Mock(side_effect=[CoopTeammateBailout('第 6 技能检测到队友进度条仅 4/5 人（缺少 3P橙）'), None, None])

        r.navigate()

        r.game.restart.assert_called_once()
        self.assertEqual(r.done, 2)
        self.assertEqual(r.play.call_count, 3)
        self.assertIn('恢复标题开始', r.presses)
        self.assertIn('恢复登录下一步', r.presses)
        self.assertIn('恢复大厅演出', r.presses)
        self.assertIn('协力演出', r.presses)
        self.assertTrue(any('此局作废' in msg for msg in r.logs))

    def test_coop_bailout_recovers_from_transient_empty_dumpsys_after_force_stop(self):
        from device import DeviceError
        opts = Options(mode='协力', region='cn', count=1, coop_bailout=True)
        frames = (
            [nav_frame('匹配歌曲', 'expert已选中', '协力准备完毕', song=1), nav_frame('暂停')]
            + [nav_frame('恢复标题开始'), nav_frame('恢复大厅演出'), nav_frame('协力演出')]
            + [nav_frame('匹配歌曲', 'expert已选中', '协力准备完毕', song=1), nav_frame('暂停'), nav_frame('演出结算', '下一步')]
        )
        r = make_runner(opts, frames)
        r.game.restart = Mock(side_effect=DeviceError('停止游戏后前台已变化，未自动拉回游戏'))
        r.game.recovery_surface = Mock(side_effect=['other', 'launcher_closed'])
        r.game.launch = Mock()
        r.game.set_auto_restart = Mock()
        r.play = Mock(side_effect=[CoopTeammateBailout('仅 4/5 人'), None])

        r.navigate()

        r.game.restart.assert_called_once()
        r.game.launch.assert_called_once()
        self.assertEqual(r.done, 1)

    def test_coop_bailout_stops_after_five_consecutive_restarts(self):
        opts = Options(mode='协力', region='cn', count=2, coop_bailout=True)
        one_attempt = [nav_frame('匹配歌曲', 'expert已选中', '协力准备完毕', song=1), nav_frame('暂停')]
        frames = one_attempt + ([nav_frame('协力演出')] + one_attempt) * 6
        r = make_runner(opts, frames)
        r.game.restart = Mock()
        r.game.set_auto_restart = Mock()
        r.play = Mock(side_effect=CoopTeammateBailout('仅 4/5 人'))

        with self.assertRaisesRegex(RuntimeError, '协力连续跳车或退房重启已达 5 次上限'):
            r.navigate()
        self.assertEqual(r.game.restart.call_count, 5)
        self.assertEqual(r.done, 0)

    def test_ui_coop_bailout_defaults_off_persists_and_keeps_perform_scrollbar_free(self):
        from ui.model import DEFAULT_OPTIONS, MODES, Store
        self.assertIs(DEFAULT_OPTIONS['coop_bailout'], False)

        from test_ui_runs import Host
        with tempfile.TemporaryDirectory() as root:
            host = Host(root)
            host._launch = Mock()
            host.start_perform('coop', dict(coop_diff='EXPERT', coop_pick='不指定歌曲', room='传说房间', coop_bailout=True))
            self.assertIs(host._launch.call_args.args[4]['coop_bailout'], True)

            host._launch.reset_mock()
            host.start_perform('coop', dict(coop_diff='EXPERT', coop_pick='不指定歌曲', room='传说房间', coop_bailout=False))
            self.assertIs(host._launch.call_args.args[4]['coop_bailout'], False)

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
        self.assertFalse(page.controls['coop_bailout'].isChecked())
        scrolls = page.findChildren(QScrollArea)
        for mode_def in MODES:
            page.select_mode(mode_def.key)
            app.processEvents()
            self.assertEqual(page.controls['coop_bailout'].isVisibleTo(page), mode_def.key == 'coop')
            self.assertFalse(scrolls[0].verticalScrollBar().isVisible(), f'Unexpected scrollbar in mode {mode_def.key}')
        page.close()


if __name__ == '__main__':
    unittest.main()
