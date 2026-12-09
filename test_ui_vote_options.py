"""Native Qt option -> persisted draft -> real backend launch, no device."""
import tempfile
import unittest
from unittest.mock import Mock
import test_qt_session_pages as qt
from public_vote_page import DIRECT_CONFIRM_LABEL
from test_ui_runs import Host

class VoteOptionsTests(unittest.TestCase):
 setUpClass=classmethod(qt.SessionTests.setUpClass.__func__)
 setUp=qt.SessionTests.setUp
 tearDown=qt.SessionTests.tearDown
 chart=qt.SessionTests.chart
 page=qt.SessionTests.page
 def test_choose_remember_room_switch_device_refresh_and_launch(self):
  p=self.page();p.select_mode('coop');p.controls['coop_diff'].setCurrentText('HARD')
  p.controls['coop_pick'].setCurrentText(DIRECT_CONFIRM_LABEL)
  self.assertEqual(self.b.save_perform_options.call_args.args[0]['coop_pick'],DIRECT_CONFIRM_LABEL)
  p.controls['room'].setCurrentText('自由房间');p.refresh()
  self.s.device.device.serial='another-emulator';p.refresh()
  p.select_mode('single');p.select_mode('coop');p.refresh()
  self.assertEqual(p.controls['coop_pick'].currentText(),DIRECT_CONFIRM_LABEL)
  self.s.chart=None;p.refresh();p.start_run()
  options=self.b.start_perform.call_args.args[1]
  self.assertEqual(options['coop_pick'],DIRECT_CONFIRM_LABEL)
  with tempfile.TemporaryDirectory() as tmp:
   host=Host(tmp);host.selected_chart=None;host._launch=Mock();host.start_perform('coop',options)
   self.assertEqual(host._launch.call_args.args[4]['pick'],'直接点确定')
 def test_old_saved_direct_label_is_displayed_and_delivered(self):
  self.s.options.update(mode='coop',coop_diff='HARD',coop_pick='直接点确定')
  p=self.page();p.refresh();p.start_run()
  self.assertEqual(p.controls['coop_pick'].currentText(),DIRECT_CONFIRM_LABEL)
  self.assertEqual(self.b.start_perform.call_args.args[1]['coop_pick'],DIRECT_CONFIRM_LABEL)
 def test_explicit_chart_vote_not_rewritten(self):
  self.s.options.update(mode='coop',coop_diff='HARD',coop_pick='当前谱面')
  p=self.page();p.refresh()
  self.assertEqual(p.controls['coop_pick'].currentText(),'当前谱面')
  with tempfile.TemporaryDirectory() as tmp:
   host=Host(tmp);host._launch=Mock();host.start_perform('coop',dict(coop_diff='HARD',coop_pick='当前谱面'))
   self.assertEqual(host._launch.call_args.args[4]['pick'],'指定歌曲')
if __name__=='__main__':unittest.main()
