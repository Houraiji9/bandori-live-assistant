import unittest
from frame_presentation_clock import FramePresentationClock


def metadata(i,extra=0.,base=100.,jitter=0.,fps=60):
    pts=round(i*1e6/fps)
    decoded=base+pts/1e6+.040+jitter+extra
    return {'device_pts_us':pts,'decoded':decoded,'packet_received':decoded-.002}


def warm(clock,count=60,fps=60):
    for i in range(count):clock.record(i,metadata(i,jitter=(i%3-1)*.0005,fps=fps))


class FrameClockTest(unittest.TestCase):
    def test_extra_35ms_removed_but_fixed_40ms_retained(self):
        clock=FramePresentationClock();warm(clock)
        data=metadata(60,extra=.035);stamp=clock.record(60,data)
        self.assertTrue(stamp.corrected)
        self.assertAlmostEqual(stamp.removed_delay,.035,delta=.001)
        expected=100+data['device_pts_us']/1e6+.040
        self.assertAlmostEqual(stamp.presentation_time,expected,delta=.001)
        self.assertFalse(clock.diagnostics()['fixed_end_to_end_latency_known'])
    def test_normal_jitter_unchanged(self):
        clock=FramePresentationClock();warm(clock)
        stamp=clock.record(60,metadata(60,jitter=.002))
        self.assertFalse(stamp.corrected);self.assertEqual(stamp.decoded,stamp.presentation_time)
    def test_correction_bounded_and_current_frame_not_baseline(self):
        clock=FramePresentationClock();warm(clock)
        stamp=clock.record(60,metadata(60,extra=.090))
        self.assertAlmostEqual(stamp.removed_delay,.050)
    def test_small_sample_no_correction(self):
        clock=FramePresentationClock();warm(clock,10)
        stamp=clock.record(10,metadata(10,extra=.035))
        self.assertFalse(stamp.corrected)
    def test_pts_restart_and_stream_gap_rewarm(self):
        for restart in (True,False):
            clock=FramePresentationClock();warm(clock)
            data=metadata(60)
            if restart:data['device_pts_us']=0
            else:
                data['device_pts_us']+=1_000_000;data['decoded']+=1.;data['packet_received']+=1.
            stamp=clock.record(99,data)
            self.assertFalse(stamp.corrected)
            self.assertEqual(clock.diagnostics()['history_samples'],1)
    def test_unstable_prior_path_no_correction(self):
        clock=FramePresentationClock()
        for i in range(60):
            # Slowly varying +25ms ensures decoded times remain increasing.
            delay=(i%30)*.001
            clock.record(i,metadata(i,extra=delay))
        stamp=clock.record(60,metadata(60,extra=.050))
        self.assertFalse(stamp.corrected)
    def test_exact_frame_lookup_never_uses_latest(self):
        clock=FramePresentationClock();warm(clock)
        data=metadata(60,extra=.035);stamp=clock.record(60,data)
        self.assertEqual(clock.time_for(60,data),stamp.presentation_time)
        wrong=metadata(61,extra=.030)
        self.assertEqual(clock.time_for(60,wrong),wrong['decoded'])
        self.assertEqual(clock.time_for(999,wrong),wrong['decoded'])
        self.assertEqual(clock.record(60,data),stamp)
    def test_missing_metadata_falls_back_and_invalid_decoded_rejected(self):
        clock=FramePresentationClock();warm(clock)
        stamp=clock.record(60,{'decoded':101.08})
        self.assertFalse(stamp.corrected)
        self.assertEqual(stamp.presentation_time,101.08)
        with self.assertRaises(ValueError):clock.record(61,{'decoded':float('nan')})
    def test_very_high_frame_rate_order_is_preserved(self):
        clock=FramePresentationClock(min_span=.1);warm(clock,60,fps=240)
        a=clock.record(60,metadata(60,extra=.007,fps=240))
        b=clock.record(61,metadata(61,extra=.009,fps=240))
        self.assertGreater(b.presentation_time,a.presentation_time)
        self.assertLessEqual(b.removed_delay,.050)

if __name__=='__main__':unittest.main()
