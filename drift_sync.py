"""Per-play visual phase measurement from distinct observed note times."""
import bisect
import math
import statistics
from collections import defaultdict, deque

from live_sync import LivePhaseTracker


class AdaptivePhaseEvidence:
    def __init__(self, raw, clock, *, initial_band=None, strict_initial=True,
                 dedup_window=0.0, expected_gap_h=0.0, detect_delay_s=0.0):
        self.initial_band = initial_band
        self.strict_initial = strict_initial
        self.dedup_window = max(0.0, float(dedup_window))
        self.expected_gap_h = max(0.0, float(expected_gap_h))
        self.detect_delay_s = max(0.0, float(detect_delay_s))
        self.clock = clock
        self.by_lane = defaultdict(list)
        for event in raw:
            if event.action == 'down':
                self.by_lane[round(event.lane)].append(event.t)
        for times in self.by_lane.values():
            times.sort()
        self.used = set()
        self.last_index = {}
        self.samples = deque(maxlen=96)
        self._pending_obs = []
        self._speeds = deque(maxlen=64)
        self.baseline = None
        self.correction = 0.
        self.suspended_until = -math.inf
        self.last_update = -math.inf
        self.pending = None
        self.reason = '等待多轨独立音符'
        self.trace = []
        self.window_seconds = None

    def _has_stable_speed(self):
        if len(self._speeds) < 4:
            return False
        med = statistics.median(self._speeds)
        if med <= 0.0:
            return False
        mad = statistics.median(abs(s - med) for s in self._speeds)
        return (mad / med) <= 0.15

    def expected_center(self):
        if self.expected_gap_h > 0.0 and self._has_stable_speed():
            med_spd = statistics.median(self._speeds)
            return max(0.0, min(0.060, self.expected_gap_h / med_spd - self.detect_delay_s))
        return 0.0

    def _initial_limits(self):
        if self.expected_gap_h > 0.0 and self._has_stable_speed():
            exp = self.expected_center()
            if exp > 0.0:
                return max(.030, .045 - exp), max(.050, exp + .045)
        return .030, .050

    def suspend(self, now, reason):
        self.samples.clear()
        self._pending_obs.clear()
        if self.baseline is None:
            self._speeds.clear()
        self.pending = None
        self.suspended_until = now + .4
        self.reason = reason

    def _unique_isolated_index(self, lane, crossing):
        """Return unique chart index for crossing if no neighboring chart note is within 115ms."""
        refs = self.by_lane.get(lane, ())
        if not refs:
            return None
        offset = self.baseline + self.correction if self.baseline is not None else self.expected_center()
        est = self.clock.chart(crossing - offset)
        pos = bisect.bisect_left(refs, est)
        cands = [(abs(refs[k] - est), k) for k in (pos - 1, pos) if 0 <= k < len(refs)]
        if not cands:
            return None
        dist, idx = min(cands)
        if dist > 0.090:
            return None
        min_gap = max(0.115, self.dedup_window + 0.055)
        if idx > 0 and refs[idx] - refs[idx - 1] < min_gap:
            return None
        if idx + 1 < len(refs) and refs[idx + 1] - refs[idx] < min_gap:
            return None
        return idx

    def _same_isolated_note(self, lane, cr1, cr2):
        idx1 = self._unique_isolated_index(lane, cr1)
        if idx1 is None:
            return False
        return idx1 == self._unique_isolated_index(lane, cr2)

    def flush(self, now):
        """Flush buffered crossings whose trailing-edge dedup window has elapsed."""
        if not self._pending_obs or not math.isfinite(now):
            return self.correction
        age_limit = self.dedup_window + 0.005
        ready = []
        keep = []
        for item in self._pending_obs:
            if now - item[1] >= age_limit:
                ready.append(item)
            else:
                keep.append(item)
        if not ready:
            return self.correction
        self._pending_obs = keep
        ready.sort(key=lambda item: item[1])
        for ln, cr, q, spd, _ in ready:
            self._observe_clean(ln, cr, q, spd)
        return self.correction

    def _measurement(self, crossing):
        # Chord lanes support geometry, but each musical instant casts one vote.
        for seconds, minimum in ((3., 7), (5., 5), (7., 4)):
            group = defaultdict(list)
            for stamp, residual, lane, t in self.samples:
                if crossing - stamp <= seconds:
                    group[round(t, 5)].append((residual, lane))
            if len(group) < minimum:
                continue
            votes = {t: statistics.median(r for r, lane in v) for t, v in group.items()}
            center = statistics.median(votes.values())
            inliers = {t for t, value in votes.items() if abs(value-center) <= .023}
            if len(inliers) < max(minimum, math.ceil(.70 * len(votes))):
                continue
            lanes = {lane for t in inliers for r, lane in group[t] if abs(r-center) <= .023}
            if len(lanes) < 2 or max(inliers)-min(inliers) < .65:
                continue
            self.window_seconds = seconds
            return statistics.median(votes[t] for t in inliers), inliers, lanes
        return None

    def observe(self, lane, crossing, quality=1., *, speed_hps=None):
        if not math.isfinite(crossing) or quality < .9 or crossing < self.suspended_until:
            return self.correction
        if self.dedup_window <= 0.0:
            return self._observe_clean(lane, crossing, quality, speed_hps)
        self.flush(crossing)
        # Same-lane double-emit dedup: a single note sprite often emits a leading-edge track
        # ~25ms before its true body/trailing-edge track. Replace ONLY when both crossings
        # resolve to the exact same unique isolated chart index (gap >= 115ms), while capping
        # total span from first_crossing <= dedup_window to prevent slide-trail chaining.
        for i in range(len(self._pending_obs) - 1, -1, -1):
            p_ln, p_cr, _, _, p_first = self._pending_obs[i]
            if p_ln != lane:
                continue
            dt = crossing - p_cr
            if 0.0 <= dt <= self.dedup_window and crossing - p_first <= self.dedup_window:
                if self._same_isolated_note(lane, p_cr, crossing):
                    self._pending_obs[i] = (lane, crossing, quality, speed_hps, p_first)
                    return self.correction
            elif -self.dedup_window <= dt < 0.0 and p_cr - min(p_first, crossing) <= self.dedup_window:
                if self._same_isolated_note(lane, p_cr, crossing):
                    # Earlier leading-edge crossing arrived out-of-order after body crossing; ignore it.
                    return self.correction
        self._pending_obs.append((lane, crossing, quality, speed_hps, crossing))
        return self.correction

    def _observe_clean(self, lane, crossing, quality=1., speed_hps=None):
        if not math.isfinite(crossing) or quality < .9 or crossing < self.suspended_until:
            return self.correction
        if speed_hps is not None and math.isfinite(speed_hps) and 0.3 < float(speed_hps) < 5.0:
            self._speeds.append(float(speed_hps))
        refs = self.by_lane.get(lane, ())
        # Physical onset windows include every same-lane competitor. The old
        # nearest-neighbor estimate is kept for replay and post-lock voting.
        old_estimate=self.clock.chart(crossing-self.correction)
        old_index=bisect.bisect_left(refs,old_estimate)
        old_choices=sorted((abs(refs[i]-old_estimate),i) for i in (old_index-1,old_index) if 0<=i<len(refs))
        old_accept=bool(old_choices and old_choices[0][0]<=.138 and
            not(len(old_choices)>1 and old_choices[1][0]-old_choices[0][0]<.036))
        guarded=False
        if self.baseline is None:
            max_neg, max_pos = self._initial_limits()
            lo=bisect.bisect_left(refs,self.clock.chart(crossing-max_pos-1e-9))
            hi=bisect.bisect_right(refs,self.clock.chart(crossing+max_neg+1e-9))
            if self.strict_initial:
                if hi-lo!=1:
                    self.reason='首拍窗口缺少唯一音符，等待独立音符'
                    return self.correction
                idx=lo
            else:
                # Only for replaying recordings made before strict onset matching.
                if hi-lo>1 or not old_accept:
                    return self.correction
                idx=old_choices[0][1]
        else:
            # A note is identifiable only if exactly one chart onset implies a
            # legal absolute correction in the controller's [-90,+90]ms range.
            # Do NOT choose nearest to the current correction: a 60ms rhythm
            # shifted by 48ms is indistinguishable from its following note.
            # Ambiguous dense repetitions remain observers, never clock anchors.
            anchor=crossing-self.baseline
            lo=bisect.bisect_left(refs,self.clock.chart(anchor-.090-1e-9))
            hi=bisect.bisect_right(refs,self.clock.chart(anchor+.090+1e-9))
            if hi-lo!=1:
                self.reason='同轨存在多个合法相位或超出范围，等待独立音符'
                return self.correction
            idx=lo
            # When both models identify the same isolated onset, preserve the
            # old vote/consumption exactly. New handling is needed only for an
            # actual phase ambiguity or a baseline-induced disagreement/drop.
            guarded=not old_accept or old_choices[0][1]!=idx
        if idx <= self.last_index.get(lane,-1):
            return self.correction
        chart = refs[idx]
        residual=crossing-self.clock.wall(chart)
        # A displaced but unambiguous onset may support genuine drift. It must
        # not consume a future index before the offset is independently proved.
        # Grouping by chart time still gives one musical instant one vote.
        if guarded:
            current_center=self.baseline+self.correction
            existing=[sample for sample in self.samples if sample[2]==lane and sample[3]==chart]
            if existing:
                if min(abs(sample[1]-current_center) for sample in existing)<=abs(residual-current_center):
                    return self.correction
                self.samples=deque((sample for sample in self.samples if not(sample[2]==lane and sample[3]==chart)),maxlen=96)
        if not guarded or abs(residual-current_center)<=.023:
            self.last_index[lane] = idx
            self.used.add((lane,idx))
        self.samples.append((crossing,residual,lane,chart))
        while self.samples and crossing-self.samples[0][0] > 7:
            self.samples.popleft()
        measured = self._measurement(crossing)
        if measured is None:
            return self.correction
        center, times, lanes = measured
        if self.baseline is None:
            max_neg, max_pos = self._initial_limits()
            if not -max_neg <= center <= max_pos:
                self.reason = '初始观测与首拍距离过大'
                return self.correction
            # Delay locking until corroborated, including charts with a long intro.
            if self.pending is None or abs(center-self.pending[1]) > .012:
                self.pending = (0,center,max(times))
                return self.correction
            if sum(t > self.pending[2] for t in times) < 2:
                return self.correction
            self.baseline = statistics.median((center,self.pending[1]))
            if self.initial_band is not None:
                # Anchor neutral point around the physical detect_y->touch_y geometric center
                # only when speed measurements are stable; otherwise keep safe 1-frame (1/60s) band.
                if self.expected_gap_h > 0.0 and self._has_stable_speed():
                    exp = self.expected_center()
                    if exp > 0.0:
                        band = self.initial_band
                    else:
                        exp = 0.0
                        band = max(self.initial_band, 1 / 60)
                else:
                    exp = 0.0
                    band = max(self.initial_band, 1 / 60)
                self.baseline = max(exp-band,min(exp+band,self.baseline))
            self.pending = None
            self.reason = '已建立本局画面基准'
            return self.correction
        error = center-self.baseline-self.correction
        continuing = self.pending is not None and self.pending[0] * error > 0
        if abs(error) < (.007 if continuing else .015):
            self.pending = None
            return self.correction
        sign = 1 if error > 0 else -1
        if self.pending is None or self.pending[0] != sign:
            self.pending = (sign,center,max(times))
            return self.correction
        fresh = {t for t in times if t > self.pending[2]+.001}
        fresh_lanes = {l for stamp,r,l,t in self.samples if round(t,5) in fresh and abs(r-center)<=.023}
        if len(fresh)<2 or len(fresh_lanes)<2 or crossing-self.last_update < .24:
            return self.correction
        # One re-used noisy window cannot push the offset several steps.
        step = max(-.006, min(.006, error))
        self.correction = max(-.090, min(.090, self.correction+step))
        self.pending = (sign,center,max(times))
        self.last_update = crossing
        self.reason = '独立的新音符确认同向偏移'
        self.trace.append((round(chart,3),round(center*1000,1),round(self.correction*1000,1)))
        return self.correction


class AdaptiveDriftTracker(LivePhaseTracker):
    def __init__(self, device, options, raw, clock, *, public_opening=False):
        super().__init__(device, options, raw, clock)
        self._evidence_raw = list(raw)
        self._expected_gap_h = max(0.0, float(options.touch_y) - float(options.detect_y)) if public_opening else 0.0
        self._detect_delay_s = max(0.0, float(getattr(options, 'delay_ms', 0.0))) / 1000.0 if public_opening else 0.0
        self._initial_band = 0.003 if self._expected_gap_h > 0.0 else 1 / 60
        self.model = self.new_evidence(clock)
        self.sample_rate = 48

    def new_evidence(self, clock):
        return AdaptivePhaseEvidence(
            self._evidence_raw, clock, initial_band=self._initial_band,
            dedup_window=0.060, expected_gap_h=self._expected_gap_h,
            detect_delay_s=self._detect_delay_s,
        )
