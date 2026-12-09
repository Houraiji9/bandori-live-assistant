"""Exact catalog proof for long mixed-language titles; no aliases or fuzzy OCR."""
from pathlib import Path
from unittest import TestCase,main
from unittest.mock import patch
from PIL import Image
from vision import Vision,_normalize
from coop_line_recognition import exact_catalog_line

RECORDED=Path(r'G:\Agent\Codex\工具开发\协力离线复核-20261115\novice-easy-20261115-0220\nav-0128.jpg')


class CatalogLineTests(TestCase):
    @classmethod
    def setUpClass(cls):cls.v=Vision()
    def test_recorded_long_mixed_title_needs_no_detector(self):
        if not RECORDED.is_file():self.skipTest('recorded novice frame absent')
        with Image.open(RECORDED) as source:image=source.convert('RGB')
        self.v._coop_preparation_cache=None;self.v._coop_preparation_history={}
        with patch.object(self.v,'_run_ocr',side_effect=AssertionError('whole-line catalog proof should bypass detection')):
            result=self.v.recognize_coop_preparation(image)
        self.assertEqual((result['song_id'],result['difficulty'],result['level']),(25,'easy',8))

    def test_whole_exact_long_title_accepts_but_single_character_error_rejects(self):
        text='キラキラだとか夢だとか〜Sing Girls～'
        self.assertTrue(exact_catalog_line(text,.917,self.v._coop_titles,_normalize))
        for wrong in ('キラキラだとか夢だとか〜Sing Giris～','キラキラだとか夢だとか','Sing Girls','UNREGISTERED LONG TITLE'):
            self.assertFalse(exact_catalog_line(wrong,.94,self.v._coop_titles,_normalize))

    def test_short_or_repetitive_strings_keep_strict_confidence(self):
        for text in ('YES','ABABABABABABABABABAB'):
            titles={_normalize(text):{1}}
            self.assertFalse(exact_catalog_line(text,.94,titles,_normalize))
            self.assertTrue(exact_catalog_line(text,.98,titles,_normalize))

    def test_all_actual_duplicate_catalog_titles_reject_even_at_high_confidence(self):
        conflicts=[(name,ids) for name,ids in self.v._coop_titles.items() if len(ids)>1]
        self.assertTrue(conflicts)
        for name,ids in conflicts:
            with self.subTest(name=name,ids=ids):
                self.assertFalse(exact_catalog_line(name,.999,self.v._coop_titles,_normalize))

    def test_prefix_fragment_cannot_override_full_title(self):
        # Fake detector sees a short known name and an unrelated continuation.
        # Only the concatenation may be considered, never the first fragment.
        if not RECORDED.is_file():self.skipTest('recorded novice frame absent')
        with Image.open(RECORDED) as source:image=source.convert('RGB')
        self.v._coop_preparation_cache=None;self.v._coop_preparation_history={}
        with patch.object(self.v,'_read_coop_japanese_title',return_value=None),patch.object(self.v,'_read_coop_short_title',return_value=None),patch.object(self.v,'_coop_titles',{'yes':{25}}),patch.object(self.v,'_run_ocr',return_value=[('YES',.2,.2,.99),('UNRELATED',.6,.2,.99),('Lv.8',.1,.8,.99)]):
            self.assertIsNone(self.v.recognize_coop_preparation(image))

if __name__=='__main__':main()
