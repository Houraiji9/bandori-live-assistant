"""Optional pinned upstream executable tests; never builds or accesses devices."""
import hashlib,json,math,struct,tempfile,unittest
from pathlib import Path

from songbook import ROW,read_chart,SongBook,ChartError,Touch
from vision import DEFAULT_BASE
from ssm_upstream import compile_ssmc,generate_ssmc,DEFAULT_HELPER,_adapt_events,_config,settle_moving_up_flicks


def canonical(events):
    active={};gestures=[]
    for event in events:
        if event.action=='down':active[event.finger]=[]
        active[event.finger].append((event.t,event.action,round(event.lane,8),round(event.dy,8)))
        if event.action=='up':gestures.append(tuple(active.pop(event.finger)))
    if active:raise AssertionError('unfinished contacts')
    return sorted(gestures)


@unittest.skipUnless(DEFAULT_HELPER.is_file(),'Explicit ssm_build.py is required; no automatic build')
class UpstreamTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'fixture.ssmc'

    def chart(self,rows):
        self.path.write_bytes(b'SSMC'+struct.pack('<HI',1,len(rows))+b'\0'*6+b''.join(ROW.pack(*row) for row in rows))
        return self.path

    def test_real_upstream_defaults_and_raw_output_identity(self):
        path=self.chart([(1.,.5,1/6,0.,1,-1,-1,-1)])
        data=generate_ssmc(path);events=compile_ssmc(path)
        self.assertEqual(data['upstream_commit'],'8682c11e80d58e711332d6f192547fb587438986')
        self.assertEqual(data['config']['TapDuration'],10)
        self.assertEqual([(e.t,e.action,e.lane) for e in events],[(1.,'down',3.),(1.01,'up',3.)])
        self.assertTrue(all(not e.tap_eligible and e.slide_tail is None for e in events))

    def test_isolated_kind7_uses_real_upstream_tap_duration(self):
        path=self.chart([(1.,.5,1/6,0.,7,-1,-1,-1)])
        events=compile_ssmc(path)
        self.assertEqual([(e.t,e.action) for e in events],[(1.,'down'),(1.01,'up')])
        events=compile_ssmc(path,config={'TapDuration':25})
        self.assertAlmostEqual(events[-1].t-events[0].t,.025)

    def test_real_helper_ten_contact_equal_ms_handoff_can_compile(self):
        rows=[(t,(i%7)/6,1/6,0.,1,-1,-1,-1) for t in (1.,1.01) for i in range(10)]
        path=self.chart(rows);raw=generate_ssmc(path)
        self.assertGreaterEqual(max(e['pointerId'] for f in raw['events'] for e in f['events']),10)
        events=compile_ssmc(path);self.assertEqual(sum(e.action=='down' for e in events),20)
        self.assertLess(max(e.finger for e in events),10);self.assertEqual(len(canonical(events)),20)

    @unittest.skipUnless(DEFAULT_BASE.exists(),'Requires existing readable local charts')
    def test_real_786_special_all_isolated_kind7_are_ten_ms(self):
        book=SongBook(DEFAULT_BASE);path=book._charts.get((786,'special'))
        if path is None:self.skipTest('786 SP not in local corpus')
        rows=read_chart(path);singles=[r for r in rows if r[4]==7];gestures=canonical(compile_ssmc(path))
        self.assertEqual(len(singles),52)
        for row in singles:
            expected_ms=math.floor(row[0]*1000+.5)
            matched=[g for g in gestures if len(g)==2 and abs(g[0][0]*1000-expected_ms)<1e-6 and abs(g[0][2]-row[1]*6)<1e-6]
            self.assertEqual(len(matched),1);self.assertAlmostEqual(matched[0][-1][0]-matched[0][0][0],.01)

    def test_formal_helper_provenance_and_unmodified_upstream_sources(self):
        from ssm_upstream import ROOT,COMMIT
        manifest=json.loads(DEFAULT_HELPER.with_suffix('.build.json').read_text(encoding='utf8'))
        self.assertEqual(manifest['commit'],COMMIT)
        self.assertEqual(hashlib.sha256(DEFAULT_HELPER.read_bytes()).hexdigest(),manifest['binary_sha256'])
        for name,digest in manifest['original_source_sha256'].items():
            self.assertEqual(hashlib.sha256((Path(manifest['source'])/name).read_bytes()).hexdigest(),digest,name)
        for name,key in [('ssm_helper/bridge/ssmc_bridge.go.txt','bridge_sha256'),('ssm_helper/main.go','main_sha256')]:
            self.assertEqual(hashlib.sha256((ROOT/name).read_bytes()).hexdigest(),manifest[key])

    def test_unsafe_config_rejected_before_subprocess(self):
        path=self.chart([(1.,.5,1/6,0.,1,-1,-1,-1)])
        from unittest.mock import patch
        for config in [{'SlideReportInterval':2**63-1},{'FlickReportInterval':1001},{'FlickFactor':float('inf')},{'FlickPow':1e300},{'FlickPow':float('nan')},{'TapDuration':True},{'unknown':1}]:
            with self.subTest(config=config),patch('ssm_upstream.subprocess.run') as run:
                with self.assertRaises(ValueError):compile_ssmc(path,config=config)
                run.assert_not_called()

    def test_helper_also_rejects_unsafe_direct_input_and_huge_chart_time(self):
        import subprocess
        from ssm_upstream import DEFAULT_CONFIG
        path=self.chart([(1.,.5,1/6,0.,1,-1,-1,-1)])
        request={'chart':str(path),'config':{**DEFAULT_CONFIG,'SlideReportInterval':2**63-1}}
        result=subprocess.run([str(DEFAULT_HELPER)],input=json.dumps(request),text=True,capture_output=True,cwd=self.temp.name,timeout=3)
        self.assertNotEqual(result.returncode,0);self.assertIn('unsafe',result.stderr)
        path=self.chart([(1e20,.5,1/6,0.,1,-1,-1,-1)])
        with self.assertRaises(ChartError):compile_ssmc(path)

    def test_moving_tail_arrives_then_flicks_same_contact_without_new_down(self):
        path=self.chart([(1.,0.,1/6,0.,3,-1,1,-1),(2.,1.,1/6,math.pi/2,12,0,-1,0)])
        events=compile_ssmc(path)
        self.assertEqual(sum(e.action=='down' for e in events),1)
        self.assertEqual(len({e.finger for e in events}),1)
        endpoint=[e for e in events if e.t==2. and e.action=='move']
        self.assertTrue(endpoint);self.assertAlmostEqual(endpoint[0].lane,6.)
        self.assertEqual(endpoint[0].dy,0.)
        self.assertAlmostEqual(events[-1].t,2.065)
        self.assertAlmostEqual(events[-1].dy,-.0642)
        self.assertEqual(events[-1].action,'up')

    def test_repeated_generation_preserves_gestures_modulo_pointer_names(self):
        path=self.chart([(1.,0.,1/6,0.,1,-1,-1,-1),(1.,1.,1/6,0.,1,-1,-1,-1),(2.,.5,1/6,math.pi/2,13,-1,-1,-1)])
        a,b=compile_ssmc(path),compile_ssmc(path)
        self.assertEqual(canonical(a),canonical(b))

    def test_source_is_read_only_and_res_json_stays_out_of_chart_directory(self):
        path=self.chart([(1.,.5,1/6,0.,1,-1,-1,-1)]);before=path.read_bytes()
        compile_ssmc(path)
        self.assertEqual(path.read_bytes(),before)
        self.assertEqual([p.name for p in path.parent.iterdir()],[path.name])

    def test_explicit_touch_geometry_only_changes_vertical_mapping(self):
        path=self.chart([(1.,.5,1/6,math.pi/2,13,-1,-1,-1)])
        a=compile_ssmc(path,touch_y=.821);b=compile_ssmc(path,touch_y=.75)
        self.assertAlmostEqual(a[-1].dy,-.0642);self.assertAlmostEqual(b[-1].dy,-.05)
        self.assertEqual([(e.t,e.action,e.lane) for e in a],[(e.t,e.action,e.lane) for e in b])

    @unittest.skipUnless(DEFAULT_BASE.exists(),'Requires existing readable local charts')
    def test_five_actual_charts_have_complete_lifetimes_and_same_head_count(self):
        book=SongBook(DEFAULT_BASE)
        for sid,diff in [(359,'expert'),(283,'expert'),(128,'special'),(586,'special'),(684,'special')]:
            with self.subTest(song=sid,diff=diff):
                path=book._charts[(sid,diff)];rows=read_chart(path);events=compile_ssmc(path)
                self.assertEqual(sum(e.action=='down' for e in events),sum(row[4] in (1,3,7,13) for row in rows))
                self.assertTrue(canonical(events))
                self.assertLessEqual(max(e.finger for e in events),9)


class MovingUpFlickSettleTests(unittest.TestCase):
    """Pure adapter regressions; optional real helper cases stay file-only."""
    @staticmethod
    def chain(finger,points,offset=0,angle=math.pi/2):
        rows=[];events=[]
        for i,(t,lane) in enumerate(points):
            last=i==len(points)-1
            rows.append((t,lane/6,1/6,angle if last else float('nan'),12 if last else 3 if i==0 else 0,
                         offset+i-1 if i else -1,-1 if last else offset+i+1,offset if i else -1))
            if not i:events.append(Touch(t,finger,'down',lane,0.));continue
            t0,lane0=points[i-1]
            # Interpolated final segment with explicit original chart-node
            # events, just like upstream's source-node/linear move sequence.
            n=1
            while t0+n*.01<t-1e-9:
                at=round(t0+n*.01,9);events.append(Touch(at,finger,'move',lane0+(lane-lane0)*(at-t0)/(t-t0),0.));n+=1
            events.append(Touch(t,finger,'move',lane,0.))
        end,lane=points[-1]
        for ms in range(5,61,5):
            events.append(Touch(end+ms/1000,finger,'move',lane,-.0642*ms/60 if angle==math.pi/2 else 0.))
        events.append(Touch(end+.065,finger,'up',lane,-.0642 if angle==math.pi/2 else 0.))
        return rows,events

    @staticmethod
    def by_contact(events):
        return {finger:[e for e in events if e.finger==finger] for finger in {e.finger for e in events}}

    def assert_ownership_and_releases_fixed(self,old,new):
        self.assertEqual(len(old),len(new))
        for finger,before in self.by_contact(old).items():
            after=self.by_contact(new)[finger]
            self.assertEqual([(e.finger,e.action,e.lane,e.dy) for e in before],[(e.finger,e.action,e.lane,e.dy) for e in after])
            self.assertEqual([e for e in before if e.action in ('down','up')],[e for e in after if e.action in ('down','up')])
            self.assertEqual([e.t for e in after],sorted(e.t for e in after))

    def test_moving_tail_advances_only_final_part_and_swipe_not_release(self):
        rows,events=self.chain(0,[(1.,0.),(1.9,3.),(2.,4.)]);before=list(events)
        partner,other=self.chain(1,[(1.,6.),(1.9,6.),(2.,5.)],offset=len(rows))
        combined=sorted(events+other,key=lambda e:e.t)
        adjusted=settle_moving_up_flicks(combined,rows+partner,16)
        self.assertEqual(events,before);self.assert_ownership_and_releases_fixed(combined,adjusted)
        old,new=self.by_contact(events)[0],self.by_contact(adjusted)[0]
        self.assertEqual([e for e in old if e.t<=1.968],[e for e in new if e.t<=1.968])
        endpoint=next(e for e in new if e.action=='move' and e.lane==4 and e.dy==0)
        self.assertAlmostEqual(endpoint.t,1.984)
        self.assertAlmostEqual(next(e for e in new if e.dy<0).t,1.989)
        self.assertAlmostEqual(new[-1].t,2.065)
        self.assertLess(sum(e.t for e in new),sum(e.t for e in old))

    def test_simultaneous_mirrored_hands_keep_separate_ownership(self):
        a,ea=self.chain(2,[(1.,0.),(1.9,1.),(2.,2.)])
        b,eb=self.chain(7,[(1.,6.),(1.9,5.),(2.,4.)],offset=len(a))
        original=sorted(ea+eb,key=lambda e:e.t);adjusted=settle_moving_up_flicks(original,a+b,16)
        self.assert_ownership_and_releases_fixed(original,adjusted)
        for finger,endpoint_lane in [(2,2),(7,4)]:
            endpoint=next(e for e in adjusted if e.finger==finger and e.action=='move' and e.lane==endpoint_lane and e.dy==0)
            self.assertAlmostEqual(endpoint.t,1.984)

    def test_stationary_final_segment_is_not_retimed(self):
        rows,events=self.chain(0,[(1.,0.),(1.9,4.),(2.,4.)])
        partner,other=self.chain(1,[(1.,6.),(1.9,6.),(2.,5.)],offset=len(rows))
        combined=sorted(events+other,key=lambda e:e.t)
        self.assertEqual(settle_moving_up_flicks(combined,rows+partner,16),combined)

    def test_single_hand_same_direction_diverging_crossed_and_different_ms_unchanged(self):
        cases=[('single',[(1.,0.),(1.9,1.),(2.,2.)],None),
               ('same_direction',[(1.,0.),(1.9,1.),(2.,2.)],[(1.,3.),(1.9,4.),(2.,5.)]),
               ('diverging',[(1.,2.),(1.9,2.),(2.,1.)],[(1.,4.),(1.9,4.),(2.,5.)]),
               ('crossed',[(1.,0.),(1.9,2.),(2.,4.)],[(1.,6.),(1.9,4.),(2.,2.)]),
               ('different_ms',[(1.,0.),(1.9,1.),(2.,2.)],[(1.,6.),(1.9,5.),(2.001,4.)])]
        for name,first,second in cases:
            with self.subTest(shape=name):
                rows,events=self.chain(0,first)
                if second:
                    partner,other=self.chain(1,second,offset=len(rows));rows+=partner;events=sorted(events+other,key=lambda e:e.t)
                self.assertEqual(settle_moving_up_flicks(events,rows,16),events)

    def test_unrelated_taps_flicks_and_horizontal_tail_remain_unchanged(self):
        rows,events=self.chain(0,[(1.,0.),(1.9,3.),(2.,4.)])
        partner,other=self.chain(1,[(1.,6.),(1.9,6.),(2.,5.)],offset=len(rows))
        rows+=partner;events=sorted(events+other,key=lambda e:e.t)
        side_rows,side=self.chain(2,[(1.,6.),(1.9,4.),(2.,2.)],offset=len(rows),angle=0.)
        tap=[Touch(.5,3,'down',1.,0.),Touch(.51,3,'up',1.,0.)]
        ordinary=[Touch(2.,4,'down',6.,0.),Touch(2.005,4,'move',6.,-.01),Touch(2.065,4,'up',6.,-.0642)]
        original=sorted(events+side+tap+ordinary,key=lambda e:e.t)
        adjusted=settle_moving_up_flicks(original,rows+side_rows,16)
        self.assertEqual([e for e in adjusted if e.finger not in (0,1)],[e for e in original if e.finger not in (0,1)])

    def test_nearby_hidden_node_caps_shift_and_stays_at_original_time(self):
        rows,events=self.chain(0,[(1.,0.),(1.998,3.),(2.,4.)])
        partner,other=self.chain(1,[(1.,6.),(1.9,6.),(2.,5.)],offset=len(rows))
        combined=sorted(events+other,key=lambda e:e.t);adjusted=settle_moving_up_flicks(combined,rows+partner,16)
        self.assert_ownership_and_releases_fixed(combined,adjusted)
        hidden=next(e for e in adjusted if e.finger==0 and e.lane==3 and e.dy==0)
        self.assertEqual(hidden.t,1.998)
        endpoint=next(e for e in adjusted if e.finger==0 and e.lane==4 and e.dy==0)
        self.assertAlmostEqual(endpoint.t,1.9995)
        self.assertGreater(endpoint.t,hidden.t)

    def test_same_endpoint_different_approaches_are_both_untouched(self):
        a,ea=self.chain(0,[(1.,0.),(1.9,2.),(2.,3.)])
        b,eb=self.chain(1,[(1.,6.),(1.98,4.),(2.,3.)],offset=len(a))
        original=sorted(ea+eb,key=lambda e:e.t);adjusted=settle_moving_up_flicks(original,a+b,16)
        self.assertEqual(adjusted,original)
        # Reversing source row enumeration must not bind both approaches to
        # whichever terminal candidate happens to be first in the dictionary.
        b2,eb2=self.chain(1,[(1.,6.),(1.98,4.),(2.,3.)])
        a2,ea2=self.chain(0,[(1.,0.),(1.9,2.),(2.,3.)],offset=len(b2))
        self.assertEqual(adjusted,settle_moving_up_flicks(sorted(ea2+eb2,key=lambda e:e.t),b2+a2,16))

    def test_inward_pair_with_distinct_sources_caps_each_hands_own_advance(self):
        a,ea=self.chain(0,[(1.,0.),(1.9,2.),(2.,3.)])
        b,eb=self.chain(1,[(1.,6.),(1.98,5.),(2.,4.)],offset=len(a))
        original=sorted(ea+eb,key=lambda e:e.t);adjusted=settle_moving_up_flicks(original,a+b,16)
        self.assert_ownership_and_releases_fixed(original,adjusted)
        for finger,lane,t in [(0,3,1.984),(1,4,1.995)]:
            endpoint=next(e for e in adjusted if e.finger==finger and e.lane==lane and e.dy==0)
            self.assertAlmostEqual(endpoint.t,t)

    def test_missing_matching_source_node_does_not_guess_from_endpoint(self):
        rows,_=self.chain(0,[(1.,0.),(1.9,2.),(2.,3.)])
        _,events=self.chain(0,[(1.,6.),(1.98,4.),(2.,3.)])
        partner,other=self.chain(1,[(1.,6.),(1.9,5.),(2.,4.)],offset=len(rows))
        combined=sorted(events+other,key=lambda e:e.t);adjusted=settle_moving_up_flicks(combined,rows+partner,16)
        self.assertEqual([e for e in adjusted if e.finger==0],events)

    @unittest.skipUnless(DEFAULT_HELPER.is_file(),'Requires already-built official helper; never builds')
    def test_real_raw_generation_unchanged_and_optional_settle_keeps_original_release(self):
        rows,_=self.chain(0,[(1.,0.),(1.9,3.),(2.,4.)])
        partner,_=self.chain(1,[(1.,6.),(1.9,6.),(2.,5.)],offset=len(rows));rows+=partner
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'moving.ssmc'
            path.write_bytes(b'SSMC'+struct.pack('<HI',1,len(rows))+b'\0'*6+b''.join(ROW.pack(*r) for r in rows))
            raw=generate_ssmc(path);raw_snapshot=json.dumps(raw,sort_keys=True)
            generated=_adapt_events(raw['events'],.821);compiled=compile_ssmc(path)
            self.assertEqual(canonical(generated),canonical(compiled))
            original=list(compiled);adjusted=settle_moving_up_flicks(compiled,read_chart(path),16)
            self.assertNotEqual(adjusted,compiled);self.assertEqual(compiled,original)
            self.assertEqual(json.dumps(raw,sort_keys=True),raw_snapshot)
            self.assert_ownership_and_releases_fixed(compiled,adjusted)
            self.assertEqual(canonical(compile_ssmc(path)),canonical(compiled))

    @unittest.skipUnless(DEFAULT_HELPER.is_file() and DEFAULT_BASE.exists(),'Requires existing helper and real readable charts')
    def test_other_real_songs_same_shape_are_generic_and_releases_do_not_change(self):
        book=SongBook(DEFAULT_BASE);changed_songs=[]
        for sid,diff in [(359,'expert'),(283,'expert'),(128,'special'),(586,'special'),(684,'special')]:
            with self.subTest(song=sid,difficulty=diff):
                path=book._charts[(sid,diff)];rows=read_chart(path);events=compile_ssmc(path)
                adjusted=settle_moving_up_flicks(events,rows,16)
                self.assert_ownership_and_releases_fixed(events,adjusted)
                if adjusted!=events:changed_songs.append(sid)
        # Single/mismatched pairs on unrelated charts must retain raw upstream
        # events, protecting the observed 128 regression without song-ID rules.
        self.assertEqual(changed_songs,[359,283])


class AdapterSafetyTests(unittest.TestCase):
    @staticmethod
    def event(pointer,action,x=.5):return dict(pointerId=pointer,action=action,x=x,y=0.)

    def test_same_ms_ten_contact_handoff_reuses_only_released_slot(self):
        e=self.event
        frames=[dict(timestamp=0,events=[e(i,0) for i in range(10)]),
                dict(timestamp=10,events=[e(10,0,.7),e(0,2,.6),e(0,1,.6)]),
                dict(timestamp=20,events=[e(i,1) for i in range(1,11)])]
        result=_adapt_events(frames,.821);canonical(result)
        middle=[r for r in result if r.t==.01]
        self.assertEqual([(r.finger,r.action) for r in middle],[(0,'move'),(0,'up'),(0,'down')])
        self.assertAlmostEqual(middle[-1].lane,4.2)

    def test_true_eleven_simultaneous_contacts_are_rejected(self):
        with self.assertRaisesRegex(ChartError,'more than10'):
            _adapt_events([dict(timestamp=0,events=[self.event(i,0) for i in range(11)])],.821)

    def test_ordinary_labels_preserve_exact_same_tick_order(self):
        frames=[dict(timestamp=0,events=[self.event(3,0)]),dict(timestamp=10,events=[self.event(2,0),self.event(3,1)]),dict(timestamp=20,events=[self.event(2,1)])]
        self.assertEqual([(r.finger,r.action) for r in _adapt_events(frames,.821)],[(3,'down'),(2,'down'),(3,'up'),(2,'up')])

    def test_invalid_time_and_nonfinite_geometry_rejected(self):
        for tick in (-1,2**63-1,float('nan'),True):
            with self.subTest(tick=tick),self.assertRaises(ChartError):_adapt_events([dict(timestamp=tick,events=[])],.821)
        with self.assertRaises(ChartError):_adapt_events([dict(timestamp=0,events=[self.event(0,0,float('inf'))])],.821)


if __name__=='__main__':unittest.main()
