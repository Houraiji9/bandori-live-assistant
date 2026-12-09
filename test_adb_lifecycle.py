"""Device-free ADB ownership checks."""
import os
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch
from adb_lifecycle import OwnedAdb, PrivateAdb, shared_alias_boot_id


class AdbExitTests(unittest.TestCase):
    def setUp(self):
        self.owner = OwnedAdb()
        self.owner.owner = (100, '1', 'app-adb.exe')
        self.connection = MagicMock()
        self.connection.__enter__.return_value = self.connection
        self.connection.getsockname.return_value = ('127.0.0.1', 60000)
        self.info = dict(pid=100, created='1', path='app-adb.exe', peers=[60000])

    def run_close(self, empty=True, **info):
        with patch('adb_lifecycle._devices_empty', return_value=empty), \
             patch('adb_lifecycle.socket.create_connection', return_value=self.connection), \
             patch('adb_lifecycle._snapshot', return_value=dict(self.info, **info)):
            return self.owner.close_if_idle()

    def test_owned_idle_server_receives_quit_on_the_verified_socket(self):
        self.assertTrue(self.run_close())
        self.connection.sendall.assert_called_once_with(b'0009host:kill')
        self.assertFalse(self.run_close())

    def test_external_clients_devices_replaced_process_or_missing_owner_are_preserved(self):
        for situation in (dict(empty=False),dict(peers=[60000,60555]),dict(peers=[]),
                          dict(pid=102),dict(created='2'),dict(path='other.exe')):
            with self.subTest(situation=situation):
                self.assertFalse(self.run_close(**situation))
                self.connection.sendall.assert_not_called()
        self.owner.owner = None
        self.assertFalse(self.run_close())

    @unittest.skipUnless(os.name=='nt','Windows process ownership')
    def test_shared_server_not_claimed_on_banner_or_executable_name_alone(self):
        self.owner.owner = None
        adb = Path('adb.exe').resolve()
        with patch.dict(os.environ, {'ADB_SERVER_SOCKET':'','ANDROID_ADB_SERVER_PORT':'','ANDROID_ADB_SERVER_ADDRESS':''}), \
             patch('adb_lifecycle._snapshot',return_value=dict(self.info, parent=123, path=str(adb))) as snapshot:
            self.owner.observe(adb,123,b'')
            snapshot.assert_not_called()
            self.owner.observe(adb,321,b'daemon started successfully')
            self.owner.observe(adb.parent/'other'/'adb.exe',123,b'daemon started successfully')
            self.assertIsNone(self.owner.owner)
            self.owner.observe(adb,123,b'daemon started successfully')
            self.assertEqual(self.owner.owner,(100,'1',str(adb)))


@unittest.skipUnless(os.name == 'nt', 'Windows private ADB')
class PrivateAdbTests(unittest.TestCase):
    def test_legacy_alias_reads_existing_socket_without_a_cli_process(self):
        connection = MagicMock()
        connection.__enter__.return_value = connection
        boot_id = b'12345678-abcd-1234-abcd-123456789abc\n'
        connection.recv.side_effect = (b'OKAY', b'OKAY', boot_id, b'')
        with patch.dict(os.environ, {'ADB_SERVER_SOCKET': '', 'ANDROID_ADB_SERVER_PORT': '',
                                     'ANDROID_ADB_SERVER_ADDRESS': ''}), \
             patch('adb_lifecycle.socket.create_connection', return_value=connection) as connect, \
             patch('adb_lifecycle.subprocess.Popen') as launch:
            self.assertEqual(shared_alias_boot_id('adb.exe', 'emulator-5554'), boot_id)
        connect.assert_called_once_with(('127.0.0.1', 5037), timeout=1)
        launch.assert_not_called()
        self.assertEqual([call.args[0][4:] for call in connection.sendall.call_args_list],
                         [b'host:transport:emulator-5554', b'shell:cat /proc/sys/kernel/random/boot_id'])

    def test_private_client_uses_numeric_host_and_explicit_override_stays_shared(self):
        server = PrivateAdb()
        server.port = 49152
        server.process = MagicMock()
        server.process.poll.return_value = None
        with patch.dict(os.environ, {'ADB_SERVER_SOCKET': '', 'ANDROID_ADB_SERVER_PORT': '',
                                     'ANDROID_ADB_SERVER_ADDRESS': ''}):
            self.assertEqual(server.command('adb.exe', 'devices'),
                             ['adb.exe', '-H', '127.0.0.1', '-P', '49152', 'devices'])
            with patch.dict(os.environ, {'ADB_SERVER_SOCKET': 'tcp:remote:5037'}):
                self.assertEqual(server.command('adb.exe', 'devices'), ['adb.exe', 'devices'])

    def test_close_uses_owned_process_handle_without_probing_shared_transports(self):
        server = PrivateAdb()
        process = server.process = MagicMock()
        process.poll.return_value = None
        kernel = MagicMock()
        server.job = (kernel, 123)
        server.port = 49152
        with patch('adb_lifecycle.socket.create_connection') as connect:
            server.close()
            server.close()
        connect.assert_not_called()
        kernel.CloseHandle.assert_called_once_with(123)
        process.terminate.assert_called_once_with()
        process.wait.assert_called_once_with(timeout=3)
        self.assertIsNone(server.process)
        self.assertIsNone(server.port)

    def test_mumu_and_phone_commands_use_separate_endpoints(self):
        from device import Device
        from game_control import GameControl
        serial = '127.0.0.1:33333'
        with patch('device._assets', return_value=('adb.exe', None)), \
             patch('game_control._assets', return_value=('adb.exe', None)), \
             patch('game_control._verify_vendor'), \
             patch('game_control._run', return_value=b'ok') as run, \
             patch('adb_lifecycle.private.command', return_value=['private-adb']) as command:
            mumu = Device('.', serial)
            phone = Device('.', serial, phone=True)
            self.assertEqual(mumu.adb_command('shell'), ['private-adb'])
            self.assertEqual(phone.adb_command('shell'), ['adb.exe', 'shell'])
            game = GameControl('.', serial, mumu=True)
            self.assertEqual(game._adb('shell'), 'ok')
            run.assert_called_once_with(['private-adb'], 8)
            command.assert_called_with('adb.exe', '-s', serial, 'shell')
            run.reset_mock()
            GameControl('.', serial)._adb('shell')
            run.assert_called_once_with(['adb.exe', '-s', serial, 'shell'], 8)
            run.reset_mock()
            GameControl('.', '127.0.0.1:16384')._adb('shell')
            run.assert_called_once_with(['private-adb'], 8)

    def test_compatibility_scan_does_not_connect_mumu_to_shared_adb(self):
        from device import Device
        serial = '127.0.0.1:16384'
        with patch('device._assets', return_value=('adb.exe', None)), \
             patch('device._mumu_ports', return_value=[16384]) as ports, \
             patch('adb_lifecycle.private.command', side_effect=lambda adb, *args: ['private-adb', *args]), \
             patch('device._run', side_effect=[b'connected', b'127.0.0.1:16384 device\n',
                                              b'USB-1 device\n192.168.1.5:5555 device\n']) as run:
            self.assertEqual(Device.scan('.'), ['USB-1', '192.168.1.5:5555', serial])
            self.assertEqual([call.args[0] for call in run.call_args_list],
                             [['private-adb', 'connect', serial], ['private-adb', 'devices'],
                              ['adb.exe', 'devices']])
            ports.assert_called_once_with()

