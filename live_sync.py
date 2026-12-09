"""Optional read-only visual phase monitor; disabled unless options.live_sync.

Use `with LivePhaseTracker(device, options, raw, clock) as phase:` and add
phase.correction_seconds() to clock.wall(t). No device/control methods are called.
The sender only reads one locked float. Detection runs on a daemon at <=24Hz.
Initial evidence failure returns 0; after evidence loss an existing correction is
frozen (never snapped to zero). This is experimental and requires real validation.
"""
import bisect
import math
import statistics
import threading
import time
import copy
import dataclasses
import hashlib
import json
from pathlib import Path
import sys
import types
from collections import defaultdict,deque
import cv2
import numpy as np


class LivePhaseUnhealthy(RuntimeError):
    """A read-only failure detector confirmed a fresh, persistent failure page."""


def startup_phase_diagnostic(downs, observations, clock):
    """Conservative *diagnostic*, never a clock correction or stop decision.

    A video backlog can produce exactly the same crossings as game slowdown.
    Evaluate a bounded, early multilaned pattern, retaining that ambiguity.
    """
    if not downs or clock is None:return {'suspected':False,'reason':'insufficient evidence'}
    first=min(n['t'] for n in downs);refs=defaultdict(list)
    for n in downs:
        if n['t']<=first+10:refs[round(n['lane'])].append(n['t'])
    rows=[(lane,clock.chart(crossing)) for lane,crossing in observations
          if first+2<=clock.chart(crossing)<=first+8][-128:]
    if len(rows)<16 or len({l for l,t in rows})<3 or max(t for l,t in rows)-min(t for l,t in rows)<2:
        return {'suspected':False,'reason':'insufficient independent early evidence','observations':len(rows)}
    def fit(shift):
        matches=[]
        for lane,t in rows:
            candidates=refs.get(lane,())
            if not candidates:continue
            note=min(candidates,key=lambda r:abs(t-shift-r))
            if abs(t-shift-note)<=.050:matches.append((lane,note,t-note))
        return matches
    baseline=fit(0.)
    best=max((fit(i*.01) for i in range(-50,51)),key=lambda v:len(v))
    distinct={(l,t) for l,t,r in best};offset=statistics.median(r for l,t,r in best) if best else 0.
    suspected=(len(best)>=.85*len(rows) and len(best)-len(baseline)>=8 and len(distinct)>=12 and abs(offset)>.120)
    return {'suspected':suspected,'observations':len(rows),'large_offset_matches':len(best),
            'zero_offset_matches':len(baseline),'distinct_contacts':len(distinct),
            'offset_ms':offset*1000,'automatic_abort':False,
            'reason':'crossing delay cannot distinguish game phase from video backlog'}


def controller_runtime_fingerprint(controller):
    """Fingerprint loaded method bytecode, even if its .py file changes mid-run."""
    cls=controller if isinstance(controller,type) else type(controller)
    digest=hashlib.sha256()
    def stable_code(code):
        return [code.co_code.hex(),code.co_argcount,code.co_kwonlyargcount,code.co_flags,
            code.co_names,code.co_varnames,code.co_freevars,code.co_cellvars,
            [stable_code(x) if isinstance(x,types.CodeType) else repr(x) for x in code.co_consts]]
    for name,value in sorted(cls.__dict__.items()):
        if isinstance(value,types.FunctionType):
            digest.update(name.encode());digest.update(json.dumps(stable_code(value.__code__),ensure_ascii=True).encode())
    return digest.hexdigest()


class PhaseEvidence:
    """Pure lane-aware robust phase estimator, independent of video/device."""
    def __init__(self,raw,clock,warmup=2.0):
        self.clock=clock
        self.by_lane=defaultdict(list)
        for event in raw:
            if event.action=='down':self.by_lane[int(round(event.lane))].append(float(event.t))
        for values in self.by_lane.values():values.sort()
        self.warmup=float(warmup)
        self.started=None;self.baseline=None;self.correction=0.
        self.samples=deque(maxlen=28);self.used=set()
        self.pending_since=None;self.pending_sign=0;self.last_update=-math.inf
        self.reason='waiting for stable initial observations'
        self.suspended_until=-math.inf

    def suspend(self,now,reason):
        self.samples.clear();self.pending_since=None;self.pending_sign=0
        self.suspended_until=float(now)+1.
        self.reason=reason

    def observe(self,lane,crossing,quality=1.):
        if not math.isfinite(crossing) or quality<.90:return self.correction
        lane=int(lane);refs=self.by_lane.get(lane,[])
        if not refs:return self.correction
        if self.started is None:self.started=crossing
        if crossing<self.suspended_until:return self.correction
        # Match around the ORIGINAL fit, allowing an observed +/-160ms shift.
        chart=self.clock.chart(crossing)
        at=bisect.bisect_left(refs,chart)
        choices=sorted((abs(crossing-self.clock.wall(refs[i])),i)
                       for i in (at-1,at) if 0<=i<len(refs))
        if not choices or choices[0][0]>.16:return self.correction
        if len(choices)>1 and choices[1][0]-choices[0][0]<.025:
            self.reason='ambiguous repeated lane rhythm';return self.correction
        index=choices[0][1];key=(lane,index)
        if key in self.used:return self.correction
        self.used.add(key)
        if len(self.used)>8192:self.used={key}
        residual=crossing-self.clock.wall(refs[index])
        self.samples.append((crossing,residual,lane,refs[index]))
        while self.samples and crossing-self.samples[0][0]>3.:self.samples.popleft()
        samples=list(self.samples)
        if len(samples)<7 or len({s[2] for s in samples})<3:
            self.reason='need seven unique onsets across three lanes';return self.correction
        groups={round(s[3]/.012) for s in samples}
        span=samples[-1][0]-samples[0][0]
        if len(groups)<5 or span<.8:
            self.reason='need five timing groups spanning 0.8 seconds';return self.correction
        median=statistics.median(s[1] for s in samples)
        deviations=[abs(s[1]-median) for s in samples]
        inliers=[s for s,d in zip(samples,deviations) if d<=.014]
        if len(inliers)<max(7,math.ceil(len(samples)*.80)) or len({s[2] for s in inliers})<3:
            self.reason='visual/chart residuals are inconsistent';return self.correction
        if statistics.median(abs(s[1]-median) for s in inliers)>.006:
            self.reason='visual trajectory noise exceeds tolerance';return self.correction
        if self.baseline is None:
            if crossing-self.started<self.warmup:return self.correction
            if crossing-self.started>8.:
                self.reason='initial stable window expired';return self.correction
            # A wrong initial clock must not be silently trained as a baseline.
            if abs(median)>.035:
                self.reason='initial fit differs too far from visual clock';return self.correction
            self.baseline=median;self.samples.clear()
            self.reason='stable baseline established';return self.correction
        desired=median-self.baseline
        error=desired-self.correction
        if abs(desired)>.16:
            self.reason='phase jump exceeds safe matching range';return self.correction
        if abs(error)<.015:
            self.pending_since=None;self.pending_sign=0
            self.reason='within phase deadband';return self.correction
        sign=1 if error>0 else -1
        # Hysteresis: start a new correction only at >45ms. Once a supported
        # correction starts, continue toward that supported target within 15ms.
        continuing=abs(self.correction)>.001 and self.correction*desired>0
        if not continuing and abs(error)<.045:
            self.reason='below phase activation threshold';return self.correction
        if self.pending_sign!=sign:
            self.pending_sign=sign;self.pending_since=crossing
            self.reason='waiting for sustained independent evidence';return self.correction
        if crossing-self.pending_since<.35 or crossing-self.last_update<.25:return self.correction
        step=max(-.008,min(.008,error))
        self.correction=max(-.16,min(.16,self.correction+step))
        self.last_update=crossing
        self.reason='bounded phase correction from multiple visual onsets'
        return self.correction


class _BarTracker:
    def __init__(self,line_y):
        self.y=line_y;self.tracks=[];self.last=None

    def feed(self,candidates,stamp,*,with_quality=False):
        """Legacy output is (lane,crossing); opt-in adds a geometry dictionary.

        quality is a geometric consistency score, NOT a calibrated probability.
        Accepted tracks score .95..1, preserving both existing .90/.95 gates.
        No acceptance threshold, matching, prediction or legacy output changes.
        """
        if self.last is not None and stamp<=self.last:return []
        if self.last is not None and stamp-self.last>.20:self.tracks=[]
        self.last=stamp
        old=[t for t in self.tracks if stamp-t['history'][-1][0]<.14]
        used=set();updated=[];out=[]
        for lane,y in sorted(candidates,key=lambda c:-c[1]):
            possible=[]
            for i,t in enumerate(old):
                if i in used or t['lane']!=lane:continue
                last=t['history'][-1];dt=stamp-last[0];dy=y-last[1]
                if -.002<=dy<min(.3,dt*12+.005):
                    predicted=last[1]+t.get('speed',0)*dt
                    possible.append((abs(predicted-y),i))
            if possible:
                _,index=min(possible);used.add(index);track=old[index]
                history=track['history']
                if abs(y-history[-1][1])>.001:history=(history+[(stamp,y)])[-5:]
            else:track={'lane':lane,'emitted':False};history=[(stamp,y)]
            track['history']=history
            if len(history)>=3 and history[-1][0]-history[0][0]>=.04:
                times=np.array([v[0]-stamp for v in history]);ys=np.array([v[1] for v in history])
                speed,pos=np.polyfit(times,ys,1);track['speed']=float(speed)
                error=float(np.max(np.abs(ys-(times*speed+pos))))
                remaining=(self.y-pos)/speed if speed>0 else math.inf
                if not track['emitted'] and .15<speed<12 and error<.008 and y>self.y*.86 and .006<remaining<.065:
                    track['emitted']=True
                    crossing=stamp+remaining
                    if with_quality:
                        geometry={'quality':float(.95+.05*(1-min(1.,error/.008))),
                            'fit_error_h':error,
                            'fit_rms_h':float(np.sqrt(np.mean((ys-(times*speed+pos))**2))),
                            'speed_hps':float(speed),'samples':len(history),
                            'span_seconds':float(history[-1][0]-history[0][0]),
                            'horizon_seconds':float(remaining),'last_y':float(y),
                            'line_y':float(self.y)}
                        out.append((lane,crossing,geometry))
                    else:out.append((lane,crossing))
            updated.append(track)
        updated.extend(t for i,t in enumerate(old) if i not in used)
        self.tracks=updated
        return out


class LaneROI:
    """Vectorized cyan/white horizontal strip test on a 360p narrow band."""
    def __init__(self,options):
        self.options=options;self.lanes=options.lanes();self.line=float(options.touch_y)

    def candidates(self,picture):
        # PIL crop/resize occurs in the observer, never in the input sender.
        if picture.height<=0 or abs(picture.width/picture.height-16/9)>.025:
            raise ValueError('Experimental live sync requires an unletterboxed 16:9 decoded frame')
        h=360;w=round(picture.width*h/picture.height)
        top=round(self.line*.45*picture.height);bottom=round(self.line*.985*picture.height)
        roi=picture.crop((0,top,picture.width,bottom))
        small=np.asarray(roi.resize((w,max(1,round((bottom-top)*h/picture.height))),resample=0))
        hsv=cv2.cvtColor(small,cv2.COLOR_RGB2HSV)
        cyan=(hsv[:,:,0]>=35)&(hsv[:,:,0]<=105)&(hsv[:,:,1]>65)&(hsv[:,:,2]>175)
        bright=cyan|((hsv[:,:,1]<75)&(hsv[:,:,2]>225))
        rows=np.arange(small.shape[0]);yn=top/picture.height+rows/h
        factor=(yn-.035)/(self.line-.035)
        valid_global=bright.mean(axis=1)<.35
        output=[]
        offsets=np.linspace(-1.,1.,23)
        for lane,endpoint in enumerate(self.lanes):
            centers=(.5+(endpoint-.5)*factor)*w
            radii=np.maximum(4,w*.032*factor)
            xs=np.rint(centers[:,None]+radii[:,None]*offsets).astype(int)
            valid=(xs.min(axis=1)>=0)&(xs.max(axis=1)<w)&valid_global
            xs=np.clip(xs,0,w-1)
            row_index=rows[:,None]
            accepted=np.flatnonzero(valid&(bright[row_index,xs].mean(axis=1)>.76)&(cyan[row_index,xs].mean(axis=1)>.12))
            if not len(accepted):continue
            groups=np.split(accepted,np.flatnonzero(np.diff(accepted)>2)+1)
            for group in groups:
                if len(group)>9:continue
                output.append((lane,float(yn[group].mean())))
        return output


class LivePhaseTracker:
    def __init__(self,device,options,raw,clock,enabled=None,*,replay_limit=20000):
        raw=list(raw)
        self.device=device;self.options=options
        self._bound_clock=clock
        self._opening=None
        self._reanchor=None
        self.enabled=bool(getattr(options,'live_sync',False) if enabled is None else enabled)
        self.model=PhaseEvidence(raw,clock)
        self._clock_ready=threading.Event()
        if clock is not None:self._clock_ready.set()
        self.detector=LaneROI(options);self.tracker=_BarTracker(options.touch_y)
        self._lock=threading.Lock();self._stop=threading.Event();self._thread=None
        self._correction=0.;self._error=None;self._frames=0;self._max_work=0.
        self._last_sequence=None;self._last_stamp=None;self._pts_offsets=deque(maxlen=30)
        self._source_offset=None
        self._recent_observations=[]
        self._matched=0
        self._replay_events=[];self._replay_seen=0
        self._replay_limit=max(0,min(20000,int(replay_limit)))
        self._replay_runtime=None;self._replay_controller_changed=False
        self._replay_downs=[];self._replay_downs_truncated=False
        for e in raw:
            if e.action=='down':
                if len(self._replay_downs)<20000:self._replay_downs.append({'t':float(e.t),'lane':float(e.lane)})
                else:self._replay_downs_truncated=True
        self.sample_rate=24
        self._frame_timings=deque(maxlen=192);self._frame_timing_prefix=[];self._timing_seen=0;self._last_timing=-math.inf
        self._health_observations=deque(maxlen=128)
        self._failure_detector=None;self._failure_hits=deque(maxlen=3)
        self._last_failure_check=-math.inf;self._unhealthy=None;self._failure_image=None;self._entered=False
        self._bailout_monitor=None;self._bailout_reason=None

    def set_failure_detector(self,detector):
        """Install fn(PIL)->bool. Runs on observer only, <=4Hz, never sender.

        Only literal True counts. Caller must use independently verified failure
        page evidence, not absence of notes or an ambiguous single icon.
        """
        if detector is not None and not callable(detector):raise TypeError('failure detector must be callable')
        with self._lock:self._failure_detector=detector;self._failure_hits.clear()
        self._ensure_observer()

    def set_bailout_monitor(self,monitor):
        """Install read-only teammate disconnect monitor on the observer thread."""
        if monitor is not None and not callable(getattr(monitor,'observe',None)):
            raise TypeError('bailout monitor must provide observe(picture, chart_seconds, wall_stamp)')
        with self._lock:
            self._bailout_monitor=monitor
            self._bailout_reason=None
        self._ensure_observer()

    def raise_if_unhealthy(self):
        """Constant-time sender check; no detection, image access or adb."""
        with self._lock:
            bailout=self._bailout_reason
            reason=self._unhealthy
        if bailout:
            from coop_bailout import CoopTeammateBailout
            raise CoopTeammateBailout(bailout)
        if reason:raise LivePhaseUnhealthy(reason)

    def failure_evidence(self):
        with self._lock:
            return {'reason':self._unhealthy,'frames':list(self._failure_hits),
                    'image_time':getattr(self,'_failure_image_time',None),
                    'image':self._failure_image.copy() if self._failure_image is not None else None}

    def _check_failure_frame(self,picture,stamp,started):
        with self._lock:detector=self._failure_detector
        if detector is None or started-stamp>.12 or started-stamp<0:return
        if stamp-self._last_failure_check<.24:return
        self._last_failure_check=stamp
        try:confirmed=detector(picture) is True
        except Exception:
            with self._lock:self._failure_hits.clear()
            return
        with self._lock:
            if not confirmed:self._failure_hits.clear();return
            if self._failure_hits and stamp-self._failure_hits[-1]>.6:self._failure_hits.clear()
            self._failure_hits.append(float(stamp))
            if len(self._failure_hits)==3 and self._failure_hits[-1]-self._failure_hits[0]>=.45:
                self._unhealthy='fresh failure page confirmed on three independent video frames'
                if self._failure_image is None:
                    self._failure_image=picture.copy();self._failure_image_time=float(stamp)

    def _record_frame_timing(self,stamp,metadata,started):
        self._timing_seen+=1
        if started-self._last_timing<.10:return None
        self._last_timing=started
        def finite(key):
            value=metadata.get(key)
            return float(value) if isinstance(value,(int,float)) and math.isfinite(value) else None
        received=finite('packet_received');decoded=finite('decoded')
        row={'device_pts_us':finite('device_pts_us'),'packet_received':received,
             'decoded':decoded,'frame_stamp':float(stamp),'processing_started':float(started),
             'processing_finished':None,'frame_age_ms':(started-stamp)*1000,
             'decode_ms':(decoded-received)*1000 if received is not None and decoded is not None else None}
        with self._lock:
            self._frame_timings.append(row)
            if len(self._frame_timing_prefix)<64:self._frame_timing_prefix.append(row)
        return row

    def _check_bailout_frame(self,picture,stamp,started):
        with self._lock:
            monitor=self._bailout_monitor
            already=self._bailout_reason
        if monitor is None or already or not self._clock_ready.is_set():return
        clock=self._bound_clock
        if clock is None or started-stamp>.25 or started-stamp<0:return
        try:
            chart_seconds=clock.chart(stamp-self.correction_seconds(stamp))
            reason=monitor.observe(picture,chart_seconds,stamp)
        except Exception as exc:
            if not getattr(self,'_bailout_error_logged',False):
                self._bailout_error_logged=True
                log_fn=getattr(monitor,'log',None)
                if callable(log_fn):
                    try:log_fn('协力跳车检测单帧分析异常，已忽略本帧 · '+str(exc))
                    except Exception:pass
            return
        if reason:
            with self._lock:
                if self._bailout_reason is None:
                    self._bailout_reason=str(reason)

    def _ensure_observer(self):
        if (self._entered and not self._stop.is_set() and self._thread is None
                and (self.enabled or self._failure_detector is not None or self._bailout_monitor is not None)):
            # No adb screenshot fallback: an existing decoded stream is required.
            if not all(hasattr(self.device,key) for key in ('_frames','_latest','_sequence','_latest_time')):
                self._error='existing decoded video snapshot unavailable'
            else:
                self._thread=threading.Thread(target=self._run,name='readonly-live-phase',daemon=True)
                self._thread.start()

    def __enter__(self):
        self._entered=True
        self._ensure_observer()
        return self

    def bind_clock(self,clock):
        if clock is None or self._clock_ready.is_set():
            raise ValueError('观察器每局只能绑定一次有效时钟')
        self._bound_clock=clock
        self.model.clock=clock
        self._clock_ready.set()

    def prepare_opening(self,nodes,first,phase_factory):
        from phase_acquisition import CrossingPhase
        self._opening=CrossingPhase(nodes)
        self._first_chart_time=first
        self._phase_factory=phase_factory

    def _expected_opening_offset(self):
        reference=getattr(self.model,'reference',None)
        if reference is not None:
            return float(reference.center)
        gap_h=float(getattr(self.model,'expected_gap_h',0.0) or 0.0)
        if gap_h<=0.0:
            return 0.0
        has_speed=getattr(self.model,'_has_stable_speed',None)
        if callable(has_speed) and has_speed():
            return float(self.model.expected_center())
        rows=getattr(self._opening,'rows',())
        speeds=[float(r[2]) for r in rows if 0.3<float(r[2])<5.0]
        if len(speeds)>=4:
            med=statistics.median(speeds)
            mad=statistics.median(abs(s-med) for s in speeds)
            if med>0.0 and (mad/med)<=0.15:
                delay_s=float(getattr(self.model,'detect_delay_s',0.0) or 0.0)
                return max(0.0,min(0.060,gap_h/med-delay_s))
        return None

    def _check_opening(self,lane,crossing,geometry):
        if self._opening is None:
            return
        clock=self._bound_clock
        reference=getattr(self.model,'reference',None)
        established=(self.model.baseline is not None if reference is None else self.model.target is not None)
        if established or clock.chart(crossing)-self._first_chart_time>15:
            self._opening=None
            return
        match=self._opening.observe(clock,lane,crossing,geometry)
        if match is None:
            return
        expected=self._expected_opening_offset()
        if expected is None:
            return
        measured=match.shift*clock.scale
        shift=measured-expected
        gap_h=float(getattr(self.model,'expected_gap_h',0.0) or 0.0)
        threshold=.038 if (reference is None and gap_h>0.0 and expected>0.0) else .050
        if abs(shift)<=threshold or (reference is not None and reference.lower<=measured<=reference.upper):
            if abs(shift)<=2/60:self._opening=None
            return
        self._opening=None
        # Rebuild the fine model on the corrected origin. Its previous votes
        # may have consumed the preceding note on a repeated lane.
        from sync_fit import ClockFit
        new_model=self._phase_factory(ClockFit(clock.zero+shift,clock.scale))
        with self._lock:
            self.model=new_model
            self._correction=0.
            self._reanchor={'start':crossing,'shift':shift,'train':match.train,
                            'confirmed':match.confirmed,'lanes':match.lanes,
                            'measured':measured,'expected':expected,
                            'max_residual':match.residual,'slew_rate':.08}

    def _applied_correction(self,wall):
        correction=self._correction
        if self._reanchor is not None:
            shift=self._reanchor['shift']
            # A continuous 8% slew keeps successive event deadlines ordered.
            amount=min(abs(shift),max(0.,wall-self._reanchor['start'])*self._reanchor['slew_rate'])
            correction+=math.copysign(amount,shift)
        return correction

    def __exit__(self,*args):
        self._entered=False
        self._stop.set()
        self._clock_ready.set()
        if self._thread:self._thread.join(timeout=.6)
        return False

    def correction_seconds(self,wall=None):
        with self._lock:return self._applied_correction(time.perf_counter() if wall is None else wall)

    def diagnostics(self):
        with self._lock:
            return {'enabled':self.enabled,'correction_seconds':self._applied_correction(time.perf_counter()),
                    'reason':self.model.reason,'error':self._error,
                    'processed_frames':self._frames,'max_work_ms':self._max_work*1000,
                    'matches':self._matched,'baseline':self.model.baseline,
                    'unhealthy':self._unhealthy,
                    'observations':list(self._recent_observations)}

    def replay_data(self):
        """JSON-ready replay, bounded in memory; caller may save after the round.

        Observe/suspend events are in invocation order and retain full float QPC
        precision. Truncation keeps the prefix and explicitly prevents a claim
        that its final correction can be reconstructed. No files are written.
        Call after context exit for a complete round; live snapshots are prefixes.
        """
        with self._lock:
            model=self.model;clock=self._bound_clock or model.clock
            config={}
            if getattr(model,'initial_band',None) is not None:config['initial_band']=model.initial_band
            if hasattr(model,'strict_initial'):config['strict_initial']=model.strict_initial
            if getattr(model,'dedup_window',0.0) > 0.0:config['dedup_window']=float(model.dedup_window)
            if getattr(model,'expected_gap_h',0.0) > 0.0:config['expected_gap_h']=float(model.expected_gap_h)
            if getattr(model,'detect_delay_s',0.0) > 0.0:config['detect_delay_s']=float(model.detect_delay_s)
            if hasattr(model,'warmup'):config['warmup']=float(model.warmup)
            if hasattr(model,'reference') and dataclasses.is_dataclass(model.reference):
                config['reference']=dataclasses.asdict(model.reference)
                config['max_correction']=float(model.max_correction)
            module=sys.modules.get(type(model).__module__)
            path=getattr(module,'__file__',None)
            source_hash=hashlib.sha256(Path(path).read_bytes()).hexdigest() if path and Path(path).is_file() else None
            downs=copy.deepcopy(self._replay_downs)
            return {'schema':'phase_observer_replay_v2' if self._reanchor else 'phase_observer_replay_v1',
                'clock':{'zero':float(clock.zero),'scale':float(clock.scale)} if clock is not None else None,
                'controller':{'module':type(model).__module__,'class':type(model).__name__,
                              'config':config,'source_sha256':source_hash,
                              'runtime_sha256':self._replay_runtime or controller_runtime_fingerprint(model)},
                'controller_changed':self._replay_controller_changed,
                'chart_downs':downs,'chart_downs_sha256':hashlib.sha256(json.dumps(downs,sort_keys=True,separators=(',',':')).encode()).hexdigest(),
                'events':copy.deepcopy(self._replay_events),'event_limit':self._replay_limit,
                'events_seen':self._replay_seen,'dropped_events':self._replay_seen-len(self._replay_events),
                'truncated':self._replay_seen>len(self._replay_events) or self._replay_downs_truncated,
                'chart_truncated':self._replay_downs_truncated,
                'final_correction':self._applied_correction(time.perf_counter()),
                'opening_reanchor':copy.copy(self._reanchor),'observer_running':bool(self._thread and self._thread.is_alive()),
                'geometry':{'touch_y':float(self.options.touch_y),'lanes':[float(x) for x in self.options.lanes()]},
                'frame_timings':copy.deepcopy(self._frame_timing_prefix+[r for r in self._frame_timings if not self._frame_timing_prefix or r['processing_started']>self._frame_timing_prefix[-1]['processing_started']]),
                'frame_timings_retention':'first 64 plus latest 192 sampled frames (deduplicated)',
                'frame_timings_seen':self._timing_seen,'frame_timings_limit':256,
                'frame_timing_semantics':'same-frame QPC timestamps; device PTS clock unsynchronized; no absolute end-to-end latency',
                'startup_health':startup_phase_diagnostic(downs,list(self._health_observations),clock),
                'failure_guard':{'reason':self._unhealthy,'confirmed_frames':list(self._failure_hits)},
                'quality_semantics':'accepted geometric consistency .95..1; not calibrated probability'}

    def _append_replay_locked(self,event):
        self._replay_seen+=1
        if len(self._replay_events)<self._replay_limit:self._replay_events.append(event)

    def _check_replay_controller(self):
        # Controller classes are assigned by subclasses before collection starts.
        # Compute once in the ordinary case, not on every decoded frame/onset.
        cls=type(self.model)
        if getattr(self,'_replay_type',None) is not cls:
            if self._replay_runtime is not None:self._replay_controller_changed=True
            self._replay_type=cls
            self._replay_runtime=controller_runtime_fingerprint(cls)

    def _suspend(self,stamp,reason):
        if self._opening is not None:self._opening.clear()
        self._check_replay_controller()
        self.model.suspend(stamp,reason)
        with self._lock:
            self._append_replay_locked({'kind':'suspend','now':float(stamp),'reason':str(reason),
                'correction_after':self._applied_correction(stamp)})

    def _observe(self,lane,crossing,geometry=None):
        """Single ordered observation path shared by live collection and tests."""
        self._check_replay_controller()
        geometry=dict(geometry or {})
        quality=float(geometry.get('quality',1.))
        if crossing>=getattr(self.model,'suspended_until',-math.inf):
            self._check_opening(lane,crossing,geometry)
        before=len(self.model.used)
        if getattr(self.model,'dedup_window',0.0) > 0.0:
            correction=self.model.observe(lane,crossing,quality,speed_hps=geometry.get('speed_hps'))
        else:
            correction=self.model.observe(lane,crossing,quality)
        with self._lock:
            if quality>=.9 and len(self._health_observations)<128:self._health_observations.append((int(lane),float(crossing)))
            self._correction=correction
            self._append_replay_locked({'kind':'observe','lane':int(lane),'crossing':float(crossing),
                'quality':quality,'geometry':geometry,'correction_after':self._applied_correction(crossing)})
            added=len(self.model.used)-before
            if added>0 and self.model.samples:
                self._matched+=added
                sample=self.model.samples[-1]
                if not self._recent_observations or sample[3]-self._recent_observations[-1][0]>=4:
                    self._recent_observations.append((round(sample[3],3),round(sample[1]*1000,1)))
        return correction

    def _snapshot(self):
        # Shared video state is read under its existing condition lock. Copying
        # a PIL object is bounded; no device method or decoded-frame consumer is
        # called, and frame_time/_taken are untouched.
        with self.device._frames:
            seq=self.device._sequence
            if seq==self._last_sequence or self.device._latest is None:return None
            picture=self.device._latest.copy();stamp=float(self.device._latest_time)
            metadata=dict(getattr(self.device,'_latest_diagnostics',{}))
        self._last_sequence=seq
        return picture,stamp,metadata

    def _run(self):
        next_due=time.perf_counter()
        while not self._stop.is_set():
            if not self._clock_ready.is_set() and self._failure_detector is None:
                self._clock_ready.wait(.05);continue
            delay=next_due-time.perf_counter()
            if delay>0 and self._stop.wait(delay):break
            idle_rate = 5 if self._bailout_monitor is not None else 4
            next_due=max(next_due+1/(self.sample_rate if self.enabled else idle_rate),time.perf_counter())
            started=time.perf_counter()
            timing=None
            try:
                snapshot=self._snapshot()
                if snapshot is None:continue
                picture,stamp,metadata=snapshot
                timing=self._record_frame_timing(stamp,metadata,started)
                self._check_failure_frame(picture,stamp,started)
                self._check_bailout_frame(picture,stamp,started)
                if not self.enabled or not self._clock_ready.is_set():continue
                if started-stamp>.12:
                    self._suspend(stamp,'stale decoded frame');continue
                if self._last_stamp is not None and stamp-self._last_stamp>.20:
                    self._suspend(stamp,'video interruption; wait for fresh evidence')
                    self.tracker=_BarTracker(self.options.touch_y)
                self._last_stamp=stamp
                pts=metadata.get('device_pts_us')
                if pts is not None:
                    offset=stamp-float(pts)/1e6
                    if self._source_offset is None:
                        self._pts_offsets.append(offset)
                        if len(self._pts_offsets)>=20:self._source_offset=statistics.median(self._pts_offsets)
                    elif abs(offset-self._source_offset)>.025:
                        self._suspend(stamp,'PTS-to-decoded timing changed; game/video attribution unknown')
                        continue
                # Existing guard is read only; no process or foreground query.
                if hasattr(self.device,'foreground_ok') and not self.device.foreground_ok():
                    self._suspend(stamp,'foreground guard not healthy');continue
                for lane,crossing,geometry in self.tracker.feed(self.detector.candidates(picture),stamp,with_quality=True):
                    self._observe(lane,crossing,geometry)
                if getattr(self.model,'dedup_window',0.0) > 0.0 and callable(getattr(self.model,'flush',None)):
                    before=len(self.model.used)
                    prev_corr=self._correction
                    flushed=self.model.flush(stamp)
                    with self._lock:
                        self._correction=flushed
                        added=len(self.model.used)-before
                        if added>0 or flushed!=prev_corr:
                            self._append_replay_locked({'kind':'flush','now':float(stamp),
                                'correction_after':self._applied_correction(stamp)})
                        if added>0 and self.model.samples:
                            self._matched+=added
                            sample=self.model.samples[-1]
                            if not self._recent_observations or sample[3]-self._recent_observations[-1][0]>=4:
                                self._recent_observations.append((round(sample[3],3),round(sample[1]*1000,1)))
                elapsed=time.perf_counter()-started
                with self._lock:
                    self._frames+=1;self._max_work=max(self._max_work,elapsed)
            except Exception as exc:
                with self._lock:self._error=str(exc)
                if self.enabled and self._clock_ready.is_set():self._suspend(time.perf_counter(),'visual observer error; correction frozen')
                self._stop.wait(.1)
            finally:
                if timing is not None:
                    with self._lock:timing['processing_finished']=time.perf_counter()
