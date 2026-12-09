"""Opt-in pure-file adapter for pinned, unmodified SSM generation/Colorize.

Raw compilation performs no hardware access or local retiming.
Playback can separately apply calibrated endpoint timing to moving up-flicks.
Raw generator Y maps exactly as upstream scrcpy yy-(yy-H/2)*Y; X is lane fraction.
"""
from dataclasses import replace
import hashlib
import json
import math
from pathlib import Path
import subprocess
import tempfile

from songbook import Touch,read_chart,ChartError

ROOT=Path(__file__).resolve().parent
COMMIT='8682c11e80d58e711332d6f192547fb587438986'
DEFAULT_HELPER=ROOT/'vendor/ssm/ssm-helper.exe'
DEFAULT_CONFIG=dict(TapDuration=10,FlickDuration=60,FlickReportInterval=5,FlickFactor=.2,FlickPow=1,SlideReportInterval=10)


def _config(config):
    if config is None:return None
    if not isinstance(config,dict) or any(key not in DEFAULT_CONFIG for key in config):raise ValueError('Unknown SSM generator configuration')
    result={**DEFAULT_CONFIG,**config}
    for key in ('TapDuration','FlickDuration','FlickReportInterval','SlideReportInterval'):
        value=result[key]
        if type(value) is not int or not 1<=value<=1000:raise ValueError(key+' must be an integer between1 and1000ms')
    for key,low,high in [('FlickFactor',1e-6,1.),('FlickPow',.1,8.)]:
        value=result[key]
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or not low<=value<=high:raise ValueError(key+' outside safe finite range')
    return result


def _validated_frames(frames):
    """Validate raw output without mistaking colour labels for hardware slots."""
    previous=-1;result=[]
    if not isinstance(frames,list):raise ChartError('SSM output events must be a list')
    for frame in frames:
        tick=frame['timestamp']
        if type(tick) is not int or not 0<=tick<=86_402_000 or tick<previous:raise ChartError('SSM output time must be finite, nonnegative and ordered')
        previous=tick;events=[]
        for e in frame['events']:
            pointer=e['pointerId'];action=e['action'];x=e['x'];y=e['y']
            if type(pointer) is not int or pointer<0 or type(action) is not int or action not in (0,1,2):raise ChartError('SSM output contact/action unsupported')
            if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in (x,y)):raise ChartError('SSM output geometry must be finite')
            events.append(e)
        if result and result[-1]['timestamp']==tick:result[-1]['events'].extend(events)
        else:result.append(dict(timestamp=tick,events=events))
    return result


def _adapt_events(frames,touch_y):
    frames=_validated_frames(frames)
    compact=any(e['pointerId']>=10 for frame in frames for e in frame['events'])
    output=[];active={};actions={0:'down',1:'up',2:'move'}
    for frame in frames:
        events=frame['events'];t=frame['timestamp']/1000.
        if compact:
            # Only in the overflow-label case: finish already active lifetimes
            # first at this exact millisecond. Their final moves precede their
            # own up; newly starting contacts retain their original order.
            prior=set(active)
            events=[e for e in events if e['pointerId'] in prior]+[e for e in events if e['pointerId'] not in prior]
        for e in events:
            pointer=e['pointerId'];action=e['action']
            if action==0:
                if pointer in active:raise ChartError('SSM repeated down on active pointer')
                if compact:
                    used=set(active.values());slot=next((i for i in range(10) if i not in used),None)
                    if slot is None:raise ChartError('SSM plan requires more than10 simultaneous contacts')
                else:slot=pointer
                active[pointer]=slot
            elif pointer not in active:raise ChartError('SSM move/up without active pointer')
            slot=active[pointer]
            output.append(Touch(t,slot,actions[action],e['x']*6,-(touch_y-.5)*e['y']))
            if action==1:del active[pointer]
    if active:raise ChartError('SSM output ends with active contacts')
    return output


def generate_ssmc(path,*,touch_y=.821,helper_path=None,config=None,timeout=30.0):
    config=_config(config)
    path=Path(path).resolve();read_chart(path)  # existing independent format checks
    if not math.isfinite(touch_y) or not .5<touch_y<1:raise ValueError('touch_y must lie between .5 and1')
    helper=Path(helper_path or DEFAULT_HELPER).resolve()
    if not helper.is_file():raise FileNotFoundError('先显式运行ssm_build.py构建上游离线helper')
    manifest_path=helper.with_suffix('.build.json')
    manifest=json.loads(manifest_path.read_text(encoding='utf8'))
    binary_hash=hashlib.sha256(helper.read_bytes()).hexdigest()
    if manifest.get('commit')!=COMMIT or manifest.get('binary_sha256')!=binary_hash:raise ValueError('SSM helper provenance/hash mismatch')
    from runtime_paths import USER_ROOT
    runs=USER_ROOT/'缓存'/'SSM';runs.mkdir(parents=True,exist_ok=True)
    request={'chart':str(path)}
    if config is not None:request['config']=config
    with tempfile.TemporaryDirectory(prefix='ssm-',dir=str(runs)) as directory:
        if not Path(directory).resolve().is_relative_to(runs.resolve()):raise ValueError('Temporary CWD escaped cache')
        process=subprocess.run([str(helper)],input=json.dumps(request),cwd=directory,text=True,encoding='utf8',
            capture_output=True,timeout=timeout,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)|getattr(subprocess,'BELOW_NORMAL_PRIORITY_CLASS',0))
        if process.returncode:raise ChartError('SSM upstream generation failed: '+(process.stderr or process.stdout)[-1600:])
        data=json.loads(process.stdout)
    if data.get('upstream_commit')!=COMMIT or data.get('schema')!='ssm-offline-events-v1':raise ChartError('Unexpected upstream output identity')
    # Validate raw-generation callers as well as the Touch adapter. This is a
    # preflight only: original returned raw events and labels remain unchanged.
    _adapt_events(data['events'],touch_y)
    data['provenance']={'chart_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'helper_sha256':binary_hash,
                        'commit':COMMIT,'format_bridge':'local_ssmc_bridge.go (not upstream parser)',
                        'directional_width':'not represented by SSMC; not reconstructed','touch_y':touch_y,
                        'isolated_kind7':'upstream tap semantics',
                        'pointer_mapping':'labels>=10 compacted by actual lifetime; same-ms existing ends first'}
    return data



def settle_moving_up_flicks(events, rows, milliseconds):
    """Settle two inward-moving slides before their simultaneous upward swipes.

    Only the last part of the final chart segment and its swipe moves advance.
    The upstream down, intermediate chart nodes, up, and pointer ownership stay
    fixed. An ordinary tap, flick or stationary final segment stays untouched.
    """
    if not math.isfinite(milliseconds) or not 0 <= milliseconds <= 24:
        raise ValueError("滑尾提前到位须在 0 到 24 ms 之间")
    if not milliseconds:
        return events

    # SSM quantizes nonnegative seconds with Go math.Round (half up).
    def tick(seconds):
        return math.floor(seconds * 1000 + .5)

    # A single moving tail already has time to change direction in the
    # upstream gesture. Modify only paired inward approaches ending on
    # distinct lanes, where both contacts reverse axis on the same beat.
    endings = {}
    for end_time, end_x, _, angle, kind, previous, _, _ in rows:
        if kind == 12 and math.isclose(angle, math.pi / 2, abs_tol=1e-7):
            start_time, start_x = rows[previous][:2]
            endings.setdefault(tick(end_time), []).append((end_x, start_x, start_time))
    candidates = {}
    for end, tails in endings.items():
        if len(tails) != 2:
            continue
        left, right = sorted(tails)
        if not left[1] < left[0] < right[0] < right[1]:
            continue
        for end_x, start_x, start_time in tails:
            candidates[end, round(end_x * 6, 6)] = (tick(start_time), start_x * 6)
    if not candidates:
        return events

    output = list(events)
    active = {}
    for index, event in enumerate(events):
        if event.action == 'down':
            active[event.finger] = []
        indices = active[event.finger]
        indices.append(index)
        if event.action != 'up':
            continue
        del active[event.finger]
        if event.dy >= -1e-7 or len(indices) < 4:
            continue
        pivot = next((i for i in reversed(range(len(indices)-1))
                      if abs(events[indices[i]].dy) < 1e-7), 0)
        endpoint = events[indices[pivot]]
        if (pivot < 1 or endpoint.action != 'move' or
                abs(events[indices[pivot-1]].lane - endpoint.lane) < 1e-7):
            continue
        end = tick(endpoint.t)
        segment = candidates.get((end, round(endpoint.lane, 6)))
        if segment is None:
            continue
        start, lane = segment
        source_nodes = {(tick(events[i].t), round(events[i].lane, 6)) for i in indices[:pivot]}
        if start >= end or (start, round(lane, 6)) not in source_nodes:
            continue
        lead = min(milliseconds, (end - start) / 4) / 1000
        boundary = endpoint.t - 2 * lead
        for i in indices[1:-1]:
            move = events[i]
            if move.t > boundary:
                shift = min(lead, (move.t - boundary) / 2)
                output[i] = replace(move, t=move.t - shift)
    return sorted(output, key=lambda e: e.t)


def compile_ssmc(path,*,touch_y=.821,helper_path=None,config=None,timeout=30.0):
    """Return genuine upstream events as Touch, without resampling/retiming.

    Lane is rawX*6 (can exceed0..6 for flicks). dy follows upstream screen mapping.
    Tap/slide eligibility flags deliberately remain false: do not local-retime.
    Original event order/pointers preserved when all labels fit0..9. Overflow
    colour labels compact by actual lifetimes, ending old contacts first at an
    equal timestamp. Truly more than10 simultaneous contacts fail preflight.
    """
    data=generate_ssmc(path,touch_y=touch_y,helper_path=helper_path,config=config,timeout=timeout)
    return _adapt_events(data['events'],touch_y)
