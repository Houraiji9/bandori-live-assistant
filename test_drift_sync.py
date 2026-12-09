import unittest
import json
from pathlib import Path
from types import SimpleNamespace
from drift_sync import AdaptivePhaseEvidence
from sync_fit import ClockFit


class AdaptiveDriftTests(unittest.TestCase):
    def test_stationary_hold_does_not_split_flick_into_extra_input_reports(self):
        from engine import touch_batches
        from songbook import Touch
        down = Touch(29.,0,'down',1.)
        hold = Touch(29.,1,'down',5.)
        flick = Touch(29.00875,0,'move',1.,-.02)
        end = Touch(29.04,0,'up',1.,-.02)
        second = Touch(29.04 + 1e-12,1,'move',4.)
        release = Touch(29.2,1,'up',4.)
        sequence = [down,hold,Touch(29.008,1,'move',5.),flick,end,second,release]
        self.assertEqual(list(touch_batches(sequence)),[(29.,[down,hold]),(29.00875,[flick]),
                                                        (29.04,[end,second]),(29.2,[release])])

    def setUp(self):
        self.clock = ClockFit(514.)
        self.raw = [SimpleNamespace(lane=i%6, t=3.2+i*.4, action='down') for i in range(220)]
        self.model = AdaptivePhaseEvidence(self.raw, self.clock)

    def sample(self, event, delta):
        return self.model.observe(event.lane, self.clock.wall(event.t)+delta)

    def test_sparse_song_locks_then_tracks_without_changing_first_note_clock(self):
        for i, event in enumerate(self.raw):
            drift = min(.060, max(0,i-25)*.001)
            actual = self.sample(event, .018+drift)
        self.assertAlmostEqual(self.model.baseline,.018)
        self.assertAlmostEqual(actual,.06,delta=.01)
        self.assertEqual(self.clock.zero,514.)

    def test_lone_outlier_and_monochannel_do_not_move_deadline(self):
        for event in self.raw[:18]: self.sample(event,.018)
        self.assertEqual(self.sample(self.raw[18],.106),0)
        self.model.suspend(self.clock.wall(11),'video lost')
        for event in self.raw[20:]:
            if event.lane==0:self.sample(event,.077)
        self.assertEqual(self.model.correction,0)

    def test_locked_fifty_ms_baseline_dense_sixty_ms_waits_for_independent_anchor(self):
        seed=[SimpleNamespace(lane=i%3,t=1+i*.5,action='down') for i in range(15)]
        dense=[SimpleNamespace(lane=lane,t=20+i*.060,action='down') for i in range(60) for lane in (0,1,2)]
        model=AdaptivePhaseEvidence(seed+dense,self.clock)
        for e in seed:model.observe(e.lane,self.clock.wall(e.t)+.050)
        self.assertAlmostEqual(model.baseline,.050)
        last=dict(model.last_index)
        for event in dense:
            model.observe(event.lane,self.clock.wall(event.t)+.050)
            self.assertEqual(model.last_index,last)
        self.assertEqual(model.correction,0.)

    def test_before_lock_dense_candidates_are_rejected_including_omitted_predecessor(self):
        # At +50ms on a 40ms rhythm, bisect's adjacent entries are +40/+80ms;
        # the actual +0ms entry is an additional reasonable initial candidate.
        raw=[SimpleNamespace(lane=lane,t=1+i*.040,action='down') for i in range(100) for lane in (0,1,2)]
        model=AdaptivePhaseEvidence(raw,self.clock)
        for e in raw[:240]:model.observe(e.lane,self.clock.wall(e.t)+.050)
        self.assertIsNone(model.baseline)
        self.assertEqual(len(model.samples),0)
        self.assertEqual(model.last_index,{})
        self.assertEqual(model.correction,0.)

    def test_only_legal_initial_onset_votes_and_early_noise_cannot_consume_it(self):
        events=[SimpleNamespace(lane=0,t=t,action='down') for t in (1.,1.080)]
        model=AdaptivePhaseEvidence(events,self.clock)
        model.observe(0,self.clock.wall(1.)-.075)
        self.assertFalse(model.used)
        model.observe(0,self.clock.wall(1.)+.047)
        self.assertEqual(model.samples[-1][3],1.)
        self.assertEqual(model.used,{(0,0)})

    def test_locked_exact_bisect_hit_still_checks_following_competitor(self):
        raw=[SimpleNamespace(lane=0,t=t,action='down') for t in (1.,2.,2.020)]
        model=AdaptivePhaseEvidence(raw,self.clock);model.baseline=.050
        model.observe(0,self.clock.wall(2.)+.050)
        self.assertEqual(len(model.samples),0)
        self.assertEqual(model.last_index,{})

    def test_unconfirmed_far_dense_residual_does_not_consume_future_index(self):
        raw=[SimpleNamespace(lane=0,t=t,action='down') for t in (1.,3.,3.060,5.)]
        model=AdaptivePhaseEvidence(raw,self.clock);model.baseline=.018
        model.observe(0,self.clock.wall(3.)+.100)
        self.assertEqual(model.last_index,{})
        self.assertEqual(model.used,set())
        # Repetition remains ambiguous even near the current phase; do not guess.
        model.observe(0,self.clock.wall(3.)+.018)
        self.assertEqual(model.last_index,{})
        self.assertEqual(model.used,set())

    def test_110ms_baseline50_zero_drift_identifies_current_but_23ms_freezes(self):
        raw=[SimpleNamespace(lane=0,t=10+i*.110,action='down') for i in range(30)]
        for drift in (0.,.023):
            with self.subTest(drift=drift):
                model=AdaptivePhaseEvidence(raw,self.clock);model.baseline=.050
                event=raw[8]
                model.observe(0,self.clock.wall(event.t)+.050+drift)
                if drift==0.:
                    self.assertEqual(model.last_index[0],8)
                    self.assertEqual(model.samples[-1][3],event.t)
                else:
                    self.assertEqual(model.last_index,{})
                    self.assertEqual(len(model.samples),0)
                self.assertEqual(model.correction,0.)

    def test_60ms_sustained48ms_drift_never_aliases_next_index(self):
        raw=[SimpleNamespace(lane=lane,t=10+i*.060,action='down') for i in range(100) for lane in (0,1,2)]
        model=AdaptivePhaseEvidence(raw,self.clock);model.baseline=.050
        for event in raw[:270]:model.observe(event.lane,self.clock.wall(event.t)+.098)
        self.assertEqual(model.last_index,{})
        self.assertEqual(len(model.samples),0)
        self.assertEqual(model.correction,0.)

    def test_ambiguous_repeats_wait_while_other_lanes_measure_real_drift(self):
        dense=[SimpleNamespace(lane=0,t=10+i*.06,action='down') for i in range(600)]
        anchors=[SimpleNamespace(lane=1+i%2,t=10+i*.4,action='down') for i in range(90)]
        raw=sorted(dense+anchors,key=lambda e:e.t)
        model=AdaptivePhaseEvidence(raw,self.clock);model.baseline=.050
        # Keep later reference notes present: the terminal boundary can itself
        # make a last note identifiable, which is valid rather than an alias.
        for event in raw:
            if event.t<44:model.observe(event.lane,self.clock.wall(event.t)+.098)
        self.assertNotIn(0,model.last_index)
        self.assertAlmostEqual(model.correction,.048,delta=.012)

    def test_large_unambiguous_drift_both_directions_is_not_filtered_out(self):
        for sign in (-1,1):
            with self.subTest(sign=sign):
                model=AdaptivePhaseEvidence(self.raw,self.clock)
                for i,event in enumerate(self.raw):
                    shift=sign*.070 if i>=25 else 0.
                    model.observe(event.lane,self.clock.wall(event.t)+.018+shift)
                self.assertAlmostEqual(model.baseline,.018)
                self.assertAlmostEqual(model.correction,sign*.070,delta=.012)

    def test_large_startup_disagreement_is_not_an_unchangeable_bias(self):
        for measured in (.042,-.029):
            model=AdaptivePhaseEvidence(self.raw,self.clock,initial_band=1/60)
            for event in self.raw:
                model.observe(event.lane,self.clock.wall(event.t)+measured)
            self.assertLessEqual(abs(model.baseline),1/60)
            self.assertLess(abs(measured-model.correction),1/60+.015)
            if measured>.04:self.assertGreater(model.correction,.01)

    def test_ordinary_intervals_keep_original_current_note_matching(self):
        raw=[SimpleNamespace(lane=i%3,t=1+i*.158,action='down') for i in range(150)]
        model=AdaptivePhaseEvidence(raw,self.clock)
        for event in raw:model.observe(event.lane,self.clock.wall(event.t)+.018)
        self.assertAlmostEqual(model.baseline,.018)
        self.assertEqual(model.correction,0.)
        self.assertEqual(len(model.used),len(raw))

    def test_saved_song_counterfactuals_remain_bounded_without_claiming_step_identity(self):
        paths=[path for path in (Path(__file__).parent/'本地数据/校时记录').glob('*.json')
               if any(('-'+str(song)+'-expert') in path.name for song in (359,24))]
        if len(paths)<2:self.skipTest('Requires separately captured 359/24 observation recordings; never captures a device')
        for path in paths:
            data=json.loads(path.read_text(encoding='utf8'))
            with self.subTest(song=data['song']):
                self.assertFalse(data['truncated'])
                raw=[SimpleNamespace(t=e['t'],lane=e['lane'],action='down') for e in data['chart_downs']]
                config={'strict_initial':False,**data['controller'].get('config',{})}
                model=AdaptivePhaseEvidence(raw,ClockFit(**data['clock']),**config)
                for index,event in enumerate(data['events']):
                    before=model.correction
                    if event['kind']=='observe':model.observe(event['lane'],event['crossing'],event['quality'])
                    else:model.suspend(event['now'],event['reason'])
                    self.assertLessEqual(abs(model.correction-before),.006000001)
                    self.assertLessEqual(abs(model.correction),.090000001)
                self.assertAlmostEqual(model.correction,data['final_correction'],places=12)

    def test_trailing_edge_dedup_and_coop_geometric_center_prevent_negative_baseline_poisoning(self):
        # Reproduce tonight's failure mode: every note emits an early leading-edge phantom 25ms
        # before the real body crossing, AND first-note trigger starts 18ms late (body at +9ms
        # instead of geometric (0.821-0.795)/0.95 = +27.4ms).
        # Old behavior locked baseline at -16ms and pushed +18..+24ms SLOW!
        # Fixed behavior must keep the body crossing (+9ms), anchor baseline near +27.4ms,
        # and pull correction NEGATIVE (-15..-18ms) to repair the late start!
        model = AdaptivePhaseEvidence(
            self.raw, self.clock, initial_band=0.003,
            dedup_window=0.060, expected_gap_h=0.821 - 0.795, detect_delay_s=0.0,
        )
        for i, ev in enumerate(self.raw[:90]):
            t_body = self.clock.wall(ev.t) + 0.009
            # Leading-edge phantom 25ms earlier
            model.observe(ev.lane, t_body - 0.025, 0.98, speed_hps=0.95)
            # True body crossing 25ms later
            model.observe(ev.lane, t_body, 0.98, speed_hps=0.95)
        model.flush(self.clock.wall(self.raw[90].t) + 1.0)
        self.assertIsNotNone(model.baseline)
        # Baseline anchored near (0.821 - 0.795) / 0.95 = 27.37ms (within ±3ms)
        self.assertAlmostEqual(model.baseline, (0.821 - 0.795) / 0.95, delta=0.0031)
        # Correction pulled NEGATIVE (earlier) to restore effective phase near +27.4ms!
        self.assertLess(model.correction, -0.010)
        self.assertGreater(model.correction, -0.030)

    def test_trailing_edge_dedup_preserves_zero_correction_on_healthy_coop_start(self):
        # Healthy coop start: body crossing at +28ms (exact geometric offset), leading phantom at +3ms.
        # Must NOT falsely drift positive or negative (correction stays ~0ms).
        model = AdaptivePhaseEvidence(
            self.raw, self.clock, initial_band=0.003,
            dedup_window=0.060, expected_gap_h=0.821 - 0.795, detect_delay_s=0.0,
        )
        for ev in self.raw[:90]:
            t_body = self.clock.wall(ev.t) + 0.028
            model.observe(ev.lane, t_body - 0.025, 0.98, speed_hps=0.95)
            model.observe(ev.lane, t_body, 0.98, speed_hps=0.95)
        model.flush(self.clock.wall(self.raw[90].t) + 1.0)
        self.assertIsNotNone(model.baseline)
        self.assertAlmostEqual(model.baseline, 0.028, delta=0.004)
        self.assertEqual(model.correction, 0.0)

    def test_trailing_edge_dedup_never_merges_real_rapid_same_lane_notes_or_chains_slides(self):
        # 1) Rapid 50ms same-lane real chart notes must NOT be deduplicated into one note.
        rapid = [SimpleNamespace(lane=0, t=1.0 + i * 0.050, action='down') for i in range(4)]
        m = AdaptivePhaseEvidence(rapid, self.clock, dedup_window=0.060)
        flushed_calls = []
        orig_clean = m._observe_clean
        def spy_clean(lane, crossing, quality=1., speed_hps=None):
            flushed_calls.append(crossing)
            return orig_clean(lane, crossing, quality, speed_hps)
        m._observe_clean = spy_clean
        for ev in rapid:
            m.observe(0, self.clock.wall(ev.t), 0.98, speed_hps=0.95)
        m.flush(self.clock.wall(rapid[-1].t) + 0.2)
        self.assertEqual(len(flushed_calls), 4)

        # 2) Grok P0-1 regression: 180-200 BPM 16th-note (80ms gap) where note B's -25ms phantom
        # arrives only 55ms after note A's body MUST NOT overwrite note A's body!
        sixteenth = [SimpleNamespace(lane=0, t=10.000, action='down'),
                     SimpleNamespace(lane=0, t=10.080, action='down')]
        m16 = AdaptivePhaseEvidence(sixteenth, self.clock, dedup_window=0.060)
        seen16 = []
        m16._observe_clean = lambda ln, cr, q=1., s=None: seen16.append(cr) or 0.0
        a_body = self.clock.wall(10.000) + 0.028
        b_body = self.clock.wall(10.080) + 0.028
        m16.observe(0, a_body, 0.98, speed_hps=0.95)
        m16.observe(0, b_body - 0.025, 0.98, speed_hps=0.95)  # 55ms after a_body!
        m16.observe(0, b_body, 0.98, speed_hps=0.95)
        m16.flush(b_body + 0.2)
        self.assertIn(a_body, seen16)
        self.assertEqual(len(seen16), 3)

        # 3) Slide trail emitting every 25ms over 150ms must NOT chain-replace past 60ms from first emit.
        single = [SimpleNamespace(lane=0, t=5.0, action='down')]
        m2 = AdaptivePhaseEvidence(single, self.clock, dedup_window=0.060)
        base_t = self.clock.wall(5.0)
        for step_ms in (0, 25, 50, 75, 100):
            m2.observe(0, base_t + step_ms / 1000.0, 0.98, speed_hps=0.95)
        # First entry replaced up to +50ms (<=60ms), +75ms starts a separate entry (cannot chain forever).
        self.assertGreaterEqual(len(m2._pending_obs), 2)
        self.assertAlmostEqual(m2._pending_obs[0][1], base_t + 0.050, places=6)

        # 4) Missing/unstable speed_hps must fall back to 1/60s band instead of clamping to 0 +/- 3ms.
        m_nospd = AdaptivePhaseEvidence(
            self.raw, self.clock, initial_band=0.003,
            dedup_window=0.060, expected_gap_h=0.821 - 0.795, detect_delay_s=0.0,
        )
        for ev in self.raw[:40]:
            m_nospd.observe(ev.lane, self.clock.wall(ev.t) + 0.028, 0.98, speed_hps=None)
        m_nospd.flush(self.clock.wall(self.raw[40].t) + 1.0)
        self.assertIsNotNone(m_nospd.baseline)
        self.assertAlmostEqual(m_nospd.baseline, 1 / 60, delta=0.0005)

        # 5) AdaptiveDriftTracker with public_opening=True wires geometric gap & tight band on bound clock.
        from drift_sync import AdaptiveDriftTracker
        from engine import Options
        tracker = AdaptiveDriftTracker(
            SimpleNamespace(), Options(live_sync=True, touch_y=0.821, detect_y=0.795, delay_ms=-24),
            self.raw, None, public_opening=True,
        )
        tracker.bind_clock(self.clock)
        self.assertGreater(tracker.model.expected_gap_h, 0.020)
        self.assertAlmostEqual(tracker.model.initial_band, 0.003, places=6)
        self.assertEqual(tracker.model.detect_delay_s, 0.0)
