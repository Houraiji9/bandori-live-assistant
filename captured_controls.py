"""Fixed CN emulator controls. A layout or label change falls through to OCR."""
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image


@lru_cache(maxsize=16)
def _reference(name):
    try:
        with Image.open(Path(__file__).parent / 'presets' / 'cn' / name) as source:
            pixels = np.array(source)
    except OSError:
        return None
    return pixels, cv2.blur(pixels, (3, 3))


def matches_capture(pixels, name, x, y):
    ref = _reference(name)
    if ref is None:
        return False
    raw, smoothed = ref
    height, width = raw.shape[:2]
    crop = pixels[y:y+height, x:x+width]
    if crop.shape != raw.shape or cv2.norm(crop, raw, cv2.NORM_L1) > 4 * raw.size:
        return False
    # The local maximum rejects a changed price digit even on a large white panel.
    return cv2.norm(cv2.blur(crop, (3, 3)), smoothed, cv2.NORM_INF) <= 30
