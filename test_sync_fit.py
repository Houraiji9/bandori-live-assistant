"""Synthetic timing evidence only; no live game precision claims."""
import random
import unittest
from dataclasses import dataclass
from sync_fit import ClockFit, ClockMatcher, CrossingTracker, remaining_events


@dataclass(frozen=True)
class E:
    t: float
    finger: int
    action: str
    lane: float


def events(points):
    output = []
    for i, (t, lane) in enumerate(points):
        output += [E(t, i % 10, 'down', lane), E(t + .02, i % 10, 'up', lane)]
    return sorted(output, key=lambda e: e.t)


class SyncFitTests(unittest.TestCase):
    def test_two_spatial_samples_predict_precise_future_crossing(self):
        t = CrossingTracker(.8)
        self.assertEqual(t.feed([(2, .68, .5, .02)], 10), [])
        hit = t.feed([(2, .74, .5, .02)], 10.03)
        self.assertEqual(hit[0][0], 2)
        self.assertAlmostEqual(hit[0][1], 10.06, places=8)
        self.assertEqual(t.feed([(2, .80, .5, .02)], 10.06), [])

    def test_single_frame_requires_explicit_user_speed(self):
        self.assertEqual(CrossingTracker(.8).feed([(0, .77, .2, .02)], 3), [])
        result = CrossingTracker(.8, fixed_speed=1.5).feed([(0, .77, .2, .02)], 3)
        self.assertAlmostEqual(result[0][1], 3.02)
        with self.assertRaises(ValueError): CrossingTracker(.8, fixed_speed=-1)

    def test_same_lane_distinct_notes_and_dropped_frame(self):
        tracker = CrossingTracker(.8)
        tracker.feed([(1, .7, .3, .02)], 1)
        tracker.feed([], 1.01)
        first = tracker.feed([(1, .76, .3, .02)], 1.03)
        tracker.feed([(1, .72, .3, .02)], 1.07)
        second = tracker.feed([(1, .78, .3, .02)], 1.10)
        self.assertAlmostEqual(first[0][1], 1.05)
        self.assertAlmostEqual(second[0][1], 1.11)

    def test_static_points_do_not_create_a_velocity(self):
        tracker = CrossingTracker(.8)
        tracker.feed([(3, .78, .5, .02)], 1)
        self.assertEqual(tracker.feed([(3, .78, .5, .02)], 1.02), [])
        with self.assertRaises(ValueError): tracker.feed([], 1.02)

    def irregular(self):
        return [(0, 0), (.23, 4), (.71, 1), (.94, 6), (1.56, 2), (1.56, 5),
                (1.87, 0), (2.43, 3), (2.61, 6), (3.19, 2), (3.62, 1), (4.31, 5)]

    def test_resync_after_missed_notes_and_outlier(self):
        matcher = ClockMatcher(events(self.irregular()))
        observations = [(lane, 100 + t) for t, lane in self.irregular()[2:10]]
        observations.insert(3, (4, 101.19))  # false positive
        result = None
        for lane, stamp in observations:
            candidate = matcher.observe(lane, stamp)
            if candidate: result = candidate
        self.assertIsNotNone(result, matcher.reason)
        self.assertAlmostEqual(result.zero, 100, places=7)
        self.assertGreaterEqual(result.matches, 7)
        self.assertFalse(result.provisional)

    def test_lane_identity_rejects_wrong_chart(self):
        matcher = ClockMatcher(events([(i * .37, 0) for i in range(15)]))
        for i in range(10): self.assertIsNone(matcher.observe(6, 100 + i * .37))
        self.assertIsNone(matcher.fit)

    def test_periodic_rhythm_ambiguity_is_refused(self):
        matcher = ClockMatcher(events([(i * .5, i % 2) for i in range(30)]))
        for i in range(8): self.assertIsNone(matcher.observe(i % 2, 100 + i * .5))
        self.assertIn('ambiguous', matcher.reason)

    def test_drift_and_jitter_fit(self):
        matcher = ClockMatcher(events(self.irregular()), tolerance=.025)
        rng = random.Random(73)
        for t, lane in self.irregular():
            matcher.observe(lane, 20 + 1.003 * t + rng.uniform(-.002, .002))
        self.assertIsNotNone(matcher.fit, matcher.reason)
        self.assertAlmostEqual(matcher.fit.scale, 1.003, delta=.0015)
        self.assertAlmostEqual(matcher.fit.wall(3), 23.009, delta=.004)

    def test_explicit_first_anchor_is_marked_provisional(self):
        matcher = ClockMatcher(events(self.irregular()), trust_first=True)
        first = matcher.observe(0, 20)
        self.assertTrue(first.provisional)
        self.assertEqual(first.wall(0), 20)
        for t, lane in self.irregular()[1:]: matcher.observe(lane, 20 + t)
        self.assertFalse(matcher.fit.provisional)

    def test_duplicate_crossings_do_not_inflate_support(self):
        matcher = ClockMatcher(events(self.irregular()))
        matcher.observe(0, 10)
        matcher.observe(0, 10.01)
        self.assertEqual(len(matcher.observations), 1)

    def test_skip_missed_whole_gestures_without_burst_or_orphan_up(self):
        seq = [E(0, 0, 'down', 1), E(.8, 0, 'move', 2), E(1, 0, 'up', 2),
               E(2, 1, 'down', 3), E(2.1, 1, 'up', 3)]
        fit = ClockFit(10)
        self.assertEqual(remaining_events(seq, fit, 10.5), seq[3:])
        with self.assertRaises(ValueError): remaining_events(seq, fit, 10.5, skip_missed=False)
        with self.assertRaises(ValueError): remaining_events(seq[1:], fit, 9)


if __name__ == '__main__':
    unittest.main()
