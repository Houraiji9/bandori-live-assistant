import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import io

import optimizer_official as optimizer


CACHE = Path(__file__).parent / 'tmp/optimizer-source'
REQUEST = dict(song_id=789, difficulty='expert', song_level=28, total_power=250000,
               server='JP', team=[dict(card_id=i, skill_level=5) for i in [4,8,12,16,20]],
               skill_order_slots=[3,2,4,1,5],
               chart=json.loads((CACHE/'chart-789-expert.json').read_text(encoding='utf8')) if (CACHE/'chart-789-expert.json').exists() else [])


class InputTests(unittest.TestCase):
    def test_bounds(self):
        self.assertEqual(optimizer._bounds([-2, 2]), [-2., 2.])
        for invalid in ([1], [3, -3], [float('nan'), 0], [-31, 0]):
            with self.assertRaises(ValueError):
                optimizer._bounds(invalid)

    def test_bad_identity_rejected_without_network(self):
        with self.assertRaises(ValueError):
            optimizer.calculate(dict(REQUEST, song_id=-1), 'unused', download=False)

    def test_missing_chart_refused_before_network_or_node(self):
        q=dict(REQUEST);q.pop('chart')
        with patch.object(optimizer,'_asset') as asset,patch.object(optimizer.subprocess,'run') as process:
            with self.assertRaisesRegex(ValueError,'已核验的本地谱面'):optimizer.calculate(q,'unused')
        asset.assert_not_called();process.assert_not_called()

    def test_pin_rejects_modified_source(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, 'x').write_bytes(b'wrong')
            with self.assertRaises(ValueError):
                optimizer._asset(directory, 'x', 'https://bestdori.com/x', '0'*64, False)

    def test_download_verified_then_atomically_published(self):
        data = b'official-public-fixture'
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(optimizer.urllib.request, 'urlopen', return_value=io.BytesIO(data)):
                actual, provenance = optimizer._asset(directory, 'fixture', 'https://bestdori.com/test', hashlib.sha256(data).hexdigest())
            self.assertEqual(actual, data)
            self.assertEqual([p.name for p in Path(directory).iterdir()], ['fixture'])


@unittest.skipUnless(os.environ.get('BANDORI_LIVE_PUBLIC_OPTIMIZER')=='1', 'Opt-in live Bestdori download; no private cache or user data')
class FreshPublicPackageTests(unittest.TestCase):
    def test_empty_public_package_downloads_all_pinned_assets_and_calculates(self):
        chart=[{'type':'BPM','bpm':120,'beat':0}]+[
            dict(type='Single',lane=i%7,beat=i,**({'skill':True} if i in (10,25,40,55,70,85) else {}))
            for i in range(1,101)]
        request=dict(song_id=1,difficulty='expert',song_level=25,total_power=250000,
                     server='JP',team=[dict(card_id=i,skill_level=5) for i in (4,8,12,16,20)],
                     skill_order_slots=[3,2,4,1,5],chart=chart)
        with tempfile.TemporaryDirectory(prefix='bestdori-public-clean-') as directory:
            root=Path(directory);cache=root/'downloaded';missing=root/'no-bundled-resources'
            self.assertFalse(cache.exists());self.assertFalse(missing.exists())
            with patch('runtime_paths.RESOURCE_ROOT',missing):
                result=optimizer.calculate(request,cache,timeout=120,download=True)
            self.assertEqual(set(p.name for p in cache.iterdir()),set(optimizer.SOURCES))
            for name,(_,expected) in optimizer.SOURCES.items():
                self.assertEqual(hashlib.sha256((cache/name).read_bytes()).hexdigest(),expected)
                self.assertEqual(result['provenance']['assets'][name]['sha256'],expected)
            cards=json.loads((cache/'cards-all.5.json').read_text(encoding='utf-8'))
            skills=json.loads((cache/'skills-all.10.json').read_text(encoding='utf-8'))
            characters=json.loads((cache/'characters-all.2.json').read_text(encoding='utf-8'))
            self.assertTrue(all(str(c['skillId']) in skills and str(c['characterId']) in characters for c in cards.values()))
            self.assertTrue(all(isinstance(skill['duration'],list) and skill['duration'] for skill in skills.values()))
            self.assertEqual(result['expected_notes'],100);self.assertEqual(sum(result['predicted_judgement_counts'].values()),100)
            self.assertEqual(result['baseline_score'],1449892);self.assertEqual(result['score'],1459990)
            self.assertEqual(result['offsets'],[{'index':25,'offset_frames':-.5},{'index':41,'offset_frames':-1}])
            self.assertEqual(result['unit'],optimizer.UNIT);self.assertEqual(result['semantics'],optimizer.SEMANTICS)
            evidence=dict(assets=result['provenance']['assets'],cards=len(cards),skills=len(skills),characters=len(characters),
                          score=result['score'],baseline_score=result['baseline_score'],offsets=result['offsets'],
                          expected_notes=result['expected_notes'],predicted_judgement_counts=result['predicted_judgement_counts'],
                          isolation='empty temporary cache, nonexistent bundled resource root, public synthetic team and chart')
            target=os.environ.get('BANDORI_LIVE_OPTIMIZER_EVIDENCE')
            if target:Path(target).write_text(json.dumps(evidence,ensure_ascii=False,indent=2),encoding='utf-8')
            print('Fresh public optimizer:',json.dumps(evidence,ensure_ascii=True),flush=True)


@unittest.skipUnless(all((CACHE / name).exists() for name in optimizer.SOURCES) and (CACHE / 'chart-789-expert.json').exists(), 'Requires separately cached official public assets; tests never download')
class PublicAlgorithmTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = optimizer.calculate(REQUEST, CACHE, download=False)

    def test_node_environment_drops_preload_paths(self):
        captured={}
        original=optimizer.subprocess.run
        def observe(*args,**kwargs):
            captured.update(kwargs.get('env',{}));return original(*args,**kwargs)
        with patch.dict(optimizer.os.environ,{'NODE_OPTIONS':'--require nonexistent-evil.js','NODE_PATH':'bad-modules','Keep_Micro_Test':'yes'}),patch.object(optimizer.subprocess,'run',side_effect=observe):
            events=optimizer.flatten_chart(REQUEST['chart'],CACHE,download=False)
        self.assertEqual(len(events),880)
        self.assertFalse(any(key.upper() in ('NODE_OPTIONS','NODE_PATH') for key in captured))
        self.assertEqual({key.upper():value for key,value in captured.items()}.get('KEEP_MICRO_TEST'),'yes')

    def test_actual_public_chart_and_card_example(self):
        result = self.result
        self.assertEqual(result['expected_notes'], 880)
        self.assertEqual(result['baseline_score'], 1424733)
        self.assertEqual(result['score'], 1433686)
        self.assertEqual(result['predicted_judgement_counts']['0'], 880)
        self.assertEqual(len(result['offsets']), 12)
        self.assertIn(dict(index=843, offset_frames=-2), result['offsets'])
        self.assertEqual(result['unit'], 'bestdori_frame_60')
        self.assertEqual(result['semantics'], 'bestdori-83867b14-v1')

    def test_official_index_and_seconds(self):
        chart = json.loads((CACHE / 'chart-789-expert.json').read_text(encoding='utf8'))
        events = optimizer.flatten_chart(chart, CACHE, download=False)
        self.assertEqual(len(events), 880)
        self.assertEqual(sum(bool(e.get('skill')) for e in events), 6)
        self.assertAlmostEqual(events[842]['time'], 97.88947368421053)
        self.assertAlmostEqual(events[842]['time'] - 2/60, 97.8561403508772)

    def test_duplicate_character_and_bad_skill_rejected(self):
        q = copy.deepcopy(REQUEST)
        q['team'][0]['card_id'] = 8
        with self.assertRaises(ValueError):
            optimizer.calculate(q, CACHE, download=False)
        q = copy.deepcopy(REQUEST)
        q['team'][0]['skill_level'] = 0
        with self.assertRaises(ValueError):
            optimizer.calculate(q, CACHE, download=False)

    def test_constraints_and_zero_offset_search(self):
        q = dict(REQUEST, ranges={kind:[0,0] for kind in ['tap','flick','directionalFlick','longStart','longEnd','longFlick','slideStart','slideTick','slideEnd','slideFlick']})
        r = optimizer.calculate(q, CACHE, download=False)
        self.assertEqual(r['score'], r['baseline_score'])
        self.assertEqual(r['offsets'], [])

    def test_out_of_chart_and_nonzero_mandatory_rejected(self):
        for restriction in ({881:[-1,1]}, {843:[-2,-1]}):
            with self.assertRaises(RuntimeError):
                optimizer.calculate(dict(REQUEST, restrictions=restriction), CACHE, download=False)

    def test_step_and_ap_clamp(self):
        r = optimizer.calculate(dict(REQUEST, step=1, ranges={'tap':[-20,20]}), CACHE, download=False)
        self.assertEqual(r['predicted_judgement_counts']['0'], 880)
        self.assertTrue(all(item['offset_frames'] == int(item['offset_frames']) for item in r['offsets']))

    def test_public_catalog_and_exact_unification(self):
        catalog = optimizer.card_catalog(CACHE, download=False)
        kasumi = next(item for item in catalog if item['card_id'] == 4)
        self.assertIn('香澄', kasumi['label'])
        self.assertEqual(self.result['unification'], {'bandId':1, 'type':None})
        with self.assertRaises(ValueError):
            optimizer.calculate(dict(REQUEST, unification={'bandId':2,'type':None}), CACHE, download=False)


if __name__ == '__main__':
    unittest.main()
