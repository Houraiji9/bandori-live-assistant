"""All native calls mocked. Never loads SDK or connects to a MuMu instance."""
import tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from device import Device,DeviceError
from mumu_touch_backend import MuMuTouchBackend,verified_sdk

class FakeAPI:
 def __init__(self):self.calls=[];self.fail_down=False;self.fail_up=False
 def connect(self,*args):self.calls.append(('connect',args));return 17
 def display(self,*args):self.calls.append(('display',args));return 3
 def disconnect(self,*args):self.calls.append(('disconnect',args))
 def down(self,*args):self.calls.append(('down',args));return 5 if self.fail_down else 0
 def up(self,*args):self.calls.append(('up',args));return 5 if self.fail_up else 0
class BackendTests(unittest.TestCase):
 def make(self):
  api=FakeAPI();backend=MuMuTouchBackend('unused',2,'test.package',(1280,720),api=api);backend.open();return backend,api
 def test_multitouch_move_and_up_preserve_independent_contacts(self):
  b,a=self.make();b.touch(0,0,.1,.2);b.touch(0,1,.9,.2)
  self.assertEqual(len(a.calls),2);b.commit();b.touch(2,0,.2,.3);b.touch(1,1,.9,.2);b.commit()
  events=[c for c in a.calls if c[0] in ('down','up')]
  self.assertEqual([v[1][2] for v in events],[1,2,1,2]);self.assertEqual([v[0] for v in events],['down','down','down','up'])
  self.assertEqual(set(b.active),{0});self.assertFalse(b.capabilities['atomic_commit']);b.close()
 def test_lifecycle_uncommitted_release_and_repeated_close(self):
  b,a=self.make();b.touch(0,0,.1,.2)
  with self.assertRaises(ValueError):b.touch(0,0,.2,.3)
  self.assertTrue(b.release());self.assertFalse(any(c[0]=='up' for c in a.calls))
  with self.assertRaises(ValueError):b.touch(2,0,.2,.3)
  b.close();b.close();self.assertEqual(sum(c[0]=='disconnect' for c in a.calls),1)
 def test_partial_failure_releases_maybe_delivered_contact_and_stops(self):
  b,a=self.make();a.fail_down=True;b.touch(0,2,.5,.5)
  with self.assertRaises(DeviceError):b.commit()
  self.assertTrue(any(c[0]=='up' and c[1][2]==3 for c in a.calls));self.assertTrue(b.failed)
  with self.assertRaises(DeviceError):b.touch(0,0,.2,.3)
  b.close()
 def test_failed_release_bounded_and_reported(self):
  b,a=self.make();b.touch(0,0,.1,.2);b.commit();a.fail_up=True
  self.assertFalse(b.close());self.assertEqual(b.unreleased_contacts,(0,));self.assertEqual(sum(c[0]=='up' for c in a.calls),2)
 def test_unknown_installed_library_rejected_before_loading(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'nx_main/sdk/external_renderer_ipc.dll';p.parent.mkdir(parents=True);p.write_bytes(b'untrusted')
   with patch('mumu_touch_backend.ctypes.CDLL') as load:
    with self.assertRaises(DeviceError):verified_sdk(d)
   load.assert_not_called()

class DeviceIntegrationTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();root=Path(self.temp.name);(root/'adb').mkdir();(root/'adb/adb.exe').touch();(root/'scrcpy-server-v3.3.1').touch()
  self.device=Device(root,'offline-sdk',phone=False)
  self.device._sock=type('Socket',(),{'sendall':lambda *a:None,'shutdown':lambda *a:None,'close':lambda *a:None})()
  self.device._size=(1280,720);self.device._latest=Image.new('RGB',(1280,720));self.device._latest_time=time.perf_counter()
 def tearDown(self):self.device.close();self.temp.cleanup()
 def test_explicit_selection_dispatch_and_safe_switch(self):
  api=FakeAPI();b=MuMuTouchBackend('unused',0,'test.package',(1280,720),api=api)
  with patch('mumu_touch_backend.MuMuTouchBackend',return_value=b):self.assertTrue(self.device.enable_mumu_sdk('unused',0,'test.package'))
  self.assertEqual(self.device.touch_backend,'mumu_sdk');self.device.touch('down',0,.5,.5);self.device.commit();self.device.touch('move',0,.6,.6);self.device.commit()
  self.device.disable_minitouch();self.assertEqual(self.device.touch_backend,'scrcpy');self.assertIsNone(self.device._mumu_sdk)
  self.assertEqual([c[0] for c in api.calls if c[0] in ('down','up')],['down','down','up'])
 def test_setup_failure_falls_back_before_input_and_no_frame_refuses(self):
  with patch('mumu_touch_backend.MuMuTouchBackend',side_effect=DeviceError('unsupported')):
   self.assertFalse(self.device.use_mumu_sdk('unused',0,'test.package'))
  self.assertEqual(self.device.touch_backend,'scrcpy')
  self.device._latest=None
  with self.assertRaises(DeviceError):self.device.use_mumu_sdk('unused',0,'test.package')
if __name__=='__main__':unittest.main()
