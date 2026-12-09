"""Bounded removal of extra decoded-frame arrival delay, not absolute latency.

Publisher: stamp = presentation_clock.record(sequence, frame_metadata)
Store stamp alongside that SAME decoded image, under the publisher's frame lock.
Detector: use stamp.presentation_time, or time_for(sequence, SAME metadata).
Never ask for a global 'latest timestamp': it can belong to a different frame.

PTS is an unsynchronized device stream clock. A low quantile of prior
(decoded-QPC - PTS-seconds) estimates only the normal observed delivery path.
It cannot reveal the path's fixed end-to-end/display/audio delay.
"""
from collections import OrderedDict,deque
from dataclasses import dataclass
import math
import statistics
import threading


def _quantile(values,q):
    values=sorted(values)
    position=(len(values)-1)*q
    lo=int(position);hi=min(lo+1,len(values)-1);fraction=position-lo
    return values[lo]*(1-fraction)+values[hi]*fraction


@dataclass(frozen=True)
class FrameStamp:
    frame_id:object
    generation:int
    device_pts_us:int
    decoded:float
    packet_received:float
    presentation_time:float
    removed_delay:float=0.
    reason:str='raw decoded timestamp'

    @property
    def corrected(self):return self.removed_delay>0


class FramePresentationClock:
    """One shared publisher clock, thread-safe; bounded cache for frame lookup.

    record() uses only preceding frames as its baseline, then remembers the
    current frame. time_for() NEVER updates/trains the model or borrows another
    frame's correction. Pass per-connection frame IDs, e.g. (connection, seq),
    when possible; metadata matching also protects reused sequence numbers.
    """
    def __init__(self,window_seconds=3.,min_samples=18,min_span=.25,
                 quantile=.10,threshold=.008,max_correction=.050,
                 max_gap=.30,stability=.012,cache_size=512):
        if not .5<=window_seconds<=10 or min_samples<4 or not 0<min_span<window_seconds:
            raise ValueError('Invalid history window/sample requirements')
        if not 0<=quantile<=.25 or not 0<=threshold<max_correction<=.100:
            raise ValueError('Invalid correction bounds')
        if not .05<=max_gap<=1 or not 0<stability<=.05 or cache_size<min_samples:
            raise ValueError('Invalid gap, stability, or cache size')
        self.window=float(window_seconds);self.min_samples=int(min_samples);self.min_span=float(min_span)
        self.quantile=float(quantile);self.threshold=float(threshold);self.max_correction=float(max_correction)
        self.max_gap=float(max_gap);self.stability=float(stability);self.cache_size=int(cache_size)
        self._history=deque(maxlen=max(1024,cache_size))
        self._intervals=deque(maxlen=60)
        self._cache=OrderedDict();self._lock=threading.RLock()
        self._last=None;self.generation=0;self.last_reason='warming up'
        self.corrected_frames=0;self.recorded_frames=0

    @staticmethod
    def _metadata(metadata):
        try:decoded=float(metadata['decoded'])
        except (KeyError,TypeError,ValueError):raise ValueError('Finite per-frame decoded QPC timestamp required')
        if not math.isfinite(decoded):raise ValueError('Finite decoded QPC timestamp required')
        try:
            raw_pts=metadata['device_pts_us'];pts=int(raw_pts)
            received=float(metadata['packet_received'])
            valid=(not isinstance(raw_pts,bool) and float(raw_pts)==pts and pts>=0 and
                   math.isfinite(received) and received<=decoded and decoded-received<1.)
        except (KeyError,TypeError,ValueError,OverflowError):pts=-1;received=decoded;valid=False
        return pts,decoded,received,valid

    def _reset(self,reason,clear_cache=True):
        self._history.clear();self._intervals.clear();self._last=None
        if clear_cache:self._cache.clear()
        self.generation+=1;self.last_reason=reason

    def reset(self):
        with self._lock:self._reset('explicit stream reset')

    def _remember(self,stamp):
        self._cache[stamp.frame_id]=stamp
        self._cache.move_to_end(stamp.frame_id)
        while len(self._cache)>self.cache_size:self._cache.popitem(last=False)
        return stamp

    def record(self,frame_id,metadata):
        """Publish one frame's immutable stamp. Never supply another frame's PTS."""
        pts,decoded,received,valid=self._metadata(metadata)
        with self._lock:
            existing=self._cache.get(frame_id)
            if existing:
                if (existing.device_pts_us,existing.decoded,existing.packet_received)==(pts,decoded,received):return existing
                self._reset('frame ID reused with different metadata')
            self.recorded_frames+=1
            if not valid:
                self._reset('missing or invalid stream metadata')
                return self._remember(FrameStamp(frame_id,self.generation,pts,decoded,received,decoded,reason=self.last_reason))
            reason='warming up';removed=0.;normal_offset=None
            if self._last is not None:
                last_pts,last_decoded,last_presented=self._last
                pts_delta=(pts-last_pts)/1e6;host_delta=decoded-last_decoded
                if pts_delta<=0 or host_delta<=0:
                    self._reset('PTS restart/non-increasing stream timestamp')
                elif pts_delta>self.max_gap or host_delta>self.max_gap:
                    self._reset('stream gap; baseline discarded')
                else:self._intervals.append(pts_delta)
            while self._history and decoded-self._history[0][0]>self.window:self._history.popleft()
            history=list(self._history)
            if len(history)>=self.min_samples and history[-1][0]-history[0][0]>=self.min_span:
                offsets=[v[1] for v in history]
                low=_quantile(offsets,self.quantile)
                spread=_quantile(offsets,.75)-low
                # A changing device clock rate or unstable normal path cannot be
                # distinguished safely from latency. Compare lower quantiles
                # of the first/last half, rejecting >12ms baseline movement.
                middle=len(offsets)//2
                movement=abs(_quantile(offsets[:middle],self.quantile)-_quantile(offsets[middle:],self.quantile))
                intervals=list(self._intervals)
                interval_stable=(len(intervals)>=self.min_samples-1 and
                                 _quantile(intervals,.90)-_quantile(intervals,.10)<=.010)
                if spread<=self.stability and movement<=self.stability and interval_stable:
                    normal_offset=low
                    extra=decoded-pts/1e6-normal_offset
                    if extra>self.threshold:
                        removed=min(extra,self.max_correction)
                        reason='extra frame-arrival delay removed' if extra<=self.max_correction else 'extra delay correction bounded'
                    else:reason='arrival within normal jitter threshold'
                else:reason='prior stream/path not stable enough'
            presentation=decoded-removed
            if self._last is not None:
                # Preserve increasing timestamps at very high frame rates when
                # the threshold boundary could otherwise reorder nearby frames.
                floor=self._last[2]+min(1e-6,max(0.,decoded-self._last[1])*.1)
                if presentation<floor:
                    presentation=min(decoded,floor)
                    removed=max(0.,decoded-presentation)
                    reason='extra delay bounded by frame order'
            stamp=FrameStamp(frame_id,self.generation,pts,decoded,received,presentation,removed,reason)
            self._history.append((decoded,decoded-pts/1e6))
            self._last=(pts,decoded,presentation)
            self.last_reason=reason
            if stamp.corrected:self.corrected_frames+=1
            return self._remember(stamp)

    def lookup(self,frame_id,metadata):
        """Return exact-frame stamp, otherwise an uncorrected own-frame stamp."""
        pts,decoded,received,valid=self._metadata(metadata)
        with self._lock:
            stamp=self._cache.get(frame_id)
            if valid and stamp and (stamp.device_pts_us,stamp.decoded,stamp.packet_received)==(pts,decoded,received):return stamp
            return FrameStamp(frame_id,self.generation,pts,decoded,received,decoded,
                              reason='frame absent/metadata mismatch; own decoded fallback')

    def time_for(self,frame_id,metadata):
        return self.lookup(frame_id,metadata).presentation_time

    def diagnostics(self):
        with self._lock:
            return {'generation':self.generation,'history_samples':len(self._history),
                    'cached_frames':len(self._cache),'recorded_frames':self.recorded_frames,
                    'corrected_frames':self.corrected_frames,'reason':self.last_reason,
                    'fixed_end_to_end_latency_known':False}
