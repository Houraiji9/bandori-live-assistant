import threading,time,unittest
from types import SimpleNamespace
from dataclasses import dataclass
import cv2,numpy as np
from PIL import Image
from engine import Options
from sync_fit import ClockFit
from live_sync import LivePhaseTracker,PhaseEvidence,LaneROI,_BarTracker

@dataclass
class Event:
    t:float
    lane:int
    action:str='down'


def chart(count=90):
    lanes=[0,3,6,1,4,2,5]
    return [Event(1+i*.21,lanes[i%7]) for i in range(count)]


class LiveSyncTest(unittest.TestCase):
    def test_seventy_ms_late_step_is_bounded_and_recovers(self):
        raw=chart();model=PhaseEvidence(raw,ClockFit(100))
        history=[]
        for event in raw:
            delay=.008+(.070 if event.t>5 else 0)
            previous=model.correction
            history.append(model.observe(event.lane,100+event.t+delay))
            self.assertLessEqual(abs(model.correction-previous),.00800001)
        self.assertIsNotNone(model.baseline)
        self.assertGreater(model.correction,.050)
        self.assertLessEqual(model.correction,.080)
        self.assertTrue(all(v==0 for e,v in zip(raw,history) if e.t<5))
    def test_normal_noise_never_adjusts(self):
        raw=chart();model=PhaseEvidence(raw,ClockFit(100))
        for i,event in enumerate(raw):model.observe(event.lane,100+event.t+.008+(i%3-1)*.003)
        self.assertEqual(model.correction,0.)
    def test_wrong_lanes_do_not_establish_clock(self):
        raw=chart();model=PhaseEvidence(raw,ClockFit(100))
        for event in raw:model.observe((event.lane+1)%7,100+event.t+.07)
        self.assertEqual(model.correction,0.)
        self.assertIsNone(model.baseline)
    def test_prepared_observer_only_reads_frames_after_binding_and_can_cancel_beforehand(self):
        from unittest.mock import Mock
        class WaitingDevice:
            _frames = _latest = _sequence = _latest_time = None
        for cancelled in (False, True):
            tick=threading.Event()
            observer=LivePhaseTracker(WaitingDevice(),Options(live_sync=True),chart(),None)
            observer._snapshot=Mock(side_effect=lambda: tick.set())
            with observer:
                self.assertFalse(tick.wait(.025))
                if not cancelled:
                    clock=ClockFit(100)
                    observer.bind_clock(clock)
                    self.assertIs(observer.model.clock,clock)
                    self.assertTrue(tick.wait(.5))
                    with self.assertRaises(ValueError):observer.bind_clock(clock)
            self.assertFalse(observer._thread.is_alive())
            if cancelled:observer._snapshot.assert_not_called()

    def test_disabled_context_never_reads_device(self):
        class Forbidden:
            def __getattr__(self,name):raise AssertionError('Device accessed while disabled')
        with LivePhaseTracker(Forbidden(),Options(),chart(),ClockFit(100)) as tracker:
            self.assertEqual(tracker.correction_seconds(),0.)
    def test_suspension_discards_noisy_evidence(self):
        raw=chart();model=PhaseEvidence(raw,ClockFit(100))
        for event in raw[:20]:model.observe(event.lane,100+event.t+.008)
        model.suspend(110,'synthetic frame interruption')
        for event in raw[40:43]:model.observe(event.lane,100+event.t+.078)
        self.assertEqual(model.correction,0.)
    def test_synthetic_video_seventy_ms_late_end_to_end(self):
        options=Options(touch_y=.821);raw=chart(72)
        detector=LaneROI(options);tracker=_BarTracker(.821)
        evidence=PhaseEvidence(raw,ClockFit(100));crossings=0
        for frame_index in range(round(17*24)):
            chart_now=frame_index/24
            image=np.zeros((720,1280,3),dtype=np.uint8)
            for event in raw:
                delay=.008+(.07 if event.t>5 else 0)
                yn=.821+2*(chart_now-event.t-delay)
                if not .35<yn<.82:continue
                factor=(yn-.035)/(.821-.035)
                x=round((.5+(options.lanes()[event.lane]-.5)*factor)*1280)
                radius=round(80*factor);py=round(yn*720)
                cv2.rectangle(image,(x-radius,py-3),(x+radius,py+3),(0,255,255),-1)
            for lane,crossing in tracker.feed(detector.candidates(Image.fromarray(image)),100+chart_now):
                crossings+=1;evidence.observe(lane,crossing)
        self.assertGreater(crossings,45)
        self.assertIsNotNone(evidence.baseline)
        self.assertGreater(evidence.correction,.048)
        self.assertLess(evidence.correction,.085)
    def test_roi_moving_bar_crossing_and_static_rejection(self):
        options=Options(touch_y=.821);detector=LaneROI(options)
        tracker=_BarTracker(.821);outputs=[]
        for i in range(5):
            yn=.52+.06*i;factor=(yn-.035)/(.821-.035)
            x=round((.5+(options.lanes()[2]-.5)*factor)*1280)
            image=np.zeros((720,1280,3),dtype=np.uint8)
            cv2.rectangle(image,(x-round(80*factor),round(yn*720)-3),(x+round(80*factor),round(yn*720)+3),(0,255,255),-1)
            candidates=detector.candidates(Image.fromarray(image))
            outputs.extend(tracker.feed(candidates,100+i*.03))
        self.assertTrue(outputs)
        lane,cross=outputs[0]
        self.assertEqual(lane,2)
        self.assertAlmostEqual(cross,100+(.821-.52)/2,delta=.009)
        static=_BarTracker(.821)
        for i in range(10):self.assertEqual(static.feed(candidates,200+i*.05),[])

if __name__=='__main__':unittest.main()
