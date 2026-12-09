"""Run: py -3 -m unittest test_songbook.py; optional --full data_root audit."""
import collections
import math
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from songbook import ChartError, SongBook, Touch, compile_chart, read_chart, compile_bestdori, retime_taps,retime_gestures


def note(t, lane, kind, prev=-1, nxt=-1, root=-1, angle=math.nan):
    return (t, lane / 6, 1 / 6, angle, kind, prev, nxt, root)


class ChartTests(unittest.TestCase):
    def chart(self, rows):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        path = Path(td.name) / 'chart.ssmc'
        path.write_bytes(b'SSMC' + struct.pack('<HI', 1, len(rows)) + b'\0' * 6 + b''.join(struct.pack('<ddddiiii', *r) for r in rows))
        return path

    def test_simultaneous_notes_use_distinct_contacts(self):
        ev = compile_chart(self.chart([note(1, 0, 1), note(1, 6, 1)]))
        self.assertEqual([(e.finger, e.lane) for e in ev if e.action == 'down'], [(0, 0), (1, 6)])
        self.lifecycle(ev)

    def test_chain_keeps_contact_and_interpolates(self):
        ev = compile_chart(self.chart([note(1, 0, 3, nxt=1), note(1.5, 3, 0, 0, 2, 0), note(2, 6, 4, 1, root=0)]))
        self.assertEqual(sum(e.action == 'down' for e in ev), 1)
        self.assertTrue(any(e.action == 'move' and 0 < e.lane < 3 for e in ev))
        self.assertTrue(any(e.t == 2 and e.lane == 6 for e in ev))
        self.lifecycle(ev)

    def test_three_flick_directions_and_chain_end(self):
        for angle, dx, dy in [(0, 1, 0), (math.pi / 2, 0, -1), (math.pi, -1, 0)]:
            ev = compile_chart(self.chart([note(1, 3, 13, angle=angle)]))
            final = ev[-1]
            self.assertAlmostEqual(final.lane - 3, dx * .75)
            self.assertAlmostEqual(final.dy, dy * .08)
            self.lifecycle(ev)
        ev = compile_chart(self.chart([note(1, 3, 3, nxt=1), note(2, 3, 12, 0, root=0, angle=math.pi / 2)]))
        self.assertEqual(sum(e.action == 'down' for e in ev), 1)
        self.assertLess(ev[-1].dy, 0)
        self.lifecycle(ev)

    def test_reject_unknown_and_broken_chain(self):
        for rows in [[note(1, 3, 99)], [note(1, 3, 3, nxt=4)], [note(1, 3, 0, prev=0, nxt=0, root=0)]]:
            with self.assertRaises(ChartError):
                compile_chart(self.chart(rows))

    def test_bestdori_tempo_changes_and_hidden_slide(self):
        ev = compile_bestdori([
            {'type': 'BPM', 'beat': 0, 'bpm': 120},
            {'type': 'BPM', 'beat': 4, 'bpm': 60},
            {'type': 'Single', 'beat': 2, 'lane': 1},
            {'type': 'Slide', 'connections': [
                {'beat': 3, 'lane': 2}, {'beat': 4, 'lane': 3, 'hidden': True},
                {'beat': 5, 'lane': 4, 'flick': True}]}])
        self.assertEqual([e.t for e in ev if e.action == 'down'], [1.0, 1.5])
        self.assertAlmostEqual(ev[-1].t, 3.04)
        self.lifecycle(ev)
        with self.assertRaises(ChartError):
            compile_bestdori([{'type': 'Single', 'beat': 0, 'lane': 1}])

    def test_isolated_slide_bgm_and_long(self):
        raw = [{'type': 'BPM', 'beat': 0, 'bpm': 180},
               {'type': 'System', 'data': 'bgm001.wav', 'beat': 0},
               {'type': 'Slide', 'connections': [{'beat': 3, 'lane': 4}]},
               {'type': 'Long', 'connections': [{'beat': 6, 'lane': 2}, {'beat': 9, 'lane': 2}]},
               {'type': 'Directional', 'beat': 12, 'lane': 5, 'width': 2, 'direction': 'Right'}]
        events = compile_bestdori(raw)
        self.assertEqual([(e.t, e.lane) for e in events if e.action == 'down'], [(1, 4), (2, 2), (4, 5)])
        self.lifecycle(events)
        single = compile_chart(self.chart([note(1, 4, 7)]))
        self.assertEqual([e.action for e in single], ['down', 'up'])

    def test_hold_45_extends_only_proven_taps_both_chart_formats(self):
        local=self.chart([note(1,0,1),note(2,1,7),note(3,2,3,nxt=3),
                          note(3.001,2,4,2,root=2),note(4,3,13,angle=math.pi/2)])
        public=[{'type':'BPM','beat':0,'bpm':120},
                {'type':'Single','beat':2,'lane':0},
                {'type':'Slide','connections':[{'beat':4,'lane':1}]},
                {'type':'Long','connections':[{'beat':6,'lane':2},{'beat':6.002,'lane':2}]},
                {'type':'Directional','beat':8,'lane':3,'direction':'Up'}]
        for baseline,tuned in ((compile_chart(local),compile_chart(local,tap_hold_ms=45)),
                               (compile_bestdori(public),compile_bestdori(public,tap_hold_ms=45))):
            def gestures(events):
                active={};result={}
                for event in events:
                    if event.action=='down':active[event.finger]=[]
                    active[event.finger].append(event)
                    if event.action=='up':
                        group=active.pop(event.finger)
                        result[group[0].t]=[(e.t,e.action,e.lane,e.dy) for e in group]
                return result
            old,new=gestures(baseline),gestures(tuned)
            for start in (1,2):
                self.assertAlmostEqual(old[start][-1][0]-start,.025)
                self.assertAlmostEqual(new[start][-1][0]-start,.045)
            self.assertEqual(old[3],new[3])  # 1ms long is never a tap.
            self.assertEqual(old[4],new[4])  # flick duration/motion unchanged.
            self.lifecycle(tuned)

    def test_same_lane_clearance_and_nonoverlapping_pointer_reuse(self):
        path=self.chart([note(1,0,1),note(1.03,0,1),note(1.04,5,1)])
        events=compile_chart(path,tap_hold_ms=45)
        first_up=next(e for e in events if e.action=='up' and e.lane==0)
        self.assertAlmostEqual(first_up.t,1.026)
        last_up={}
        for event in events:
            if event.action=='down' and event.finger in last_up:
                self.assertGreaterEqual(event.t-last_up[event.finger],.004-1e-9)
            if event.action=='up':last_up[event.finger]=event.t
        self.lifecycle(events)

    def test_ten_contacts_trim_only_extended_tap_when_no_spare_id(self):
        rows=[note(0,i*.5,1) for i in range(10)]+[note(.03,5.5,1)]
        events=compile_chart(self.chart(rows),tap_hold_ms=45)
        self.assertLess(max(e.finger for e in events),10)
        self.assertTrue(any(abs(e.t-.026)<1e-9 and e.action=='up' for e in events))
        self.lifecycle(events)

    def test_dense_same_lane_20ms_never_shortens_existing_25ms_tap(self):
        path=self.chart([note(0,3,1),note(.020,3,1)])
        baseline=compile_chart(path)
        tuned=compile_chart(path,tap_hold_ms=45)
        self.assertEqual([e.finger for e in baseline if e.action=='down'],
                         [e.finger for e in tuned if e.action=='down'])
        self.assertEqual([e.finger for e in tuned if e.action=='down'],[0,1])
        self.assertAlmostEqual(next(e.t for e in tuned if e.action=='up' and e.finger==0),.025)
        self.assertAlmostEqual(next(e.t for e in tuned if e.action=='up' and e.finger==1),.065)
        self.lifecycle(tuned)

    def test_unmarked_short_tail_and_isolated_flick_are_not_extended(self):
        events=[Touch(1,0,'down',3),Touch(1.004,0,'up',3)]
        self.assertEqual([e.t for e in retime_taps(events,45)],[1,1.004])
        raw=[{'type':'BPM','beat':0,'bpm':120},
             {'type':'Slide','connections':[{'beat':2,'lane':3,'flick':True}]}]
        self.assertEqual([e.t for e in compile_bestdori(raw)],
                         [e.t for e in compile_bestdori(raw,tap_hold_ms=45)])
        for value in (0,24,101,True,float('nan')):
            with self.assertRaises(ChartError):compile_bestdori(raw,tap_hold_ms=value)

    def test_slide_settle_last_segment_only_both_sources(self):
        rows=[note(1,0,3,nxt=1),note(1.5,2,0,0,2,0),note(2,6,4,1,root=0),
              note(3,3,3,nxt=4),note(3.1,3,4,3,root=3),
              note(4,2,3,nxt=6),note(4.2,5,12,5,root=5,angle=math.pi/2),
              note(5,1,1),note(6,4,13,angle=0)]
        local=self.chart(rows)
        public=[{'type':'BPM','beat':0,'bpm':120},
                {'type':'Slide','connections':[{'beat':2,'lane':0},
                    {'beat':3,'lane':2,'hidden':True},{'beat':4,'lane':6}]},
                {'type':'Long','connections':[{'beat':6,'lane':3},{'beat':6.2,'lane':3}]},
                {'type':'Slide','connections':[{'beat':8,'lane':2},{'beat':8.4,'lane':5,'flick':True}]},
                {'type':'Single','beat':10,'lane':1},
                {'type':'Directional','beat':12,'lane':4,'direction':'Right'}]
        for baseline,tuned in ((compile_chart(local),compile_chart(local,slide_settle_ms=16)),
                               (compile_bestdori(public),compile_bestdori(public,slide_settle_ms=16))):
            self.assertEqual([e for e in baseline if e.action=='down'],[e for e in tuned if e.action=='down'])
            self.assertEqual([e for e in baseline if e.action=='up'],[e for e in tuned if e.action=='up'])
            self.assertEqual([e for e in baseline if e.t<=1.968],[e for e in tuned if e.t<=1.968])
            self.assertEqual([e for e in baseline if 2.004<e.t<4.168 or e.t>4.24],
                             [e for e in tuned if 2.004<e.t<4.168 or e.t>4.24])
            self.assertTrue(any(4.184<e.t<4.2 and e.dy<0 for e in tuned))
            self.assertTrue(all(abs(e.lane-5)<1e-8 for e in tuned if 4.184<=e.t<=4.24))
            self.assertTrue(all(e.dy<0 for e in tuned if 4.2<e.t<4.24))
            self.assertTrue(any(abs(e.t-1.984)<1e-9 and e.lane==6 for e in tuned))
            self.assertTrue(any(e.t==1.5 and e.lane==2 for e in tuned))
            self.assertTrue(any(e.t==2 and e.lane==6 for e in tuned))
            self.assertTrue(all(e.lane==6 for e in tuned if 1.984<=e.t<=2.004))
            self.lifecycle(tuned)

    def test_slide_settle_short_segment_quarter_cap_and_shifted_metadata(self):
        path=self.chart([note(1,0,3,nxt=1),note(1.996,4,0,0,2,0),note(2,6,4,1,root=0)])
        baseline=compile_chart(path)
        tuned=compile_chart(path,slide_settle_ms=24)
        self.assertTrue(any(abs(e.t-1.999)<1e-9 and e.lane==6 for e in tuned))
        self.assertEqual([e for e in baseline if e.t<=1.996],[e for e in tuned if e.t<=1.996])
        shifted=[__import__('dataclasses').replace(e,t=e.t+.123) for e in baseline]
        retimed=retime_gestures(shifted,slide_settle_ms=24)
        self.assertTrue(any(abs(e.t-2.122)<1e-9 and e.lane==6 for e in retimed))
        self.assertEqual([e for e in shifted if e.action=='down'],[e for e in retimed if e.action=='down'])
        for bad in (-1,.5,25,True,float('nan')):
            with self.assertRaises(ChartError):compile_chart(path,slide_settle_ms=bad)
        self.assertEqual(compile_chart(path),compile_chart(path,slide_settle_ms=0))

    def test_short_moving_slide_head_hold_both_sources_preserves_nodes(self):
        end=1+1/19
        local=self.chart([note(1,6,3,nxt=1),note(end,5,0,0,2,0),
                          note(1.2,4,12,1,root=0,angle=math.pi/2),
                          note(2,1,1),note(3,3,3,nxt=5),note(3.05,3,4,4,root=4),
                          note(4,0,3,nxt=7),note(4.2,2,4,6,root=6)])
        public=[{'type':'BPM','beat':0,'bpm':120},
            {'type':'Slide','connections':[{'beat':2,'lane':6},
                {'beat':2*end,'lane':5,'hidden':True},{'beat':2.4,'lane':4,'flick':True}]},
            {'type':'Single','beat':4,'lane':1},
            {'type':'Long','connections':[{'beat':6,'lane':3},{'beat':6.1,'lane':3}]},
            {'type':'Slide','connections':[{'beat':8,'lane':0},{'beat':8.4,'lane':2}]}]
        for baseline,tuned in ((compile_chart(local),compile_chart(local,slide_head_hold_ms=12)),
                               (compile_bestdori(public),compile_bestdori(public,slide_head_hold_ms=12))):
            self.assertEqual([e for e in baseline if e.action=='down'],[e for e in tuned if e.action=='down'])
            self.assertEqual([e for e in baseline if e.action=='up'],[e for e in tuned if e.action=='up'])
            self.assertTrue(any(abs(e.t-1.012)<1e-9 and e.lane==6 for e in tuned))
            self.assertTrue(all(e.lane==6 for e in tuned if 1<=e.t<=1.012))
            self.assertEqual([e for e in baseline if e.t>=end],[e for e in tuned if e.t>=end])
            self.assertTrue(any(abs(e.t-end)<1e-9 and e.lane==5 for e in tuned))
            self.lifecycle(tuned)

    def test_short_horizontal_tail_flick_preserves_movement_at_arrival(self):
        for angle in (0.,math.pi):
            path=self.chart([note(1,2,3,nxt=1),note(1.080,3,12,0,root=0,angle=angle)])
            settled=compile_chart(path,slide_settle_ms=16)
            held=compile_chart(path,slide_settle_ms=16,slide_head_hold_ms=12)
            after=lambda events:[(e.t,e.action,e.lane,e.dy) for e in events if e.t>=1.064-1e-8]
            self.assertEqual(after(settled),after(held))
            self.assertTrue(any(abs(e.lane-3)>.05 and 1.064<e.t<1.080 for e in held))

    def test_head_hold_quarter_cap_combines_with_tail_and_relative_clock(self):
        path=self.chart([note(1,0,3,nxt=1),note(1.008,6,4,0,root=0)])
        events=compile_chart(path,slide_head_hold_ms=20,slide_settle_ms=24)
        self.assertTrue(any(abs(e.t-1.002)<1e-9 and e.lane==0 for e in events))
        self.assertTrue(any(abs(e.t-1.006)<1e-9 and e.lane==6 for e in events))
        self.assertTrue(any(abs(e.t-1.008)<1e-9 and e.lane==6 for e in events))
        self.assertAlmostEqual(events[-1].t,1.012)
        from dataclasses import replace
        shifted=[replace(e,t=e.t+.321) for e in compile_chart(path)]
        retimed=retime_gestures(shifted,slide_head_hold_ms=20)
        self.assertTrue(any(abs(e.t-1.323)<1e-9 and e.lane==0 for e in retimed))
        self.assertEqual(compile_chart(path),compile_chart(path,slide_head_hold_ms=0))
        for value in (-1,21,True,float('nan')):
            with self.assertRaises(ChartError):compile_chart(path,slide_head_hold_ms=value)

    def test_release_22_only_moving_normal_tail_both_sources(self):
        local=self.chart([note(1,4,3,nxt=1),note(1.2,6,4,0,root=0),note(1.2,3,1),
            note(2,3,3,nxt=4),note(2.1,3,4,3,root=3),
            note(3,6,3,nxt=6),note(3.2,0,12,5,root=5,angle=math.pi/2)])
        public=[{'type':'BPM','beat':0,'bpm':120},
            {'type':'Slide','connections':[{'beat':2,'lane':4},{'beat':2.4,'lane':6}]},
            {'type':'Single','beat':2.4,'lane':3},
            {'type':'Long','connections':[{'beat':4,'lane':3},{'beat':4.2,'lane':3}]},
            {'type':'Slide','connections':[{'beat':6,'lane':6},{'beat':6.4,'lane':0,'flick':True}]}]
        for old,new in ((compile_chart(local),compile_chart(local,slide_release_ms=22)),
                        (compile_bestdori(public),compile_bestdori(public,slide_release_ms=22))):
            self.assertEqual([e for e in old if e.action!='up'],[e for e in new if e.action!='up'])
            self.assertAlmostEqual(next(e.t for e in new if e.action=='up' and e.slide_tail),1.222)
            self.assertEqual([e for e in old if e.action=='up' and not e.slide_tail],
                             [e for e in new if e.action=='up' and not e.slide_tail])
            self.lifecycle(new)
        self.assertEqual(compile_chart(local),compile_chart(local,slide_release_ms=4))
        for invalid in (0,3,36,True,float('nan')):
            with self.assertRaises(ChartError):compile_chart(local,slide_release_ms=invalid)

    def test_release_extension_caps_at_next_same_lane_head_never_below_original(self):
        for next_t,expected in [(1.2,1.204),(1.202,1.204),(1.210,1.206)]:
            path=self.chart([note(1,4,3,nxt=1),note(1.2,6,4,0,root=0),note(next_t,6,1)])
            events=compile_chart(path,slide_release_ms=22)
            release=next(e for e in events if e.action=='up' and e.slide_tail)
            self.assertAlmostEqual(release.t,expected)
            self.assertGreaterEqual(release.t,1.204-1e-9)
            self.lifecycle(events)

    def test_release_extension_ten_contacts_reclaims_only_optional_tail_time(self):
        rows=[]
        for index in range(10):
            rows.extend([note(0,index*.5,3,nxt=2*index+1),
                         note(.1,index*.5+.1,4,2*index,root=2*index)])
        rows.append(note(.11,5.8,1))
        events=compile_chart(self.chart(rows),slide_release_ms=22)
        self.assertLess(max(e.finger for e in events),10)
        tail_ups=[e.t for e in events if e.action=='up' and e.slide_tail]
        self.assertTrue(all(t>=.104-1e-9 for t in tail_ups))
        self.assertTrue(any(abs(t-.106)<1e-9 for t in tail_ups))
        self.assertAlmostEqual(next(e.t for e in events if e.action=='up' and e.tap_eligible),.135)
        self.lifecycle(events)

    def test_overlay_metadata_and_chart_fallback(self):
        import json
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / 'base'
            score = base / 'assets/star/forassetbundle/startapp/musicscore/pack/001'
            score.mkdir(parents=True)
            (base / 'all.5.json').write_text(json.dumps({'1': {'musicTitle': ['JP', 'EN', None, 'CN', None]}}), encoding='utf-8')
            (score / 'no_numeric_prefix_easy.ssmc').write_bytes(self.chart([note(1, 2, 1)]).read_bytes())
            overlay = Path(td) / 'overlay'
            (overlay / 'charts/2').mkdir(parents=True)
            (overlay / 'all.5.json').write_text(json.dumps({'2': {'musicTitle': ['New JP', 'New EN']}, '3': {'musicTitle': ['Missing chart']}}), encoding='utf-8')
            (overlay / 'charts/2/hard.json').write_text(json.dumps([{'type':'BPM','beat':0,'bpm':120},{'type':'Single','beat':2,'lane':3}]), encoding='utf-8')
            book = SongBook(base, overlay)
            self.assertEqual(book.search('en')[0].title, 'CN')
            self.assertEqual(book.difficulties(1), ['easy'])
            self.assertEqual(book.events(1, 'easy')[0].lane, 2)
            self.assertEqual(book.events(2, 'hard')[0].t, 1)
            self.assertAlmostEqual(book.events(1,'easy',tap_hold_ms=45)[-1].t-1,.045)
            self.assertAlmostEqual(book.events(2,'hard',tap_hold_ms=45)[-1].t-1,.045)
            self.assertEqual([x.id for x in book.search('')], [1, 2])
            self.assertEqual([x.id for x in book.search('', include_unavailable=True)], [1, 2, 3])
            self.assertEqual(book.difficulties(3), [])

    def lifecycle(self, events):
        active = set()
        last = -1.0
        for e in events:
            self.assertGreaterEqual(e.t, last)
            last = e.t
            if e.action == 'down':
                self.assertNotIn(e.finger, active)
                active.add(e.finger)
            else:
                self.assertIn(e.finger, active)
                if e.action == 'up':
                    active.remove(e.finger)
        self.assertFalse(active)


def audit(root):
    book = SongBook(Path(root))
    checker = ChartTests()
    failures = collections.Counter()
    success = events = peak = 0
    for key, path in book._charts.items():
        try:
            touches = compile_chart(path)
            checker.lifecycle(touches)
            events += len(touches)
            peak = max(peak, max((e.finger for e in touches), default=-1) + 1)
            success += 1
        except ChartError as exc:
            failures[str(exc).split(' in ')[0]] += 1
    print('songs=%s charts=%s compiled=%s events=%s peak_contacts=%s' % (len(book.search('')), len(book._charts), success, events, peak))
    print('refused=', dict(failures))
    return failures


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--full':
        audit(sys.argv[2])
    else:
        unittest.main()
