"""Match complete title lettering on the regional cooperative preparation footer.

AutoBangDream's SongMatcher compares grayscale templates using normalized
correlation and separates the best two identities. Here the footer contains
only title and Lv, so match the entire title width and let the caller check Lv.
"""
import hashlib
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import cv2
import numpy as np
from PIL import Image, PngImagePlugin


def _letters(crop):
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
    if not gray.size or np.median(gray) < 190:
        return None
    ink = gray < 150
    rows = np.flatnonzero(ink.sum(axis=1) >= 2)
    bands = [b for b in np.split(rows, np.flatnonzero(np.diff(rows) > 2) + 1)
             if len(b) and b[-1] - b[0] >= 7]
    if len(bands) != 1:
        return None
    top, bottom = int(bands[0][0]), int(bands[0][-1]) + 1
    cols = np.flatnonzero(ink[top:bottom].any(axis=0))
    if (len(cols) < 4 or cols[0] < 2 or cols[0] > 28 or cols[-1] >= gray.shape[1] - 3
            or bottom - top > 33):
        return None
    return gray[top:bottom, cols[0]:cols[-1]+1].copy()


def _filename(title):
    return hashlib.sha256(title.encode('utf8')).hexdigest() + '.png'


class CoopTitleTemplates:
    def __init__(self, seed_dir, user_dir=None):
        self.user_dir = Path(user_dir) if user_dir else None
        self.by_title = {}
        for folder in (Path(seed_dir) if seed_dir is not None else None, self.user_dir):
            if folder is None:
                continue
            for path in folder.glob('*.png'):
                try:
                    with Image.open(path) as image:
                        key = image.info.get('bandori_title_key')
                        if (not isinstance(key, str) or not 1 <= len(key) <= 256
                                or path.name != _filename(key)
                                or not (4 <= image.width <= 462 and 8 <= image.height <= 33)):
                            continue
                        self.by_title.setdefault(key, np.array(image.convert('L')))
                except (OSError, ValueError):
                    continue

    def match(self, title_crop):
        if not self.by_title:
            return None
        line = _letters(title_crop)
        if line is None:
            return None
        height, width = line.shape
        best, second, best_key = -1., -1., None
        for key, ref in self.by_title.items():
            h, w = ref.shape
            if abs(w - width) > 2 or abs(h - height) > 1:
                continue
            probe = line if ref.shape == line.shape else cv2.resize(line, (w,h), interpolation=cv2.INTER_AREA)
            score = float(cv2.matchTemplate(probe, ref, cv2.TM_CCOEFF_NORMED)[0,0])
            if score > best:
                best, second, best_key = score, best, key
            else:
                second = max(second, score)
        if best >= .965 and (best - second >= .055 if second >= 0. else best >= .975):
            return best_key, best
        return None

    def remember(self, title_crop, normalized_title, *, overwrite=False):
        if (not normalized_title or len(normalized_title) > 256
                or (not overwrite and normalized_title in self.by_title)):
            return False
        line = _letters(title_crop)
        if line is None:
            return False
        if self.user_dir is None:
            self.by_title[normalized_title] = line
            return True
        temp = None
        try:
            self.user_dir.mkdir(parents=True, exist_ok=True)
            meta = PngImagePlugin.PngInfo()
            meta.add_itxt('bandori_title_key', normalized_title)
            with NamedTemporaryFile(dir=self.user_dir, suffix='.tmp', delete=False) as f:
                temp = Path(f.name)
                Image.fromarray(line).save(f, format='PNG', pnginfo=meta)
            os.replace(temp, self.user_dir / _filename(normalized_title))
            self.by_title[normalized_title] = line
            return True
        except (OSError, UnicodeEncodeError, ValueError):
            return False
        finally:
            if temp is not None:
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    pass
