"""Independent auto-reconnect regression; all Android/process/network boundaries mocked."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch
from PIL import Image
from test_ui_device import Host
from device import Device,DeviceError
from ui_backend import DesktopBackend
from game_control import PACKAGES

class EmulatorReconnectTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.h=Host(Path(self.temp.name));self.serial='127.0.0.1:16384';self.h.settings['serial']=self.serial
        owner=patch('device._mumu_ports',return_value=[16384])
        self.ports=owner.start();self.addCleanup(owner.stop)
        guest=patch('ui_device.emulator_installation_id',return_value='guest-one')
        self.identity=guest.start();self.addCleanup(guest.stop)
        self.transport=Mock(serial=self.serial,touch_backend='scrcpy',touch_backend_reason='compatibility')
        self.transport.frame.return_value=Image.new('RGB',(1280,720))
        self.game=Mock(package=PACKAGES['cn']);self.game.current_foreground.return_value=PACKAGES['cn']
        self.device_patch=patch('ui_device.Device',return_value=self.transport);self.make_device=self.device_patch.start();self.addCleanup(self.device_patch.stop)
        self.game_patch=patch('ui_device.GameControl',return_value=self.game);self.make_game=self.game_patch.start();self.addCleanup(self.game_patch.stop)
    def test_default_enabled_connects_and_persists_exact_serial(self):
        self.h.reconnect_saved_emulator()
        self.make_device.assert_called_once_with(self.h.transport_root,self.serial,False)
        self.transport.open.assert_called_once();self.transport.frame.assert_called_once();self.make_device.scan.assert_not_called()
        settings=json.loads((self.h.output_root/'settings.json').read_text(encoding='utf8'))
        self.assertEqual(settings['serial'],self.serial);self.assertEqual(settings['source'],'MuMu 模拟器')
        self.assertEqual(self.h._ui_device_state.device.serial,self.serial);self.assertTrue(self.h._ui_device_state.connected)
        self.game.launch.assert_not_called();self.transport.tap.assert_not_called()
    def test_disabled_phone_and_blank_or_nonstring_do_not_touch_device(self):
        variants=[dict(auto_connect_emulator=False),dict(source='安卓手机'),dict(serial=''),dict(serial='   '),dict(serial=None),dict(serial=123)]
        for values in variants:
            with self.subTest(values=values):
                self.h.settings={'source':'MuMu 模拟器','serial':self.serial,**values}
                self.assertFalse(self.h.reconnect_saved_emulator());self.make_device.assert_not_called();self.make_device.scan.assert_not_called()
    def test_illegal_or_nonlocal_saved_target_does_not_touch_device(self):
        for serial in ('USB-123','emulator-5554','192.168.1.2:5555','127.0.0.1:0','127.0.0.1:65536','127.0.0.1:bad','127.0.0.1:16384\x00'):
            with self.subTest(serial=serial):
                h=Host(Path(self.temp.name)/str(abs(hash(serial))));h.settings['serial']=serial
                self.make_device.reset_mock();self.make_game.reset_mock()
                try:h.reconnect_saved_emulator()
                except (ValueError,DeviceError):pass
                self.make_device.assert_not_called();self.make_game.assert_not_called()
    def test_nonstandard_and_reused_mumu_ports_never_open_saved_connection(self):
        self.h.settings['serial']='127.0.0.1:33333'
        self.assertFalse(self.h.reconnect_saved_emulator())
        self.h.settings.update(serial=self.serial,last_emulator_identity='old-guest')
        for mode in ({'automatic':True},{'remembered':True}):
            with self.assertRaisesRegex(ValueError,'实例已更换'):
                self.h.connect(self.serial,'MuMu 模拟器',**mode)
        self.make_device.assert_not_called()

    def test_other_emulator_owns_saved_port(self):
        self.ports.return_value=[]
        with self.assertRaisesRegex(DeviceError,'MuMu'):
            self.h.reconnect_saved_emulator()
        self.ports.assert_called_once_with(16384)
        self.make_device.assert_not_called()
        self.assertEqual(self.h.settings['serial'],self.serial)

    def test_manual_custom_mumu_port_is_owned_but_not_automatically_reconnected(self):
        from device import saved_emulator_serial
        serial = '127.0.0.1:33333'
        self.ports.return_value = [33333]
        self.transport.serial = serial
        self.h.connect(serial, 'MuMu 模拟器')
        self.ports.assert_called_once_with(33333)
        self.identity.assert_not_called()
        self.make_device.assert_called_once_with(self.h.transport_root, serial, False)
        self.make_game.assert_called_once_with(self.h.transport_root, serial, 'cn', mumu=True)
        settings = json.loads((self.h.output_root/'settings.json').read_text(encoding='utf8'))
        self.assertEqual(settings['serial'], serial)
        self.assertNotIn('last_emulator_identity', settings)
        self.assertEqual(saved_emulator_serial(settings), '')

    def test_manual_alias_resolves_to_guest_on_dedicated_mumu_port(self):
        from device import resolve_mumu_target
        guest=b'd6ab4bdd-5ad7-445f-9da2-87b1ecec2bd9'
        with patch('device._assets',return_value=('adb','server')),patch('device.Device.scan',return_value=['127.0.0.1:7555',self.serial]),patch('device._run',return_value=guest):
            self.assertEqual(resolve_mumu_target('root','emulator-5554'),self.serial)
        with patch('device._assets',return_value=('adb','server')),patch('device.Device.scan',return_value=[self.serial]),patch('device._run',side_effect=[guest,b'other']):
            with self.assertRaisesRegex(DeviceError,'无法唯一确认'):
                resolve_mumu_target('root','emulator-5554')

    def test_scan_only_lists_live_mumu_endpoints(self):
        with patch('device._assets',return_value=('adb','server')),patch('device._run',side_effect=[b'connected',b'127.0.0.1:16384 device\n127.0.0.1:5555 device\nemulator-5554 device\nUSB-1 device\n']):
            self.assertEqual(Device.scan('root',source='mumu'),[self.serial])

    def test_failure_keeps_saved_target_does_not_scan_or_choose_another(self):
        self.transport.open.side_effect=DeviceError('saved instance unavailable')
        with self.assertRaisesRegex(DeviceError,'unavailable'):self.h.reconnect_saved_emulator()
        self.make_device.scan.assert_not_called();self.make_device.assert_called_once_with(self.h.transport_root,self.serial,False)
        self.transport.close.assert_called_once();self.assertEqual(self.h.settings['serial'],self.serial)
        self.assertIsNone(self.h.device);self.assertIn(self.serial,self.h._ui_device_state.message);self.assertIn('失败',self.h._ui_device_state.message)
    def test_disable_then_reenable_is_persisted_and_reconnects_next_start(self):
        self.h.set_auto_connect_emulator(False);self.assertFalse(self.h.reconnect_saved_emulator());self.make_device.assert_not_called()
        self.h.set_auto_connect_emulator(True)
        self.assertTrue(json.loads((self.h.output_root/'settings.json').read_text(encoding='utf8'))['auto_connect_emulator'])
        self.h.reconnect_saved_emulator();self.transport.open.assert_called_once()
    def test_manual_phone_connection_preserves_saved_emulator_for_explicit_retry(self):
        from device import saved_emulator_serial
        self.h.connect('USB-test', '安卓手机')
        saved=json.loads((self.h.output_root/'settings.json').read_text(encoding='utf8'))
        self.assertEqual(saved['serial'],'USB-test')
        self.assertEqual(saved_emulator_serial(saved),self.serial)
        self.h.disconnect()
        self.make_device.reset_mock()
        self.assertFalse(self.h.reconnect_saved_emulator())
        self.make_device.assert_not_called()

    def test_start_invokes_reconnect_once_after_initial_model(self):
        host=Mock();host.settings={'song':789,'diff':'expert'}
        DesktopBackend.start(host)
        host.reconnect_saved_emulator.assert_called_once_with()
        names=[call[0] for call in host.mock_calls]
        self.assertGreater(names.index('reconnect_saved_emulator'),names.index('refresh_sessions'))
    def test_busy_existing_connection_and_closing_do_not_reconnect(self):
        for field,value in [('active',True),('device',Mock()),('_ui_device_closing',True)]:
            with self.subTest(field=field):
                before=getattr(self.h,field);setattr(self.h,field,value)
                self.assertFalse(self.h.reconnect_saved_emulator());self.make_device.assert_not_called();setattr(self.h,field,before)

class TransportLocalRegistrationTests(unittest.TestCase):
    def test_adb_restart_registers_exact_saved_local_target_before_state_query(self):
        from contextlib import ExitStack
        for serial,phone,should_register in [('127.0.0.1:16384',False,True),('localhost:16416',False,True),('emulator-5554',False,False),('USB-123',True,False),('192.168.1.2:5555',False,False)]:
            with self.subTest(serial=serial),ExitStack() as stack:
                stack.enter_context(patch('device._assets',return_value=('fake-adb','fake-server')))
                stack.enter_context(patch('device._verify_vendor'))
                calls=[]
                def run(args,timeout=8):
                    calls.append(args)
                    if args[1:]==['connect',serial]:return b'connected'
                    if args[-1]=='get-state':raise DeviceError('stop after registration and state query')
                    return b''
                stack.enter_context(patch('device._run',side_effect=run))
                candidate=Device(Path('fake-root'),serial,phone)
                candidate.close=Mock()
                with self.assertRaisesRegex(DeviceError,'stop after'):candidate.open()
                expected=[['fake-adb','connect',serial]] if should_register else []
                self.assertEqual(calls,expected+[['fake-adb','-s',serial,'get-state']])
                candidate.close.assert_called_once()

if __name__=='__main__':unittest.main()
