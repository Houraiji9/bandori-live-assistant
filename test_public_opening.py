"""Byte-level DETECT regression checks without any device I/O."""
import unittest
from types import SimpleNamespace

import av
import numpy as np

from public_opening import decoded_plane, detect_lane


class OpeningTests(unittest.TestCase):
    def setUp(self):
        self.o = SimpleNamespace(detect_y=.795, center=.5, gap=.11, sensitivity=.5)
        self.plane = np.full((720, 1280), 220, dtype=np.uint8)

    def test_thresholds_are_strict_and_each_lane_is_counted_separately(self):
        self.plane[565:572, 213:227] = 221
        self.plane[565:572, 1053:1067] = 221
        self.assertIsNone(detect_lane(self.plane, self.o))
        self.plane[572, 1053] = 221
        self.assertEqual(detect_lane(self.plane, self.o), (6, 99, 196))

    def test_full_screen_and_cropped_plane_refer_to_the_same_pixels(self):
        self.plane[565:579, 773:787] = 221
        hit = detect_lane(self.plane, self.o)
        self.assertEqual(hit, (4, 196, 196))
        self.assertEqual(detect_lane(self.plane[500:612,160:1120], self.o,
                                   reference_size=(1280,720), origin=(160,500)), hit)
        with self.assertRaisesRegex(ValueError, '超出'):
            detect_lane(self.plane[500:612,400:1120], self.o,
                        reference_size=(1280,720), origin=(400,500))
        self.assertIsNone(detect_lane(self.plane[:13], self.o))

    def test_decoder_stride_rotation_and_format(self):
        for w,h in ((66,32), (32,66)):
            f = av.VideoFrame(w,h,'yuv420p')
            stride = f.planes[0].line_size
            raw = np.full((h,stride), 255,np.uint8)
            raw[:,:w] = 10
            raw[1,2] = 221
            f.planes[0].update(raw.tobytes())
            plane = decoded_plane(f)
            self.assertEqual(plane.shape, (min(w,h),max(w,h)))
            self.assertEqual(int(plane.max()), 221)
            self.assertEqual(plane[1,2] if w>=h else plane[2,h-2], 221)
        with self.assertRaisesRegex(ValueError, '八位'):
            decoded_plane(av.VideoFrame(64,32,'yuv420p10le'))
