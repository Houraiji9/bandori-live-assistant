"""Regression tests for 1.0.43 live sync & coop opening reanchor fixes."""
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from drift_sync import AdaptiveDriftTracker, AdaptivePhaseEvidence
from engine import Options, RANDOM_JUDGMENT_LABEL, Runner
from songbook import Touch, compile_bestdori
from sync_fit import ClockFit


def _make_sparse_chart(count=90, start=3.137):
    # Varied intervals and lanes so CrossingPhase & AdaptivePhaseEvidence lock cleanly.
    lanes = [0, 6, 2, 4, 1, 5, 3]
    steps = [0.29, 0.34, 0.26, 0.38, 0.31, 0.27, 0.35]
    raw = []
    t = start
    for i in range(count):
        raw.append(Touch(t, i % 2, 'down', float(lanes[i % len(lanes)])))
        raw.append(Touch(t + 0.025, i % 2, 'up', float(lanes[i % len(lanes)])))
        t += steps[i % len(steps)]
    return raw


class LiveSync1043Tests(unittest.TestCase):
    def test_runner_enables_adaptive_drift_tracker_for_last_miss_profiles(self):
        raw = compile_bestdori([
            {'type': 'BPM', 'beat': 0, 'bpm': 120},
            {'type': 'Single', 'beat': 2, 'lane': 0},
            {'type': 'Single', 'beat': 3, 'lane': 3},
            {'type': 'Single', 'beat': 4, 'lane': 6},
        ])
        for profile in ('末键 MISS', '末键 MISS · 少量 GREAT', '末键 MISS · 较多 GREAT', RANDOM_JUDGMENT_LABEL):
            with self.subTest(profile=profile):
                device, book, vision, game = Mock(), Mock(), Mock(), Mock()
                device.phone = False
                device.frame_time = 100.0
                vision._failed_panel = None
                vision.sync_detector.return_value.feed_at.return_value = 100.0
                opts = Options(profile=profile, live_sync=True, early_sync=False)
                opts.validate()
                runner = Runner(device, book, vision, game, opts, threading.Event(), lambda m: None)
                now = [99.95]
                runner.wait = lambda seconds=0: now.__setitem__(0, now[0] + max(0, seconds))
                tracker = Mock()
                tracker.__enter__ = Mock(return_value=tracker)
                tracker.__exit__ = Mock(return_value=False)
                tracker.correction_seconds.return_value = 0.0
                tracker.replay_data.return_value = {'events': []}
                tracker.diagnostics.return_value = {
                    'correction_seconds': 0.0, 'processed_frames': 0,
                    'matches': 0, 'baseline': None, 'reason': 'ok',
                    'error': None, 'observations': [],
                }
                with patch('engine.time.perf_counter', side_effect=lambda: now[0]), \
                     patch('engine.random.choice', return_value='末键 MISS · 少量 GREAT'), \
                     patch('drift_sync.AdaptiveDriftTracker', return_value=tracker) as adt:
                    runner._play(125, raw)
                adt.assert_called_once()
                tracker.prepare_opening.assert_called_once()
                nodes_arg, first_arg, factory_arg = tracker.prepare_opening.call_args.args
                self.assertEqual(len(nodes_arg), 3)
                self.assertAlmostEqual(first_arg, 1.0, places=6)
                self.assertIs(factory_arg, tracker.new_evidence)

    def test_runner_keeps_live_phase_tracker_when_live_sync_disabled(self):
        raw = compile_bestdori([
            {'type': 'BPM', 'beat': 0, 'bpm': 120},
            {'type': 'Single', 'beat': 2, 'lane': 0},
            {'type': 'Single', 'beat': 4, 'lane': 6},
        ])
        device, book, vision, game = Mock(), Mock(), Mock(), Mock()
        device.phone = False
        device.frame_time = 100.0
        vision._failed_panel = None
        vision.sync_detector.return_value.feed_at.return_value = 100.0
        opts = Options(profile='末键 MISS · 少量 GREAT', live_sync=False, early_sync=False)
        runner = Runner(device, book, vision, game, opts, threading.Event(), lambda m: None)
        now = [99.95]
        runner.wait = lambda seconds=0: now.__setitem__(0, now[0] + max(0, seconds))
        with patch('engine.time.perf_counter', side_effect=lambda: now[0]), \
             patch('drift_sync.AdaptiveDriftTracker') as adt:
            runner._play(125, raw)
        adt.assert_not_called()

    def test_public_opening_reanchor_subtracts_geometric_expected_and_preserves_gap(self):
        # Reproduce #125 upward-flick early trigger (+46ms fast -> visual residual = +27.5ms + 46ms = +73.5ms).
        # Reanchor must shift by ~+46ms (NOT +73.5ms), preserve expected_gap_h/initial_band on the
        # rebuilt model, and keep total correction near +46ms with zero +27.5ms SLOW overshoot.
        raw = _make_sparse_chart(80, start=3.137)
        downs = [e for e in raw if e.action == 'down']
        nodes = [(e.t, e.lane) for e in downs]
        opts = Options(live_sync=True, touch_y=0.821, detect_y=0.795, delay_ms=-24)
        clock = ClockFit(500.0)
        tracker = AdaptiveDriftTracker(SimpleNamespace(), opts, raw, clock, public_opening=True)
        tracker.prepare_opening(nodes, downs[0].t, tracker.new_evidence)

        speed = 0.946
        expected_geom = (0.821 - 0.795) / speed  # ~27.48ms
        true_fast_error = 0.046  # 46ms early opening trigger
        geom = {'speed_hps': speed, 'quality': 0.98, 'samples': 4}

        for ev in downs:
            cr = clock.wall(ev.t) + expected_geom + true_fast_error
            tracker._observe(int(round(ev.lane)), cr, geom)
        tracker.model.flush(clock.wall(downs[-1].t) + 1.0)

        self.assertIsNotNone(tracker._reanchor)
        self.assertAlmostEqual(tracker._reanchor['expected'], expected_geom, delta=0.001)
        self.assertAlmostEqual(tracker._reanchor['shift'], true_fast_error, delta=0.002)
        # Rebuilt model must retain public_opening geometric config
        self.assertAlmostEqual(tracker.model.expected_gap_h, 0.821 - 0.795, places=6)
        self.assertAlmostEqual(tracker.model.initial_band, 0.003, places=6)
        self.assertIsNotNone(tracker.model.baseline)
        self.assertAlmostEqual(tracker.model.baseline, expected_geom, delta=0.0035)
        # Total applied correction after slew must stay right at +46ms (NOT +73.5ms!)
        final_corr = tracker._applied_correction(clock.wall(downs[-1].t) + 5.0)
        self.assertAlmostEqual(final_corr, true_fast_error, delta=0.007)

    def test_public_opening_moderate_23ms_error_does_not_false_reanchor_or_overshoot(self):
        # Reproduce 11/27 #413 (measured +50.5ms = +27.5ms geom + 23.0ms error).
        # Old code triggered +50.5ms reanchor -> 57 SLOW GREATs!
        # Fixed code must NOT reanchor; AdaptivePhaseEvidence smoothly corrects ~+23ms.
        raw = _make_sparse_chart(80, start=2.286)
        downs = [e for e in raw if e.action == 'down']
        nodes = [(e.t, e.lane) for e in downs]
        opts = Options(live_sync=True, touch_y=0.821, detect_y=0.795, delay_ms=-24)
        clock = ClockFit(700.0)
        tracker = AdaptiveDriftTracker(SimpleNamespace(), opts, raw, clock, public_opening=True)
        tracker.prepare_opening(nodes, downs[0].t, tracker.new_evidence)

        speed = 0.946
        expected_geom = (0.821 - 0.795) / speed
        true_fast_error = 0.023
        geom = {'speed_hps': speed, 'quality': 0.98, 'samples': 4}

        for ev in downs:
            cr = clock.wall(ev.t) + expected_geom + true_fast_error
            tracker._observe(int(round(ev.lane)), cr, geom)
        tracker.model.flush(clock.wall(downs[-1].t) + 1.0)

        self.assertIsNone(tracker._reanchor)
        self.assertIsNotNone(tracker.model.baseline)
        final_corr = tracker._applied_correction(clock.wall(downs[-1].t) + 5.0)
        self.assertGreater(final_corr, 0.012)
        self.assertLess(final_corr, 0.032)

    def test_public_opening_no_dead_zone_between_adaptive_window_and_reanchor(self):
        # Test across 36ms (AdaptivePhaseEvidence) and 42ms (reanchor): BOTH must recover cleanly.
        for err_ms, expect_reanchor in ((36.0, False), (42.0, True)):
            with self.subTest(err_ms=err_ms):
                raw = _make_sparse_chart(80, start=3.0)
                downs = [e for e in raw if e.action == 'down']
                nodes = [(e.t, e.lane) for e in downs]
                opts = Options(live_sync=True, touch_y=0.821, detect_y=0.795, delay_ms=-24)
                clock = ClockFit(400.0)
                tracker = AdaptiveDriftTracker(SimpleNamespace(), opts, raw, clock, public_opening=True)
                tracker.prepare_opening(nodes, downs[0].t, tracker.new_evidence)
                speed = 0.946
                expected_geom = (0.821 - 0.795) / speed
                geom = {'speed_hps': speed, 'quality': 0.98, 'samples': 4}
                for ev in downs:
                    tracker._observe(int(round(ev.lane)), clock.wall(ev.t) + expected_geom + err_ms / 1000.0, geom)
                tracker.model.flush(clock.wall(downs[-1].t) + 1.0)
                self.assertEqual(tracker._reanchor is not None, expect_reanchor)
                final_corr = tracker._applied_correction(clock.wall(downs[-1].t) + 5.0)
                self.assertAlmostEqual(final_corr, err_ms / 1000.0, delta=0.012)

    def test_mid_song_negative_phase_slip_recovers_quickly_without_false_reanchor(self):
        # Reproduce 11/30 #170: healthy start (+27.5ms geom), then -35ms slip at t=8s.
        raw = _make_sparse_chart(90, start=3.428)
        downs = [e for e in raw if e.action == 'down']
        nodes = [(e.t, e.lane) for e in downs]
        opts = Options(live_sync=True, touch_y=0.821, detect_y=0.795, delay_ms=-24)
        clock = ClockFit(1000.0)
        tracker = AdaptiveDriftTracker(SimpleNamespace(), opts, raw, clock, public_opening=True)
        tracker.prepare_opening(nodes, downs[0].t, tracker.new_evidence)
        speed = 0.946
        expected_geom = (0.821 - 0.795) / speed
        geom = {'speed_hps': speed, 'quality': 0.98, 'samples': 4}

        corr_at_16s = None
        for ev in downs:
            slip = -0.035 if ev.t >= 8.5 else 0.0
            cr = clock.wall(ev.t) + expected_geom + slip
            tracker._observe(int(round(ev.lane)), cr, geom)
            if corr_at_16s is None and ev.t >= 16.0:
                corr_at_16s = tracker._applied_correction(cr)
        tracker.model.flush(clock.wall(downs[-1].t) + 1.0)

        self.assertIsNone(tracker._reanchor)
        self.assertIsNotNone(tracker.model.baseline)
        self.assertIsNotNone(corr_at_16s)
        self.assertLess(corr_at_16s, -0.018)
        final_corr = tracker._applied_correction(clock.wall(downs[-1].t) + 5.0)
        self.assertAlmostEqual(final_corr, -0.035, delta=0.008)

    def test_public_opening_positive_delay_ms_has_symmetric_negative_limit(self):
        raw = _make_sparse_chart(40, start=2.0)
        clock = ClockFit(200.0)
        model = AdaptivePhaseEvidence(
            raw, clock, initial_band=0.003, dedup_window=0.060,
            expected_gap_h=0.026, detect_delay_s=0.025,
        )
        for ev in [e for e in raw if e.action == 'down'][:8]:
            model._speeds.append(0.95)
        max_neg, max_pos = model._initial_limits()
        exp = model.expected_center()
        self.assertAlmostEqual(exp, 0.026 / 0.95 - 0.025, places=6)
        self.assertGreaterEqual(max_neg, 0.045 - exp - 1e-9)
        self.assertGreaterEqual(max_pos, 0.050)

    def test_public_opening_delay_overshooting_gap_falls_back_to_safe_band(self):
        # Grok 4.7 P1 regression: when positive delay_ms >= gap_h/speed so expected_center()
        # clamps to 0.0, baseline must use the safe 1/60s band rather than crushing into ±3ms.
        raw = _make_sparse_chart(50, start=2.0)
        downs = [e for e in raw if e.action == 'down']
        clock = ClockFit(200.0)
        model = AdaptivePhaseEvidence(
            raw, clock, initial_band=0.003, dedup_window=0.060,
            expected_gap_h=0.026, detect_delay_s=0.040,
        )
        for ev in downs[:40]:
            model.observe(int(round(ev.lane)), clock.wall(ev.t) - 0.012, 0.98, speed_hps=0.95)
        model.flush(clock.wall(downs[40].t) + 1.0)
        self.assertEqual(model.expected_center(), 0.0)
        self.assertIsNotNone(model.baseline)
        # Must preserve -12ms within ±16.7ms band, NOT crush to -3ms!
        self.assertAlmostEqual(model.baseline, -0.012, delta=0.002)
        self.assertEqual(model.correction, 0.0)

    def test_non_public_opening_keeps_zero_expected_and_50ms_reanchor_threshold(self):
        raw = _make_sparse_chart(60, start=2.0)
        downs = [e for e in raw if e.action == 'down']
        nodes = [(e.t, e.lane) for e in downs]
        opts = Options(live_sync=True, touch_y=0.821, detect_y=0.795, delay_ms=-24)
        clock = ClockFit(300.0)
        tracker = AdaptiveDriftTracker(SimpleNamespace(), opts, raw, clock, public_opening=False)
        tracker.prepare_opening(nodes, downs[0].t, tracker.new_evidence)
        geom = {'speed_hps': 1.5, 'quality': 0.98, 'samples': 4}
        # +42ms must NOT trigger reanchor on non-public opening (threshold stays 50ms)
        for ev in downs[:20]:
            tracker._observe(int(round(ev.lane)), clock.wall(ev.t) + 0.042, geom)
        self.assertIsNone(tracker._reanchor)

        # +65ms MUST trigger reanchor with expected=0.0
        tracker2 = AdaptiveDriftTracker(SimpleNamespace(), opts, raw, clock, public_opening=False)
        tracker2.prepare_opening(nodes, downs[0].t, tracker2.new_evidence)
        for ev in downs[:20]:
            tracker2._observe(int(round(ev.lane)), clock.wall(ev.t) + 0.065, geom)
        self.assertIsNotNone(tracker2._reanchor)
        self.assertEqual(tracker2._reanchor['expected'], 0.0)
        self.assertAlmostEqual(tracker2._reanchor['shift'], 0.065, delta=0.002)

    def test_public_opening_unstable_speed_waits_instead_of_reanchoring_with_zero_expected(self):
        raw = _make_sparse_chart(40, start=2.0)
        downs = [e for e in raw if e.action == 'down']
        nodes = [(e.t, e.lane) for e in downs]
        opts = Options(live_sync=True, touch_y=0.821, detect_y=0.795, delay_ms=-24)
        clock = ClockFit(300.0)
        tracker = AdaptiveDriftTracker(SimpleNamespace(), opts, raw, clock, public_opening=True)
        tracker.prepare_opening(nodes, downs[0].t, tracker.new_evidence)
        # Speeds outside (0.3, 5.0) should prevent guessing expected=0.0
        geom = {'speed_hps': 6.0, 'quality': 0.98, 'samples': 4}
        for ev in downs[:15]:
            tracker._observe(int(round(ev.lane)), clock.wall(ev.t) + 0.065, geom)
        self.assertIsNone(tracker._reanchor)


if __name__ == '__main__':
    unittest.main()
