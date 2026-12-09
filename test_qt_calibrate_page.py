"""Exercise the production Qt calibration controls against a disconnected mock transport."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from PIL import Image
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from qt_calibrate_page import CalibratePage
from ui.model import DeviceInfo, DeviceState, Store


class CalibrateQtTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.s=Store()
        self.s.frame=Image.new('RGB',(640,360),'#445566')
        self.s.device=DeviceState(status='connected',device=DeviceInfo('1','screen','phone','','已连接'))
        self.b=Mock(active=False)
        self.b.content_region.return_value=(0,0,640,360)
        self.page=CalibratePage(SimpleNamespace(store=self.s,backend=self.b))
        self.page.resize(1024,650)
        self.page.show()
        self.app.processEvents()
        self.addCleanup(self.page.close)

    def test_sample_illustration_survives_refresh_and_keeps_production_empty(self):
        self.b.is_preview=True;self.s.frame=None
        p=CalibratePage(SimpleNamespace(store=self.s,backend=self.b));self.addCleanup(p.close)
        p.set_selection('button',(812,556,316,78),'final_cost200');p.refresh()
        self.assertEqual(p.canvas.frame.size,(1280,720));self.assertEqual(p.canvas.selection,(812,556,316,78))
        self.assertIn('非游戏截图',p.status.text());self.assertIsNone(self.s.frame)
        self.b.is_preview=False
        real=CalibratePage(SimpleNamespace(store=self.s,backend=self.b));self.addCleanup(real.close)
        self.assertIsNone(real.canvas.frame);self.assertFalse(real.record.isEnabled())

    def position(self,x,y):
        box=self.page.canvas.bounds()
        return QPoint(round(box.x()+x*box.width()), round(box.y()+y*box.height()))

    def test_selection_and_drawing_use_displayed_frame_coordinates(self):
        p=self.page
        p.tools.setCurrentIndex(p.tools.findData('button'))
        p.name.setText('确认')
        a=self.position(.2,.2)
        b=self.position(.7,.7)
        QTest.mousePress(p.canvas,Qt.LeftButton,pos=b)
        QTest.mouseMove(p.canvas,a)
        self.s.frame=self.s.frame.copy()
        p.refresh()
        QTest.mouseRelease(p.canvas,Qt.LeftButton,pos=a)
        rect=p.canvas.selection
        for actual,expected in zip(rect,(128,72,320,180)):
            self.assertAlmostEqual(actual,expected,delta=2)
        p.record.click()
        self.b.record_template.assert_called_once_with('按钮','确认',rect,'cn')
        self.assertFalse(p.mouse.isEnabled())
        self.assertFalse(p.canvas.grab().isNull())

    def test_hand_control_is_opt_in_and_disarms_on_hide(self):
        p=self.page
        where=self.position(.4,.6)
        QTest.mouseClick(p.canvas,Qt.LeftButton,pos=where)
        self.b.tap.assert_not_called()
        p.mouse.click()
        QTest.mouseClick(p.canvas,Qt.LeftButton,pos=where)
        self.b.tap.assert_called_once()
        p.live.click()
        p.hide()
        self.b.set_live.assert_called_with(False)
        self.assertFalse(p.mouse.isChecked())

    def test_device_change_clears_selection_and_letterbox_cannot_send(self):
        p=self.page
        p.mouse.click()
        QTest.mouseClick(p.canvas,Qt.LeftButton,pos=QPoint(2,2))
        self.b.tap.assert_not_called()
        p.set_selection('region',(20,30,400,200))
        p.apply.click()
        self.b.set_content_region.assert_called_once_with((20,30,400,200))
        self.s.device=DeviceState()
        p.refresh()
        self.assertIsNone(p.canvas.selection)
        self.assertTrue(p.canvas.image.isNull())
        self.assertFalse(p.apply.isEnabled())
