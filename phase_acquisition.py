"""Refine a coarse chart clock from independent moving notes, without changing tempo."""
from bisect import bisect_left
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
import math
from statistics import median

from sync_fit import ClockFit


@dataclass(frozen=True)
class PhaseLock:
    shift: float
    train: int
    confirmed: int
    lanes: int
    residual: float


@dataclass(frozen=True)
class FrozenPosition:
    """Approximate chart time of the first visually confirmed failure frame."""
    seconds: float
    screen_state: Callable


class CrossingPhase:
    """One vote per visible chart instant; search both directions including zero.

    A candidate needs a distinctive sequence followed by fresh confirming notes.
    Equal-strength alternatives a few video frames apart remain unresolved.
    """

    tolerance = .024

    def __init__(self, nodes, radius=.200):
        self.search_radius=radius
        self.lanes = [set() for _ in range(7)]
        for t, lane in nodes:
            if math.isfinite(t) and math.isfinite(lane) and 0 <= lane <= 6 and abs(lane-round(lane)) < .05:
                self.lanes[round(lane)].add(float(t))
        self.lanes = [sorted(lane) for lane in self.lanes]
        self.rows = deque(maxlen=18)

    def clear(self):
        self.rows.clear()

    def _pairs(self, rows, shift):
        pairs = {}
        for t, lane, speed in rows:
            refs = self.lanes[lane]
            k = bisect_left(refs,t-shift)
            choices = refs[max(k-1,0):k+1]
            if not choices:
                continue
            node = min(choices,key=lambda ref: abs(t-ref-shift))
            error = t-node-shift
            if abs(error) > self.tolerance:
                continue
            # Nearest in sorted time is monotone per lane. A chord or two
            # detections of one bar must not outvote distinct musical instants.
            key = round(node,5)
            if key not in pairs or abs(error) < abs(pairs[key][0]):
                pairs[key] = (error,lane)
        return pairs

    def observe(self, clock, lane, wall, geometry):
        speed = geometry.get('speed_hps',0)
        if not (0 <= lane < 7 and math.isfinite(wall) and .15 <= speed < 12 and
                geometry.get('quality',0) >= .95 and geometry.get('samples',0) >= 3):
            return None
        t = clock.chart(wall)
        if self.rows and t < self.rows[-1][0]-.1:
            self.clear()
        if any(lane==old_lane and abs(t-old_t)<.040 for old_t,old_lane,_ in self.rows):
            return None
        self.rows.append((t,lane,speed))
        if len(self.rows)<6:
            return None
        rows = sorted(row for row in self.rows if abs(t-row[0]) <= 5.)
        speed_center = median(row[2] for row in rows)
        rows = [row for row in rows if .70*speed_center <= row[2] <= 1.40*speed_center]
        if len(rows)<6 or rows[-1][0]-rows[0][0]<.45 or len({row[1] for row in rows})<3:
            return None
        # Separate by musical instants rather than observation count. A chord
        # must not occupy both the training and confirmation windows, or turn
        # into two misses in the coverage denominator.
        instants=[]
        for row in rows:
            if not instants or row[0]-instants[-1][0][0]>2*self.tolerance:
                instants.append([])
            instants[-1].append(row)
        if len(instants)<6:return None
        train=[row for group in instants[:-2] for row in group]
        confirm=instants[-2]+instants[-1]
        ranked = []
        ticks=math.ceil(self.search_radius/.010)
        for tick in range(-ticks,ticks+1):
            guess = tick*.010
            pairs = self._pairs(train,guess)
            if len(pairs)<4:
                continue
            errors = [err for err,_ in pairs.values()]
            shift = guess+median(errors)
            if abs(shift)>self.search_radius:
                continue
            ranked.append((len(pairs),median(abs(err+guess-shift) for err in errors),shift))
        if not ranked:
            return None
        count, dispersion, shift = min(ranked,key=lambda v:(-v[0],v[1]))
        if count < .7*(len(instants)-2) or dispersion>.014:
            return None
        if any(n>=count-1 and abs(s-shift)>2*self.tolerance for n,_,s in ranked):
            return None
        training = self._pairs(train,shift)
        held = self._pairs(confirm,shift)
        if len(training)<4 or len(held)!=2 or min(held) <= max(training) or len({l for _,l in training.values()})<2:
            return None
        matched=[*training.values(),*held.values()]
        lanes=len({lane for _,lane in matched})
        if lanes<3:
            return None
        errors=[err for err,_ in matched]
        return PhaseLock(median(errors)+shift,len(training),len(held),lanes,max(abs(e) for e in errors))


def refine_resume_clock(device, options, nodes, hint, stop, log):
    """A position hint never authorizes touches until live moving bars confirm timing."""
    import time
    from device import DeviceError
    from live_sync import LaneROI, _BarTracker
    from engine import Cancelled
    detector = LaneROI(options)
    tracker = _BarTracker(options.touch_y)
    frozen = hint if isinstance(hint,FrozenPosition) else None
    align = CrossingPhase(nodes,radius=2.0 if frozen else .200)
    start = time.perf_counter()
    previous = start
    end = start+(120 if frozen else 6)
    if frozen:hint=None
    while time.perf_counter()<end:
        if stop.is_set():
            raise Cancelled()
        if not device.foreground_ok():
            raise RuntimeError('续打时游戏已离开前台')
        try:
            frame = device.frame_fast(timeout=2)
        except DeviceError as exc:
            # scrcpy can suppress unchanged frames while the player is deciding.
            if frozen and hint is None and str(exc)=='等待新视频帧超时':
                continue
            raise
        stamp = device.frame_time
        if stamp <= previous or time.perf_counter()-stamp > .12:
            continue
        if stamp-previous>.20:
            tracker = _BarTracker(options.touch_y)
            align.clear()
        previous = stamp
        if frozen:
            state=frozen.screen_state(frame)
            if state=='left':
                raise Cancelled()
            if state=='dialog':
                if hint is not None:
                    raise RuntimeError('续打定位期间再次出现失败弹窗，已停止')
                tracker=_BarTracker(options.touch_y)
                continue
        for lane,cross,geometry in tracker.feed(detector.candidates(frame),stamp,with_quality=True):
            if hint is None:
                hint=ClockFit(cross-frozen.seconds)
                end=time.perf_counter()+6
            match = align.observe(hint,lane,cross,geometry)
            if match is not None:
                # Leave a previously valid clock inside two video frames alone.
                shift=match.shift if frozen or abs(match.shift)>2/60 else 0.
                log('已用移动音符确认续打时机，修正 %+.1f ms，%d 个定位音符、%d 个后续音符' %
                    (shift*1000,match.train,match.confirmed))
                return ClockFit(hint.zero+shift,matches=match.train+match.confirmed)
    raise TimeoutError('已找到续打段，但移动音符不足以确认时机，触控未开始')

