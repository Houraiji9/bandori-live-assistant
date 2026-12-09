"""Bounded integration checks for the upstream gate adapter; no device access."""
import unittest
from unittest.mock import patch

import numpy as np

from public_start import PublicPerformanceStart


class Gate:
    def __init__(self, steps):
        self.steps = iter(steps)
        self.frozen = False

    def observe(self, frame, stamp):
        self.frozen, anchor = next(self.steps)
        return anchor


class Lane:
    horizon = .074

    def __init__(self, crossing):
        self.crossing = crossing

    def feed_at(self, frame, stamp):
        return self.crossing


class PublicStartTests(unittest.TestCase):
    frame = np.zeros((2, 2, 3), dtype=np.uint8)

    def make(self, steps, crossings):
        gate = Gate(steps)
        created = []
        candidates = iter(crossings)

        def factory():
            lane = Lane(next(candidates))
            created.append(lane)
            return lane

        with patch('public_start.cooperative_start_gate', return_value=gate):
            start = PublicPerformanceStart(factory, .0407)
        return start, created

    def test_popup_discards_old_track_after_baseline_was_frozen(self):
        start, created = self.make(
            [(True, None), (False, None), (True, None), (True, 10.)],
            [9.9, 10.01],
        )
        self.assertIsNone(start.observe(self.frame, 9.))
        previous = start.lanes
        self.assertEqual(start.crossing, 9.9)
        self.assertIsNone(start.observe(self.frame, 9.1))
        self.assertIsNone(start.lanes)
        self.assertIsNone(start.crossing)
        self.assertIsNone(start.observe(self.frame, 9.2))
        self.assertIsNot(start.lanes, previous)
        self.assertEqual(len(created), 2)
        self.assertEqual(start.observe(self.frame, 9.95), 10.01)

    def test_geometry_cannot_output_before_upstream_anchor_exists(self):
        start, _ = self.make([(True, None), (True, None)], [9.98, None])
        self.assertIsNone(start.observe(self.frame, 9.8))
        self.assertIsNone(start.observe(self.frame, 10.2))
        self.assertIsNone(start.source)

    def test_expired_lane_candidate_does_not_block_the_real_first_note(self):
        start, lanes = self.make([(True, None), (True, None), (True, 11.)], [9.98, 11.01])
        self.assertIsNone(start.observe(self.frame, 9.9))
        self.assertIsNone(start.observe(self.frame, 10.94))
        self.assertEqual(start.observe(self.frame, 10.95), 11.01)
        self.assertEqual(len(lanes), 2)

    def test_missing_geometry_stops_at_bounded_window_without_late_takeover(self):
        start, _ = self.make([(True, 10.)], [None])
        self.assertIsNone(start.observe(self.frame, 9.95))
        with self.assertRaisesRegex(RuntimeError,'首拍未确认，本局未发送演奏触控'):
            start.observe(self.frame, 10.034)
        self.assertIsNone(start.source)

    def test_geometry_after_old_cutoff_can_still_dispatch_on_time(self):
        start, _ = self.make([(True, 10.)], [None])
        self.assertIsNone(start.observe(self.frame, 9.96))
        start.lanes.crossing = 10.045
        self.assertEqual(start.observe(self.frame, 10.), 10.045)

    def test_cached_preband_decoration_does_not_starve_real_first_note(self):
        start, created = self.make([(True, None), (True, 10.)], [9.80, 10.02])
        self.assertIsNone(start.observe(self.frame, 9.76))
        self.assertEqual(start.observe(self.frame, 9.82), 10.02)
        self.assertEqual(len(created), 2)

    def test_discarded_preband_candidate_cannot_extend_opening_deadline(self):
        start, _ = self.make([(True, None), (True, 10.)], [9.80, None])
        self.assertIsNone(start.observe(self.frame, 9.76))
        with self.assertRaisesRegex(RuntimeError, '首拍未确认，本局未发送演奏触控'):
            start.observe(self.frame, 10.034)

    def test_capture_delay_cannot_dispatch_an_expired_first_note(self):
        start, _ = self.make([(True, 10.)], [10.02])
        with self.assertRaisesRegex(RuntimeError, '已错过首拍发送时机，本局未发送演奏触控'):
            start.observe(self.frame, 9.96, now=10.)

    def test_current_frame_can_dispatch_without_waiting_for_an_extra_frame(self):
        start, _ = self.make([(True, 10.)], [10.032])
        start.dispatch_lead = .024
        self.assertEqual(start.observe(self.frame, 9.99, now=lambda: 10.), 10.032)

    def test_processing_latency_is_included_before_accepting_the_crossing(self):
        start, _ = self.make([(True, 10.)], [10.032])
        start.dispatch_lead = .024
        with self.assertRaisesRegex(RuntimeError, '未发送演奏触控'):
            start.observe(self.frame, 9.99, now=lambda: 10.012)

    def test_later_same_lane_note_outside_opening_window_is_rejected(self):
        start, _ = self.make([(True, 10.)], [10.8])
        with self.assertRaisesRegex(RuntimeError, '首拍未确认，本局未发送演奏触控'):
            start.observe(self.frame, 10.034)

    def test_diagnostics_keep_only_twelve_samples_and_do_not_duplicate_frames(self):
        start, _ = self.make([(False, None)]*50, [])
        for stamp in np.arange(0., 2., .05):
            start.observe(self.frame, stamp)
        self.assertEqual(len(start.frames), 12)
        before = len(start.frames)
        start.observe(self.frame, 1.96)
        self.assertEqual(len(start.frames), before)

    def test_diagnostics_write_frames_and_metadata_offline(self):
        import tempfile
        import json
        from pathlib import Path
        start, _ = self.make([(False, None)], [])
        start.gate.report = lambda: {'photogate_latency_ms': 190.}
        start.observe(self.frame, 1.)
        with tempfile.TemporaryDirectory() as temp:
            start.save_diagnostics(temp, 325, 'expert')
            folder = Path(temp) / '开场-325-expert'
            report = json.loads((folder / 'diagnostics.json').read_text(encoding='utf8'))
            self.assertEqual(report['frames'][0]['stamp'], 1.)
            self.assertTrue((folder / report['frames'][0]['file']).is_file())
            original = (folder / 'diagnostics.json').read_bytes()
            start.source = '首轨过线'
            start.save_diagnostics(temp, 325, 'expert')
            self.assertEqual((folder / 'diagnostics.json').read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
