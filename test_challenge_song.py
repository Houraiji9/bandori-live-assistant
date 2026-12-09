import tempfile,unittest,struct,json,hashlib
from pathlib import Path
from types import SimpleNamespace
from PIL import Image
import numpy as np
from challenge_song import TargetSpec,ReviewedFrame,IdentityROI,build_song_profile,SongChallengeObserver
from challenge_streak import ChallengeObserver,ChallengeError
from songbook import ROW

class ChallengeSongTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.chart=self.root/'123.ssmc';n=float('nan')
        rows=[(1.,0.,1/6,n,1,-1,-1,-1),(2.,1.,1/6,n,1,-1,-1,-1)]
        self.chart.write_bytes(b'SSMC'+struct.pack('<HI',1,len(rows))+b'\0'*6+b''.join(ROW.pack(*r) for r in rows))
        self.book=SimpleNamespace(_charts={(123,'expert'):self.chart},_metadata={'123':{'musicTitle':[None,None,None,'unit fixture'], 'notes':{'3':2}, 'difficulty':{'3':{'playLevel':27}}}})
        self.target=TargetSpec.from_book(self.book,123,'expert');self.base=ChallengeObserver(None)
        self.a=np.zeros((720,1280,3),dtype=np.uint8)
        for key in ('header','selection_expert','selection_confirm'):
            x,y,X,Y=self.base.manifest['templates'][key]['box'];self.a[y:Y,x:X]=self.base.templates[key][:,:,None]
        rng=np.random.default_rng(15)
        self.boxes={'selection_song':(280,330,530,363),'selection_jacket':(683,132,998,437),'selection_level':(1207,449,1243,482)}
        for x,y,X,Y in self.boxes.values():self.a[y:Y,x:X]=rng.integers(0,255,(Y-y,X-x,3),dtype=np.uint8)
        self.path=self.root/'reviewed-fixture.png';Image.fromarray(self.a).save(self.path)
        self.frame=ReviewedFrame(self.path,123,'expert','selection','offline test fixture','Synthetic fixture: validates plumbing, not live gameplay')
    def tearDown(self):self.temp.cleanup()
    def build(self):
        return build_song_profile(self.target,{key:IdentityROI(self.frame,box) for key,box in self.boxes.items()},
                                  {key:self.frame for key in ('header','selection_expert','selection_confirm')},self.root/'profile')
    def test_local_target_and_only_observed_page_enabled(self):
        observer=self.build()
        self.assertEqual(self.target.expected_notes,2);self.assertEqual(self.target.level,27)
        self.assertEqual(observer.page(Image.fromarray(self.a)),'selection')
        self.assertEqual(observer.manifest['enabled_pages'],['selection'])
        self.assertIn('result',observer.manifest['unavailable_pages'])
        self.assertTrue(all(item['source']['sha256'] for item in observer.manifest['templates'].values()))
    def test_mismatching_jacket_does_not_match_selection(self):
        observer=self.build();wrong=self.a.copy();wrong[132:437,683:998]=0
        self.assertEqual(observer.page(Image.fromarray(wrong)),'unknown')
    def test_wrong_review_target_and_missing_review_rejected(self):
        for frame in (ReviewedFrame(self.path,456,'expert','selection','test','test'),ReviewedFrame(self.path,123,'expert','selection','','')):
            with self.assertRaises(ChallengeError):build_song_profile(self.target,{'selection_song':IdentityROI(frame,self.boxes['selection_song'])},{},self.root/'bad')
    def test_shared_templates_need_actual_same_roi_evidence(self):
        bad=self.a.copy();x,y,X,Y=self.base.manifest['templates']['header']['box'];bad[y:Y,x:X]=0;Image.fromarray(bad).save(self.path)
        with self.assertRaises(ChallengeError):self.build()
    def test_crop_tamper_and_chart_change_rejected(self):
        observer=self.build();root=self.root/'profile'
        SongChallengeObserver(None,root,book=self.book)
        self.chart.write_bytes(self.chart.read_bytes()+b'x')
        with self.assertRaises((ChallengeError,ValueError)):SongChallengeObserver(None,root,book=self.book)
        Image.new('RGB',(250,33)).save(root/'selection_song.png')
        with self.assertRaises(ChallengeError):SongChallengeObserver(None,root)
    def test_expected_count_identity_cannot_be_replaced_independently(self):
        self.build();path=self.root/'profile/manifest.json'
        data=json.loads(path.read_text(encoding='utf-8'));data['expected_notes']=42
        path.write_text(json.dumps(data),encoding='utf-8')
        with self.assertRaises(ChallengeError):SongChallengeObserver(None,path.parent)
    def test_built_real_profiles_if_available(self):
        here=Path(__file__).parent
        from songbook import SongBook
        from vision import DEFAULT_BASE
        book=SongBook(DEFAULT_BASE)
        expected={448:({'perfect':856,'great':0,'good':0,'bad':0,'miss':0},856,True,'other1'),
                  570:({'perfect':311,'great':322,'good':0,'bad':0,'miss':4},336,False,'other2')}
        for sid,(counts,combo,ap,prefix) in expected.items():
            profile=here/'presets/cn/challenge_songs'/('%d-expert'%sid)
            image=here/'tmp/current-practice'/(prefix+'-stable.png')
            if not profile.exists() or not image.exists():self.skipTest('Reviewed local captures unavailable')
            observer=SongChallengeObserver(None,profile,book=book)
            result=observer.result(Image.open(image));self.assertIsNotNone(result)
            self.assertEqual(result,{'counts':counts,'max_combo':combo,'ap':ap})
        self.assertEqual(SongChallengeObserver(None,here/'presets/cn/challenge_songs/448-expert').page(Image.open(here/'tmp/current-practice/other2-final.png')),'unknown')
    def test_unknown_result_without_verified_identity_is_none(self):
        observer=self.build();self.assertIsNone(observer.result(Image.fromarray(self.a)))

if __name__=='__main__':unittest.main()
