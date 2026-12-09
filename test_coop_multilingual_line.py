"""Bounded whole-line recognition: real synthetic pixels and mocked OCR cases.

These are synthetic regressions, not captures of the unidentified 06:16 room.
"""
from pathlib import Path
import tempfile
import json
import unittest
from unittest.mock import Mock, patch
from PIL import Image, ImageDraw, ImageFont
from vision import Vision, _normalize
from coop_line_recognition import normalize_catalog_title, exact_catalog_line, complementary_catalog_lines

ROOT=Path(__file__).parent
FRAME=ROOT/'验证/自由房不指定歌曲实测/free-easy-20261115T065156/replay-frames/prep-karma-easy.png'

class MultilingualLineTests(unittest.TestCase):
    def setUp(self):
        self.v=Vision()
        self.v._coop_title_templates=None

    def image(self,title='蝴蝶飞翔的星月夜',level=7):
        with Image.open(FRAME) as source:im=source.convert('RGB')
        font=Path('C:/Windows/Fonts/msyh.ttc')
        if not font.exists():self.skipTest('synthetic raster fixture needs Microsoft YaHei')
        draw=ImageDraw.Draw(im)
        draw.rectangle((102,540,559,578),fill='white')
        draw.text((112,540),title,font=ImageFont.truetype(str(font),22),fill=(65,65,65))
        draw.rectangle((102,578,192,609),fill='white')
        draw.text((113,578),'Lv.'+str(level),font=ImageFont.truetype('C:/Windows/Fonts/arial.ttf',20),fill=(65,65,65))
        return im

    def reset(self):
        self.v._coop_preparation_cache=None
        self.v._coop_preparation_history={}

    def test_real_ocr_full_chinese_line_now_bypasses_detection(self):
        image=self.image()
        # Actual recognition models: Japanese cannot prove this synthetic long
        # Chinese title. The old <=4 aspect gate skipped its Latin/CN reader.
        a=self.v._prepare(image)
        self.assertIsNone(self.v._read_coop_japanese_title(a[540:578,102:559]))
        with patch.object(self.v,'_run_ocr',side_effect=AssertionError('whole line needs no detector')):
            result=self.v.recognize_coop_preparation(image)
        self.assertEqual((result['song_id'],result['difficulty'],result['level']),(10004,'easy',7))
        self.assertIn('multilingual',self.v.coop_read_detail)

    def test_synthetic_fullwidth_ocr_was_unmatched_before_nfkc(self):
        image=self.image('Daylight -デイライト-',8)
        raw='Ｄａｙｌｉｇｈｔ－デイライト－'
        self.v._coop_japanese_ocr=lambda *args,**kw:([(raw,.995)],0.)
        with patch.object(self.v,'_read_coop_short_title',return_value=None),patch.object(self.v,'_run_ocr',return_value=[]),patch('vision.normalize_catalog_title',_normalize):
            self.assertIsNone(self.v.recognize_coop_preparation(image))
        self.reset()
        with patch.object(self.v,'_run_ocr',side_effect=AssertionError('exact normalized title should bypass detector')):
            result=self.v.recognize_coop_preparation(image)
        self.assertEqual((result['song_id'],result['level']),(255,8))

    def test_normalization_does_not_repair_missing_or_confusable_letters(self):
        titles={normalize_catalog_title('Daylight -デイライト-'):{255}}
        self.assertTrue(exact_catalog_line('Ｄａｙｌｉｇｈｔ - ﾃﾞｲﾗｲﾄ-',.99,titles,normalize_catalog_title))
        for wrong in ['Dayligh -デイライト-','DayIight -デイライト-','Daylight','デイライト']:
            self.assertFalse(exact_catalog_line(wrong,.999,titles,normalize_catalog_title))

    def test_whole_chinese_line_wrong_level_remains_rejected(self):
        with patch.object(self.v,'_run_ocr',side_effect=AssertionError('conflict cannot guess')):
            self.assertIsNone(self.v.recognize_coop_preparation(self.image(level=8)))
        self.assertEqual(self.v.coop_recognition_diagnostics['stage'],'catalog_conflict')

    def test_clean_friend_catalog_needs_no_cover_or_original_templates(self):
        with tempfile.TemporaryDirectory() as directory:
            base=Path(directory)
            catalog=json.loads((ROOT/'runtime_assets/all.5.json').read_text('utf-8-sig'))
            (base/'all.5.json').write_text(json.dumps({'10004':catalog['10004']}),encoding='utf-8')
            self.v=Vision(base=base);self.v._coop_title_templates=None
            self.assertEqual((len(self.v.jackets),len(self.v.songs)),(0,0))
            with patch.object(self.v,'_run_ocr',side_effect=AssertionError('no detector')):
                self.assertEqual(self.v.recognize_coop_preparation(self.image())['song_id'],10004)
            self.assertFalse((base/'缓存').exists())

    def test_template_conflict_falls_back_and_unknown_template_cannot_authorize(self):
        templates=Mock();templates.match.return_value=('Daylight -デイライト-',.999)
        self.v._coop_title_templates=templates
        # Lv7 contradicts #255 Lv8, so real OCR must still prove #10004.
        result=self.v.recognize_coop_preparation(self.image())
        self.assertEqual(result['song_id'],10004)
        templates.remember.assert_not_called()  # No explicit cache opt-in.

    def test_diagnostic_is_bounded_local_copy_and_cache_keeps_reason(self):
        im=self.image(level=8)
        self.assertIsNone(self.v.recognize_coop_preparation(im))
        detail=self.v.coop_read_detail
        snapshot=self.v.coop_recognition_diagnostics;snapshot['stage']='mutated'
        self.assertIsNone(self.v.recognize_coop_preparation(im))
        self.assertIn('catalog_conflict',self.v.coop_read_detail)
        self.assertNotIn('mutated',self.v.coop_read_detail)
        self.assertLessEqual(len(detail),360)
        self.assertNotIn('\n',detail)

    def test_learning_requires_opt_in_full_title_and_high_confidence_level(self):
        for confidence,level,expected in [(.995,8,True),(.97,8,False),(.995,7,False)]:
            self.reset()
            templates=Mock();templates.match.return_value=None
            self.v._coop_title_templates=templates
            self.v.coop_title_cache_dir=Path('unused-mock-cache')
            with patch.object(self.v,'_read_coop_japanese_title',return_value=('Daylight -デイライト-',confidence)),patch.object(self.v,'_read_coop_level_line',return_value=(level,.995)):
                self.v.recognize_coop_preparation(self.image('Daylight -デイライト-',level))
            self.assertEqual(templates.remember.called,expected)
            if expected:
                self.assertEqual(templates.remember.call_args.args[1],normalize_catalog_title('Daylight -デイライト-'))

    def test_complementary_substitutions_require_distinct_positions_and_margin(self):
        title=normalize_catalog_title('HOWLING AMBITION')
        titles={title:{672}}
        def reads(a,b,confidence=.99):
            return [dict(engine='japanese',text=a,confidence=confidence),
                    dict(engine='multilingual',text=b,confidence=.995)]
        pair=reads('XOWLING AMBITION','HOWLING AMBITIOX')
        self.assertEqual(complementary_catalog_lines(pair,titles,self.v._catalog,'expert',26,'cn'),(672,title))
        for a,b in [('XOWLING AMBITION','XOWLING AMBITION'),
                    ('HOWLING AMBITIO','HOWLING AMBITIO'),
                    ('UNKNOWN TITLE AA','UNKNOWN TITLE BB'),
                    ('HOWLING','HOWL1NG'),
                    ('XXWLING AMBITION','HOWLING AMBITIOX')]:
            self.assertIsNone(complementary_catalog_lines(reads(a,b),titles,self.v._catalog,'expert',26,'cn'))
        self.assertIsNone(complementary_catalog_lines(reads(pair[0]['text'],pair[1]['text'],.95999),titles,self.v._catalog,'expert',26,'cn'))
        self.assertIsNone(complementary_catalog_lines(pair,titles,self.v._catalog,'expert',25,'cn'))
        competing=dict(titles,**{normalize_catalog_title('XOWLING AMBITIOX'):{999}})
        self.assertIsNone(complementary_catalog_lines(pair,competing,self.v._catalog,'expert',26,'cn'))
        truncated_competitor=dict(titles,**{normalize_catalog_title('XOWLING AMBITIONX'):{999}})
        self.assertIsNone(complementary_catalog_lines(pair,truncated_competitor,self.v._catalog,'expert',26,'cn'))

    def test_synthetic_two_model_complement_proves_level_but_is_never_learned(self):
        image=self.image('HOWLING AMBITION',7)
        templates=Mock();templates.match.return_value=None
        self.v._coop_title_templates=templates
        self.v.coop_title_cache_dir=Path('unused-mock-cache')
        self.v._coop_japanese_ocr=lambda *args,**kw:([('XOWLING AMBITION',.995)],0.)
        self.v._coop_level_ocr=lambda *args,**kw:([('HOWLING AMBITIOX',.995)],0.)
        with patch.object(self.v,'_read_coop_level_line',return_value=(7,.999)),patch.object(self.v,'_run_ocr',return_value=[]):
            result=self.v.recognize_coop_preparation(image)
        self.assertEqual(result['song_id'],672)
        self.assertEqual(self.v.coop_recognition_diagnostics['stage'],'confirmed_complementary')
        templates.remember.assert_not_called()

if __name__=='__main__':unittest.main()
