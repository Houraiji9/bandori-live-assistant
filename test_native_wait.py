import sys,threading,time,unittest
from native_wait import NativeWait,WAIT_OBJECT_0,WAIT_TIMEOUT

class Clock:
    def __init__(self):self.now=100.
    def __call__(self):return self.now
    def fallback(self,seconds):self.now+=seconds

class API:
    def __init__(self,clock):
        self.clock=clock;self.created=[];self.closed=[];self.cancelled=[]
        self.high_fail=False;self.all_fail=False;self.arm_fail=False;self.wait_fail=False
        self.close_fails=0;self.cancel_fail=False;self.early=False;self.timeout=False
        self.duration=0.;self.on_wait=None;self.live=set()
    def create(self,high):
        self.created.append(high)
        if self.all_fail or high and self.high_fail:raise OSError('unsupported')
        handle=len(self.created);self.live.add(handle);return handle
    def arm(self,handle,seconds):
        if self.arm_fail:raise OSError('arm failed')
        self.duration=seconds
    def wait(self,handle,timeout_ms):
        if self.wait_fail:raise OSError('wait failed')
        self.clock.now+=self.duration*(.5 if self.early else 1.)
        if self.on_wait:self.on_wait()
        return WAIT_TIMEOUT if self.timeout else WAIT_OBJECT_0
    def cancel(self,handle):
        self.cancelled.append(handle)
        if self.cancel_fail:raise OSError('cancel failed')
    def close(self,handle):
        if self.close_fails:
            self.close_fails-=1;raise OSError('temporary close failure')
        self.closed.append(handle);self.live.discard(handle)

class NativeWaitTest(unittest.TestCase):
    def make(self,clock,api,**kwargs):
        return NativeWait(_api_factory=lambda:api,_clock=clock,_platform='win32',_fallback=clock.fallback,**kwargs)
    def test_high_resolution_absolute_deadline_and_cleanup(self):
        clock=Clock();api=API(clock)
        with self.make(clock,api) as wait:
            self.assertEqual(wait.mode,'windows-high-resolution')
            self.assertTrue(wait.wait_until(100.027))
            self.assertAlmostEqual(clock.now,100.027)
            self.assertEqual(wait.native_waits,3)
        self.assertEqual(api.created,[True]);self.assertEqual(api.cancelled,[1]);self.assertEqual(api.closed,[1])
    def test_early_signals_recalculate_original_deadline(self):
        clock=Clock();api=API(clock);api.early=True
        with self.make(clock,api) as wait:
            self.assertTrue(wait.wait_until(100.011))
            self.assertAlmostEqual(clock.now,100.011)
            self.assertGreater(wait.native_waits,2)
    def test_regular_timer_fallback(self):
        clock=Clock();api=API(clock);api.high_fail=True
        with self.make(clock,api) as wait:
            self.assertEqual(wait.mode,'windows-standard');self.assertTrue(wait.wait_until(100.012))
        self.assertEqual(api.created,[True,False]);self.assertFalse(api.live)
    def test_allocation_and_runtime_failure_fall_back(self):
        for fault in ('all_fail','arm_fail','wait_fail','timeout'):
            clock=Clock();api=API(clock);setattr(api,fault,True)
            with self.make(clock,api) as wait:
                self.assertTrue(wait.wait_until(100.023));self.assertEqual(wait.mode,'python-event')
                self.assertGreater(wait.fallback_waits,0)
            self.assertFalse(api.live)
    def test_cancel_during_segment_and_overdue_cancel_first(self):
        clock=Clock();api=API(clock);stop=threading.Event();api.on_wait=stop.set
        with self.make(clock,api,stop=stop) as wait:
            self.assertFalse(wait.wait_until(110.))
            self.assertLessEqual(clock.now,100.010001)
            self.assertFalse(wait.wait_until(1.))
    def test_exception_cleanup_and_context_reuse(self):
        clock=Clock();api=API(clock);wait=self.make(clock,api)
        with self.assertRaisesRegex(ValueError,'body'):
            with wait:raise ValueError('body')
        self.assertFalse(api.live)
        with wait:self.assertTrue(wait.wait_until(clock.now+.002))
        self.assertEqual(len(api.closed),2)
    def test_failed_close_retained_then_retried(self):
        clock=Clock();api=API(clock);api.close_fails=2;wait=self.make(clock,api)
        with wait:pass
        self.assertTrue(wait.diagnostics()['open_handle'])
        with wait:
            self.assertEqual(wait.mode,'python-event')
            self.assertEqual(api.created,[True])
            self.assertTrue(wait.wait_until(clock.now+.001))
        self.assertFalse(api.live)
        self.assertTrue(wait.retry_close())
    def test_cancel_failure_still_closes_handle(self):
        clock=Clock();api=API(clock);api.cancel_fail=True
        with self.make(clock,api):pass
        self.assertFalse(api.live)
    def test_disabled_and_nonwindows_never_load_api(self):
        def forbidden():raise AssertionError('native API loaded')
        for kwargs in ({'enabled':False},{'_platform':'linux'}):
            clock=Clock()
            with NativeWait(_api_factory=forbidden,_clock=clock,_fallback=clock.fallback,**kwargs) as wait:
                self.assertTrue(wait.wait_until(100.001));self.assertEqual(wait.mode,'python-event')
    @unittest.skipUnless(sys.platform=='win32','Windows-only native handle smoke test')
    def test_real_windows_short_wait_and_no_device(self):
        with NativeWait(max_slice=.005) as wait:
            started=time.perf_counter();self.assertTrue(wait.wait_until(started+.015))
            self.assertGreaterEqual(time.perf_counter(),started+.015)
            self.assertIn(wait.mode,('windows-high-resolution','windows-standard','python-event'))
        self.assertFalse(wait.diagnostics()['open_handle'])

if __name__=='__main__':unittest.main()
