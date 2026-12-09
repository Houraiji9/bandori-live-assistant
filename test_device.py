"""Offline transport tests. Never calls a real adb or connects to a device."""
import io
import os
from pathlib import Path
import struct
import tempfile
import time
import threading
import json
import hashlib
import unittest
from unittest.mock import patch, Mock

from PIL import Image
import device


class FakeSocket:
    def __init__(self):
        self.sent = []
        self.closed = False
        self.fail = False

    def sendall(self, data):
        if self.fail:
            raise OSError('transport disconnected')
        self.sent.append(data)

    def shutdown(self, mode):
        pass

    def close(self):
        self.closed = True

    def recv(self, count):
        return b'\x00'

    def settimeout(self, timeout):
        pass

    def setsockopt(self, *args):
        pass


def png(size):
    image = Image.new('RGB', size)
    image.putpixel((0, 0), (255, 0, 0))
    output = io.BytesIO()
    image.save(output, format='PNG')
    return output.getvalue()


def messages(sock):
    raw = b''.join(sock.sent)
    return [struct.unpack('>BBQiiHHHII', raw[i:i+32])
            for i in range(0, len(raw), 32)]


class DeviceTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        root = Path(self.root.name)
        (root / 'adb').mkdir()
        (root / 'adb' / 'adb.exe').touch()
        (root / 'scrcpy-server-v3.3.1').touch()
        self.device = device.Device(root, 'offline-test', phone=True)
        self.sock = FakeSocket()
        self.device._sock = self.sock
        self.device._size = (1200, 600)
        self.adb = patch.object(self.device, '_adb', return_value=b'')
        self.adb.start()

    def tearDown(self):
        self.device.close()
        self.adb.stop()
        self.root.cleanup()

    def test_multi_finger_batch_and_close_release(self):
        self.device.touch('down', 0, 0.1, 0.8)
        self.device.touch('down', 1, 0.9, 0.8)
        self.assertEqual(self.sock.sent, [])
        self.device.commit()
        self.assertEqual(len(self.sock.sent), 1)
        self.assertEqual([m[2] for m in messages(self.sock)], [0, 1])
        self.device.touch('move', 0, 0.2, 0.8)
        self.device.commit()
        self.device.touch('down', 2, 0.5, 0.5)  # uncommitted: must be dropped
        self.device.close()
        msg = messages(self.sock)
        self.assertEqual([m[1] for m in msg], [0, 0, 2, 1, 1])
        self.assertTrue(self.sock.closed)
        self.assertEqual(self.device._active, {})

    def test_public_release_is_idempotent_and_keeps_connection(self):
        self.device.touch('down', 0, 0.5, 0.5)
        self.device.commit()
        self.device.release()
        self.device.release()
        self.assertIs(self.device._sock, self.sock)
        self.assertEqual([m[1] for m in messages(self.sock)], [0, 1])
        self.device.tap(0.2, 0.2)
        self.assertEqual([m[1] for m in messages(self.sock)], [0, 1, 0, 1])

    def test_portrait_frame_matches_touch_inverse(self):
        self.device._adb.return_value = png((3, 5))
        result = self.device.frame()
        self.assertEqual(result.size, (5, 3))
        self.assertEqual(result.mode, 'RGB')
        self.assertEqual(result.getpixel((4, 0)), (255, 0, 0))
        self.device.tap(1, 0)
        down, up = messages(self.sock)
        self.assertEqual(down[3:7], (0, 0, 3, 5))
        self.assertEqual(up[1], 1)

    def test_manual_lanes_use_calibrated_points_and_leave_held_notes_down(self):
        lanes = [.17, .27, .37, .47, .57, .67, .77]
        self.device.touch('down', 2, .47, .8)
        self.device.commit()
        self.device.tap_lanes(lanes, .74, hold_seconds=0, cancelled=lambda: False)
        self.assertEqual(len(self.sock.sent), 3)
        sent = messages(self.sock)[1:]
        self.assertEqual([m[1] for m in sent], [0] * 7 + [1] * 7)
        self.assertEqual([m[3:5] for m in sent], [(round(x*1199), round(.74*599)) for x in lanes] * 2)
        self.assertEqual([m[2] for m in sent[:7]], [m[2] for m in sent[7:]])
        self.assertNotIn(2, [m[2] for m in sent])
        self.assertEqual(self.device._active, {2: (.47, .8)})

    def test_manual_lanes_wait_for_player_batch_and_split_across_free_contacts(self):
        for finger in range(8):
            self.device.touch('down', finger, .3, .8)
        waiting = threading.Event()
        def current():
            waiting.set()
            return False
        thread = threading.Thread(target=self.device.tap_lanes,
            args=([.2, .3, .4, .5, .6, .7, .8], .8), kwargs=dict(hold_seconds=0, cancelled=current))
        thread.start()
        try:
            self.assertTrue(waiting.wait(1))
            self.assertEqual(self.sock.sent, [])
            self.device.commit()
            thread.join(1)
            self.assertFalse(thread.is_alive())
            self.assertEqual([len(packet)//32 for packet in self.sock.sent], [8,2,2,2,2,2,2,1,1])
            self.assertEqual(set(self.device._active), set(range(8)))
        finally:
            thread.join(1)

    def test_rotation_releases_old_coordinates(self):
        self.device.touch('down', 0, 1, 1)
        self.device.commit()
        self.device._adb.return_value = png((600, 1200))
        self.device.frame()
        self.assertEqual(messages(self.sock)[1][3:7], (1199, 599, 1200, 600))
        self.assertEqual(self.device._planned, {})

    def test_invalid_and_duplicate_events(self):
        for coords in ((float('nan'), 0), (2, 0), (-0.1, 0), (0, float('inf'))):
            with self.assertRaises(ValueError):
                self.device.tap(*coords)
        for finger in (-1, 10, True):
            with self.assertRaises(ValueError):
                self.device.touch('down', finger, 0, 0)
        with self.assertRaises(ValueError):
            self.device.touch('up', 0, 0, 0)
        self.device.touch('down', 0, 0, 0)
        with self.assertRaises(ValueError):
            self.device.touch('down', 0, 0, 0)

    def test_send_failure_closes_session(self):
        self.device.touch('down', 0, 0, 0)
        self.sock.fail = True
        with self.assertRaises(device.DeviceError):
            self.device.commit()
        self.assertTrue(self.sock.closed)
        self.assertIsNone(self.device._sock)
        with self.assertRaises(device.DeviceError):
            self.device.commit()

    def test_all_ten_fingers(self):
        for i in range(10):
            self.device.touch('down', i, i / 10, 0.5)
        self.device.commit()
        with self.assertRaises(device.DeviceError):
            self.device.tap(0.1, 0.1)
        self.assertEqual(len(messages(self.sock)), 10)

    def test_open_handshake_and_owned_cleanup(self):
        self.device.close()
        self.device._adb.side_effect = [b'device\n', png((20, 10)), b'', b'42424\n']
        process = Mock()
        process.poll.return_value = None
        process.wait.return_value = 0
        with patch.object(device.subprocess, 'Popen', return_value=process) as popen, \
             patch.object(device.importlib.util, 'find_spec', return_value=None), \
             patch.object(device.socket, 'create_connection', return_value=self.sock):
            self.assertIs(self.device.open(), self.device)
            command = popen.call_args[0][0]
            self.assertIn('video=false', command)
            self.assertIn('power_on=false', command)
            self.assertIn('clipboard_autosync=false', command)
        self.device._adb.side_effect = None
        self.device.close()
        calls = [c.args for c in self.device._adb.call_args_list]
        self.assertIn(('forward', '--remove', 'tcp:42424'), calls)
        self.assertFalse(any('kill-server' in c for c in calls))

    def test_failed_start_removes_owned_forward(self):
        self.device.close()
        self.device._adb.side_effect = [b'device', png((20, 10)), b'', b'42425', b'', b'']
        process = Mock()
        process.poll.return_value = 1
        with patch.object(device.subprocess, 'Popen', return_value=process):
            with self.assertRaises(device.DeviceError):
                self.device.open()
        self.assertIsNone(self.device._port)
        self.assertIsNone(self.device._process)

    def test_scan_only_authorized_and_mumu_owned_ports(self):
        from adb_lifecycle import PrivateAdb
        private = PrivateAdb()
        private.port = 49152
        private.process = Mock()
        private.process.poll.return_value = None
        def run(command, timeout=8):
            if command[-1] == 'devices':
                return b'List of devices attached\nUSB123\tdevice\nno\tunauthorized\noff\toffline\n127.0.0.1:16384\tdevice\n'
            self.assertEqual(command[-2:], ['connect', '127.0.0.1:16384'])
            if os.name == 'nt':
                self.assertEqual(command[1:-2], ['-H', '127.0.0.1', '-P', '49152'])
            return b'connected'
        with patch.object(device, '_run', side_effect=run), \
             patch('adb_lifecycle.private', private), \
             patch.dict(os.environ, {'ADB_SERVER_SOCKET': '', 'ANDROID_ADB_SERVER_PORT': '',
                                     'ANDROID_ADB_SERVER_ADDRESS': ''}), \
             patch.object(device, '_mumu_ports', return_value=[16384]):
            self.assertEqual(device.Device.scan(self.root.name),
                             ['USB123', '127.0.0.1:16384'])

    def test_bad_png_never_returns_stale_frame(self):
        self.device._adb.return_value = b'bad image'
        with self.assertRaises(device.DeviceError):
            self.device.frame()

    def test_fast_png_fallback_and_timestamp(self):
        self.device._adb.return_value = png((20, 10))
        before = time.perf_counter()
        self.assertEqual(self.device.frame_fast().size, (20, 10))
        self.assertGreaterEqual(self.device.frame_time, before)

    def test_public_opening_reads_matching_video_generation_without_rgb_fallback(self):
        import av
        with self.assertRaisesRegex(device.DeviceError, 'H.264'):
            self.device.check_public_opening_stream()
        self.device._adb.assert_not_called()
        self.device._av = av
        decoded = av.VideoFrame(66, 32, 'yuv420p')
        storage = bytearray(decoded.planes[0].buffer_size)
        storage[decoded.planes[0].line_size+12] = 221
        decoded.planes[0].update(storage)
        self.device._latest_decoded = decoded
        self.device._latest = Image.new('RGB', (66, 32), 'white')
        self.device._latest_time = 456.75
        self.device._sequence = 2
        raw = self.device.public_opening_plane()
        self.assertEqual((raw.shape, int(raw[0,0]), int(raw[1,12])), ((32,66),0,221))
        self.assertEqual(self.device.frame_time, 456.75)
        with self.assertRaisesRegex(device.DeviceError, '超时'):
            self.device.public_opening_plane(timeout=.001)

    def test_frame_capture_and_age_use_same_precise_clock(self):
        self.device._adb.return_value = png((20, 10))
        with patch.object(device.time, 'perf_counter', return_value=123.456789), \
             patch.object(device.time, 'monotonic', side_effect=AssertionError('coarse clock used')):
            self.device.frame()
            self.assertEqual(self.device.frame_time, 123.456789)
            self.device._latest = Image.new('RGB', (20, 10))
            self.device._latest_time = 123.456
            stats = self.device.frame_stats()
            self.assertAlmostEqual(stats['frame_age_ms'], .789, places=5)

    def test_video_decoding_rotation_freshness_and_timeout(self):
        codec = Mock()
        codec.parse.return_value = [object()]
        decoded = Mock()
        decoded.to_image.return_value = Image.new('RGB', (10, 20))
        codec.decode.return_value = [decoded]
        av = Mock()
        av.CodecContext.create.return_value = codec
        self.device._av = av
        stream = io.BytesIO(struct.pack('>IIIQI', 0x68323634, 10, 20, 0, 4) + b'data')
        self.device._video = Mock()
        self.device._video.recv.side_effect = stream.read
        self.device._read_video()
        codec.parse.assert_not_called()
        self.assertEqual(self.device.frame_fast().size, (20, 10))
        self.assertEqual(self.device._size, (10, 20))
        with self.assertRaises(device.DeviceError):
            self.device.frame_fast(timeout=0.01)  # cannot serve the same frame twice
        self.device._video_error = None
        with self.assertRaisesRegex(device.DeviceError, '超时'):
            self.device.frame_fast(timeout=0.01)

    def test_partial_video_read_keeps_bytes_across_timeout(self):
        connection = Mock()
        connection.recv.side_effect = [b'12', device.socket.timeout(), b'34']
        self.assertEqual(device.Device._read_exact(connection, 4), b'1234')

    def test_vendor_requires_all_tools_and_rechecks_before_execution(self):
        vendor = Path(self.root.name) / 'vendor'
        vendor.mkdir()
        (vendor / 'adb').mkdir()
        names = ['adb/adb.exe', 'adb/AdbWinApi.dll', 'adb/AdbWinUsbApi.dll', 'scrcpy-server-v3.3.1']
        files = {}
        for name in names:
            data = name.encode()
            (vendor/name).write_bytes(data)
            files[name] = hashlib.sha256(data).hexdigest()
        with self.assertRaises(device.DeviceError):
            device._assets(vendor)
        (vendor/'来源与SHA256.json').write_text(json.dumps({'files': files}), encoding='utf-8')
        verified = device.Device(vendor, 'offline-test')
        self.assertEqual(verified.resource_verification, 'verified-vendor')
        for name in names:
            previous = (vendor/name).read_bytes()
            (vendor/name).write_bytes(b'tampered')
            with patch.object(device, '_run') as run:
                with self.assertRaises(device.DeviceError):
                    verified._adb('get-state')
                run.assert_not_called()
                with self.assertRaises(device.DeviceError):
                    device.Device.scan(vendor)
                run.assert_not_called()
            (vendor/name).write_bytes(previous)
        verified.close()

    def test_scrcpy_failure_log_never_exposes_raw_content(self):
        raw = 'SecurityException token=private-token https://private.example/path?secret=123 C:/private/file'
        message = device._scrcpy_failure(raw)
        self.assertIn('权限', message)
        for secret in ('private-token', 'private.example', '/private', 'secret=123'):
            self.assertNotIn(secret, message)

    def test_direct_packet_configuration_needs_no_following_frame(self):
        codec = Mock()
        decoded = Mock()
        decoded.to_image.return_value = Image.new('RGB', (20, 10))
        codec.decode.return_value = [decoded]
        av = Mock()
        av.CodecContext.create.return_value = codec
        self.device._av = av
        stream = io.BytesIO(struct.pack('>III', 0x68323634, 20, 10) +
            struct.pack('>QI', 1 << 63, 3) + b'SPS' +
            struct.pack('>QI', (1 << 62) | 123, 3) + b'IDR')
        self.device._video = Mock()
        self.device._video.recv.side_effect = stream.read
        with patch.object(device.time, 'perf_counter', return_value=123.456789), \
             patch.object(device.time, 'monotonic', side_effect=AssertionError('coarse decode clock')):
            self.device._read_video()
            av.Packet.assert_called_once_with(b'SPSIDR')
            codec.parse.assert_not_called()
            self.assertEqual(self.device.frame_fast().size, (20, 10))
            self.assertEqual(self.device.frame_time, 123.456789)
            stats = self.device.frame_stats()
            self.assertEqual(stats['decoder'], 'direct-av.Packet')
            self.assertEqual(stats['packet_received'], 123.456789)
            self.assertEqual(stats['decoded'], 123.456789)
            self.assertEqual(stats['frame_age_ms'], 0)

    def test_foreground_guard_reads_only_background_and_latches_loss(self):
        stopped = threading.Event()
        query_threads = []
        def query():
            query_threads.append(threading.current_thread().name)
            return 'other.app'
        with patch('game_control.GameControl.current_foreground', side_effect=query):
            self.device.start_foreground_guard('com.bilibili.star.bili', stopped)
            self.assertFalse(self.device.wait_foreground_guard(1))
            self.assertTrue(stopped.is_set())
            self.assertFalse(self.device.foreground_ok())
            self.assertTrue(all(name == 'bandori-foreground' for name in query_threads))
        self.device.stop_foreground_guard()


if __name__ == '__main__':
    unittest.main()
