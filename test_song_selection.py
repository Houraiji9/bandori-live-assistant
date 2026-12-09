"""Selected-song recognition; synthetic isolation and existing real captures."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
import cv2
import numpy as np
from vision import Vision,DEFAULT_BASE


class SelectedSongTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.v=Vision(Path(self.temp.name)/'missing','cn',Path(self.temp.name)/'custom')
        self.a=np.full((720,1280,3),210,dtype=np.uint8)
        art=np.random.default_rng(123).integers(0,256,(320,320,3),dtype=np.uint8)
        self.a[120:440,680:1000]=art
        self.v.jackets=[(123,cv2.resize(art,(32,32)))]
        self.v._catalog={'123':{'difficulty':{'3':{'playLevel':27}}}}
        self.v._titles={'alpha':{123},'bravo':{456}}
        self.words=[('选择乐曲',.14,.096,.99),('挑战演出',.14,.048,.99),('27',.95,.647,.99),
                    ('EASY',.55,.798,.99),('NORMAL',.64,.798,.99),('HARD',.73,.798,.99),('EXPERT',.819,.798,.99),
                    ('bravo',.30,.30,.99),('alpha',.30,.48,.99)]
        self.a[514:550,1014:1082]=(255,30,30)
        self.v.texts=lambda image:list(self.words)

    def test_selected_card_not_other_visible_list_rows(self):
        result=self.v.recognize_selected_chart(self.a)
        self.assertEqual((result['song_id'],result['difficulty'],result['mode'],result['level']),(123,'expert','challenge',27))
        self.assertGreater(result['confidence'],.99)
        self.assertEqual(self.v.song(self.a)[0],123)

    def test_missing_heading_mode_level_or_selected_colour_fails_closed(self):
        for remove in ('选择乐曲','挑战演出','27','EXPERT'):
            original=list(self.words);self.words[:]=[row for row in original if row[0]!=remove]
            with self.subTest(remove=remove):self.assertIsNone(self.v.recognize_selected_chart(self.a))
            self.words[:]=original
        self.a[514:550,1014:1082]=210
        self.assertIsNone(self.v.recognize_selected_chart(self.a))

    def test_wrong_level_conflicting_selected_title_and_duplicate_jackets_refused(self):
        self.words[2]=('28',.95,.647,.99)
        self.assertIsNone(self.v.recognize_selected_chart(self.a))
        self.words[2]=('27',.95,.647,.99)
        self.words[-1]=('bravo',.30,.48,.99)
        self.assertIsNone(self.v.recognize_selected_chart(self.a))
        self.words[-1]=('alpha',.30,.48,.99)
        self.v.jackets.append((456,self.v.jackets[0][1].copy()))
        self.v._catalog['456']={'difficulty':{'3':{'playLevel':27}}}
        self.words[-1]=('unknown glyph',.30,.48,.99)
        self.assertIsNone(self.v.recognize_selected_chart(self.a))

    def test_conflict_diagnostic_is_per_frame_without_relaxing_identity(self):
        self.v._catalog['123']['musicTitle']=['alpha']
        self.words[-1]=('bravo',.30,.48,.99)
        diagnostics={'old_error':'must clear'}
        self.assertIsNone(self.v.recognize_selected_chart(self.a,diagnostics=diagnostics))
        self.assertEqual(diagnostics['code'],'selected_title_jacket_conflict')
        self.assertEqual(diagnostics['screen_titles'],['bravo'])
        self.assertEqual(diagnostics['screen_song_ids'],[456])
        self.assertEqual(diagnostics['jacket_songs'],[dict(song_id=123,title='alpha')])
        self.assertNotIn('old_error',diagnostics)
        self.words[-1]=('alpha',.30,.48,.99)
        self.assertEqual(self.v.recognize_selected_chart(self.a,diagnostics=diagnostics)['song_id'],123)
        self.assertEqual(diagnostics,{})
        diagnostics['code']='old conflict';self.words[:]=[]
        self.assertIsNone(self.v.recognize_selected_chart(self.a,diagnostics=diagnostics));self.assertEqual(diagnostics,{})
        diagnostics['code']='old conflict'
        self.assertIsNone(self.v.recognize_selected_chart(self.a,region='jp',diagnostics=diagnostics));self.assertEqual(diagnostics,{})
    def test_identical_art_requires_exact_selected_title_or_distinct_level(self):
        self.v.jackets.append((456,self.v.jackets[0][1].copy()))
        self.v._catalog['456']={'difficulty':{'3':{'playLevel':27}}}
        self.assertEqual(self.v.recognize_selected_chart(self.a)['song_id'],123)
        self.words[-1]=('unknown',.30,.48,.99)
        self.assertIsNone(self.v.recognize_selected_chart(self.a))
        self.v._catalog['456']['difficulty']['3']['playLevel']=33
        self.assertEqual(self.v.recognize_selected_chart(self.a)['song_id'],123)

    def test_special_difficulty_and_explicit_letterbox_calibration(self):
        self.words[2]=('30',.95,.647,.99)
        self.words[6]=('SPECIAL',.819,.798,.99)
        self.v._catalog['123']['difficulty']['4']={'playLevel':30}
        self.assertEqual(self.v.recognize_selected_chart(self.a)['difficulty'],'special')
        padded=np.zeros((720,1600,3),dtype=np.uint8);padded[:,160:1440]=self.a
        self.v.calibrate_content((.1,0,.9,1))
        self.words[:]=[(text,.1+x*.8,y,score) for text,x,y,score in self.words]
        self.assertEqual(self.v.recognize_selected_chart(padded)['difficulty'],'special')

    def test_two_coloured_difficulties_and_other_region_refused(self):
        self.a[514:550,901:968]=(255,120,30)
        self.assertIsNone(self.v.recognize_selected_chart(self.a))
        self.assertIsNone(self.v.recognize_selected_chart(self.a,region='jp'))

    def test_alternate_jacket_requires_selected_row_exact_band_and_unique_title(self):
        self.v.jackets.clear()
        self.v._catalog['123']['bandId']=8
        self.v._bands={'8':{'bandName':['Band Name']}}
        self.words.append(('BandName',.30,.517,.96))
        self.assertIsNone(self.v.recognize_selected_chart(self.a))
        self.a[300:390,209:555]=(252,89,148)
        self.assertEqual(self.v.recognize_selected_chart(self.a)['confidence_kind'],'ocr_title_and_band')
        self.words[-1]=('other',.30,.517,.99)
        self.assertIsNone(self.v.recognize_selected_chart(self.a))
        self.words[-1]=('BandName',.30,.517,.99)
        self.v._titles['alpha'].add(456)
        self.assertIsNone(self.v.recognize_selected_chart(self.a))

    def test_book_gate_requires_matching_local_chart_and_level(self):
        book=Mock();book.difficulties.return_value=['expert'];book._metadata=self.v._catalog
        self.assertIsNotNone(self.v.recognize_selected_chart(self.a,book))
        book.difficulties.return_value=['special']
        self.assertIsNone(self.v.recognize_selected_chart(self.a,book))

    @unittest.skipUnless(DEFAULT_BASE.exists(),'Requires existing readable game assets; never downloads or connects')
    def test_real_challenge_selection_captures(self):
        root=Path(__file__).parent/'tmp/current-practice'
        if not all((root/name).exists() for name in ('other1-selection.png','other2-selection.png')):
            self.skipTest('Authorized local screenshots are not distributed')
        vision=Vision()
        for name,song,level,diff in [('other1-selection.png',448,27,'expert'),('other2-selection.png',570,25,'expert'),
                ('formal359-reteam.png',359,28,'expert'),('formal359-sp.png',359,30,'special'),('ssm283select.png',283,28,'expert')]:
            with self.subTest(name=name):
                if not (root/name).exists():continue
                result=vision.recognize_selected_chart(root/name)
                self.assertIsNotNone(result)
                self.assertEqual((result['song_id'],result['difficulty'],result['level']),(song,diff,level))


if __name__=='__main__':unittest.main()
