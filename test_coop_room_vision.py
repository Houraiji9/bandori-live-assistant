"""Replay observed room screens with production recognition, without devices."""
from pathlib import Path
import unittest
from unittest.mock import Mock, call
from PIL import Image
from vision import Vision
from selection import Selector, SelectionOptions
from test_navigation import Book, Options, make_runner, EndScenario


class ObservedCoopRoomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root=Path(__file__).parent
        cls.evidence=root/'验证'/'传说房EXIST实测'/'legend-exist-20261115063136'
        cls.vision=Vision()
        # These room decisions must work with the recorded templates alone.
        cls.vision.texts=lambda image:[]

    def screen(self,name):
        with Image.open(self.evidence/name) as image:return image.convert('RGB')

    def test_real_selected_legend_card_is_confirmed(self):
        image=self.screen('room-legend-selected.png')
        selector=Selector(SelectionOptions('协力',room='传说房间'),Book())
        self.assertEqual(selector.step(image,self.vision,'room').kind,'ready')
        hit=self.vision.button(image,['房间决定'],ocr=False)
        self.assertGreater(hit[3],.99)
        self.assertTrue(.7<hit[1]<.92 and .86<hit[2]<.95)

    def test_other_selected_card_does_not_confirm_legend(self):
        image=self.screen('room-other-with-legend.png')
        selector=Selector(SelectionOptions('协力',room='传说房间'),Book())
        decision=selector.step(image,self.vision,'room')
        self.assertEqual(decision.kind,'tap')
        self.assertEqual(decision.hit[0],'传说房间')
        self.assertGreater(decision.hit[1],.7)
        self.assertIsNone(self.vision.button(image,['传说房间已选中'],ocr=False))

    def test_real_navigation_selects_target_before_confirming(self):
        chief=self.screen('room-other-with-legend.png')
        legend=self.screen('room-legend-selected.png')
        images=[chief,chief,legend,legend]
        runner=make_runner(Options(mode='协力'),images)
        runner.vision=self.vision
        runner.device.tap=Mock()
        with self.assertRaises(EndScenario):runner.navigate()
        arrow=self.vision._to_screen(900/1280,360/720)
        confirm=self.vision._to_screen(1050/1280,650/720)
        self.assertEqual(runner.device.tap.call_args_list,
                         [call(*arrow,hold_seconds=.045),call(*confirm,hold_seconds=.045)])

    def test_selected_card_without_room_page_never_confirms(self):
        image=self.screen('room-legend-selected.png')
        image.paste('black',(100,48,450,96))
        runner=make_runner(Options(mode='协力'),[image])
        runner.vision=self.vision
        with self.assertRaises(EndScenario):runner.navigate()
        self.assertNotIn('房间决定',runner.presses)

    def test_free_room_selected_requires_matching_title_geometry_and_page_dot(self):
        path=self.evidence.parent.parent/'自由房EXIST实测'/'free-easy-20261115T064615'/'room-free-selected.png'
        with Image.open(path) as image:image=image.convert('RGB')
        self.assertEqual(self.vision.recognize_coop_room(image),'自由房间')
        # The upstream selector performs a fresh capture before tapping the
        # confirmed card and sends the tap through the device itself.
        runner=make_runner(Options(mode='协力',room='自由房间'),[image,image.copy()])
        runner.vision=self.vision
        runner.device.tap=Mock()
        with self.assertRaises(EndScenario):runner.navigate()
        x,y=self.vision._to_screen(1050/1280,650/720)
        runner.device.tap.assert_called_once_with(x,y,hold_seconds=.045)
        altered=image.copy();altered.paste('white',(575,550,705,579))
        self.assertIsNone(self.vision.recognize_coop_room(altered))
        legend=self.screen('room-legend-selected.png')
        selector=Selector(SelectionOptions('协力',room='自由房间'),Book())
        self.assertNotEqual(selector.step(legend,self.vision,'room').kind,'ready')


if __name__=='__main__':unittest.main()
