"""Read CN cooperative skill activations from the decoded HUD, without game input."""
import json
import math
import numbers
import threading
import time
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from songbook import DIFFICULTIES, bestdori_hit_nodes

DIRECT = ('看见技能发动横幅','看见技能返场横幅')


def _valid(starts):
    return (isinstance(starts, (list, tuple)) and len(starts) == 6
            and all(isinstance(t, (int,float)) and math.isfinite(t) and t >= 0 for t in starts)
            and all(b > a for a,b in zip(starts, starts[1:])))


def _starts(chart):
    starts = [n['time'] for n in bestdori_hit_nodes(chart) if n['skill']]
    return tuple(starts) if _valid(starts) else ()


class SkillSchedule:
    def __init__(self, book, song, difficulty, stop=None):
        is_int = isinstance(song, numbers.Integral) and not isinstance(song, bool)
        song_int = int(song) if is_int else None
        self.key = (song_int if song_int is not None else song, difficulty)
        self.starts = ()
        self.source = '无技能时刻表'
        self._done = threading.Event()
        if song_int is None or not 0 < song_int <= 99999999 or difficulty not in DIFFICULTIES:
            self._done.set()
            return
        song = song_int
        getter = getattr(book, 'official_chart_path', None)
        overlay = getattr(book, 'overlay', None)
        try:
            local = getter(song, difficulty) if callable(getter) else None
            if isinstance(local, (str,Path)) and Path(local).is_file():
                self.starts = _starts(json.loads(Path(local).read_bytes()))
                if self.starts:
                    self.source = '本地谱面'
                    self._done.set()
                    return
            if not isinstance(overlay, Path):
                self._done.set()
                return
            self.cache = overlay.parent/'缓存/协力技能时刻'/str(song)/(difficulty+'.json')
            if self.cache.is_file():
                data = json.loads(self.cache.read_bytes())
                if _valid(data):
                    self.starts = tuple(data)
                    self.source = '技能时刻缓存'
                    self._done.set()
                    return
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            pass
        if isinstance(overlay, Path):
            self.cache = overlay.parent/'缓存/协力技能时刻'/str(song)/(difficulty+'.json')
            threading.Thread(target=self._fetch, args=(stop,), daemon=True, name='coop-skill-chart').start()
        else:
            self._done.set()

    def wait_ready(self, timeout=1.2, stop=None):
        """Wait briefly for async Bestdori skill fetch to settle, honoring cancellation."""
        if self.starts or self._done.is_set() or timeout <= 0:
            return self.starts
        deadline = time.monotonic() + float(timeout)
        while not self._done.is_set():
            if stop is not None and stop.is_set():
                break
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            self._done.wait(min(0.05, rem))
        return self.starts

    def _fetch(self, stop):
        from updates import CHART_LIMIT, _fetch
        from product_updates import _atomic_json
        song, diff = self.key
        try:
            raw = _fetch('https://bestdori.com/api/charts/%d/%s.json' % (song,diff), CHART_LIMIT, stop)
            starts = _starts(json.loads(raw))
            if starts:
                self.source = 'Bestdori 谱面'
                self.starts = starts
                self.cache.parent.mkdir(parents=True, exist_ok=True)
                _atomic_json(self.cache, list(starts))
        except (ValueError, OSError, KeyError, IndexError, TypeError):
            return
        finally:
            self._done.set()


def _highpass(pixels):
    gray = pixels.astype(np.float32)
    return gray - cv2.GaussianBlur(gray, (0,0), 1.5)


@lru_cache(maxsize=2)
def _banner(name):
    with Image.open(Path(__file__).parent/'presets/cn/coop_skills'/(name+'.png')) as im:
        return _highpass(np.asarray(im.convert('L')))


def _part(image, content, rect, size):
    w,h = image.size
    l,t,r,b = content
    x1,y1,x2,y2 = rect
    box = (w*(l+(r-l)*x1/1280), h*(t+(b-t)*y1/720),
           w*(l+(r-l)*x2/1280), h*(t+(b-t)*y2/720))
    return image.resize(size, Image.Resampling.BICUBIC, box=box)


def skill_signals(image, content):
    if not isinstance(image, Image.Image):
        return None
    l,t,r,b = content
    if min(r-l,b-t) <= 0 or abs(image.width*(r-l)/(image.height*(b-t))-16/9) > .035:
        return None
    # A darkened interruption popup and a hidden gauge do not provide evidence.
    bar = np.asarray(_part(image, content, (20,20,470,110), (450,90)).convert('RGB'))
    if (np.mean(bar[7:11,10:445].min(axis=2)>=185) < .78
            or np.mean(bar[37:41,10:445].min(axis=2)>=185) < .78):
        return None
    # Challenge uses a single line; co-op can show a player's name above
    # the activation or encore. Restrict matching to the fixed central text.
    title = _part(image, content, (508,6*330/248,200+430/.75,54*330/248), (199,48))
    roi = _highpass(np.asarray(title.convert('L')))[:,44:145]
    scores = [cv2.minMaxLoc(cv2.matchTemplate(roi, _banner(name), cv2.TM_CCOEFF_NORMED))[1]
              for name in ('activation','encore')]
    banner = False
    if max(scores) >= .62 and abs(scores[0]-scores[1]) >= .075:
        banner = '发动' if scores[0] > scores[1] else '返场'

    def gold(patch):
        red,green,blue = np.moveaxis(patch.astype(np.int16), 2, 0)
        return np.mean((red>=128)&(green>=105)&(red-blue>=40)&(green-blue>=18)&(red>=green-5))

    glow = (gold(bar[1:6,34:425]) >= .55 and gold(bar[42:48,220:430]) >= .55
            and gold(bar[83:89,25:165]) >= .48)
    return banner, bool(glow)


class CoopSkillCounter:
    def __init__(self, schedule, content, log, on_feedback=None):
        self.schedule, self.content, self.log = schedule, content, log
        self.on_feedback = on_feedback
        self.samples = []
        self.next_sample = 0.
        self.reported = 0
        self.banner_count = 0
        self.finished = False

    def observe(self, image, seconds):
        if seconds < self.next_sample or self.reported == 6:
            return
        self.next_sample = seconds+.19
        signals = skill_signals(image, self.content)
        if signals is not None:
            self.samples.append((seconds,*signals))
        starts = self.schedule.starts
        if not starts and signals and signals[0]:
            count = self._separate_banners()
            if count > self.banner_count:
                self.banner_count = count
                detail = '协力技能 · 已实读 %d 次横幅，等待谱面时刻核对' % count
                self.log(detail)
                if callable(self.on_feedback):
                    self.on_feedback(detail)
        while starts and self.reported < 6 and seconds >= self._end(self.reported, starts):
            self.reported += 1
            slots = self._slots(starts, self.reported)
            slot = slots[-1]
            detail = '技能窗口 %d/6 · %s（谱面 %.2f 秒），已实读 %d 次横幅' % (
                self.reported,slot['status'],slot['start'],sum(s['status'] in DIRECT for s in slots))
            missing = [str(i) for i,s in enumerate(slots,1) if s['status']=='覆盖完整，未见发动反馈']
            if missing:
                detail += '；第 %s 次未见发动反馈' % '、'.join(missing)
            self.log(detail)
            if callable(self.on_feedback):
                self.on_feedback(detail)

    @staticmethod
    def _end(i, starts):
        return min(starts[i]+5.8, starts[i+1]-.30) if i<5 else starts[i]+5.8

    def _slot(self, i, starts):
        start = starts[i]
        end = self._end(i, starts)
        rows = [s for s in self.samples if start+.12 <= s[0] < end]
        neutral = any(not banner and not glow for t,banner,glow in self.samples if start-1.8 <= t <= start+.25)
        encore = [t for t,b,_ in rows if b=='返场']
        banners = [t for t,b,_ in rows if b and (b!='返场' or i==5)]
        glows = [t for t,_,g in rows if g]
        def repeats(times):
            return len(times)>=2 and times[-1]-times[0]>=.16
        def continuous_repeats(times, max_gap=.70):
            for idx, first in enumerate(times):
                for later in times[idx+1:]:
                    span = later - first
                    if span > max_gap:
                        break
                    if span >= .16:
                        return True
            return False
        if i!=5 and encore:
            status = '返场与谱面时段不符'
        elif repeats(encore):
            status = DIRECT[1]
        elif repeats(banners):
            status = DIRECT[0]
        elif neutral and (continuous_repeats(glows) or (banners and glows)):
            status = '技能时段得分框亮起'
        elif banners or glows:
            status = '反馈不足以确认'
        else:
            times = [start+.12] + [t for t,_,_ in rows] + [end]
            covered = len(rows)>=8 and max(b-a for a,b in zip(times,times[1:])) <= .70
            status = '覆盖完整，未见发动反馈' if neutral and covered else '采样不足'
        return dict(start=round(start,3), status=status, frames=len(rows),
                    banner_frames=len(banners), encore_frames=len(encore), glow_frames=len(glows), neutral_before=neutral)

    def _slots(self, starts, count):
        slots = [self._slot(i,starts) for i in range(count)]
        if not any(s['status'] in DIRECT or s['status']=='技能时段得分框亮起' for s in slots):
            for s in slots:
                if s['status']=='覆盖完整，未见发动反馈':
                    s['status']='本局尚未验证反馈可见'
        return slots

    def _separate_banners(self):
        # Without a chart, only count explicit banners separated by observed
        # clear HUD frames. A video gap cannot create a second activation.
        count, hits, first, absent, armed = 0, 0, 0., None, True
        previous = None
        for t,banner,_ in self.samples:
            if previous is not None and t-previous>.7:
                hits, absent = 0, None
            previous = t
            if banner:
                absent = None
                if not hits: first = t
                hits += 1
                if armed and hits>=2 and t-first>=.16:
                    count += 1
                    armed = False
            else:
                hits = 0
                if absent is None: absent = t
                if t-absent>=1.6: armed = True
        return count

    def finish(self, directory):
        if self.finished:
            return
        self.finished = True
        starts = self.schedule.starts
        slots = self._slots(starts,6) if starts else []
        direct = sum(s['status'] in DIRECT for s in slots) if slots else self._separate_banners()
        glow = sum(s['status']=='技能时段得分框亮起' for s in slots)
        missing = [i for i,s in enumerate(slots,1) if s['status']=='覆盖完整，未见发动反馈']
        detail = '技能实测 · 横幅 %d 次，金边独立佐证 %d 次' % (direct,glow)
        if missing:
            detail += '；第 %s 个窗口未见发动反馈' % '、'.join(map(str,missing))
        if not slots:
            detail += '；无技能时刻表，仅统计明确横幅'
        elif len(missing)+direct+glow<6:
            detail += '；其余窗口证据不全'
        self.log(detail)
        if isinstance(directory, (str,Path)):
            from product_updates import _atomic_json
            song, diff = self.schedule.key
            report = dict(song=song, difficulty=diff, schedule=self.schedule.source, banner=direct,
                          score_effect=glow, no_visible_feedback=missing, slots=slots)
            try:
                _atomic_json(Path(directory)/('协力技能-%s-%d.json' % (song,time.time_ns())),report)
            except OSError as exc:
                self.log('协力技能记录保存失败 · '+str(exc))
