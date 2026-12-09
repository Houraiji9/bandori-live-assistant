"""Official 83867b14 semantics; all tests offline and never connect to a device."""
import json, unittest
from pathlib import Path
from songbook import bestdori_hit_nodes,compile_bestdori,ChartError
from ui.micro import NoteOffset,MicroPlan,parse_optimizer_text

class OfficialMicroTest(unittest.TestCase):
    def chart(self):
        def p(beat,lane,**kw):return dict(beat=beat,lane=lane,**kw)
        return [dict(type='BPM',beat=0,bpm=60),
                dict(type='Single',beat=1,lane=0,skill=True),
                dict(type='Single',beat=1,lane=1),
                dict(type='Single',beat=2,lane=2,flick=True),
                dict(type='Directional',beat=3,lane=3,direction='Left'),
                dict(type='Long',connections=[p(4,0),p(5,0)]),
                dict(type='Long',connections=[p(6,0),p(7,0,flick=True)]),
                dict(type='Slide',connections=[p(8,0),p(8.5,1,hidden=True),p(9,2),p(10,3)]),
                dict(type='Slide',connections=[p(11,0),p(12,3,flick=True)])]
    def test_official_stable_skill_tie_hidden_and_ten_types(self):
        hits=bestdori_hit_nodes(self.chart())
        self.assertEqual([h['lane'] for h in hits[:2]],[2,1])
        self.assertEqual(len(hits),13)
        self.assertEqual(len(set(h['kind'] for h in hits)),10)
        self.assertFalse(any(h['time']==8.5 for h in hits))
        self.assertEqual([h['index'] for h in hits],list(range(1,14)))
    def test_raw_unit_sign_and_step(self):
        offsets,_=parse_optimizer_text('+3.5 @ 105\n-2 @ 843')
        self.assertAlmostEqual(offsets[0].seconds,3.5/60)
        self.assertAlmostEqual(offsets[1].milliseconds,-1000/30)
        self.assertEqual(offsets[1].offset_frames,-2)
    def test_every_type_compiles_with_chain_finger_intact(self):
        raw=self.chart();hits=bestdori_hit_nodes(raw)
        default=compile_bestdori(raw)
        # Shift every visible hit equally; hidden motion remains anchored.
        adjusted=compile_bestdori(raw,note_time_overrides={h['index']:h['time']+.5/60 for h in hits})
        self.assertEqual(sum(e.action=='down' for e in default),sum(e.action=='down' for e in adjusted))
        self.assertEqual(sum(e.action=='up' for e in default),sum(e.action=='up' for e in adjusted))
        self.assertEqual(compile_bestdori(raw),compile_bestdori(raw,note_time_overrides={}))
        live=set()
        for event in adjusted:
            if event.action=='down':self.assertNotIn(event.finger,live);live.add(event.finger)
            elif event.action=='up':self.assertIn(event.finger,live);live.remove(event.finger)
            else:self.assertIn(event.finger,live)
        self.assertFalse(live)
    def test_no_hidden_crossing_or_invalid_ids(self):
        raw=self.chart();hits=bestdori_hit_nodes(raw)
        head=next(h for h in hits if h['time']==8)
        for overrides in [{head['index']:8.6},{True:1},{100:1},{1:float('nan')}]:
            with self.assertRaises(ChartError):compile_bestdori(raw,note_time_overrides=overrides)
    def test_real_789_screenshot_843_and_17_offsets(self):
        root=Path(__file__).resolve().parent
        raw=json.loads((root/'本地数据/曲库/charts/789/expert.json').read_text(encoding='utf-8'))
        hits=bestdori_hit_nodes(raw)
        self.assertEqual(len(hits),880)
        self.assertEqual(hits[842]['kind'],'long_start')
        self.assertEqual('%.3f'%(hits[842]['time']-2/60),'97.856')
        sample=json.loads((root/'presets/cn/challenge_789/bestdori_example.json').read_text(encoding='utf-8'))
        offsets,meta=parse_optimizer_text(sample['text']);self.assertEqual(len(offsets),17)
        self.assertEqual(meta['score'],4825759)
        result=compile_bestdori(raw,note_time_overrides={o.index:hits[o.index-1]['time']+o.seconds for o in offsets})
        self.assertTrue(result)

if __name__=='__main__':unittest.main()
