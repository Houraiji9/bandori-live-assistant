import unittest
from unittest.mock import Mock

from device import DeviceError
from minitouch_backend import MinitouchBackend, TouchCalibration, surface_rotation, derive_calibration


class MinitouchTests(unittest.TestCase):
    def setUp(self):
        self.owner = Mock()
        self.owner._size = (1280, 720)
        self.calibration = TouchCalibration((1280, 720), 1, (0, 1, 0, -1, 0, 1), True)
        self.backend = MinitouchBackend(self.owner, 'unused', self.calibration)
        self.backend.rotation = 1
        self.backend.capabilities = {'contacts': 10, 'max_x': 1000, 'max_y': 2000, 'pressure': 100}
        self.backend.socket = Mock()

    def test_mapped_multitouch_and_batched_commit(self):
        self.backend.touch(0, 0, .25, .5)
        self.backend.touch(0, 1, .75, .5)
        self.backend.commit()
        self.backend.socket.sendall.assert_called_once_with(b'd 0 500 1500 50\nd 1 500 500 50\nc\n')
        self.backend.release()
        self.assertEqual(self.backend.socket.sendall.call_args.args, (b'r\n',))

    def test_same_finger_events_get_commit_boundaries(self):
        self.backend.touch(0, 0, .5, .5)
        self.backend.touch(1, 0, .5, .5)
        self.backend.commit()
        self.backend.socket.sendall.assert_called_once_with(b'd 0 500 1000 50\nc\nu 0\nc\n')

    def test_unknown_or_changed_mapping_sends_nothing(self):
        for calibration in (None, TouchCalibration((1280, 720), 1, (1, 0, 0, 0, 1, 0), False),
                            TouchCalibration((720, 1280), 1, (1, 0, 0, 0, 1, 0), True)):
            self.backend.calibration = calibration
            with self.assertRaises(DeviceError):
                self.backend.touch(0, 0, .5, .5)
        self.backend.socket.sendall.assert_not_called()

    def test_readonly_session_release_never_sends_reset(self):
        self.backend.release()
        self.backend.release()
        self.backend.socket.sendall.assert_not_called()

    def test_rotation_must_be_unambiguous(self):
        adb = Mock(return_value=b'SurfaceOrientation: 1\n')
        self.assertEqual(surface_rotation(adb), 1)
        adb.return_value = b'SurfaceOrientation: 1\nSurfaceOrientation: 2'
        with self.assertRaises(DeviceError):
            surface_rotation(adb)

    def test_derive_from_complete_inputreader_and_reject_custom_affine(self):
        dump = '''Touch Input Mapper (mode - DIRECT):
 OrientationAware: true
 Raw Touch Axes:
   X: min=0, max=720
   Y: min=0, max=1280
 Affine Transformation:
   X scale: 1.000
   X ymix: 0.000
   X offset: 0.000
   Y xmix: 0.000
   Y scale: 1.000
   Y offset: 0.000
 Viewport INTERNAL: displayId=0, orientation=1, logicalFrame=[0, 0, 1280, 720], physicalFrame=[0, 0, 1280, 720]
 RawSurfaceWidth: 720px
 RawSurfaceHeight: 1280px
 SurfaceOrientation: 1
 Translation and Scaling Factors:
   XTranslate: 0.000
   YTranslate: 0.000
   XScale: 0.999
   YScale: 0.999
'''
        caps = {'max_x': 720, 'max_y': 1280, 'surface_rotation': 1}
        mapping = derive_calibration(dump, caps, (1280, 720))
        self.assertEqual(mapping.matrix, (0, -1, 1, 1, 0, 0))
        self.assertEqual(mapping.map(0, 0), (1, 0))
        self.assertEqual(mapping.map(1, 1), (0, 1))
        for invalid in (dump+dump, dump.replace('X ymix: 0.000', 'X ymix: 0.100'),
                        dump.replace('XScale: 0.999', 'XScale: 0.400')):
            with self.assertRaises(DeviceError):
                derive_calibration(invalid, caps, (1280, 720))


if __name__ == '__main__':
    unittest.main()
