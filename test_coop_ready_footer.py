"""#203 ready animations cannot prove a return to recruitment."""
from pathlib import Path
import unittest
from unittest.mock import patch
from PIL import Image
from vision import Vision

ROOT=Path(__file__).resolve().parent/'tests/fixtures/coop_ready_footer'


class ReadyFooterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.v=Vision()
    def image(self,name):
        # Only the observed footer is needed; upper player information was
        # deliberately discarded from these checked-in test assets.
        if isinstance(name,int):name='ready-%04d'%name
        with Image.open(ROOT/(name+'.png')) as source:footer=source.convert('RGB')
        self.assertEqual(footer.size,(1280,190))
        image=Image.new('RGB',(1280,720),'white');image.paste(footer,(0,530))
        return image
    def test_ready_click_animation_and_sticker_keep_independent_footer(self):
        for n in (258,259,260,267,268,269):
            with self.subTest(frame=n):
                self.assertTrue(self.v.coop_preparation_footer_present(self.image(n)))
    def test_genuine_recruitment_and_download_do_not_have_footer(self):
        for name in ('recruitment-empty','recruitment-lit','download','transition'):
            with self.subTest(frame=name):
                self.assertFalse(self.v.coop_preparation_footer_present(self.image(name)))
    def test_veto_does_not_depend_on_cancel_button_match(self):
        original=self.v.button
        def button(image,names,ocr=True):
            if '协力本方已准备' in names:return None
            return original(image,names,ocr)
        with patch.object(self.v,'button',side_effect=button):
            self.assertTrue(self.v.coop_preparation_footer_present(self.image(258)))

if __name__=='__main__':unittest.main()
