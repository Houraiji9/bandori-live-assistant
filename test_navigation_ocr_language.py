"""General JP OCR uses the bundled Japanese recognizer and CN limits CPU usage."""
from pathlib import Path
import unittest
from unittest.mock import patch
import numpy as np
from PIL import Image
from vision import Vision

ROOT=Path(__file__).parent


class NavigationOCRLanguageTests(unittest.TestCase):
    def test_region_selects_recognizer_and_cn_thread_limit(self):
        for region in ('cn','jp'):
            v=Vision(region=region)
            with patch('rapidocr_onnxruntime.RapidOCR') as ctor:
                ctor.return_value.return_value=([],0)
                v._run_ocr(np.full((50,100,3),255,dtype=np.uint8))
                if region=='cn':ctor.assert_called_once_with(intra_op_num_threads=4, inter_op_num_threads=1)
                else:self.assertEqual(Path(ctor.call_args.kwargs['rec_model_path']).name,'japan_PP-OCRv4_rec_mobile.onnx')

    def test_real_japanese_room_label_is_recovered(self):
        source=ROOT/'verification/versus-page32-Image275.jpg'
        if not source.is_file():self.skipTest('manual embedded JP screenshot absent')
        with Image.open(source) as im:a=np.array(im.convert('RGB'))
        values=Vision(region='jp')._run_ocr(a)
        self.assertTrue(any(text=='イベント楽曲ルーム' and score>.88 for text,x,y,score in values),values)

    def test_cn_recorded_cost_page_keeps_chinese_text(self):
        source=ROOT/'tmp/current-practice/cost.png'
        if not source.is_file():self.skipTest('recorded CN cost page absent')
        with Image.open(source) as im:a=np.array(im.convert('RGB').crop((0,0,400,100)))
        values=Vision(region='cn')._run_ocr(a)
        self.assertTrue(any(text=='挑战演出' for text,x,y,score in values),values)


if __name__=='__main__':unittest.main()
