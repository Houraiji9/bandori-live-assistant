"""Duplicate exact names resolve only through observed Lv and release facts."""
import unittest
from unittest.mock import patch
from PIL import Image
from vision import Vision,_normalize
from coop_line_recognition import resolve_catalog_candidates
from test_coop_catalog_line import RECORDED


class DuplicateTitleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.v=Vision()
    def test_two_actual_names_disambiguate_by_real_difficulty_level(self):
        for title,diff,level,sid in [('orange','hard',19,316),('orange','hard',22,676),
                                     ('シル・ヴ・プレジデント','easy',8,389),('シル・ヴ・プレジデント','easy',7,462)]:
            ids=self.v._coop_titles[_normalize(title)]
            self.assertEqual(resolve_catalog_candidates(ids,self.v._catalog,diff,level,'cn'),sid)

    def test_equal_level_stays_ambiguous(self):
        for title,diff,level in [('orange','easy',7),('orange','expert',25),('閃光','easy',8)]:
            self.assertIsNone(resolve_catalog_candidates(self.v._coop_titles[_normalize(title)],self.v._catalog,diff,level,'cn'))

    def test_unverified_release_null_cannot_resolve_same_level(self):
        ids=self.v._coop_titles[_normalize('優勝 feat. Afterglow')]
        self.assertIsNone(resolve_catalog_candidates(ids,self.v._catalog,'easy',7,'cn'))
        self.assertIsNone(resolve_catalog_candidates(ids,self.v._catalog,'easy',7,'jp'))
        # Separate trustworthy facts are explicitly scoped to a server; the
        # incomplete publishedAt arrays above never become that evidence.
        proof={('cn',528):False}
        self.assertEqual(resolve_catalog_candidates(ids,self.v._catalog,'easy',7,'cn',verified_release=proof),377)
        self.assertIsNone(resolve_catalog_candidates(ids,self.v._catalog,'easy',7,'jp',verified_release=proof))

    def test_missing_metadata_cannot_falsely_eliminate_competitor(self):
        catalog={'1':{'difficulty':{'0':{'playLevel':7}}},'2':{}}
        self.assertIsNone(resolve_catalog_candidates({1,2},catalog,'easy',7,'cn'))
        catalog['2']={'difficulty':{'0':{'playLevel':7}},'publishedAt':[None,None,None,'broken']}
        self.assertIsNone(resolve_catalog_candidates({1,2},catalog,'easy',7,'cn'))

    def test_actual_page_pipeline_uses_level_without_title_fuzzy_matching(self):
        self.v._coop_title_templates=None  # This case injects a different OCR title.
        if not RECORDED.is_file():self.skipTest('recorded page absent')
        with Image.open(RECORDED) as source:im=source.convert('RGB')
        for text,level,expected in [('orange',19,316),('orange',22,676),('orange',25,None)]:
            self.v._coop_preparation_cache=None;self.v._coop_preparation_history={}
            with patch.object(self.v,'coop_personal_difficulty',return_value='hard' if level in (19,22) else 'expert'),patch.object(self.v,'_read_coop_japanese_title',return_value=(text,.99)),patch.object(self.v,'_read_coop_level_line',return_value=(level,.99)),patch.object(self.v,'_run_ocr',side_effect=AssertionError('exact candidate set already known')):
                result=self.v.recognize_coop_preparation(im)
            self.assertEqual(result['song_id'] if result else None,expected)

if __name__=='__main__':unittest.main()
