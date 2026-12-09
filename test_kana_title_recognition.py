"""Real #499 アイウエ captures and typographic kana fallback regressions."""
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
import numpy as np
from PIL import Image
from vision import Vision
from coop_line_recognition import (
    contains_kana,
    normalize_catalog_title,
    normalize_kana_title,
)
from public_draw_recognition import TitleIndex, title_candidates

ROOT = Path(__file__).parent
FIXTURES = ROOT / 'tests/fixtures/coop-kana-title-20261118'
PREP_BASE = ROOT / '验证/自由房不指定歌曲实测/free-easy-20261115T065156/replay-frames/prep-karma-easy.png'


class KanaTitleRecognitionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.v = Vision()
        cls.v.prepare_coop_recognition()

    def setUp(self):
        self.v.reset_public_draw()
        self.v._public_ad_templates = {}
        self.v._coop_preparation_cache = None
        self.v._coop_preparation_history = {}
        self.v._coop_title_templates = None

    def composite_public_screen(self, name):
        image = Image.new('RGB', (1280, 720), 'white')
        with Image.open(FIXTURES / name) as crop:
            image.paste(crop.convert('RGB'), (102, 540))
        return image

    def composite_coop_screen(self, name):
        with Image.open(PREP_BASE) as source:
            screen = source.convert('RGB')
        with Image.open(FIXTURES / name) as crop:
            screen.paste(crop.convert('RGB'), (102, 540))
        return screen

    def test_real_aiue_captures_identify_in_public_draw_without_templates(self):
        for name in ('aiue-1.png', 'aiue-2.png'):
            with self.subTest(fixture=name):
                self.v.reset_public_draw()
                with patch.object(self.v, 'coop_personal_difficulty', return_value='expert'):
                    result = self.v.recognize_public_draw(self.composite_public_screen(name))
                self.assertIsNotNone(result)
                self.assertEqual(result['song_id'], 499)
                self.assertEqual(result['difficulty'], 'expert')
                self.assertEqual(self.v._public_draw_diagnostics['stage'], 'confirmed_title')
                reads = self.v._public_draw_diagnostics['reads']
                self.assertTrue(any(r['text'] == 'アイウエ' and r['confidence'] >= .96 for r in reads))

    def test_real_aiue_captures_identify_in_coop_preparation_and_verify_level(self):
        for name in ('aiue-1.png', 'aiue-2.png'):
            screen = self.composite_coop_screen(name)
            for level, expected in ((26, 499), (25, None)):
                with self.subTest(fixture=name, level=level):
                    self.v._coop_preparation_cache = None
                    self.v._coop_preparation_history = {}
                    with patch.object(self.v, 'coop_personal_difficulty', return_value='expert'), \
                         patch.object(self.v, '_read_coop_level_line', return_value=(level, .998)), \
                         patch.object(self.v, '_run_ocr', side_effect=AssertionError('balanced Japanese OCR must bypass detector')):
                        result = self.v.recognize_coop_preparation(screen)
                    self.assertEqual(result['song_id'] if result else None, expected)

    def test_typographic_kana_fallback_recovers_common_ocr_confusions(self):
        index = TitleIndex(self.v._catalog)
        cases = [
            ('アィウエ', 499),
            ('空色ディズ', 8),
            ('イエスタディ', 318),
            ('フォニィ', 466),
            ('前ヘススメ！', 43),
            ('やっほ－！いっぽ！わんだふぉ－！', 691),
            ('ピコたるもの、ふい一ば一！', 364),
            ('えがお、あ一ゆ一れでい？？？', 460),
            ('と一くとうみ一・と一くとうゆ一', 721),
            ('うい一きゃん☆フレフレっ！', 262),
            ('れっつ・スマイル・すとリーみんぐっ', 664),
        ]
        for ocr_text, expected_sid in cases:
            with self.subTest(ocr_text=ocr_text):
                cands = index.candidates(ocr_text)
                self.assertEqual(set(cands), {expected_sid})

    def test_kanji_ichi_before_kanji_is_preserved(self):
        self.assertEqual(normalize_kana_title('六兆年と一夜物語'), '六兆年と一夜物語')
        self.assertEqual(normalize_kana_title('大盛り一丁！'), '大盛り一丁')
        self.assertEqual(normalize_kana_title('ふい一ば一'), 'ふいば')

    def test_kana_fallback_preserves_catalog_safety_and_rejects_wrong_titles(self):
        index = TitleIndex(self.v._catalog)
        for wrong in ('アイウオ', 'カルミ', 'ア', 'あ', 'ー', 'アーーー'):
            with self.subTest(wrong=wrong):
                self.assertEqual(index.candidates(wrong), {})
        # Duplicate kana titles stay ambiguous under kana canonicalization.
        dup_catalog = {
            '1': {'musicTitle': ['アイウエ'], 'bandId': 1},
            '2': {'musicTitle': ['アイウエ'], 'bandId': 2},
        }
        self.assertEqual(set(title_candidates('アィウエ', dup_catalog)), {1, 2})
        # Non-kana Latin titles do not trigger kana canonicalization.
        self.assertFalse(contains_kana('HOWLING AMBITION'))
        self.assertFalse(contains_kana('R・I・O・T'))

    def test_real_catalog_has_zero_new_exact_collisions_from_kana_folding(self):
        index = TitleIndex(self.v._catalog)
        for ktitle, sids in index.kana_exact.items():
            if len(sids) <= 1:
                continue
            already_duplicate = any(
                orig_ids >= sids
                for orig_title, orig_ids in index.exact.items()
                if contains_kana(orig_title) and normalize_kana_title(orig_title) == ktitle
            )
            self.assertTrue(already_duplicate, f'Unexpected kana collision {ktitle!r}: {sorted(sids)}')

    def test_coop_preparation_kana_fallback_checks_level_and_never_auto_learns(self):
        screen = self.composite_coop_screen('aiue-1.png')
        templates = Mock()
        templates.match.return_value = None
        self.v._coop_title_templates = templates
        self.v.coop_title_cache_dir = Path('unused-mock-cache')
        with patch.object(self.v, 'coop_personal_difficulty', return_value='expert'), \
             patch.object(self.v, '_coop_japanese_ocr', return_value=([('アィウエ', .985)], 0.)), \
             patch.object(self.v, '_read_coop_short_title', return_value=None), \
             patch.object(self.v, '_read_coop_level_line', return_value=(26, .998)), \
             patch.object(self.v, '_run_ocr', side_effect=AssertionError('kana fallback must bypass detector')):
            result = self.v.recognize_coop_preparation(screen)
        self.assertEqual((result['song_id'], result['difficulty'], result['level']), (499, 'expert', 26))
        self.assertEqual(self.v.coop_recognition_diagnostics['stage'], 'confirmed_kana')
        templates.remember.assert_not_called()

        # Wrong Lv must still reject even with high-confidence kana fallback.
        self.v._coop_preparation_cache = None
        self.v._coop_preparation_history = {}
        with patch.object(self.v, 'coop_personal_difficulty', return_value='expert'), \
             patch.object(self.v, '_coop_japanese_ocr', return_value=([('アィウエ', .985)], 0.)), \
             patch.object(self.v, '_read_coop_short_title', return_value=None), \
             patch.object(self.v, '_read_coop_level_line', return_value=(25, .998)), \
             patch.object(self.v, '_run_ocr', side_effect=AssertionError('conflict must reject')):
            self.assertIsNone(self.v.recognize_coop_preparation(screen))
        self.assertEqual(self.v.coop_recognition_diagnostics['stage'], 'catalog_conflict')

    def test_public_draw_falls_back_to_16px_only_when_compact_misses(self):
        screen = self.composite_public_screen('aiue-1.png')
        jp_shapes = []
        def fake_jp(img, **kw):
            jp_shapes.append(img.shape[:2])
            if len(jp_shapes) == 1:
                return ([('unmatched', .50)], 0.)
            return ([('アイウエ', .98)], 0.)
        ch_mock = Mock(return_value=([('', 0.)], 0.))
        with patch.object(self.v, 'coop_personal_difficulty', return_value='expert'), \
             patch.object(self.v, '_coop_japanese_ocr', side_effect=fake_jp), \
             patch.object(self.v, '_coop_level_ocr', ch_mock):
            result = self.v.recognize_public_draw(screen)
        self.assertEqual(result['song_id'], 499)
        self.assertEqual(len(jp_shapes), 2)
        self.assertLess(jp_shapes[0][0], jp_shapes[1][0])
        ch_mock.assert_called_once()


if __name__ == '__main__':
    unittest.main()
