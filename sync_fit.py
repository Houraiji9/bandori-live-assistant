"""Pure chart-clock fitting and near-line crossing estimates.

Times must use one monotonic wall clock. No device or vision dependencies.
A returned clock is observational evidence, not proof of game judgments.
"""
from dataclasses import dataclass
from bisect import bisect_left
from collections import defaultdict
import math
import statistics


@dataclass(frozen=True)
class ClockFit:
    zero: float
    scale: float = 1.0
    matches: int = 0
    groups: int = 0
    rms: float = 0.0
    provisional: bool = False

    def wall(self, chart_seconds):
        return self.zero + self.scale * chart_seconds

    def chart(self, wall_seconds):
        return (wall_seconds - self.zero) / self.scale


@dataclass
class _Track:
    lane: int
    stamp: float
    y: float
    speed: float = None
    emitted: bool = False


class CrossingTracker:
    """candidates: (lane, normalized_y, normalized_x, normalized_width).

    Positive speed means notes moving downwards (screen heights / second).
    fixed_speed is an explicit user calibration, never an inferred default.
    Two observations estimate the crossing before or after the actual line.
    """
    def __init__(self, line_y, fixed_speed=None, max_gap=.12,
                 min_speed=.15, max_speed=15.0, lookahead=.14):
        if not 0 < line_y < 1 or (fixed_speed is not None and fixed_speed <= 0):
            raise ValueError('Invalid line or fixed speed')
        self.line_y, self.fixed_speed = line_y, fixed_speed
        self.max_gap, self.min_speed, self.max_speed = max_gap, min_speed, max_speed
        self.lookahead = lookahead
        self.tracks = []
        self.last_stamp = None

    def feed(self, candidates, walltime):
        if not math.isfinite(walltime) or (self.last_stamp is not None and walltime <= self.last_stamp):
            raise ValueError('Frame timestamps must increase strictly')
        self.last_stamp = walltime
        self.tracks = [t for t in self.tracks if walltime - t.stamp <= self.max_gap]
        used, outputs, updated = set(), [], []
        for lane, y, x, width in sorted(candidates, key=lambda c: (c[0], -c[1])):
            lane = int(lane)
            if not (0 <= lane <= 6 and all(math.isfinite(v) for v in (y, x, width)) and 0 <= y <= 1 and width > 0):
                continue
            proposals = []
            for index, old in enumerate(self.tracks):
                if index in used or old.lane != lane:
                    continue
                dt = walltime - old.stamp
                dy = y - old.y
                if dy < -.003 or dy > self.max_speed * dt + .005:
                    continue
                predicted = old.y + (old.speed or self.fixed_speed or 0) * dt
                proposals.append((abs(y - predicted), index))
            if proposals:
                _, index = min(proposals)
                used.add(index)
                old = self.tracks[index]
                speed = (y - old.y) / (walltime - old.stamp)
                if not self.min_speed <= speed <= self.max_speed:
                    speed = None
                track = _Track(lane, walltime, y, speed, old.emitted)
            else:
                track = _Track(lane, walltime, y)
            speed = track.speed or self.fixed_speed
            if speed and not track.emitted:
                crossing = walltime + (self.line_y - y) / speed
                if abs(crossing - walltime) <= self.lookahead:
                    outputs.append((lane, crossing))
                    track.emitted = True
            updated.append(track)
        # Retain unmatched tracks briefly; a detector may miss one frame.
        updated.extend(t for i, t in enumerate(self.tracks) if i not in used)
        self.tracks = updated
        return outputs


class ClockMatcher:
    """Fit wall = zero + scale * chart using lane-aware onset correspondences.

    Regular repeated rhythms are intentionally ambiguous without an anchor or
    distinct lane/timing sequence. max_groups bounds reference work, start_chart
    allows later-song resynchronization. feed only actual crossing observations.
    """
    def __init__(self, events, min_matches=5, min_groups=3, tolerance=.035,
                 max_drift=.01, max_groups=128, start_chart=0.0,
                 trust_first=False, max_observations=24, min_inlier_ratio=.65):
        downs = sorted((e.t, int(round(e.lane))) for e in events if e.action == 'down' and e.t >= start_chart)
        self.reference, group, last = [], -1, None
        for t, lane in downs:
            if last is None or abs(t - last) > .012:
                group += 1
                last = t
            if group >= max_groups:
                break
            self.reference.append((t, lane, group))
        if not self.reference:
            raise ValueError('No chart onsets in reference window')
        self.by_lane = defaultdict(list)
        for index, (t, lane, group) in enumerate(self.reference):
            self.by_lane[lane].append((t, index))
        self.times = {lane: [v[0] for v in values] for lane, values in self.by_lane.items()}
        self.min_matches, self.min_groups = min_matches, min_groups
        self.tolerance, self.max_drift = tolerance, max_drift
        self.max_observations = max_observations
        self.min_inlier_ratio = min_inlier_ratio
        self.trust_first = trust_first
        self.observations = []
        self.fit = None
        self.reason = 'waiting for observations'

    def _pairs(self, zero, scale):
        pairs, used = [], set()
        for lane, wall in self.observations:
            times = self.times.get(lane, [])
            estimated = (wall - zero) / scale
            at = bisect_left(times, estimated)
            choices = [j for j in (at - 1, at) if 0 <= j < len(times)]
            if not choices:
                continue
            j = min(choices, key=lambda k: abs(zero + scale * times[k] - wall))
            index = self.by_lane[lane][j][1]
            error = wall - zero - scale * times[j]
            if index not in used and abs(error) <= self.tolerance:
                used.add(index)
                pairs.append((times[j], wall, self.reference[index][2]))
        return pairs

    def _refine(self, zero, scale):
        pairs = self._pairs(zero, scale)
        required = max(self.min_matches, math.ceil(len(self.observations) * self.min_inlier_ratio))
        if len(pairs) < required:
            return None
        for _ in range(2):
            xs, ys = [p[0] for p in pairs], [p[1] for p in pairs]
            mx, my = statistics.mean(xs), statistics.mean(ys)
            variance = sum((x - mx) ** 2 for x in xs)
            if variance > 1e-8:
                scale = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / variance
            if abs(scale - 1) > self.max_drift + 1e-9:
                return None
            zero = statistics.median(y - scale * x for x, y in zip(xs, ys))
            pairs = self._pairs(zero, scale)
            if len(pairs) < required:
                return None
        groups = len({p[2] for p in pairs})
        if groups < self.min_groups or max(p[0] for p in pairs) - min(p[0] for p in pairs) < .25:
            return None
        rms = math.sqrt(sum((y - zero - scale * x) ** 2 for x, y, _ in pairs) / len(pairs))
        return ClockFit(zero, scale, len(pairs), groups, rms)

    def observe(self, lane, crossing_wall):
        lane = int(lane)
        if not 0 <= lane <= 6 or not math.isfinite(crossing_wall):
            raise ValueError('Invalid crossing observation')
        if any(lane == old_lane and abs(crossing_wall - old_time) < .025 for old_lane, old_time in self.observations):
            return None
        self.observations.append((lane, crossing_wall))
        self.observations.sort(key=lambda p: p[1])
        self.observations = self.observations[-self.max_observations:]
        if self.trust_first and self.fit is None and len(self.observations) == 1:
            first_time = self.reference[0][0]
            if any(l == lane and abs(t - first_time) < .012 for t, l, _ in self.reference):
                self.fit = ClockFit(crossing_wall - first_time, matches=1, groups=1, provisional=True)
                self.reason = 'explicitly trusted first onset; provisional'
                return self.fit
        if len(self.observations) < self.min_matches:
            self.reason = 'insufficient observations'
            return None
        hypotheses = {}
        scales = [1.0] if not self.max_drift else [1 + self.max_drift * f for f in (-1, -.5, 0, .5, 1)]
        for scale in scales:
            for lane, wall in self.observations:
                for t, _ in self.by_lane.get(lane, []):
                    zero = wall - scale * t
                    key = (round(zero / .01), scale)
                    if key not in hypotheses:
                        fit = self._refine(zero, scale)
                        hypotheses[key] = fit
        ranked = sorted((fit for fit in hypotheses.values() if fit is not None), key=lambda f: (-f.matches, -f.groups, f.rms))
        if not ranked:
            self.reason = 'no supported clock'
            return None
        best = ranked[0]
        # Compare mappings by predicted wall time near the current evidence,
        # so scale/zero covariance cannot masquerade as an alternative clock.
        pivot = best.chart(statistics.median(wall for _, wall in self.observations))
        alternatives = [f for f in ranked[1:] if abs(f.wall(pivot) - best.wall(pivot)) > self.tolerance * 2]
        if any(f.matches >= best.matches - 1 and f.groups >= best.groups - 1 for f in alternatives):
            self.reason = 'ambiguous repeated rhythm; wait for distinct notes'
            return None
        self.fit = best
        self.reason = 'unique lane/timing clock'
        return best


def remaining_events(events, fit, now, skip_missed=True, grace=.002):
    """Return future whole gestures. A missed down drops its move/up as well.

    Returns original event objects in chart time, for scheduling with fit.wall().
    If skipping is disabled, overdue gestures are rejected instead of bursting.
    Call before beginning/rebuilding playback, with no active device contacts.
    """
    active, gestures = {}, []
    for event in events:
        if event.action == 'down':
            if event.finger in active:
                raise ValueError('Duplicate down')
            active[event.finger] = [event]
        else:
            if event.finger not in active:
                raise ValueError('Orphan move/up')
            active[event.finger].append(event)
            if event.action == 'up':
                gestures.append(active.pop(event.finger))
    if active:
        raise ValueError('Unreleased contacts')
    output = []
    for gesture in gestures:
        if fit.wall(gesture[0].t) < now - grace:
            if not skip_missed:
                raise ValueError('Overdue gesture would cause a burst')
            continue
        output.extend(gesture)
    return sorted(output, key=lambda e: (e.t, {'up': 0, 'down': 1, 'move': 2}[e.action], e.finger))
