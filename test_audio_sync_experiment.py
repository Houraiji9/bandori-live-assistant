"""Offline signal tests only; no sound hardware, device, or UI calls."""
import unittest,time
from pathlib import Path
import numpy as np
from audio_sync_experiment import AudioMatcher,AudioMatch,AudioVisualProbe,AudioEvidenceError,capture_capabilities,decode_audio,RATE
class SignalTests(unittest.TestCase):
 def setUp(self):
  self.rate=1000;self.rng=np.random.RandomState(83);self.reference=self.rng.normal(0,.1,self.rate*40)
 def test_gain_noise_and_exact_position(self):
  matcher=AudioMatcher(self.reference,self.rate);query=self.reference[17234:21234]*.4+self.rng.normal(0,.003,4000)
  hit=matcher.match(query,100.2)
  self.assertIsNotNone(hit);self.assertAlmostEqual(hit.reference_seconds,17.234,places=6);self.assertGreater(hit.correlation,.98)
 def test_silence_unrelated_and_periodic_are_rejected(self):
  matcher=AudioMatcher(self.reference,self.rate)
  self.assertIsNone(matcher.match(np.zeros(3000),0))
  self.assertIsNone(matcher.match(self.rng.normal(0,.1,3000),0))
  t=np.arange(40000)/self.rate;periodic=np.sin(2*np.pi*20*t)
  self.assertIsNone(AudioMatcher(periodic,self.rate).match(periodic[5000:9000],0))
 def test_no_silent_stereo_or_unknown_live_clock(self):
  matcher=AudioMatcher(self.reference,self.rate)
  for kwargs in ({'source_kind':'system_mix'},{'source_kind':'process_loopback'}):
   with self.assertRaises(AudioEvidenceError):matcher.match(self.reference[:3000],0,**kwargs)
  with self.assertRaises(AudioEvidenceError):matcher.match(np.zeros((2,3000)),0)
 def test_diagnostic_never_equates_bgm_start_to_chart_start(self):
  probe=AudioVisualProbe()
  for i in range(4):
   match=AudioMatch(10+3*i,100+3*i,3,.99,.1,.002,.001,'local_file')
   report=probe.observe(match,10+3*i-.080-.001*i,.004)
  self.assertEqual(report['status'],'diagnostic_only');self.assertIsNone(report['absolute_correction_seconds'])
  self.assertAlmostEqual(report['observed_relative_drift_ppm'],1000/3,places=5)
  self.assertAlmostEqual(report['worst_timestamp_uncertainty_seconds'],.006)
 def test_real_crossing_time_not_file_start_is_compared(self):
  probe=AudioVisualProbe();match=AudioMatch(10,100,4,.99,.1,.002,.001,'local_file')
  probe.observe_crossing(match,11.92,102,.003)
  self.assertAlmostEqual(probe.rows[0]['delta'],.08)
  with self.assertRaises(AudioEvidenceError):probe.observe_crossing(match,20,105)

 def test_capability_probe_never_opens_audio(self):
  value=capture_capabilities(32);self.assertFalse(value['capture_started']);self.assertFalse(value['capture_implemented']);self.assertFalse(value['android_playback_duplicate_supported'])

@unittest.skipUnless(Path('tmp/audio-sync-experiment/783-jp-bgm783.mp3').is_file(),'Requires an explicitly downloaded public reference; never downloads in tests')
class ActualReferenceTest(unittest.TestCase):
 def test_public_game_reference_excerpt(self):
  reference,meta=decode_audio('tmp/audio-sync-experiment/783-jp-bgm783.mp3')
  matcher=AudioMatcher(reference);rng=np.random.RandomState(9)
  start=round(17.12325*RATE);query=reference[start:start+4*RATE]*.35+rng.normal(0,.0005,4*RATE)
  began=time.perf_counter();hit=matcher.match(query,100.0);elapsed=time.perf_counter()-began
  self.assertIsNotNone(hit);self.assertLessEqual(abs(hit.reference_seconds-start/RATE),1/RATE)
  self.assertGreater(hit.correlation,.95)
  self.assertIsNotNone(meta['first_input_pts_seconds'])
  print('public BGM excerpt: reference %.6fs, correlation %.6f, competing %.6f, match %.1fms; synthetic excerpt only'%(hit.reference_seconds,hit.correlation,hit.competing_peak,elapsed*1000))
if __name__=='__main__':unittest.main()
