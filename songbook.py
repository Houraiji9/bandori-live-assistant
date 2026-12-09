"""Read only local song metadata and SSMC v1 charts; no original application code.

SSMC: 16-byte header (magic, uint16 version, uint32 count, six reserved
bytes), then count * <ddddiiii>: seconds, normalized x, width, flick
angle (radians), kind, previous, next, chain root. Coordinates 0..1 map
to lanes 0..6. Kinds observed: 1 tap, 3 chain start, 0 chain node,
4 chain end, 13 flick, 12 flick chain end. 7 isolated one-point slide (tap gesture).
The layout/link interpretation is checked against local data; gesture duration,
linear interpolation and angle-to-screen convention still require game testing.
"""
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import List
import heapq
import json
import math
import re
import struct
import bisect
import copy
import hashlib
import os
import tempfile


@dataclass(frozen=True)
class Song:
    id: int
    title: str


@dataclass(frozen=True)
class Touch:
    t: float
    finger: int
    action: str
    lane: float
    dy: float = 0.0
    tap_eligible: bool = field(default=False,compare=False,repr=False)
    slide_tail: tuple = field(default=None,compare=False,repr=False)
    slide_head: tuple = field(default=None,compare=False,repr=False)


class ChartError(ValueError):
    """Malformed or unsupported chart; playback must not begin."""


DIFFICULTIES = ('easy', 'normal', 'hard', 'expert', 'special')
ROW = struct.Struct('<ddddiiii')


def read_chart(path):
    """Validate the public data structure and return raw rows."""
    b = Path(path).read_bytes()
    if len(b) < 16 or b[:4] != b'SSMC':
        raise ChartError('Not an SSMC chart: %s' % path)
    version, count = struct.unpack_from('<HI', b, 4)
    if version != 1 or len(b) != 16 + count * ROW.size:
        raise ChartError('Unsupported SSMC version or size: %s' % path)
    rows = list(ROW.iter_unpack(b[16:]))
    for i, a in enumerate(rows):
        t, x, width, angle, kind, prev, nxt, root = a
        if kind not in (0, 1, 3, 4, 7, 12, 13):
            raise ChartError('Unsupported note kind %s at note %s in %s' % (kind, i, path))
        if not (math.isfinite(t) and t >= 0 and math.isfinite(x) and (-1 / 12 - 1e-8 <= x <= 13 / 12 + 1e-8 if kind == 0 else 0 <= x <= 1)):
            raise ChartError('Invalid time/coordinate at note %s' % i)
        if abs(width - 1 / 6) > 1e-7:
            raise ChartError('Unsupported note width at note %s' % i)
        if kind in (12, 13) and not any(abs(angle - v) < 1e-6 for v in (0, math.pi / 2, math.pi)):
            raise ChartError('Unsupported flick angle at note %s' % i)
        if kind in (1, 7, 13) and (prev, nxt, root) != (-1, -1, -1):
            raise ChartError('Unexpected standalone note links')
        if kind == 3 and (prev != -1 or root != -1):
            raise ChartError('Unexpected chain start links')
        if kind in (0, 4, 12):
            if not (0 <= prev < count and 0 <= root < count):
                raise ChartError('Invalid chain predecessor/root')
            if rows[prev][6] != i or rows[root][4] != 3 or rows[prev][0] > t:
                raise ChartError('Broken or backwards chain')
        if kind in (0, 3):
            if not (0 <= nxt < count and rows[nxt][5] == i and rows[nxt][0] >= t):
                raise ChartError('Broken chain successor')
        elif kind in (4, 12) and nxt != -1:
            raise ChartError('Unexpected chain end successor')
    return rows


def compile_chart(path, *, tap_hold_ms=25,slide_settle_ms=0,slide_head_hold_ms=0,slide_release_ms=4):
    return _compile_rows(read_chart(path),tap_hold_ms=tap_hold_ms,slide_settle_ms=slide_settle_ms,
                         slide_head_hold_ms=slide_head_hold_ms,slide_release_ms=slide_release_ms)


def _compile_rows(rows, *, tap_hold_ms=25,slide_settle_ms=0,slide_head_hold_ms=0,slide_release_ms=4, excluded_taps=()):
    gestures = []
    visited = set()
    for i, a in enumerate(rows):
        if a[4] not in (1, 3, 7, 13):
            continue
        indices = [i]
        if a[4] == 3:
            while rows[indices[-1]][6] != -1:
                nxt = rows[indices[-1]][6]
                if nxt in indices:
                    raise ChartError('Cyclic chain')
                indices.append(nxt)
                if len(indices) > len(rows):
                    raise ChartError('Cyclic chain')
            if rows[indices[-1]][4] not in (4, 12):
                raise ChartError('Unterminated chain')
        if visited.intersection(indices):
            raise ChartError('Shared chain node')
        visited.update(indices)
        start = a[0]
        sequence = [(start, 'down', a[1] * 6, 0.0)]
        for left, right in zip(indices, indices[1:]):
            p, q = rows[left], rows[right]
            steps = max(1, math.ceil((q[0] - p[0]) * 120))
            for step in range(1, steps + 1):
                f = step / steps
                sequence.append((p[0] + (q[0] - p[0]) * f, 'move', (p[1] + (q[1] - p[1]) * f) * 6, 0.0))
        end = rows[indices[-1]]
        if end[4] in (12, 13):
            # +pi/2 is upward in chart space; screen y grows downward.
            for step in range(1, 5):
                f = step / 4
                sequence.append((end[0] + .035 * f, 'move', end[1] * 6 + math.cos(end[3]) * .75 * f, -math.sin(end[3]) * .08 * f))
            release = end[0] + .04
            lane, dy = sequence[-1][2:]
        else:
            release = end[0] + (.025 if end[4] in (1, 7) else .004)
            lane, dy = end[1] * 6, 0.0
        sequence.append((release, 'up', lane, dy))
        tail=None
        head=None
        if a[4]==3 and len(indices)>1:
            following=rows[indices[1]]
            duration=following[0]-start
            if 1e-6<duration<=.100000001 and abs(following[1]-a[1])>1e-8:
                head=(0.,duration,a[1]*6,following[1]*6)
        if a[4]==3 and end[4] in (4,12) and len(indices)>1:
            previous=rows[indices[-2]]
            if end[0]>previous[0] and abs(end[1]-previous[1])>1e-8:
                tail=(previous[0]-start,end[0]-start,previous[1]*6,end[1]*6)
                if end[4]==12:tail+=('flick',)
        gestures.append((start, i, release, sequence, a[4] in (1,7) and i not in excluded_taps,tail,head))
    if len(visited) != len(rows):
        raise ChartError('Orphan chain node')
    return _allocate_gestures(gestures,tap_hold_ms,slide_settle_ms,slide_head_hold_ms,slide_release_ms)


def _tap_hold(tap_hold_ms):
    if isinstance(tap_hold_ms,bool) or not isinstance(tap_hold_ms,(int,float)) or not math.isfinite(tap_hold_ms) or not 25<=tap_hold_ms<=100:
        raise ChartError('Tap hold must be a finite 25..100 milliseconds')
    return float(tap_hold_ms)/1000


def _slide_settle(milliseconds):
    if (isinstance(milliseconds,bool) or not isinstance(milliseconds,(int,float)) or
            not math.isfinite(milliseconds) or not (milliseconds==0 or 1<=milliseconds<=24)):
        raise ChartError('Slide settle must be 0 or 1..24 milliseconds')
    return milliseconds/1000


def _slide_head_hold(milliseconds):
    if (isinstance(milliseconds,bool) or not isinstance(milliseconds,(int,float)) or
            not math.isfinite(milliseconds) or not 0<=milliseconds<=20):
        raise ChartError('Slide head hold must be a finite 0..20 milliseconds')
    return milliseconds/1000


def _slide_release(milliseconds):
    if (isinstance(milliseconds,bool) or not isinstance(milliseconds,(int,float)) or
            not math.isfinite(milliseconds) or not 4<=milliseconds<=35):
        raise ChartError('Moving normal slide release must be a finite 4..35 milliseconds')
    return milliseconds/1000


def _hold_head(sequence,start,head,hold,tail,settle):
    if head is None or not hold:return sequence
    left,right,left_lane,right_lane=head
    left+=start;right+=start
    hold=min(hold,(right-left)/4)
    arrival=right
    if tail is not None and abs(tail[0]+start-left)<1e-9 and abs(tail[1]+start-right)<1e-9:
        arrival-=min(settle,(right-left)/4)
    result=[]
    for t,action,lane,dy in sequence:
        if action=='move' and left<t<arrival-1e-9:
            fraction=min(1,max(0,(t-left-hold)/(arrival-left-hold)))
            lane=left_lane+(right_lane-left_lane)*fraction
        result.append((t,action,lane,dy))
    edge=left+hold
    if not any(abs(event[0]-edge)<1e-9 for event in result):
        result.append((edge,'move',left_lane,0.))
    return sorted(result,key=lambda event:(event[0],{'down':0,'move':1,'up':2}[event[1]]))


def _settle_tail(sequence,start,tail,settle):
    if tail is None or not settle:return sequence
    left,right,left_lane,right_lane=tail[:4]
    left+=start;right+=start
    duration=right-left
    if duration<=1e-6:return sequence
    settle=min(settle,duration/4)
    arrive=right-settle
    accelerate=right-2*settle
    # Keep the original trajectory until the final 2*settle window. Reach the
    # endpoint at arrive, then retain the endpoint at the original node time.
    # All earlier visible/hidden nodes and the original release remain intact.
    result=[event for event in sequence if not(event[1]=='move' and accelerate+1e-9<event[0]<=right+1e-9)]
    steps=max(1,math.ceil(duration*120))
    times=[left+duration*(step/steps) for step in range(1,steps+1)
           if left+duration*(step/steps)>accelerate+1e-9]
    if not any(abs(t-arrive)<1e-9 for t in times):times.append(arrive)
    for t in sorted(times):
        virtual=t if t<=accelerate else min(right,accelerate+2*(t-accelerate))
        fraction=min(1,max(0,(virtual-left)/duration))
        lane=right_lane if t>=arrive-1e-9 else left_lane+(right_lane-left_lane)*fraction
        result.append((t,'move',lane,0.))
    if len(tail)==5:
        # A moving flick tail needs real directional movement at the musical
        # instant. Start its existing swipe at the settled endpoint, preserving
        # its full distance, monotonic direction and final release time.
        result=[(t-settle if t>right+1e-9 and action=='move' else t,action,lane,dy)
                for t,action,lane,dy in result if not (action=='move' and arrive+1e-9<t<=right+1e-9)]
    return sorted(result,key=lambda event:(event[0],{'down':0,'move':1,'up':2}[event[1]]))


def _allocate_gestures(gestures,tap_hold_ms=25,slide_settle_ms=0,slide_head_hold_ms=0,slide_release_ms=4):
    hold=_tap_hold(tap_hold_ms)
    settle=_slide_settle(slide_settle_ms)
    head_hold=_slide_head_hold(slide_head_hold_ms)
    tail_release=_slide_release(slide_release_ms)
    release_tuned=slide_release_ms!=4
    tuned=hold!=.025
    gestures=[(start,index,release,list(sequence),eligible,tail,head)
              for start,index,release,sequence,eligible,tail,head in gestures]
    if tuned:
        lane_events={}
        for start,index,release,sequence,eligible,tail,head in gestures:
            for t,action,lane,dy in sequence:
                if action in ('down','move') and abs(dy)<1e-8:
                    lane_events.setdefault(round(lane,8),[]).append((t,index))
        for values in lane_events.values():values.sort()
        adjusted=[]
        for start,index,release,sequence,eligible,tail,head in gestures:
            if eligible:
                release=start+hold
                candidates=lane_events.get(round(sequence[0][2],8),[])
                position=bisect.bisect_right(candidates,(start,math.inf))
                for next_time,other in candidates[position:]:
                    if other!=index:
                        gap=min(.004,(next_time-start)/2)
                        # Optional extension must never create a shorter tap
                        # than the existing 25ms baseline. Dense original notes
                        # retain their independent overlapping contact layout.
                        release=max(start+.025,min(release,next_time-gap))
                        break
                sequence[-1]=(release,'up',sequence[-1][2],sequence[-1][3])
            adjusted.append((start,index,release,sequence,eligible,tail,head))
        gestures=adjusted
    if release_tuned:
        heads={}
        for start,index,release,sequence,eligible,tail,head in gestures:
            heads.setdefault(round(sequence[0][2],8),[]).append((start,index))
        for values in heads.values():values.sort()
        adjusted=[]
        for start,index,release,sequence,eligible,tail,head in gestures:
            if tail is not None and len(tail)==4:
                end=start+tail[1]
                floor=end+.004
                release=end+tail_release
                candidates=heads.get(round(tail[3],8),[])
                position=bisect.bisect_left(candidates,(end,-math.inf))
                for next_time,other in candidates[position:]:
                    if other!=index:
                        release=max(floor,min(release,next_time-.004))
                        break
                sequence[-1]=(release,'up',sequence[-1][2],sequence[-1][3])
            adjusted.append((start,index,release,sequence,eligible,tail,head))
        gestures=adjusted
    gestures=[(start,index,release,
               _hold_head(_settle_tail(sequence,start,tail,settle),start,head,head_hold,tail,settle),
               eligible,tail,head)
              for start,index,release,sequence,eligible,tail,head in gestures]
    busy, free, next_finger = [], [], 0
    assigned=[]
    active={}
    for start, index, release, sequence, eligible,tail,head in sorted(gestures):
        while busy and busy[0][0] <= start:
            _, finger = heapq.heappop(busy)
            heapq.heappush(free, finger)
            active.pop(finger,None)
        if (tuned or release_tuned) and not free and next_finger>=10:
            # Only recover optional extension time. Preserve the original tap
            # 25ms or moving-normal-tail end+4ms, never shorten flick/static hold.
            choices=[]
            for finger,previous in active.items():
                old_start,old_release,old_sequence,old_floor=previous
                slack=start-old_floor
                if old_release>old_floor+1e-9 and slack>=.001-1e-9:
                    choices.append((old_release,finger,min(.004,slack)))
            if not choices:
                raise ChartError('Optional hold would exceed ten safe contacts')
            _,finger,gap=max(choices)
            old_start,old_release,old_sequence,old_floor=active.pop(finger)
            old_sequence[-1]=(min(old_release,start-gap),'up',old_sequence[-1][2],old_sequence[-1][3])
            busy=[entry for entry in busy if entry[1]!=finger]
            heapq.heapify(busy)
            heapq.heappush(free,finger)
        if free:
            finger = heapq.heappop(free)
        else:
            finger = next_finger
            next_finger += 1
        assigned.append((finger,sequence,eligible,tail,head))
        floor=(start+.025 if eligible and tuned else
               start+tail[1]+.004 if tail is not None and len(tail)==4 and release_tuned else release)
        active[finger]=(start,release,sequence,floor)
        extra_gap=.004 if (tuned or release_tuned) and release>floor+1e-9 else 0
        heapq.heappush(busy, (release+extra_gap, finger))
    result=[Touch(t,finger,action,lane,dy,eligible,tail,head) for finger,sequence,eligible,tail,head in assigned
            for t,action,lane,dy in sequence]
    # Previous release first when a contact is reused at the exact same time.
    return sorted(result, key=lambda e: (e.t, {'up': 0, 'down': 1, 'move': 2}[e.action], e.finger))


def retime_gestures(events,tap_hold_ms=25,*,slide_settle_ms=0,slide_head_hold_ms=0,slide_release_ms=4):
    """Retune compiler-proven taps/tails, then allocate safe contact lifecycles.

    Unmarked caller-supplied short gestures are never guessed to be taps.
    """
    _tap_hold(tap_hold_ms)
    _slide_settle(slide_settle_ms)
    _slide_head_hold(slide_head_hold_ms)
    _slide_release(slide_release_ms)
    if tap_hold_ms==25 and slide_settle_ms==0 and slide_head_hold_ms==0 and slide_release_ms==4:return events
    active={};gestures=[]
    for event in events:
        if event.action=='down':
            if event.finger in active:raise ChartError('Overlapping input contact')
            active[event.finger]=[]
        if event.finger not in active:raise ChartError('Unpaired input contact')
        active[event.finger].append(event)
        if event.action=='up':
            group=active.pop(event.finger)
            eligible=all(e.tap_eligible for e in group) and [e.action for e in group]==['down','up']
            gestures.append((group[0].t,len(gestures),group[-1].t,
                [(e.t,e.action,e.lane,e.dy) for e in group],eligible,group[0].slide_tail,group[0].slide_head))
    if active:raise ChartError('Unreleased input contact')
    return _allocate_gestures(gestures,tap_hold_ms,slide_settle_ms,slide_head_hold_ms,slide_release_ms)


def retime_taps(events,tap_hold_ms=25):
    return retime_gestures(events,tap_hold_ms)


class SongBook:
    def __init__(self, data_root: Path, overlay: Path = None, *, chart_delay_path=None, public_downloads=False):
        self.data_root = Path(data_root)
        self.public_downloads = public_downloads is True
        self._metadata = json.loads((self.data_root / 'all.5.json').read_text(encoding='utf-8-sig'))
        bands_path = self.data_root / 'all.1.json'
        self._bands = json.loads(bands_path.read_text(encoding='utf-8-sig')) if bands_path.exists() else {}
        self.overlay = Path(overlay) if overlay else None
        self._load_chart_delays(chart_delay_path if chart_delay_path is not None else
                                self.overlay.parent/'单曲偏移.json' if self.overlay else None)
        if self.overlay and (self.overlay / 'all.5.json').is_file():
            self._metadata.update(json.loads((self.overlay / 'all.5.json').read_text(encoding='utf-8-sig')))
        self._charts = {}
        self._online_charts = {}
        self._generated_charts = {}
        score_root = self.data_root / 'assets' / 'star' / 'forassetbundle' / 'startapp' / 'musicscore'
        if not score_root.is_dir() and not self.public_downloads:
            raise FileNotFoundError('Local musicscore directory not found: %s' % score_root)
        for p in sorted(score_root.rglob('*.ssmc')):
            m = re.search(r'_(easy|normal|hard|expert|special)$', p.stem, re.I)
            if m and p.parent.name.isdigit():
                key = (int(p.parent.name), m[1].lower())
                prefix = re.match(r'^(\d+)_', p.stem)
                if prefix and int(prefix[1]) != key[0]:
                    raise ChartError('Chart prefix and directory disagree: %s' % p)
                if key in self._charts:
                    raise ChartError('Ambiguous duplicate chart: %s' % (key,))
                self._charts[key] = p
        if self.overlay and (self.overlay / 'charts').is_dir():
            for p in (self.overlay / 'charts').glob('*/*.json'):
                if p.parent.name.isdigit() and p.stem.lower() in DIFFICULTIES:
                    self._online_charts[(int(p.parent.name), p.stem.lower())] = p

    def _load_chart_delays(self,path):
        from chart_delays import load
        self.chart_delay_path=Path(path) if path is not None else None
        self._chart_delay_error=None
        try:self._chart_delays=load(path)
        except (OSError,ValueError,TypeError) as exc:
            self._chart_delays={};self._chart_delay_error=str(exc)

    def chart_delay_ms(self,sid,diff,region):
        """Pure snapshot getter. Positive ms delays, negative ms advances.

        No file reads, metadata guesses, global-delay changes or learned values.
        Corrupt configuration fails explicitly instead of silently playing zero.
        """
        from chart_delays import key
        identity=key(sid,diff,region)
        if self._chart_delay_error:raise ChartError('单曲偏移设置无法确认：'+self._chart_delay_error)
        return float(self._chart_delays.get(identity,0.))

    def with_chart_delay_snapshot(self):
        result=copy.copy(self);result._chart_delays=dict(self._chart_delays)
        return result

    def with_chart_delay_file(self,path):
        result=self.with_chart_delay_snapshot();result._load_chart_delays(path)
        return result

    def search(self, text: str, include_unavailable: bool = False) -> List[Song]:
        query = text.strip().casefold()
        result = []
        for sid, info in self._metadata.items():
            song_id = int(sid)
            if not include_unavailable and not self.difficulties(song_id):
                continue
            titles = [s for s in info.get('musicTitle', []) if s]
            bands = self._bands.get(str(info.get('bandId')), {}).get('bandName', [])
            haystack = ' '.join([sid] + titles + [s for s in bands if s]).casefold()
            if not query or query in haystack:
                title = next((s for s in info.get('musicTitle', [])[3:4] if s), titles[0] if titles else sid)
                result.append(Song(song_id, title))
        return sorted(result, key=lambda s: s.id)

    def difficulties(self, song_id: int) -> List[str]:
        return [d for d in DIFFICULTIES if (int(song_id), d) in self._charts or (int(song_id), d) in self._online_charts]

    def official_chart_path(self, song_id, difficulty):
        """Find an official JSON cache, including downloads since this snapshot.

        This getter performs no network access or writes. Playback preference
        remains SSMC; micro numbering independently requires official JSON.
        """
        if isinstance(song_id, bool) or not isinstance(song_id, int) or song_id <= 0 or difficulty not in DIFFICULTIES:
            raise ChartError('Invalid official chart identity')
        path = self._online_charts.get((song_id, difficulty))
        if path is None and self.overlay is not None:
            path = self.overlay / 'charts' / str(song_id) / (difficulty + '.json')
        return Path(path) if path is not None and Path(path).is_file() else None

    def upstream_chart_path(self, song_id, difficulty):
        key = (song_id, difficulty)
        if key in self._charts:
            return self._charts[key]
        source = self.official_chart_path(song_id, difficulty)
        if source is None or self.overlay is None:
            return None
        path = cache_bestdori_ssmc(source, self.overlay / 'generated-ssmc' / str(song_id) / (difficulty + '.ssmc'))
        if path is not None:
            self._generated_charts[key] = path
        return path

    def ensure_available_chart(self, song_id, difficulty, stop=None):
        """Only public-distribution books may fetch an actual recognized draw."""
        key = (song_id, difficulty)
        if key in self._charts:
            return
        source = self.official_chart_path(song_id, difficulty)
        if source is None:
            if not self.public_downloads or self.overlay is None:
                raise ChartError('实际抽选歌曲缺少本地谱面：#%s / %s' % key)
            if str(song_id) not in self._metadata:
                raise ChartError('实际歌曲不在公开目录内，不能猜测下载身份')
            from updates import download_chart
            source = download_chart(self.overlay, song_id, difficulty, stop)
        self._online_charts[key] = Path(source)
        # A one-node flick intentionally stays JSON-only: SSMC v1 cannot
        # represent its excluded-tap marker without changing gesture semantics.
        self.upstream_chart_path(song_id, difficulty)

    def opening_arrows(self, song_id, difficulty):
        """Lanes and on-screen colours when every opening head is a horizontal flick."""
        path = self._charts.get((song_id,difficulty))
        try:
            rows = read_chart(path) if path else None
        except ChartError:
            rows = None
        if rows is None:
            source = self.official_chart_path(song_id,difficulty)
            if source is None:
                return ()
            rows, _ = _bestdori_rows(json.loads(source.read_text(encoding='utf-8-sig')))
        if not rows:
            return ()
        start = min(row[0] for row in rows)
        arrows = []
        for t,x,_,angle,kind,*_ in rows:
            if abs(t-start) > .001:
                continue
            if kind != 13 or not (math.isclose(angle,0,abs_tol=1e-6) or math.isclose(angle,math.pi,abs_tol=1e-6)):
                return ()
            arrows.append((round(6*x), 'orange' if abs(angle)<1e-6 else 'purple'))
        return tuple(arrows)

    def visual_timing_nodes(self, song_id, difficulty):
        """Use actual chart coordinates, independently of the touch schedule."""
        path = self.official_chart_path(song_id,difficulty)
        native = self._charts.get((song_id,difficulty))
        try:
            rows = read_chart(native) if native else None
        except ChartError:
            if path is None:raise
            rows = None
        try:
            raw=json.loads(path.read_text(encoding='utf-8-sig')) if path else None
            return visual_timing_nodes(rows,raw)
        except (OSError,ValueError,TypeError,KeyError,IndexError):
            if rows is None:raise
            return visual_timing_nodes(rows,None)

    def events(self, song_id: int, difficulty: str, *, tap_hold_ms=25,slide_settle_ms=0,slide_head_hold_ms=0,slide_release_ms=4) -> List[Touch]:
        key = (int(song_id), difficulty.strip().lower())
        if key in self._charts:
            try:
                return compile_chart(self._charts[key],tap_hold_ms=tap_hold_ms,slide_settle_ms=slide_settle_ms,slide_head_hold_ms=slide_head_hold_ms,slide_release_ms=slide_release_ms)
            except ChartError:
                if key not in self._online_charts:
                    raise
        source = self.official_chart_path(*key)
        if source is not None:
            return compile_bestdori(json.loads(source.read_text(encoding='utf-8-sig')),tap_hold_ms=tap_hold_ms,slide_settle_ms=slide_settle_ms,slide_head_hold_ms=slide_head_hold_ms,slide_release_ms=slide_release_ms)
        raise ChartError('Local chart unavailable: %s / %s' % key)

def visual_timing_nodes(rows, raw):
    official = [(hit['time'],hit['lane']-1) for hit in bestdori_hit_nodes(raw)] if raw is not None else []
    if rows is None:
        return official
    # SSMC does not distinguish a visible slide tick from a hidden control
    # point. Keep its own timestamps, and corroborate middle nodes with JSON.
    visible = {(round(t,3),round(lane,3)) for t,lane in official}
    return [(row[0],row[1]*6) for row in rows if row[4]!=0 or
            (round(row[0],3),round(row[1]*6,3)) in visible]


def bestdori_hit_nodes(raw):
    """Official optimizer 83867b14 ordering; hidden motion nodes are not hits.

    source=(top-level index, connection index or -1). Values are seconds,
    BD offsets are 60 Hz frame units. Stable source order resolves remaining ties.
    """
    if isinstance(raw, dict):raw=raw.get('chart',raw.get('notes'))
    if not isinstance(raw,list):raise ChartError('Bestdori chart must be a list')
    bpms=sorted((float(v['beat']),float(v['bpm'])) for v in raw if v.get('type')=='BPM')
    if not bpms or bpms[0][0]!=0:raise ChartError('Official optimizer requires beat-zero BPM')
    def seconds(beat):
        beat=float(beat);elapsed=0.;previous=0.;tempo=bpms[0][1]
        if not math.isfinite(beat) or beat<0:raise ChartError('Invalid beat')
        for at,value in bpms[1:]:
            if at>beat:break
            elapsed+=(at-previous)*60/tempo;previous,tempo=at,value
        return elapsed+(beat-previous)*60/tempo
    hits=[]
    def add(point,kind,source,skill=True):
        hits.append(dict(time=seconds(point['beat']),kind=kind,lane=float(point['lane'])+1,
                         skill=bool(point.get('skill',False)) if skill else False,source=source))
    for i,item in enumerate(raw):
        kind=item.get('type')
        if kind=='Single':add(item,'flick' if item.get('flick') else 'tap',(i,-1))
        elif kind=='Directional':add(item,'directional',(i,-1),False)
        elif kind=='Long':
            points=item['connections']
            if len(points)!=2:raise ChartError('Official Long requires two nodes')
            add(points[0],'long_start',(i,0));add(points[1],'long_flick' if points[1].get('flick') else 'long_end',(i,1))
        elif kind=='Slide':
            points=item['connections']
            for j,point in enumerate(points):
                if point.get('hidden'):continue
                name='slide_start' if j==0 else ('slide_flick' if point.get('flick') else 'slide_end') if j==len(points)-1 else 'slide_tick'
                add(point,name,(i,j),name!='slide_tick')
    hits.sort(key=lambda v:(v['time'],v['skill']))
    for i,hit in enumerate(hits,1):hit['index']=i
    return hits


def _bestdori_rows(raw, *, note_time_overrides=None):
    """Compile Bestdori chart JSON. BPM integration starts at beat zero.

    Supported data: BPM, Single, Long, Slide (hidden nodes define motion),
    Directional and isolated one-point slides. Unknown gameplay types fail closed; System records containing
    known timing metadata or audio cues are ignored. No network or file writes occur.
    """
    if isinstance(raw, dict):
        raw = raw.get('chart', raw.get('notes'))
    if not isinstance(raw, list):
        raise ChartError('Bestdori chart must be a list')
    bpms = []
    for item in raw:
        if not isinstance(item, dict):
            raise ChartError('Invalid Bestdori event')
        if item.get('type') == 'BPM' or (item.get('type') == 'System' and 'bpm' in item):
            beat, bpm = float(item.get('beat', 0)), float(item['bpm'])
            if not (math.isfinite(beat) and beat >= 0 and math.isfinite(bpm) and bpm > 0):
                raise ChartError('Invalid BPM event')
            bpms.append((beat, bpm))
    bpms.sort()
    if not bpms or bpms[0][0] != 0:
        raise ChartError('A beat-zero BPM event is required')
    def seconds(beat):
        beat = float(beat)
        if not math.isfinite(beat) or beat < 0:
            raise ChartError('Invalid beat')
        elapsed, previous, tempo = 0.0, 0.0, bpms[0][1]
        for at, value in bpms[1:]:
            if at > beat:
                break
            elapsed += (at - previous) * 60 / tempo
            previous, tempo = at, value
        return elapsed + (beat - previous) * 60 / tempo
    def lane(item):
        value = float(item['lane'])
        if not math.isfinite(value) or not -.5 <= value <= 6.5:
            raise ChartError('Invalid Bestdori lane')
        return value / 6
    def angle(item):
        direction = item.get('direction', 'Up')
        if direction not in ('Up', 'Left', 'Right'):
            raise ChartError('Unsupported direction: %s' % direction)
        return {'Up': math.pi / 2, 'Left': math.pi, 'Right': 0.0}[direction]
    overrides={}
    if note_time_overrides is not None:
        hits=bestdori_hit_nodes(raw)
        if not isinstance(note_time_overrides,dict):raise ChartError('Invalid note time overrides')
        by_index={h['index']:h for h in hits}
        for index,value in note_time_overrides.items():
            if isinstance(index,bool) or not isinstance(index,int) or index not in by_index:raise ChartError('Unknown hit index')
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value<0:raise ChartError('Invalid override time')
            overrides[by_index[index]['source']]=float(value)
    def at(point,source):return overrides.get(source,seconds(point['beat']))
    if overrides:
        onsets=[]
        for source_index,item in enumerate(raw):
            if item.get('type') in ('Single','Directional'):
                onsets.append((seconds(item['beat']),at(item,(source_index,-1)),float(item['lane'])))
            elif item.get('type') in ('Long','Slide'):
                points=item['connections']
                adjusted=[at(point,(source_index,n)) for n,point in enumerate(points)]
                if any(a>=b-1e-7 for a,b in zip(adjusted,adjusted[1:])):
                    raise ChartError('Offset crosses visible/hidden chain node')
                if points:onsets.append((seconds(points[0]['beat']),adjusted[0],float(points[0]['lane'])))
        for i,a in enumerate(onsets):
            for b in onsets[i+1:]:
                if abs(a[2]-b[2])>1e-7 or abs(a[0]-b[0])<1e-7:continue
                if (a[0]-b[0])*(a[1]-b[1])<=0:raise ChartError('Offset crosses same-lane onset')
    rows = []
    excluded_taps=set()
    for source_index,item in enumerate(raw):
        kind = item.get('type')
        if kind in ('BPM', 'System'):
            if kind == 'System' and not ('bpm' in item or 'timeScale' in item or 'data' in item):
                raise ChartError('Unsupported System event')
            continue
        if kind in ('Single', 'Directional'):
            flick = item.get('flick', False) or kind == 'Directional'
            rows.append((at(item,(source_index,-1)), lane(item), 1 / 6, angle(item) if flick else math.nan, 13 if flick else 1, -1, -1, -1))
        elif kind in ('Slide', 'Long'):
            points = item.get('connections')
            if not isinstance(points, list) or not points:
                raise ChartError('Slide requires connections')
            if len(points) == 1:
                point = points[0]
                if point.get('flick',False):excluded_taps.add(len(rows))
                rows.append((at(point,(source_index,0)), lane(point), 1 / 6, math.nan, 7, -1, -1, -1))
                continue
            root = len(rows)
            for n, point in enumerate(points):
                index = len(rows)
                last = n == len(points) - 1
                flick = point.get('flick', False)
                if n == 0 and flick:
                    raise ChartError('Unsupported slide start flick')
                if not last and n and flick:
                    raise ChartError('Unsupported intermediate flick')
                note_kind = 3 if n == 0 else (12 if flick else 4) if last else 0
                rows.append((at(point,(source_index,n)), lane(point), 1 / 6, angle(point) if flick else math.nan, note_kind, index - 1 if n else -1, -1 if last else index + 1, root if n else -1))
            if any(rows[j][0] > rows[j + 1][0] for j in range(root, len(rows) - 1)):
                raise ChartError('Backwards slide')
        else:
            raise ChartError('Unsupported Bestdori note type: %s' % kind)
    return rows, excluded_taps


def compile_bestdori(raw, *, tap_hold_ms=25,slide_settle_ms=0,slide_head_hold_ms=0,slide_release_ms=4,note_time_overrides=None) -> List[Touch]:
    rows, excluded_taps = _bestdori_rows(raw, note_time_overrides=note_time_overrides)
    return _compile_rows(rows,tap_hold_ms=tap_hold_ms,slide_settle_ms=slide_settle_ms,
                         slide_head_hold_ms=slide_head_hold_ms,slide_release_ms=slide_release_ms,excluded_taps=excluded_taps)


def cache_bestdori_ssmc(source, target):
    """Cache the same double-precision rows used by JSON playback, atomically.

    JSON remains authoritative. Unknown/special gestures never get approximated.
    The source and output hashes prevent stale or modified cache reuse.
    """
    source, target = Path(source), Path(target)
    payload = source.read_bytes()
    source_sha = hashlib.sha256(payload).hexdigest()
    evidence = target.with_suffix('.source.json')
    if target.is_file() and evidence.is_file():
        try:
            receipt = json.loads(evidence.read_text('utf-8'))
            if (receipt.get('schema') == 1 and receipt.get('source_sha256') == source_sha and
                    receipt.get('ssmc_sha256') == hashlib.sha256(target.read_bytes()).hexdigest()):
                read_chart(target)
                return target
        except (OSError, ValueError, TypeError):
            pass
    rows, excluded = _bestdori_rows(json.loads(payload.decode('utf-8-sig')))
    # excluded_taps carries a semantic bit absent from the SSMC v1 wire format.
    if excluded:
        return None
    _compile_rows(rows)  # Validate all lifecycles before exposing a cache.
    binary = b'SSMC' + struct.pack('<HI', 1, len(rows)) + bytes(6) + b''.join(ROW.pack(*row) for row in rows)
    target.parent.mkdir(parents=True, exist_ok=True)
    def atomic(path, value):
        fd, name = tempfile.mkstemp(prefix='.' + path.name, dir=path.parent)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(value);stream.flush();os.fsync(stream.fileno())
            os.replace(name, path)
        finally:
            if os.path.exists(name):os.unlink(name)
    atomic(target, binary)
    atomic(evidence, json.dumps({'schema':1, 'source_sha256':source_sha,
                               'ssmc_sha256':hashlib.sha256(binary).hexdigest()}, sort_keys=True).encode('utf-8'))
    return target
