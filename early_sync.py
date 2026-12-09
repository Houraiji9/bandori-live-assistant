"""Optional, reference-gated correction of an early first-note phase error.

Uses the existing decoded-frame observer from live_sync: no adb, extra capture
connection, frame consumer, touch, or mutation of the original rise ClockFit.
The reference is a distribution from an explicitly selected, proved AP run with
the same observer/geometry/delay. It is not a universal visual-latency constant.
Insufficient evidence means zero adjustment. A proposal is not judgment proof.
"""
from dataclasses import dataclass
from collections import defaultdict,deque
from pathlib import Path
import ast
import bisect
import hashlib
import json
import math
import statistics
import re
import sys

from live_sync import LivePhaseTracker


def _fingerprint(options):
    return (int(options.song),str(options.diff),str(options.region),float(options.delay_ms),
            tuple(round(float(v),8) for v in options.lanes()),round(float(options.touch_y),8))


@dataclass(frozen=True)
class APReference:
    center: float
    mad: float
    lower: float
    upper: float
    samples: int
    configuration: tuple
    window: tuple=(4.,40.)
    source: str='explicit AP observations'
    proof: str=''
    observer: str='live_sync.LaneROI+_BarTracker/v1'
    run_count: int=1
    conditions: tuple=()
    environment: tuple=()

    @classmethod
    def from_samples(cls,observations,options,*,source,proof,window=(4.,40.)):
        # Observations are (chart seconds, residual milliseconds), as emitted
        # by the existing diagnostic log. No correction is trained from MISS.
        values=[float(residual)/1000 for chart,residual in observations
                if window[0]<=float(chart)<=window[1] and math.isfinite(float(residual))]
        if len(values)<8:raise ValueError('AP reference needs eight early samples')
        center=statistics.median(values)
        mad=statistics.median(abs(value-center) for value in values)
        if mad>.012 or abs(center)>.080:
            raise ValueError('AP reference distribution is too noisy or displaced')
        band=max(.012,2*mad)
        return cls(center,mad,center-band,center+band,len(values),_fingerprint(options),
                   tuple(window),source,proof)


def load_ap_reference(log_path,result_json,options,*,window=(4.,40.),expected_notes=None):
    """Read selected AP evidence, binding it to caller-confirmed run settings.

    The log lacks historic ROI settings: caller must select the actual options
    of that AP run. Runtime mismatches disable the observer. A single AP run is
    an initial reference, not population calibration or an acceptance claim.
    """
    log_path,result_json=Path(log_path),Path(result_json)
    record=json.loads(result_json.read_text(encoding='utf-8'))
    counts=record.get('counts',{})
    perfect=counts.get('perfect')
    if not (record.get('ap') is True and type(perfect) is int and perfect>0
            and counts==dict(perfect=perfect,great=0,good=0,bad=0,miss=0)
            and record.get('max_combo')==perfect
            and (expected_notes is None or perfect==expected_notes)):
        raise ValueError('Selected evidence does not prove a complete nonzero AP')
    latest=None;observations=None;scope=None
    text=log_path.read_text(encoding='utf-8')
    if len(text)>2*1024*1024:raise ValueError('Diagnostic log too large')
    expected_png=str(result_json.with_suffix('.png').resolve())
    for line in text.splitlines():
        match=re.search(r'等待首音符\s*·\s*#(\d+)\s*/\s*([A-Za-z]+)',line)
        if match:scope=(int(match[1]),match[2].lower())
        marker='抽样（谱面秒，偏移 ms）'
        if marker in line:
            payload=line.split(marker,1)[1]
            if len(payload)>65536:raise ValueError('Observation sample too large')
            latest=ast.literal_eval(payload)
        if expected_png in line and ' · 全P · ' in line:
            if scope!=(int(options.song),str(options.diff)):
                raise ValueError('AP log song/difficulty differs from selected options')
            observations=latest
            break
    if not isinstance(observations,list) or len(observations)>4096:
        raise ValueError('No matching AP observation block')
    digest=hashlib.sha256(log_path.read_bytes()).hexdigest()
    return APReference.from_samples(observations,options,source=str(log_path.resolve())+' sha256='+digest,
                                    proof=str(result_json.resolve()),window=window)


BUILTIN_PRESET=Path(__file__).parent/'presets'/'cn'/'challenge_789'/'early_ap_reference.json'


def _builtin_parameters(options):
    return {'song':int(options.song),'difficulty_code':{'expert':3}.get(options.diff,-1),
        'region_code':{'cn':0}.get(options.region,-1),'profile_code':{'AP':0}.get(options.profile,-1),
        **{key:float(getattr(options,key)) for key in ('center','gap','touch_y','detect_y','sensitivity',
            'delay_ms','tap_hold_ms','slide_settle_ms','slide_head_hold_ms','slide_release_ms','jitter')},
        'live_sync':int(bool(options.live_sync)),'precise_wait':int(bool(options.precise_wait))}


def _merge_ap_runs(runs,window):
    centers=[];deviations=[];rolling=[];total=0
    seen=set()
    for run in runs:
        signature=run['result_sha256']
        if signature in seen:raise ValueError('Duplicate AP run')
        seen.add(signature)
        if (run.get('song')!=789 or run.get('difficulty')!='expert' or run.get('ap') is not True or
                run.get('counts')!=dict(perfect=880,great=0,good=0,bad=0,miss=0) or run.get('max_combo')!=880):
            raise ValueError('Builtin run is not the proved 880-note AP')
        values=[]
        for chart,residual in run['samples_ms']:
            if not all(type(v) in (int,float) and math.isfinite(v) for v in (chart,residual)):
                raise ValueError('Nonfinite calibration sample')
            if window[0]<=chart<=window[1]:values.append(residual/1000)
        if len(values)<5:raise ValueError('Too few independent run samples')
        median=statistics.median(values)
        centers.append(median)
        deviations.append(statistics.median(abs(value-median) for value in values))
        rolling.extend(statistics.median(values[i:i+3]) for i in range(len(values)-2))
        total+=len(values)
    if len(centers)<3:raise ValueError('Three separate proved AP runs required')
    center=statistics.median(centers)  # More logged points never overweight one run.
    mad=statistics.median(deviations)
    between=statistics.median(abs(value-center) for value in centers)
    band=max(.012,2*mad,2*between)
    lower=min(center-band,min(rolling)-.008,min(centers)-.012)
    upper=max(center+band,max(rolling)+.008,max(centers)+.012)
    if abs(center)>.080 or upper-lower>.100:raise ValueError('AP reference too uncertain')
    return center,mad,lower,upper,total


def has_builtin_reference(options):
    """Check the bundled profile's identity before querying display timing."""
    try:
        expected = json.loads(BUILTIN_PRESET.read_text(encoding='utf8'))['calibration']['parameters']
        actual = _builtin_parameters(options)
        return set(actual)==set(expected) and all(abs(actual[k]-expected[k])<=1e-8 for k in actual)
    except (OSError,KeyError,TypeError,ValueError):
        return False


def load_builtin_reference(options,*,frame_size=None,backend=None,refresh_hz=None,preset_path=None):
    """Portable pure-data AP preset; unknown/mismatched conditions return None.

    Caller supplies actual selected MuMu backend, current frame dimensions and
    previously verified refresh Hz. This function performs no adb/device calls.
    Check refresh before playback (or use a verified cache), never on its timer.
    File paths in provenance are labels only; no original log/image is opened.
    """
    try:
        path=Path(preset_path) if preset_path is not None else BUILTIN_PRESET
        payload=json.loads(path.read_text(encoding='utf-8'))
        if payload.get('schema')!=1 or payload.get('preset_id')!='cn-789-expert-ap-mumu120-delay-24':return None
        calibration=payload['calibration']
        digest=hashlib.sha256(json.dumps(calibration,ensure_ascii=False,sort_keys=True,
            separators=(',',':'),allow_nan=False).encode('utf-8')).hexdigest()
        if digest!=payload['calibration_sha256']:return None
        expected=calibration['parameters'];actual=_builtin_parameters(options)
        if not all(type(v) in (int,float) and math.isfinite(v) for v in expected.values()):return None
        if set(actual)!=set(expected) or any(type(v) not in (int,float) or not math.isfinite(v)
                or abs(v-float(expected[key]))>1e-8 for key,v in actual.items()):return None
        display=calibration['display']
        if tuple(frame_size or ())!=(display['width'],display['height']) or backend!=display['backend']:return None
        if sys.platform!=display['host_platform'] or type(refresh_hz) not in (int,float) or not math.isfinite(refresh_hz):return None
        if abs(refresh_hz-display['refresh_hz'])>display['refresh_tolerance_hz']:return None
        if calibration['observer']!='live_sync.LaneROI+_BarTracker/v1':return None
        window=tuple(calibration['window'])
        if window!=(4,30):return None
        center,mad,lower,upper,total=_merge_ap_runs(calibration['runs'],window)
        return APReference(center,mad,lower,upper,total,_fingerprint(options),window,
            source='builtin:'+payload['preset_id']+' sha256='+digest,
            proof='three separately proved 880P/max880 runs; embedded numeric evidence',
            observer=calibration['observer'],run_count=len(calibration['runs']),
            conditions=tuple(sorted(expected.items())),
            environment=(display['width'],display['height'],backend,float(refresh_hz)))
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError):
        return None


class EarlyPhaseEvidence:
    """Pure phase model: two independent early multi-lane batches or no change."""
    def __init__(self,raw,clock,reference,*,max_correction=.040):
        self.clock,self.reference=clock,reference
        self.max_correction=float(max_correction)
        if not 0<self.max_correction<=.060:raise ValueError('Unsafe correction bound')
        self.by_lane=defaultdict(list)
        for event in raw:
            if event.action=='down':self.by_lane[int(round(event.lane))].append(float(event.t))
        for values in self.by_lane.values():values.sort()
        self.used=set();self.last_index={};self.samples=deque(maxlen=60)
        self.baseline=reference.center  # diagnostic AP anchor, not a learned initial error
        self.correction=0.;self.target=None;self.pending=None
        self.reason='waiting for early independent observations'
        self.suspended_until=-math.inf;self.last_update=-math.inf
        self.details={}

    def suspend(self,now,reason):
        self.samples.clear();self.pending=None
        if self.target is not None:self.target=self.correction
        self.suspended_until=float(now)+1.
        self.reason=reason  # Existing correction is never reset abruptly.

    def _advance(self,now):
        if self.target is not None and now-self.last_update>=.20:
            change=max(-.004,min(.004,self.target-self.correction))
            self.correction+=change;self.last_update=now
        return self.correction

    def observe(self,lane,crossing,quality=1.):
        if not math.isfinite(crossing) or quality<.95 or crossing<self.suspended_until:
            return self.correction
        chart=self.clock.chart(crossing)
        if self.target is not None:return self._advance(crossing)
        if not self.reference.window[0]-.2<=chart<=min(25.,self.reference.window[1]):
            self.reason='outside early fitting window; original rise clock retained'
            return self.correction
        lane=int(lane);refs=self.by_lane.get(lane,[])
        at=bisect.bisect_left(refs,chart)
        choices=sorted((abs(crossing-self.clock.wall(refs[i])),i)
                       for i in (at-1,at) if 0<=i<len(refs))
        if not choices or choices[0][0]>.120:return self.correction
        if len(choices)>1 and choices[1][0]-choices[0][0]<.035:
            self.reason='ambiguous repeated-lane match';return self.correction
        index=choices[0][1];key=(lane,index)
        if key in self.used or index<=self.last_index.get(lane,-1):return self.correction
        self.used.add(key);self.last_index[lane]=index
        residual=crossing-self.clock.wall(refs[index])
        self.samples.append((crossing,residual,lane,refs[index]))
        while self.samples and crossing-self.samples[0][0]>8:self.samples.popleft()
        # Chords count as one timing group, preventing one large chord from
        # manufacturing independent support. Each group has one median vote.
        groups=defaultdict(list)
        for sample in self.samples:groups[round(sample[3]/.008)].append(sample)
        votes=[statistics.median(s[1] for s in group) for group in groups.values()]
        if len(self.samples)<12 or len(groups)<8 or len({s[2] for s in self.samples})<3:
            self.reason='need twelve onsets, eight timing groups, three lanes';return self.correction
        if self.samples[-1][3]-self.samples[0][3]<2.5:return self.correction
        median=statistics.median(votes)
        mad=statistics.median(abs(value-median) for value in votes)
        inliers=[s for s in self.samples if abs(s[1]-median)<=.022]
        if mad>.012 or len(inliers)<math.ceil(.8*len(self.samples)):
            self.reason='early residuals too inconsistent';return self.correction
        lane_values=defaultdict(list)
        for s in inliers:lane_values[s[2]].append(s[1])
        medians=[statistics.median(values) for values in lane_values.values() if len(values)>=2]
        if len(medians)<3 or max(medians)-min(medians)>.020:
            self.reason='lanes do not agree on a common offset';return self.correction
        self.details={'median_ms':median*1000,'mad_ms':mad*1000,'groups':len(groups),
                      'onsets':len(self.samples),'lanes':len(lane_values),
                      'reference_band_ms':[self.reference.lower*1000,self.reference.upper*1000]}
        if self.reference.lower<=median<=self.reference.upper:
            self.pending=None;self.reason='inside proven AP band; rise unchanged'
            return self.correction
        desired=max(-self.max_correction,min(self.max_correction,median-self.reference.center))
        if self.pending is None or desired*self.pending['desired']<=0 or abs(median-self.pending['median'])>.012:
            self.pending={'desired':desired,'median':median,'last_chart':max(s[3] for s in self.samples)}
            self.reason='first candidate; require a separate supporting batch'
            return self.correction
        independent=[s for s in self.samples if s[3]>self.pending['last_chart']+.001]
        if (len(independent)<6 or len({s[2] for s in independent})<3 or
                max(s[3] for s in independent)-min(s[3] for s in independent)<.5):
            return self.correction
        independent_median=statistics.median(s[1] for s in independent)
        if abs(independent_median-self.pending['median'])>.012:
            self.pending=None;self.reason='independent batch rejected offset';return self.correction
        self.target=desired
        self.reason='early common offset supported; bounded slew, original clock immutable'
        return self._advance(crossing)


class EarlySyncObserver(LivePhaseTracker):
    """Context API: add correction_seconds() to existing playback deadlines.

    Disabled by default. Uses only an already decoded snapshot, at <=24Hz.
    The established live-sync drift term may remain separate; neither mutates
    the first-note rise clock. Do not replace rise or subtract user delay twice.
    """
    def __init__(self,device,options,raw,clock,reference=None,*,enabled=False):
        valid=(isinstance(reference,APReference) and reference.configuration==_fingerprint(options)
               and getattr(options,'profile',None)=='AP')
        if valid and reference.conditions:
            try:valid=all(abs(_builtin_parameters(options)[key]-value)<=1e-8 for key,value in reference.conditions)
            except (ValueError,TypeError,KeyError,AttributeError):valid=False
        super().__init__(device,options,raw,clock,enabled=bool(enabled and valid))
        self.reference=reference
        if valid:self.model=EarlyPhaseEvidence(raw,clock,reference)
        elif enabled:self._error='missing/mismatched proved AP reference; original rise retained'

    def diagnostics(self):
        result=super().diagnostics()
        result['early_evidence']=dict(getattr(self.model,'details',{}))
        result['target_seconds']=getattr(self.model,'target',None)
        result['reference_source']=self.reference.source if self.reference else None
        result['reference_samples']=self.reference.samples if self.reference else 0
        result['reference_runs']=self.reference.run_count if self.reference else 0
        result['reference_environment']=self.reference.environment if self.reference else ()
        result['reference_limitation']='selected proved AP distribution; not population or end-to-end latency calibration'
        result['end_to_end_latency_known']=False
        return result
