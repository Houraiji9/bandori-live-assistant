import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import unittest
from unittest.mock import Mock
from types import SimpleNamespace
from PySide6.QtWidgets import QApplication
from qt_device_log_pages import DevicePage,LogsPage
from ui.model import Store,DeviceInfo,LogEntry

class DeviceLogTest(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
 def setUp(self):
  self.s=Store();self.b=Mock(active=False,_worker_busy=False);self.ctx=SimpleNamespace(backend=self.b,store=self.s,go=Mock())
 def page(self,kind):
  p=kind(self.ctx);p.resize(1280,740);p.show();self.app.processEvents();self.addCleanup(p.close);return p
 def test_single_device_and_separate_manual_buttons(self):
  self.s.device.scanned=[DeviceInfo('127.0.0.1:16384','MuMu','emulator','1280×720','可连接')];p=self.page(DevicePage)
  self.assertEqual(p.devices.currentRow(),0);p.manual.setText('USB-draft');p.connect_btn.click();self.b.connect.assert_called_with('127.0.0.1:16384','MuMu 模拟器')
  p.manual_connect.click();self.b.connect.assert_called_with('USB-draft','MuMu 模拟器')
  p.source.setCurrentText('安卓手机');self.assertFalse(p.connect_btn.isEnabled());self.assertTrue(p.manual_connect.isEnabled())
 def test_saved_retry_and_checkbox_and_error(self):
  self.s.settings.update(serial='127.0.0.1:16384',auto_connect_emulator=True);p=self.page(DevicePage)
  self.b.set_auto_connect_emulator.assert_not_called();p.auto_connect.click();self.b.set_auto_connect_emulator.assert_called_once_with(False)
  p.retry.click();self.b.connect.assert_called_once_with('127.0.0.1:16384','MuMu 模拟器',remembered=True)
  self.s.device.status='connecting';p.refresh();self.assertFalse(p.connect_btn.isEnabled());self.assertFalse(p.retry.isEnabled())
  self.s.device.status='error';self.s.device.message='重试失败';p.refresh();self.assertIn('失败',p.connection_state.text());self.assertIn('重试失败',p.info.text())
 def test_launch_uses_applied_region_and_sync_only_when_it_changes(self):
  self.s.device.status='connected';self.s.device.device=DeviceInfo('1','MuMu','emulator','','已连接');p=self.page(DevicePage)
  p.region.setCurrentIndex(p.region.findData('jp'));p.refresh();self.assertEqual(p.region.currentData(),'jp')
  p.launch.click();self.b.launch_game.assert_called_with('cn');p.switch.click();self.b.launch_game.assert_called_with('jp')
  self.s.device.region='jp';p.refresh();self.assertEqual(p.region.currentData(),'jp')
  p.region.setCurrentIndex(p.region.findData('cn'));p.refresh();self.assertEqual(p.region.currentData(),'cn')
  p.launch.click();self.b.launch_game.assert_called_with('jp');p.switch.click();self.b.launch_game.assert_called_with('cn')
  self.s.device.region='cn';p.refresh();self.assertEqual(p.region.currentData(),'cn')
 def test_logs_filters_selection_append_and_file(self):
  e=LogEntry('12:00','error','失败',stage='识曲',detail='证据',hint='检查',file='proof.png');self.s.logs=[e];p=self.page(LogsPage);p.records.selectRow(0);item=p.records.item(0,3)
  self.s.logs.append(LogEntry('12:01','info','正常'));p.refresh();self.assertIs(item,p.records.item(0,3));self.assertEqual(p.records.currentRow(),0);self.assertIn('证据',p.detail.toPlainText())
  p.copy();self.assertIn('具体原因',self.app.clipboard().text());p.open_file();self.b.open_path.assert_called_once_with('proof.png')
  p.level.setCurrentIndex(p.level.findData('info'));self.assertEqual(p.records.rowCount(),1);self.assertIn('正常',p.detail_title.text());p.query.setText('不存在');self.assertEqual(p.records.rowCount(),0);self.assertFalse(p.file_button.isEnabled());p.query.clear();self.assertIn('正常',p.detail_title.text())

if __name__=='__main__':unittest.main()
