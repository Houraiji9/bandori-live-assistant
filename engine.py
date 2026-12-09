"""Playback and navigation for the independent desktop assistant."""
from dataclasses import dataclass, replace
from itertools import chain, groupby
from contextlib import ExitStack
from functools import lru_cache
from pathlib import Path
from sync_fit import ClockFit, CrossingTracker, ClockMatcher, remaining_events
from songbook import retime_gestures
import math
import random
import time
import sys
import threading


class PlaybackTimerResolution:
    """Scope the Windows 1 ms scheduling request to one performance only.

    QPC/perf_counter remains the timestamp source regardless of this optional
    request. A failed request or non-Windows platform does not prevent play.
    """
    _unreleased = None
    _guard = threading.RLock()

    def __init__(self, warn=None):
        self.active = False
        self._library = None
        self.release_attempts = 0
        self.release_result = None
        self.release_failed = False
        self._warn = warn
        self._reported = False
        self.blocked_by_unreleased = False
        self.release_total_attempts = 0

    def __enter__(self):
        if self.active:
            return self
        self.release_attempts = 0
        self.release_result = None
        self.release_failed = False
        self._reported = False
        if sys.platform != 'win32':
            return self
        with type(self)._guard:
            previous=type(self)._unreleased
            if previous is not None and previous is not self and previous.active:
                previous.retry_release()
                if previous.active:
                    self.blocked_by_unreleased=True
                    self._report('警告：上轮1毫秒唤醒请求仍未释放，本轮未新增申请，避免累加；QPC计时继续有效。')
                    return self
        try:
            import ctypes
            library = ctypes.WinDLL('winmm.dll', winmode=0x00000800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
            library.timeBeginPeriod.argtypes = [ctypes.c_uint]
            library.timeBeginPeriod.restype = ctypes.c_uint
            library.timeEndPeriod.argtypes = [ctypes.c_uint]
            library.timeEndPeriod.restype = ctypes.c_uint
            if library.timeBeginPeriod(1) == 0:
                self._library = library
                self.active = True
        except (OSError, AttributeError):
            pass
        return self

    def __exit__(self, exc_type, exc, traceback):
        while self.active and self.release_attempts < 2:
            self.release_attempts += 1
            self.release_total_attempts += 1
            try:
                self.release_result = self._library.timeEndPeriod(1)
            except Exception:
                self.release_result = None
            if self.release_result == 0:
                self.active = False
        self.release_failed = self.active
        if self.release_attempts and not self._reported and (self.release_failed or self.release_attempts > 1):
            self._reported = True
            message = ('警告：系统1毫秒唤醒请求释放失败，已重试；状态仍未释放，'
                       '请退出此进程以回收该请求。排程时钟QPC不受此状态影响。'
                       if self.release_failed else
                       '警告：系统1毫秒唤醒请求首次释放失败，重试已成功。')
            self._report(message)
        with type(self)._guard:
            if self.active:type(self)._unreleased=self
            elif type(self)._unreleased is self:type(self)._unreleased=None
        return False

    def retry_release(self):
        """Retry a retained failed request, at most twice per explicit attempt."""
        if self.active:
            self.release_attempts=0
            self._reported=False
            self.__exit__(None,None,None)
        return not self.active

    def _report(self,message):
        try:
            if self._warn is not None:self._warn(message)
            else:
                import warnings
                warnings.warn(message,RuntimeWarning)
        except Exception:
            pass  # Never replace the original performance exception.

MODES = ('单曲 / 排练', '挖矿', '清 CP', '协力', '车队', '对邦', '组曲', '5v5')
ROOMS = ('自由房间', '新手房间', '常规房间', '高手房间', '传说房间', '首席房间')
RANDOM_JUDGMENT_LABEL = '随机（AP / 少GR / 末键MISS）'
RANDOM_JUDGMENT_POOL = ('AP', 'FC · 少量 GREAT', '末键 MISS · 少量 GREAT')
JUDGMENTS = ('AP', 'FC · 少量 GREAT', 'FC · 较多 GREAT', '末键 MISS', '末键 MISS · 少量 GREAT', '末键 MISS · 较多 GREAT', RANDOM_JUDGMENT_LABEL)
PAUSE = ['暂停', 'pause', '暂停按钮', '协力暂停', '组曲暂停']
RESULT = ['下一步', '下一步2', '奖励确定', '再次演出', '返回房间', '演出结果']
ENTRY = {'挖矿':['自由演出','自由演出2'], '清 CP':['cp入口','挑战演出'], '协力':['协力演出'],
         '车队':[], '对邦':['对邦入口'], '组曲':['自由组曲','组曲演出'], '5v5':['团队演出','5v5匹配']}
DIFF = dict(easy='EASY',normal='NORMAL',hard='HARD',expert='EXPERT',special='SPECIAL')
STOP_DIALOG = ['回复Live Boost','回复LIVE BOOST','购买星石','消耗星石','使用道具','体力回复','ライブブースト回復']
MANUAL_CONVOY_REFILL = ['回复Live Boost', '回复LIVE BOOST', '体力回复', 'ライブブースト回復']
PURCHASE_DIALOG = ['购买星石', '消耗星石', '星石不足', '确认购买', '購入確認', '消費確認']
def use_cooperative_start_gate(options):
    return options.mode == '协力' and getattr(options, 'region', None) == 'cn'


class Cancelled(Exception):
    pass

@dataclass
class Options:
    mode: str = MODES[0]
    song: int = 1
    diff: str = 'expert'
    region: str = 'cn'
    room: str = '传说房间'
    count: int = 1  # 0 means continuous
    center: float = 0.5
    gap: float = 0.1154
    touch_y: float = 591/720
    detect_y: float = .795
    sensitivity: float = .3
    delay_ms: int = 0
    profile: str = 'AP'
    jitter: int = 0
    tap_hold_ms: float = 25
    live_sync: bool = False
    precise_wait: bool = False
    early_sync: bool = False
    slide_settle_ms: float = 0
    slide_head_hold_ms: float = 0
    slide_release_ms: float = 4
    settle: float = .55
    auto_restart: bool = False
    coop_bailout: bool = False
    coop_bailout_skill: bool = True
    coop_bailout_score: bool = False
    coop_bailout_min_score: int = 1500  # 单位：万分（1500 = 15,000,000）
    coop_bailout_short: bool = True
    auto_refill: bool = False
    refill_method: str = '小火罐'
    refill_amount: int = 10
    auto_song: bool = True
    third_miss: bool = False
    pick: str = '不指定歌曲'
    versus_room: str = '自由选曲'
    mining_queue: str = ''
    gesture_engine: str = '标准'
    def validate(self):
        if self.gesture_engine not in ('标准','SSM'):
            raise ValueError('无效的谱面手势引擎')
        if self.refill_method not in ('小火罐','大火罐','100星石'):
            raise ValueError('无效的自动补火形式')
        if isinstance(self.refill_amount,bool) or type(self.refill_amount) is not int or not 1<=self.refill_amount<=90:
            raise ValueError('自动补火数量必须为1到90之间的整数')
        if (isinstance(self.coop_bailout_min_score,bool) or type(self.coop_bailout_min_score) is not int
                or not 100<=self.coop_bailout_min_score<=5000):
            raise ValueError('跳车目标分数必须为100到5000万之间的整数')
        if (self.mode == '协力' and self.region == 'cn' and self.coop_bailout
                and not (self.coop_bailout_skill or self.coop_bailout_score or self.coop_bailout_short)):
            raise ValueError('开启跳车保体力后请至少勾选一项判定条件（少技能 / 未达到指定分数 / 少人）')
        if (isinstance(self.slide_release_ms,bool) or not isinstance(self.slide_release_ms,(int,float))
                or not math.isfinite(self.slide_release_ms) or not 4<=self.slide_release_ms<=35):
            raise ValueError('移动普通滑尾释放保持必须为4到35毫秒')
        if (isinstance(self.slide_head_hold_ms,bool) or not isinstance(self.slide_head_hold_ms,(int,float))
                or not math.isfinite(self.slide_head_hold_ms) or not 0<=self.slide_head_hold_ms<=20):
            raise ValueError('短首段滑条头部驻留必须为0到20毫秒')
        if (isinstance(self.slide_settle_ms,bool) or not isinstance(self.slide_settle_ms,(int,float))
                or not math.isfinite(self.slide_settle_ms)
                or not (self.slide_settle_ms==0 or 1<=self.slide_settle_ms<=24)):
            raise ValueError('移动普通滑尾提前到位必须为0或1到24毫秒')
        if (isinstance(self.tap_hold_ms,bool) or not isinstance(self.tap_hold_ms,(int,float))
                or not math.isfinite(self.tap_hold_ms) or not 25<=self.tap_hold_ms<=100):
            raise ValueError('普通单点保持时长必须为25到100毫秒')
        if self.room not in ROOMS or self.profile not in JUDGMENTS:
            raise ValueError('无效的房间或判定策略')
        if self.mode not in MODES or self.diff not in DIFF or self.region not in ('cn','jp'):
            raise ValueError('无效的模式、区服或难度')
        if self.mode == '组曲' and self.diff != 'expert':
            raise ValueError('原版同曲组曲使用 EXPERT 难度')
        if self.mode == '5v5' and self.region != 'cn':
            raise ValueError('本模式的预置流程与所选区服不匹配')
        if self.mode in ('协力','车队','5v5') and self.diff == 'special':
            raise ValueError(self.mode+'自动模式最高支持 EXPERT，SP 请用单曲模式')
        if self.mode == '5v5' and self.pick not in ('单人匹配','车队模式','不指定歌曲'):
            raise ValueError('5v5请选择单人匹配或车队模式')
        if self.mode == '对邦' and (self.versus_room not in ('活动歌曲','自由选曲') or self.pick not in ('不指定歌曲','直接点确定') or self.diff=='special'):
            raise ValueError('对邦请选择活动歌曲/自由选曲、投票方式及 EASY 至 EXPERT 难度')
        if not (self.count >= 0 and .02 <= self.gap <= .16 and .01 < self.center-3*self.gap
                and self.center+3*self.gap < .99 and 0 < self.detect_y < 1 and .1 <= self.touch_y <= .98
                and 0 <= self.sensitivity <= 1 and abs(self.delay_ms)<=1000 and 0 <= self.jitter <= 20):
            raise ValueError('检查循环数、七轨位置、灵敏度与毫秒设置')
    def lanes(self):
        return [self.center+(i-3)*self.gap for i in range(7)]

def playback_book_for_song(book, sid, diff):
    snapshot = getattr(type(book), 'playback_snapshot', None)
    return snapshot(book, sid, diff) if snapshot is not None else book


def applied_micro_plan(book, sid, options, events):
    verify = getattr(type(book), 'validated_micro_execution', None)
    if not callable(verify):
        return None
    book.validate_playback_options(replace(options, song=sid))
    return verify(book, sid, options.diff, options.region, events)


def _fc_or_ap(profile):
    return profile == 'AP' or str(profile).startswith('FC')


RANDOM_GREAT_SKILL_DURATION = 8.0
RANDOM_GREAT_SKILL_MARGIN = 0.10


def _may_inject_random_great(profile):
    text = str(profile or '')
    return '少量' in text or '较多' in text or text == RANDOM_JUDGMENT_LABEL


def ssm_schedule(book,sid,options,profile):
    if getattr(options,'gesture_engine','标准')!='SSM' or not _fc_or_ap(profile) or options.jitter:
        return None
    source=getattr(type(book),'upstream_chart_path',None)
    path=source(book,sid,options.diff) if source else None
    if path is None:
        return None
    from ssm_upstream import compile_ssmc, DEFAULT_HELPER
    path=Path(path).resolve()
    stat=path.stat()
    helper_stat=DEFAULT_HELPER.stat()
    revision=(helper_stat.st_size,helper_stat.st_mtime_ns,DEFAULT_HELPER.with_suffix('.build.json').read_bytes())
    return _cached_ssm_schedule(str(path),stat.st_size,stat.st_mtime_ns,revision,
                                options.touch_y,options.center,options.gap,options.slide_settle_ms,compile_ssmc)


@lru_cache(maxsize=8)
def _cached_ssm_schedule(path,size,mtime_ns,revision,touch_y,center,gap,slide_settle_ms,compiler):
    schedule=compiler(path,touch_y=touch_y)
    if slide_settle_ms:
        from songbook import read_chart
        from ssm_upstream import settle_moving_up_flicks
        schedule=settle_moving_up_flicks(schedule,read_chart(path),slide_settle_ms)
    schedule=tuple(schedule)
    check_horizontal_reach(schedule,center,gap)
    return schedule


def check_horizontal_reach(events,center,gap):
    """An outward flick must fit the calibrated display without clipping."""
    for event in events:
        x=center+(event.lane-3)*gap
        if not 0<=x<=1:
            raise ValueError('谱面 %.3f 秒的横向手势超出屏幕（%.1f%%），请在轨道校准中核对中央轨与轨距' %
                             (event.t,x*100))


def _safe_great_tap_indices(ordered, skill_starts=(),
                            skill_duration=RANDOM_GREAT_SKILL_DURATION,
                            skill_margin=RANDOM_GREAT_SKILL_MARGIN):
    """Select isolated single-tap gestures that can shift ±60ms safely without
    disturbing slides, holds, flicks, finger lifecycles, opening/closing notes,
    or any active skill window [s, s + skill_duration] (with shift margin)."""
    if len(ordered) <= 2:
        return []
    skill_windows = [
        (float(s) - float(skill_margin), float(s) + float(skill_duration) + float(skill_margin))
        for s in (skill_starts or ())
        if isinstance(s, (int, float)) and not isinstance(s, bool) and math.isfinite(s)
    ]
    first_t = ordered[0][0].t
    last_idx = len(ordered) - 1
    safe = []
    # Maintain the earlier gestures whose tails can still overlap the candidate.
    active = []
    for idx, g in enumerate(ordered):
        active = [j for j in active if ordered[j][-1].t > g[0].t - .20]
        active.append(idx)
        if idx == 0 or idx == last_idx:
            continue
        if (len(g) != 2 or g[0].action != 'down' or g[1].action != 'up'
                or abs(g[0].lane - g[1].lane) > 1e-6 or abs(g[0].dy - g[1].dy) > 1e-6
                or not (0 <= g[1].t - g[0].t <= .12)):
            continue
        if g[0].t < first_t + .5:
            continue
        t_start, t_end = g[0].t, g[-1].t
        if skill_windows and any(t_start <= hi and t_end >= lo for lo, hi in skill_windows):
            continue
        finger, lane = g[0].finger, g[0].lane
        clear = True
        for j in chain(active[:-1], range(idx + 1, len(ordered))):
            og = ordered[j]
            if og[0].t >= t_end + .20:
                break
            if og[-1].t <= t_start - .20:
                continue
            if og[0].finger == finger or any(abs(e.lane - lane) < .5 for e in og):
                clear = False
                break
        if clear:
            safe.append(idx)
    return safe


def playing_events(events, profile, jitter, rng=None, skill_starts=()):
    """Shift complete gestures together, preserving an ordered lifecycle per finger."""
    rng = rng or random.Random()
    if profile == RANDOM_JUDGMENT_LABEL:
        profile = rng.choice(RANDOM_JUDGMENT_POOL)
    gestures, active = [], {}
    for event in events:
        if event.action == 'down':
            active[event.finger] = []
        active[event.finger].append(event)
        if event.action == 'up':
            gestures.append(active.pop(event.finger))
    if active or not gestures:
        raise ValueError('谱面没有完整的触控事件')
    last = max(range(len(gestures)), key=lambda i:gestures[i][-1].t)
    if '末键' in profile:
        # Skip the final tap/flick, or release its sustained gesture early.
        gesture = gestures[last]
        if gesture[-1].t-gesture[0].t > .2:
            cutoff = gesture[-1].t-.15
            short = [e for e in gesture if e.t < cutoff]
            short.append(replace(short[-1], t=cutoff, action='up'))
            gestures[last] = short
        else:
            gestures.pop(last)
    if not gestures:
        return []
    ordered = sorted(gestures, key=lambda v:v[0].t)
    great_signs = {}
    if '少量' in profile or '较多' in profile:
        safe = _safe_great_tap_indices(ordered, skill_starts=skill_starts)
        if safe:
            if '少量' in profile:
                # Target around 5 realized GREATs (3..7 isolated single taps, slides/holds/flicks untouched).
                target_n = min(len(safe), rng.randint(3, 7))
            else:
                # Target 10..15 isolated single taps for 较多 GREAT.
                target_n = min(len(safe), rng.randint(10, 15))
            picked = rng.sample(safe, target_n)
            # Balance FAST (-1) and SLOW (+1) signs so realized GREATs neither collapse to AP nor skew one-sided.
            half = target_n // 2
            signs = [-1] * half + [1] * half
            if target_n % 2:
                signs.append(rng.choice((-1, 1)))
            rng.shuffle(signs)
            great_signs = dict(zip(picked, signs))
    events_out, busy = [], {}
    for idx, g in enumerate(ordered):
        shift = rng.uniform(-jitter,jitter)/1000 if jitter else 0
        if idx in great_signs:
            # Center deliberately inside GBP tap GREAT window (~42..83ms): ±60ms (56..66ms with jitter),
            # avoiding accidental PERFECT (AP) collapse while staying well clear of GOOD.
            sign = great_signs[idx]
            spread = min(float(jitter), 6.0)
            mag = 0.060 + (rng.uniform(-spread, spread) / 1000 if spread else 0.0)
            shift = sign * max(0.056, min(0.066, mag))
        shift = max(shift, busy.get(g[0].finger,-math.inf)-g[0].t+.00001)
        events_out.extend(replace(e,t=e.t+shift) for e in g)
        busy[g[0].finger] = g[-1].t+shift
    return sorted(events_out,key=lambda e:(e.t, {'up':0,'down':1,'move':2}[e.action],e.finger))

def touch_batches(schedule):
    """Keep held contacts down without resending stationary coordinates."""
    positions = {}
    for tick, events in groupby(schedule,key=lambda event:round(event.t*1_000_000)):
        batch = []
        for event in events:
            position = (round(event.lane,8), round(event.dy,8))
            if event.action == 'move' and positions.get(event.finger) == position:
                continue
            if event.action == 'up':
                positions.pop(event.finger,None)
            else:
                positions[event.finger] = position
            batch.append(event)
        if batch:
            yield tick/1_000_000,batch


class Runner:
    def freeze_interruption_frame(self, failure=None):
        """Freeze evidence before release or diagnostic file writes can advance video."""
        if hasattr(self, '_interruption_frame'):
            return
        if failure and failure.get('reason') and failure.get('image') is not None:
            now=time.perf_counter()
            stamps=failure.get('frames') or []
            stamp=failure.get('image_time')
            if stamp is None:stamp=stamps[-1] if stamps else None
            self._interruption_frame=dict(status='confirmed_failure',source='failure_observer',
                image=failure['image'],frame_time=stamp,
                age_ms=(now-stamp)*1000 if stamp is not None else None,frozen_at=now)
        else:
            self._interruption_frame=self.interruption_frame_evidence()
            self._interruption_frame['frozen_at']=time.perf_counter()

    def interruption_frame_evidence(self):
        """Read this performance's shared video without capture or waiting."""
        frozen=getattr(self,'_interruption_frame',None)
        if frozen is not None:return dict(frozen)
        evidence = dict(status='missing', source='playback_video', image=None,
                        frame_time=None, age_ms=None)
        baseline = getattr(self, 'activity_frame_baseline', None)
        lock = getattr(self.device, '_frames', None)
        if baseline is None or lock is None or not lock.acquire(blocking=False):
            return evidence
        try:
            stamp = getattr(self.device, '_latest_time', None)
            sequence = getattr(self.device, '_sequence', None)
            image = getattr(self.device, '_latest', None)
            if image is None or sequence is None or sequence <= baseline or stamp is None:
                return evidence
            age = time.perf_counter() - float(stamp)
            evidence.update(frame_time=float(stamp), age_ms=age*1000, sequence=sequence)
            if not 0 <= age <= .5:
                evidence['status'] = 'stale'
                return evidence
            evidence.update(status='fresh', image=image.copy())
            return evidence
        finally:
            lock.release()

    def __init__(self, device, book, vision, game, options, stop, log, offset=lambda:0):
        self.device,self.book,self.vision,self.game = device,book,vision,game
        self.o,self.stop,self.log,self.offset = options,stop,log,offset
        self.done = 0
        self.last_phase = ''
        self.on_live_status = None
        self._last_live_status = None
        self.run_directory = None
        self.consume_temp_ap = None
        self.release_temp_ap = None
        self.peek_temp_diff = None
        self.lock_temp_diff = None
        self.release_temp_diff = None

    def _save_unread_footer(self, image, room, sample):
        """Keep the song and level only, once on failure and once after the transition."""
        directory = getattr(self, 'run_directory', None)
        if directory is None or not hasattr(image, 'crop'):
            return
        try:
            from PIL import Image
            pixels = self.vision._prepare(image)
            height,width = pixels.shape[:2]
            footer = pixels[round(height*.75):round(height*.846),round(width*.08):round(width*.437)]
            path = Path(directory) / f'准备页曲名-{room:03d}-{sample}.png'
            Image.fromarray(footer).save(path)
            self.log('已留存本房间曲名和等级区域 · ' + path.name)
        except (OSError, ValueError, TypeError) as exc:
            self.log('曲名区域留存失败 · ' + str(exc))

    def room_status(self, status, detail, sid=None):
        callback = getattr(self, 'on_live_status', None)
        if callback is None or self.o.mode not in ('协力', '车队'):
            return
        event = (status, detail, sid, self.o.diff)
        if event != self._last_live_status:
            self._last_live_status = event
            callback(*event)

    def wait(self, seconds=0):
        if self.stop.wait(max(0,seconds)):
            raise Cancelled()
    def phase(self, text):
        if self.last_phase != text:
            self.log(text)
            self.last_phase = text
    def frame(self, fast=False):
        self.wait()
        image=self.device.frame_fast(timeout=2) if fast else self.device.frame()
        recorder=getattr(self,'result_recorder',None)
        if recorder is not None:recorder.observe(image)
        return image
    def frame_latest(self, *, timeout=0.06, allow_cached_after=None):
        """Fast non-stalling frame read for static screens (settlement / post-live).

        Returns (image, frame_perf_time, is_new). Uses scrcpy H.264 when frames
        are arriving, falls back to the latest decoded frame on static screens
        instead of stalling 2s, and takes one fresh PNG if a click produced no
        new video packet for >= 350ms.
        """
        from device import DeviceError
        self.wait()
        has_stream = (callable(getattr(type(self.device), 'frame_fast', None))
                      and callable(getattr(type(self.device), 'latest_video_sample', None)))
        if not has_stream:
            use_fast = callable(getattr(self.device, 'frame_fast', None))
            image = self.frame(fast=True) if use_fast else self.frame()
            return image, getattr(self.device, 'frame_time', None) or time.perf_counter(), True
        try:
            image = self.device.frame_fast(timeout=timeout)
            recorder = getattr(self, 'result_recorder', None)
            if recorder is not None:
                recorder.observe(image)
            return image, getattr(self.device, 'frame_time', None) or time.perf_counter(), True
        except DeviceError as exc:
            if str(exc) != '等待新视频帧超时':
                raise
        sample = self.device.latest_video_sample()
        if sample is not None:
            sample_perf, cached = sample
            if (allow_cached_after is not None
                    and sample_perf < allow_cached_after
                    and time.perf_counter() - allow_cached_after >= 0.35):
                image = self.frame(fast=False)
                return image, getattr(self.device, 'frame_time', None) or time.perf_counter(), True
            return cached.copy(), sample_perf, False
        image = self.frame(fast=False)
        return image, getattr(self.device, 'frame_time', None) or time.perf_counter(), True
    def foreground(self):
        if self.game.current_foreground() != self.game.package:
            raise RuntimeError('所选游戏不在前台，已停止操作')
    def press(self, hit):
        self.wait()
        self.foreground()
        self.device.tap(hit[1],hit[2])
        self.phase('点击 '+hit[0])
        self.wait(self.o.settle)
    def press_public_control(self, context, sid):
        """Use the currently visible public voting or Ready control."""
        from device import DeviceError
        self.wait()
        self.foreground()
        try:
            live = self.frame(fast=True)
        except (TimeoutError, DeviceError) as exc:
            if isinstance(exc, DeviceError) and str(exc) != '等待新视频帧超时':
                raise
            self.phase('等待协力画面的新帧')
            return False
        if context == 'pick':
            from public_vote_page import public_vote_action
            hit = public_vote_action(self.vision, live, self.o.pick)
        elif context == 'start':
            if self.vision.coop_fast_page(live) != 'difficulty':
                return False
            hit = self.vision.button(live, ['协力准备完毕','准备完毕'], ocr=False)
            if hit:
                draw = self.vision.recognize_public_draw(live)
                if not draw or (draw['song_id'], draw['difficulty']) != (sid, self.o.diff):
                    return False
        else:
            raise ValueError('未知的公开协力控件')
        if not hit:
            return False
        self.wait()
        self.device.tap(hit[1], hit[2], hold_seconds=.045)
        self.phase('已发送协力点击 · ' + hit[0])
        return True

    def press_coop(self, before, hit, context):
        # Foreground checks can block. Take the comparison frame afterwards.
        began=time.perf_counter()
        report={'context':context,'status':'checking','reason':None,'retries':0,
                'foreground_ms':0.,'capture_ms':0.,'verification_ms':0.,'frame_age_ms':None}
        self.last_coop_press=report
        self.wait()
        stage=time.perf_counter()
        self.foreground()
        report['foreground_ms']=(time.perf_counter()-stage)*1000
        retry_deadline=None
        for attempt in range(3):
            self.wait()
            stage=time.perf_counter()
            timeout=2 if attempt==0 else min(.18,max(.001,retry_deadline-stage))
            try:live=self.device.frame_fast(timeout=timeout)
            except Exception as exc:
                from device import DeviceError
                if context=='start' and (isinstance(exc,TimeoutError) or
                        isinstance(exc,DeviceError) and str(exc)=='等待新视频帧超时'):
                    report.update(status='waiting',reason='fresh_frame_wait_timeout',elapsed_ms=(time.perf_counter()-began)*1000)
                    self.phase(self.o.mode+'准备页暂未收到新帧，保留已核对候选并等待恢复')
                    return False
                report.update(status='rejected',reason='capture_failed',elapsed_ms=(time.perf_counter()-began)*1000)
                raise
            report['capture_ms']+=(time.perf_counter()-stage)*1000
            stage=time.perf_counter()
            visible=self.vision.coop_control_still_visible(before,live,hit,context)
            reason='control_or_page_changed'
            if visible and context=='room_enter':
                visible=self.vision.recognize_coop_room(live)==self.o.room
                reason='room_changed'
            if visible and context=='start':
                visible=self.vision.coop_personal_difficulty(live)==self.o.diff
                reason='difficulty_changed_or_unverified'
            if visible and context=='coop_recruitment_start':
                lobby=self.vision.recognize_coop_recruitment(live)
                visible=bool(lobby and lobby['start_enabled'] and lobby['other_players']>0)
                reason='recruitment_changed'
            report['verification_ms']+=(time.perf_counter()-stage)*1000
            stamp=self.device.frame_time
            age=time.perf_counter()-stamp if isinstance(stamp,(int,float)) and not isinstance(stamp,bool) and math.isfinite(stamp) else None
            report['frame_age_ms']=None if age is None else age*1000
            if not visible:
                report.update(status='rejected',reason=reason,elapsed_ms=(time.perf_counter()-began)*1000)
                label={'control_or_page_changed':'页面或按钮变化','room_changed':'房间变化',
                       'difficulty_changed_or_unverified':'难度变化或未确认','recruitment_changed':'招募状态变化'}[reason]
                self.phase('%s点击复核未通过（%s），未发送 · %s'%(self.o.mode,label,hit[0]))
                return False
            if age is not None and 0<=age<=.35:
                if attempt and time.perf_counter()>retry_deadline:break
                break
            if context!='start' or age is None or age<0:break
            now=time.perf_counter()
            if retry_deadline is None:retry_deadline=now+.45
            if attempt==2 or now>=retry_deadline:break
            report['retries']+=1
            self.phase('%s准备画面仅帧龄过期，短限重取复核（%d/2）'%(self.o.mode,report['retries']))
        else:
            age=None
        if age is None or not 0<=age<=.35 or (report['retries'] and time.perf_counter()>retry_deadline):
            report.update(status='rejected',reason='frame_age_expired' if age is not None else 'frame_timestamp_missing',elapsed_ms=(time.perf_counter()-began)*1000)
            self.phase('%s画面仍匹配但帧龄不可用，未发送 · %s'%(self.o.mode,hit[0]))
            return False
        # A menu touch must span a game frame. Chart touches use their own schedule.
        self.wait()
        self.device.tap(hit[1], hit[2], hold_seconds=.045)
        report.update(status='sent',reason='fresh_verified',elapsed_ms=(time.perf_counter()-began)*1000)
        self.phase('已发送%s点击 · ' % self.o.mode + hit[0])
        return True

    def play(self, sid, events=None, *, resume_from=None):
        recorder=getattr(self,'result_recorder',None)
        if recorder is not None:recorder.before_play()
        self.device.start_foreground_guard(self.game.package,self.stop)
        try:
            if not self.device.wait_foreground_guard():
                raise RuntimeError('无法确认所选游戏处于前台')
            self.wait()
            with PlaybackTimerResolution(warn=self.log) as timer:
                if sys.platform == 'win32':
                    self.log('排程时钟：QPC / perf_counter；系统1毫秒唤醒请求：' +
                             ('已申请（不保证实际唤醒延迟）' if timer.active else
                              '上轮请求未释放，本轮未新增申请' if timer.blocked_by_unreleased else '未生效'))
                else:
                    self.log('排程时钟：perf_counter；本平台不申请Windows唤醒粒度')
                self._play(sid, events, resume_from=resume_from)
            if recorder is not None:recorder.begin(sid,self.o.diff,self.done+1)
        finally:
            self.device.stop_foreground_guard()
            self.device.release()

    def prepare_public_score(self, sid):
        """Resolve the actual draw and compile it while the ready button is still ours."""
        identity = (sid, self.o.diff)
        prepared = getattr(self, '_prepared_public_score', None)
        if prepared is not None and prepared[0] == identity:
            return
        if getattr(self.book, 'public_downloads', False) is True:
            self.book.ensure_available_chart(sid, self.o.diff, self.stop)
        book = playback_book_for_song(self.book, sid, self.o.diff)
        events = book.events(sid, self.o.diff)
        if not events or not any(event.action == 'down' for event in events):
            raise ValueError('实际抽选歌曲没有可用的按键谱面，尚未就绪')
        if applied_micro_plan(book, sid, self.o, events) is None:
            warm_profile = 'AP' if self.o.profile == RANDOM_JUDGMENT_LABEL else self.o.profile
            warm_opts = replace(self.o, profile=warm_profile) if warm_profile != self.o.profile else self.o
            ssm_schedule(book, sid, warm_opts, warm_profile)
        if ((self.o.mode == '协力' and self.o.region == 'cn' and getattr(self.o, 'coop_bailout', False) is True)
                or _may_inject_random_great(self.o.profile)):
            self._skill_schedule(book, sid)
        self._prepared_public_score = (identity, book, events)

    def early_reference(self, options):
        from early_sync import has_builtin_reference, load_builtin_reference
        from device import DeviceError
        if not has_builtin_reference(options) or self.device.phone or self.device.touch_backend!='minitouch':return None
        try:
            layer='dumpsys SurfaceFlinger --latency "SurfaceView[com.bilibili.star.bili/com.bilibili.star.bili.MainActivity](BLAST)#0"'
            first=self.device._adb('shell',layer,timeout=2).splitlines()[0]
            period_ns=int(first)
            if period_ns<=0:return None
            reference=load_builtin_reference(options,frame_size=self.device._size,backend=self.device.touch_backend,refresh_hz=1e9/period_ns)
        except (DeviceError,OSError,ValueError,IndexError):reference=None
        self.log('已匹配本曲实测 AP 的画面与计时配置' if reference else '当前配置与本曲参考不符，沿用首拍检测')
        return reference

    def save_clock_trace(self, sid, phase, *, interrupted=None):
        from datetime import datetime
        import json
        import os
        from pathlib import Path
        import tempfile

        data = phase.replay_data()
        alignment = data.get('opening_reanchor')
        if isinstance(alignment,dict):
            self.log('开场已重新对时 %+.1f ms，%d 个定位音符、%d 个后续确认音符' %
                     (alignment['shift']*1000,alignment['train'],alignment['confirmed']))
        failed=phase.failure_evidence()
        if interrupted is not None:
            data['interrupted_playback'] = interrupted
        if not data['events'] and not failed['reason'] and interrupted is None:
            return
        from runtime_paths import USER_ROOT
        directory = USER_ROOT / '校时记录'
        directory.mkdir(exist_ok=True, parents=True)
        name = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        target = directory / f'{name}-{int(sid)}-{self.o.diff}.json'
        data.update(song=int(sid), difficulty=self.o.diff, region=self.o.region)
        if failed['image'] is not None:
            shot=target.with_suffix('.png')
            failed['image'].save(shot)
            data['failure_guard']['screenshot']=shot.name
            self.log('已停止发送，保存游戏失败画面 · '+str(shot))
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf8',dir=directory,
                                         suffix='.part',delete=False) as output:
            temporary = Path(output.name)
            try:
                json.dump(data,output,ensure_ascii=False,allow_nan=False,separators=(',',':'))
            except Exception:
                output.close()
                temporary.unlink(missing_ok=True)
                raise
        try:
            os.replace(temporary,target)
        finally:
            temporary.unlink(missing_ok=True)
        self.log('本局逐音符校时记录 · '+str(target))
        return target

    def _skill_schedule(self, book, sid):
        from coop_skill_count import SkillSchedule
        schedule = getattr(self, '_coop_skill_schedule', None)
        if schedule is None or schedule.key != (sid,self.o.diff):
            schedule = SkillSchedule(book, sid, self.o.diff, getattr(self,'stop',None))
            self._coop_skill_schedule = schedule
        return schedule

    def _play(self, sid, events=None, *, resume_from=None):
        with ExitStack() as resources:
            self._perform(sid, events, resources, resume_from=resume_from)

    def _perform(self, sid, events, resources, *, resume_from=None):
        self.completed_micro = None
        prepared = getattr(self, '_prepared_public_score', None)
        self._prepared_public_score = None
        if events is None and prepared is not None and prepared[0] == (sid, self.o.diff):
            _, book, events = prepared
        else:
            book = playback_book_for_song(self.book, sid, self.o.diff) if events is None else self.book
        delay_getter=getattr(type(book),'chart_delay_ms',None)
        chart_delay=delay_getter(book,sid,self.o.diff,self.o.region) if callable(delay_getter) else 0.
        if isinstance(chart_delay,bool) or not isinstance(chart_delay,(float,int)) or not math.isfinite(chart_delay):
            raise ValueError('本曲触摸偏移无效')
        if chart_delay:
            self.log('本局 #%d %s %s 单谱偏移 %+.1f ms，合计触摸延迟 %+.1f ms' %
                     (sid,self.o.diff.upper(),self.o.region,chart_delay,self.o.delay_ms+chart_delay))
        raw = events if events is not None else book.events(sid,self.o.diff)
        planned_micro = applied_micro_plan(book, sid, self.o, raw)
        profile = self.o.profile
        jitter = self.o.jitter
        temp_ap_applied = False
        temp_ap_consumer = getattr(self, 'consume_temp_ap', None)
        temp_ap_releaser = getattr(self, 'release_temp_ap', None)
        if callable(temp_ap_consumer):
            temp_ap_applied = bool(temp_ap_consumer())
            if callable(temp_ap_releaser):
                temp_ap_completed = False
                def _release_temp_ap():
                    temp_ap_releaser(temp_ap_completed)
                resources.callback(_release_temp_ap)
            if temp_ap_applied:
                profile = 'AP'
                jitter = 0
                self.log('本局已应用临时 AP（本首按 AP / 0 抖动演奏，结束后自动恢复原判定策略）')
        if planned_micro is not None and profile != 'AP':
            self.log('本局已启用逐键微操，按方案时间发送，临时停用额外 GREAT / MISS 手势。')
            profile = 'AP'
        if profile == RANDOM_JUDGMENT_LABEL:
            profile = random.choice(RANDOM_JUDGMENT_POOL)
            self.log('随机判定策略 · 本局抽中：%s' % profile)
        if self.o.mode == '组曲' and self.o.third_miss and getattr(self, 'original_medley_slot', self.done % 3 + 1) == 3:
            profile = {'FC · 少量 GREAT':'末键 MISS · 少量 GREAT', 'FC · 较多 GREAT':'末键 MISS · 较多 GREAT'}.get(profile, profile if 'MISS' in profile else '末键 MISS')
        if not raw:
            raise ValueError('空谱面')
        if any(not 0<=event.finger<10 for event in raw):
            raise ValueError('谱面超过设备支持的十指范围')
        # Visible notes retain their chart times even if the player intentionally
        # offsets individual gestures. Keep calibration on the original chart.
        reference_loader = getattr(type(book), 'timing_reference_events', None)
        chart_events = reference_loader(book, sid, self.o.diff) if callable(reference_loader) else raw
        visual_nodes = None
        if resume_from is not None or self.o.live_sync or (_fc_or_ap(profile) and self.o.early_sync):
            node_loader=getattr(type(book),'visual_timing_nodes',None)
            visual_nodes=(node_loader(book,sid,self.o.diff) if callable(node_loader) else
                          [(e.t,e.lane) for e in chart_events if e.action=='down'])
        first = min(e.t for e in chart_events if e.action=='down')
        lanes = self.o.lanes()
        start_lanes = sorted({min(6,max(0,round(e.lane))) for e in chart_events if e.action=='down' and abs(e.t-first)<.015})
        earliest_touch = min(e.t for e in raw if e.action=='down')
        advance = max(0.,first-earliest_touch)
        horizon = min(.20,.05+advance+max(0.,-chart_delay/1000))
        def make_first_detector():
            return self.vision.sync_detector([lanes[i] for i in start_lanes],self.o.touch_y,
                                             self.o.sensitivity,horizon=horizon,detect_y=self.o.detect_y)
        schedule_options = replace(self.o, profile=profile, jitter=jitter) if (temp_ap_applied or profile != self.o.profile) else self.o
        upstream=None if planned_micro is not None else ssm_schedule(book,sid,schedule_options,profile)
        if upstream is not None:
            self.log('手势引擎 · SSM 上游 8682c11，同拍相向双滑尾上甩可提前到位 %g ms' % self.o.slide_settle_ms)
        elif self.o.gesture_engine=='SSM':
            self.log('本谱使用标准手势 · 目标为微操、JSON谱或自定义判定')
        great_skill_starts = ()
        if _may_inject_random_great(profile):
            skill_sched = self._skill_schedule(book, sid)
            if not getattr(skill_sched, 'starts', ()) and resume_from is None:
                wait_budget = 1.5 if self.o.mode in ('协力', '车队', '对邦', '5v5') else 0.4
                wait_fn = getattr(skill_sched, 'wait_ready', None)
                if callable(wait_fn) and wait_budget > 0:
                    wait_fn(wait_budget, self.stop)
            great_skill_starts = tuple(getattr(skill_sched, 'starts', ()) or ())
            if great_skill_starts:
                self.log('随机 GREAT 限制 · 仅在非技能期间投放（已排除 %d 个技能时段，各 %g 秒）' % (
                    len(great_skill_starts), RANDOM_GREAT_SKILL_DURATION))
            else:
                self.log('随机 GREAT 提示 · 未获取到本曲技能时刻表，本局未过滤技能时段')
        if upstream is not None:
            schedule = playing_events(upstream, profile, 0, skill_starts=great_skill_starts) if profile != 'AP' else upstream
        else:
            schedule = playing_events(raw, profile, 0 if planned_micro is not None else jitter, skill_starts=great_skill_starts)
        if upstream is None and _fc_or_ap(profile) and (self.o.tap_hold_ms!=25 or self.o.slide_settle_ms!=0 or self.o.slide_head_hold_ms!=0 or self.o.slide_release_ms!=4):
            # Apply after any requested gesture jitter, then allocate contacts;
            # no later timing transform can collapse the guarded release gap.
            schedule=retime_gestures(schedule,self.o.tap_hold_ms,slide_settle_ms=self.o.slide_settle_ms,
                                    slide_head_hold_ms=self.o.slide_head_hold_ms,slide_release_ms=self.o.slide_release_ms)
        if upstream is None:
            check_horizontal_reach(schedule,self.o.center,self.o.gap)
        public_opening = use_cooperative_start_gate(self.o) and resume_from is None
        if public_opening:
            from public_opening import detect_lane
            plane = None
            samples = 0
            first_batch_sent = False
            def save_unstarted_opening():
                folder = getattr(self, 'run_directory', None)
                if first_batch_sent or folder is None:
                    return
                from public_opening import save_unstarted
                try:
                    save_unstarted(folder, sid, self.o, samples, plane, self.device.frame_time)
                except (OSError, ValueError) as exc:
                    self.log('未能保存协力开场诊断 · ' + str(exc))
            resources.callback(save_unstarted_opening)
        detector = None if public_opening else make_first_detector()
        arrows = ()
        arrow_reader = getattr(type(book),'opening_arrows',None)
        if not public_opening and resume_from is None and arrow_reader is not None:
            arrows = arrow_reader(book,sid,self.o.diff)
        if arrows:
            from directional_opening import DirectionalOpening
            detector = DirectionalOpening(arrows,self.o)
            self.log('按谱面方向跟踪首拍 · '+str(arrows))
        full_schedule = True
        reference=None
        chart_options = replace(self.o,song=sid,delay_ms=self.o.delay_ms+chart_delay)
        if self.o.early_sync and _fc_or_ap(profile) and upstream is None:
            reference=self.early_reference(chart_options)
        # Allocate timers, index the chart, and start the waiting observer while
        # the first note is still approaching. The observer stays idle until
        # the detector supplies this performance's actual clock.
        from live_sync import LivePhaseTracker
        from native_wait import NativeWait
        waiter=resources.enter_context(NativeWait(self.stop,enabled=self.o.precise_wait))
        if reference is not None:
            from early_sync import EarlyPhaseEvidence, EarlySyncObserver
            observer=EarlySyncObserver(self.device,chart_options,chart_events,None,reference,enabled=True)
            if resume_from is None:
                observer.prepare_opening(visual_nodes,first,lambda clk: EarlyPhaseEvidence(chart_events,clk,reference))
        elif self.o.live_sync:
            from drift_sync import AdaptiveDriftTracker
            observer=AdaptiveDriftTracker(self.device,self.o,chart_events,None,public_opening=public_opening)
            if resume_from is None:
                observer.prepare_opening(visual_nodes,first,observer.new_evidence)
        else:
            observer=LivePhaseTracker(self.device,self.o,chart_events,None)
        submitted_batches = submitted_events = 0
        last_chart_time = last_commit = first_send = None
        delayed = []
        activity_trace = hasattr(self, 'activity_frame_baseline')
        ordinary_failure = self.vision.play_failed if self.o.mode != '5v5' and getattr(self.vision,'_failed_panel',None) is not None and callable(getattr(type(self.vision),'play_failed',None)) else None
        activity_failure = getattr(self, 'activity_failure_detector', None)
        if ordinary_failure is not None or callable(activity_failure):
            def play_failed(picture):
                return ((callable(activity_failure) and activity_failure(picture) is True)
                        or (ordinary_failure is not None and ordinary_failure(picture) is True))
            observer.set_failure_detector(play_failed)
        bailout_monitor = None
        if (self.o.mode == '协力' and self.o.region == 'cn'
                and getattr(self.o, 'coop_bailout', False) is True and resume_from is None):
            from coop_bailout import CoopSkillBailoutMonitor
            from coop_skill_count import CoopSkillCounter
            last_note_t = max((float(e.t) for e in chart_events), default=None)
            if last_note_t is not None and last_note_t >= 12.0:
                skill_schedule = self._skill_schedule(book, sid)
                def report_coop_observation(detail):
                    self.room_status('playing', detail, sid)
                counter = CoopSkillCounter(skill_schedule,
                                           getattr(self.vision, 'content_box', (0., 0., 1., 1.)), self.log,
                                           on_feedback=report_coop_observation)
                resources.callback(counter.finish, getattr(self, 'run_directory', None))
                check_skill = bool(getattr(self.o, 'coop_bailout_skill', True))
                check_score = bool(getattr(self.o, 'coop_bailout_score', False))
                min_score_wan = int(getattr(self.o, 'coop_bailout_min_score', 1500))
                check_short = bool(getattr(self.o, 'coop_bailout_short', True))
                score_ocr = None
                if check_score:
                    warm_ocr = getattr(self.vision, 'prepare_coop_recognition', None)
                    if callable(warm_ocr):
                        try:
                            warm_ocr()
                        except Exception:
                            pass
                    score_ocr = getattr(self.vision, '_coop_level_ocr', None)
                bailout_monitor = CoopSkillBailoutMonitor(
                    counter,
                    last_note_t=last_note_t,
                    log=self.log,
                    check_skill=check_skill,
                    check_score=check_score,
                    min_score=min_score_wan * 10000,
                    check_short=check_short,
                    content_box=getattr(self.vision, 'content_box', (0., 0., 1., 1.)),
                    score_ocr=score_ocr,
                )
                enabled_rules = []
                if check_skill:
                    enabled_rules.append('少技能(<6)')
                if check_short:
                    enabled_rules.append('少人(缺色或极短色条)')
                if check_score:
                    enabled_rules.append('曲末分数<%d万' % min_score_wan)
                skill_starts = getattr(skill_schedule, 'starts', ())
                rule_summary = '、'.join(enabled_rules) or '无'
                if len(skill_starts) == 6:
                    self.log('协力跳车保体力已启用（规则：%s）· 返场时刻 %.1f 秒，尾音 %.1f 秒' %
                             (rule_summary, float(skill_starts[5]), float(last_note_t)))
                else:
                    self.log('协力跳车保体力已启用（规则：%s）· 尾音 %.1f 秒（正在获取技能时刻表）' %
                             (rule_summary, float(last_note_t)))
                observer.set_bailout_monitor(bailout_monitor)
                def save_bailout_evidence(exc_type, exc, traceback):
                    if exc_type is None or bailout_monitor.evidence_image is None:
                        return
                    from coop_bailout import CoopTeammateBailout
                    if not issubclass(exc_type, CoopTeammateBailout):
                        return
                    folder = getattr(self, 'run_directory', None)
                    if folder is None:
                        return
                    try:
                        base_name = '跳车保体力-%d-%03d' % (int(sid), self.done + 1)
                        shot = Path(folder) / (base_name + '.png')
                        if shot.exists():
                            suffix = 2
                            while (Path(folder) / ('%s-%d.png' % (base_name, suffix))).exists():
                                suffix += 1
                            shot = Path(folder) / ('%s-%d.png' % (base_name, suffix))
                        bailout_monitor.evidence_image.save(shot)
                        self.log('已留存跳车保体力画面 · ' + shot.name)
                    except (OSError, ValueError) as err:
                        self.log('跳车保体力画面留存失败 · ' + str(err))
                resources.push(save_bailout_evidence)
        if ordinary_failure is not None or callable(activity_failure) or activity_trace:
            def save_interruption(exc_type, exc, traceback):
                failure = observer.failure_evidence()
                failed = failure['reason']
                if not failed and not (activity_trace and exc_type is not None):
                    return
                if activity_trace:
                    try:self.freeze_interruption_frame(failure)
                    except Exception as error:
                        # Evidence is diagnostic; a bad image must never bypass release.
                        self._interruption_frame=dict(status='missing',source='playback_video',
                            image=None,error=str(error),frozen_at=time.perf_counter())
                        self.log('中断画面未能保存 · '+str(error))
                try:
                    self.device.release()
                finally:
                    try:
                        if activity_trace:
                            worst = max(delayed, default=None)
                            self.interrupted_playback = dict(
                                reason='life_failed' if failed else exc_type.__name__,
                                submitted_batches=submitted_batches, submitted_events=submitted_events,
                                last_chart_seconds=last_chart_time, last_commit_qpc=last_commit,
                                first_send_late_ms=first_send[2] if first_send else None,
                                late_batches=len(delayed), worst_late_ms=worst[0]*1000 if worst else None,
                                worst_late_chart_seconds=worst[1] if worst else None)
                            image_time=failure.get('image_time')
                            if failed and clock is not None and isinstance(image_time,(float,int)):
                                self.interrupted_playback['failure_chart_seconds']=clock.chart(
                                    image_time-observer.correction_seconds(image_time))
                            path = self.save_clock_trace(sid, observer, interrupted=self.interrupted_playback)
                            if path is not None:
                                self.interrupted_playback['trace_path'] = str(path)
                        else:
                            self.save_clock_trace(sid, observer)
                    except (OSError, ValueError, TypeError) as error:
                        self.log('中断诊断未能保存 · ' + str(error))
            resources.push(save_interruption)
        clock = None
        if resume_from is not None:
            if not any(e.action == 'down' for e in schedule):
                raise ValueError('本曲没有可续打的触控')
            self.phase('已准备本曲触控，等待从现场画面定位续打位置')
            from phase_acquisition import FrozenPosition, refine_resume_clock
            hint = resume_from(chart_events)
            if not isinstance(hint,FrozenPosition) and (not isinstance(hint,ClockFit) or
                    hint.provisional or hint.scale != 1 or not math.isfinite(hint.zero)):
                raise ValueError('续打位置尚未确认')
            clock = refine_resume_clock(self.device,self.o,visual_nodes,hint,self.stop,self.log)
            lead = max(0., (self.offset()-chart_options.delay_ms)/1000)
            schedule = remaining_events(schedule,clock,time.perf_counter()+lead+.010,grace=0)
            if not schedule:
                raise ValueError('续打位置已超过最后一个完整手势')
            full_schedule = False
        else:
            self.room_status('recognized', '已准备谱面，正在检测首拍', sid)
            self.phase('等待首音符 · #%d / %s' % (sid,self.o.diff.upper()))
        phase=resources.enter_context(observer)
        manual_bailout = getattr(self, 'consume_manual_bailout', None)
        def check_manual_bailout():
            if callable(manual_bailout) and manual_bailout() is True:
                from coop_bailout import CoopTeammateBailout
                raise CoopTeammateBailout('手动主动跳车')
        began = time.perf_counter()
        # Public navigation hands off on the cooperative pause icon.
        deadline = began+(120 if public_opening else max(55,first+22))
        recovery_at = began+max(8,first+5)
        tracker = None
        check_manual_bailout()
        while clock is None:
            self.wait()
            phase.raise_if_unhealthy()
            check_manual_bailout()
            if time.perf_counter()>=deadline:
                raise TimeoutError('未能在时限内确认演奏起点，请核对画面、谱面与检测线')
            if public_opening:
                plane = self.device.public_opening_plane()
                samples += 1
                hit = detect_lane(plane, self.o)
                if hit is None:
                    continue
                trigger_time = time.perf_counter()
                frame_stamp = self.device.frame_time
                # DETECT delay precedes PLAY. ADJUST and local chart offsets
                # remain independent of this wait, even on the first event.
                self.wait(max(0., self.o.delay_ms)/1000)
                play_start = time.perf_counter()
                # Deliberate per-note/judgment shifts are relative to the original chart.
                t0 = first if planned_micro is not None or profile != 'AP' or jitter else schedule[0].t
                clock = ClockFit(play_start - t0)
                break
            frame = self.frame(True)
            stamp = self.device.frame_time or time.perf_counter()
            if stamp < recovery_at:
                predicted = detector.feed_at(frame,stamp)
                if predicted is not None:
                    clock = ClockFit(predicted-first)
                    if arrows:
                        self.log('方向键首拍已对齐 · 预测到线还剩 %.1f ms' % ((predicted-stamp)*1000))
                    break
            else:
                if tracker is None:
                    self.phase('等待用连续音符重新确认谱面位置')
                    tracker = CrossingTracker(self.o.touch_y,lookahead=.06)
                    matcher = ClockMatcher(chart_events,max_groups=64)
                    all_lanes = self.vision.sync_detector(lanes,self.o.touch_y,self.o.sensitivity,detect_y=self.o.detect_y)
                for lane,crossing in tracker.feed(all_lanes.candidates(frame),stamp):
                    fit = matcher.observe(lane,crossing)
                    if fit is not None and not fit.provisional:
                        clock = fit
                        break
                if clock is not None:
                    lead=max(0.,(self.offset()-chart_options.delay_ms)/1000)
                    schedule = remaining_events(schedule,clock,time.perf_counter()+lead+.02,grace=0)
                    full_schedule = False
                    break
        clock_ready=time.perf_counter()
        skill_recorder = getattr(self, 'skill_recorder', None)
        if skill_recorder is not None:
            skill_recorder.clock = clock
        phase.bind_clock(clock)
        if planned_micro is not None:
            planned_micro = book.micro_execution_for_schedule(sid, self.o.diff, self.o.region, raw, schedule)
        delay = (chart_delay if public_opening else chart_options.delay_ms)/1000
        for t,group in touch_batches(schedule):
            while True:
                phase.raise_if_unhealthy()
                check_manual_bailout()
                deadline = clock.wall(t)+phase.correction_seconds()+delay-self.offset()/1000
                remaining = deadline-time.perf_counter()
                if remaining<=0:break
                if self.o.precise_wait:
                    if not waiter.wait_until(min(deadline,time.perf_counter()+.015)):raise Cancelled()
                else:self.wait(min(remaining,.015))
            self.wait()
            phase.raise_if_unhealthy()
            check_manual_bailout()
            woke=time.perf_counter()
            for e in group:
                x=self.o.center+(e.lane-3)*self.o.gap
                self.device.touch(e.action,e.finger,min(1,max(0,x)),min(1,max(0,self.o.touch_y+e.dy)))
            self.device.commit()
            last_commit=time.perf_counter()
            last_chart_time=t
            late=last_commit-deadline
            submitted_batches += 1
            submitted_events += len(group)
            if first_send is None:
                first_send=(t,(deadline-clock_ready)*1000,late*1000)
                if public_opening:
                    first_batch_sent = True
                    self.log('协力首拍 · 解码亮度第 %d 轨 %d/%d · 帧 %.6f · 触发 %.6f · PLAY %.6f · 谱面锚点 %.6f · 首批提交 %.6f' %
                             (hit[0]+1, hit[1], hit[2], frame_stamp, trigger_time, play_start, t0, last_commit))
                self.phase('正在演奏 · #%d' % sid)
                self.room_status('playing', '已发送首批触控，正在演奏', sid)
            if late>=.010:delayed.append((late,t,woke-deadline))
        phase.raise_if_unhealthy()
        check_manual_bailout()
        if bailout_monitor is not None and bailout_monitor.awaiting_decision:
            tail_deadline = min(time.perf_counter() + 2.0,
                                clock.wall(bailout_monitor.confirm_deadline + 0.8) + phase.correction_seconds())
            while bailout_monitor.decision is None and time.perf_counter() < tail_deadline:
                phase.raise_if_unhealthy()
                check_manual_bailout()
                self.wait(.015)
            phase.raise_if_unhealthy()
            check_manual_bailout()
        if callable(temp_ap_consumer) and callable(temp_ap_releaser):
            temp_ap_completed = True
        resources.close()
        if planned_micro is not None and submitted_batches:
            self.completed_micro = dict(planned_micro, submitted_events=submitted_events, submitted_batches=submitted_batches,
                                        full_schedule=full_schedule)
            self.log('微操发送完毕 · #%d，%d 个偏移，%d 批触控' % (sid, planned_micro['offset_count'], submitted_batches))
        if first_send is not None:
            self.log('首批触控 %.3f 秒 · 首拍定位余量 %+.1f ms，发送相对排定时刻 %+.1f ms' % first_send)
        if delayed:
            worst=sorted(delayed,reverse=True)[:6]
            self.log('触控发送晚于排定时刻 10 ms 的批次 %d 个 · %s' % (len(delayed), '，'.join('%.3f 秒 +%.1f ms（唤醒 %+.1f，提交 %.1f）' % (t,late*1000,wake*1000,(late-wake)*1000) for late,t,wake in worst)))
        else:self.log('触控发送各批次均在排定时刻后 10 ms 以内')
        if self.o.live_sync or reference is not None:
            try:
                self.save_clock_trace(sid,phase)
            except (OSError,TypeError,ValueError) as exc:
                self.log('本局校时记录未能保存 · '+str(exc))
            state=phase.diagnostics()
            trace = getattr(getattr(phase, 'model', None), 'trace', None)
            if trace is not None:
                self.log('全曲校时（谱面秒，画面偏移ms，应用校正ms）' + str(trace))
            if reference is not None:self.log('开头 AP 校准 · 目标 %s ms，证据 %s' % (round(state['target_seconds']*1000,1) if state['target_seconds'] is not None else '未触发',state['early_evidence']))
            self.log('画面校时 · %.1f ms，观测 %d 帧，匹配 %d 次，基准 %s。%s。抽样（谱面秒，偏移 ms）%s' % (1000*state['correction_seconds'],state['processed_frames'],state['matches'],state['baseline'],state['error'] or state['reason'],state['observations']))
        self.device.release()
        self.phase('已发完整首谱面，等待结算' if full_schedule else '已发完续打段，等待结算')
        self.room_status('reading', '本曲触控已结束，等待读取结算', sid)
    def run(self):
        self.o.validate()
        recovery = self.o.auto_restart and self.o.mode in ('挖矿','组曲')
        if not recovery:
            self.foreground()
        if self.device.phone and self.o.mode!=MODES[0]:
            raise ValueError('手机使用单曲模式')
        source_book = self.book
        try:
            if self.o.mode==MODES[0]:
                self.book = playback_book_for_song(source_book, self.o.song, self.o.diff)
                events=self.book.events(self.o.song,self.o.diff)
                if _may_inject_random_great(self.o.profile):
                    self._skill_schedule(self.book, self.o.song)
                if not self.device.phone:
                    ssm_schedule(self.book,self.o.song,self.o,self.o.profile)
                    self.phase('等待单人或协力演出暂停图标')
                    self.wait_button(PAUSE,120)
                self.play(self.o.song,events)
                self.done=1
                return
            import original_modes
            activities = {'对邦':'versus', '组曲':'medley', '5v5':'f5_team' if self.o.pick == '车队模式' else 'f5_solo'}
            if self.o.mode == '挖矿' and not self.o.mining_queue.strip() and original_modes.available(self):
                return original_modes.run_mode(self, 'mining_auto')
            if self.o.mode in activities and original_modes.available(self):
                return original_modes.run_mode(self, activities[self.o.mode])
            if self.o.mode == '对邦' and self.o.region == 'cn' and callable(getattr(self.device, 'frame_fast', None)) and callable(getattr(self.vision, '_to_screen', None)):
                raise ValueError('国服竞演演出需要安装带有国服识别图的个人版')
            if use_cooperative_start_gate(self.o) and sys.platform == 'win32' and getattr(self.device,'serial',None):
                from manual_takeover import make_manual_takeover_guard
                guard = make_manual_takeover_guard(self.device.serial, self.stop)
                with guard:
                    if guard.hotkey_available:
                        self.log('主动停止热键 Ctrl+Alt+F12 已启用；窗口中的停止按钮也可用')
                    else:
                        self.log('停止热键不可用，请使用窗口中的停止按钮')
                    try:
                        self.navigate()
                    except Cancelled:
                        if guard.reason == 'manual_stop_hotkey':
                            raise Cancelled('已按主动停止热键，自动演出与续匹配均已停止') from None
                        raise
            else:
                self.navigate()
        finally:
            self.book = source_book
            self.device.release()
    def wait_button(self,names,timeout):
        end=time.monotonic()+timeout
        next_check=0.0
        while time.monotonic()<end:
            if time.monotonic()>=next_check:
                self.foreground()
                next_check=time.monotonic()+1
            frame=self.frame()
            if self.vision.button(frame,names,ocr=False):
                return
            self.wait(.09)
        raise TimeoutError('未识别到 '+names[0]+'。可在校准页从当前截图录制对应模板')
    def navigate(self):
        self._active_manual_pick_token = None
        self._round_temp_diff_locked = False
        default_diff = self.o.diff
        try:
            return self._navigate_body()
        finally:
            was_changed = (self.o.diff != default_diff)
            self.o.diff = default_diff
            if getattr(self, '_round_temp_diff_locked', False) or was_changed:
                self._round_temp_diff_locked = False
                releaser = getattr(self, 'release_temp_diff', None)
                if callable(releaser):
                    try:
                        releaser(False)
                    except Exception:
                        pass
            token = getattr(self, '_active_manual_pick_token', None)
            self._active_manual_pick_token = None
            if token is not None:
                canceller = getattr(self, 'cancel_manual_song_pick', None)
                if callable(canceller):
                    try:
                        canceller(token, '演出导航结束')
                    except Exception:
                        pass

    def _navigate_body(self):
        from selection import SelectionOptions, Selector, Decision, perform, mode_buttons, selected_song_on_list
        import re
        o = self.o
        tokens = [v for v in re.split(r'[,，;；\s]+', o.mining_queue.strip()) if v]
        if any(not value.isdigit() or int(value) <= 0 for value in tokens):
            raise ValueError('挖矿队列请填写正整数歌曲 ID，用逗号分隔')
        queue = tuple(int(value) for value in tokens)
        selector = Selector(SelectionOptions(
            mode=o.mode, region=o.region, song=o.song, diff=o.diff,
            room=o.room, pick=o.pick, versus_room=o.versus_room, auto_song=o.auto_song, mining_songs=queue,
            mining_filter='', visible_mining=o.mode == '挖矿' and not queue,
            # These are song-list rows only; selected-song identity is obtained
            # separately on an explicit single-song details screen.
            row_box=(.02, .15, .98, .90)), self.book)
        routes = mode_buttons(selector.o)
        multiplayer = o.mode in ('协力', '车队', '对邦', '5v5')
        coop_flow = o.mode in ('协力', '车队')
        matched_required = multiplayer and (o.mode != '车队' or o.auto_song)
        state, sid, difficulty_ready = 'route', None, False
        last_change, restarts = time.monotonic(), 0
        previous_action = None
        previous_context = None
        result_counted = False
        settlement_popup_since = None
        played_ocr_at = 0.0
        result_missing = 0
        start_clicked = False
        coop_identity_lock = None
        coop_result_reader = None
        if coop_flow and o.region=='cn':
            from coop_results import CoopResultReader
            coop_result_reader=CoopResultReader(self.vision,mode=o.mode)

        fast_page = None
        fast_frame = None
        recruitment_since = None
        recruitment_ready_frames = 0
        coop_passive_since = None
        vote_attempts = 0
        vote_departure_seen = False
        room_number = 0
        title_wait_since = None
        title_samples = 0
        public_pause_since = None
        public_title_poll_at = None
        vote_sent_at = 0.
        occluded_vote_used = False
        manual_pick_token = None
        manual_pick_prompted = False
        manual_pick_deadline = None
        manual_pick_title_sig = None
        ready_song = None
        ready_sent_at = 0.
        streaming_coop = (coop_flow and o.region == 'cn'
                          and callable(getattr(self.device, 'frame_fast', None)))
        public_free_handoff = None
        public_match_active = False
        public_return = None
        from public_room_interrupt import PublicRoomInterrupt
        public_interrupt = PublicRoomInterrupt()
        manual_convoy_refill = False
        coop_bailout_enabled = bool(o.mode == '协力' and o.region == 'cn' and getattr(o, 'coop_bailout', False))
        startup_recovery = bool(o.auto_restart and o.mode in ('挖矿','组曲'))
        if startup_recovery or coop_bailout_enabled:
            from recovery_navigation import load_startup_templates
            load_startup_templates(self.vision, o.region)
        coop_bailout_restarts = 0
        coop_recovery_since = None
        coop_startup_sent_at = 0.
        coop_startup_retry_taps = 0
        coop_startup_retry_checked_at = 0.
        last_net_retry_at = 0.
        consecutive_net_retries = 0
        one_shot_vote_pending = False
        base_diff = o.diff
        round_temp_diff_locked = False
        game_diff_dirty = False
        last_accepted_diff = None
        public_difficulty_checked = False
        free_public = o.mode == '协力' and o.region == 'cn' and o.room in ('自由房间','自由房')
        public_live = streaming_coop and use_cooperative_start_gate(o)
        if public_live:
            check_stream = getattr(self.device, 'check_public_opening_stream', None)
            if callable(check_stream):
                check_stream()
            from public_vote_page import public_vote_action
            from coop_ready_controls import difficulty_action, performance_3d_action, ReadyClickVerifier
            ready_receipt = ReadyClickVerifier()
            public_difficulty_checked = False
            reset_draw = getattr(self.vision, 'reset_public_draw', None)
            if callable(reset_draw):
                reset_draw()
            warm = getattr(self.vision,'prepare_coop_recognition',None)
            if callable(warm):
                try:
                    warm()
                except (ImportError,OSError,ValueError,RuntimeError) as exc:
                    self.log('协力曲名预加载未完成，进入准备页时重试 · '+str(exc))


        def commit_one_shot_coop_pick():
            nonlocal one_shot_vote_pending
            if not one_shot_vote_pending:
                return
            one_shot_vote_pending = False
            if o.mode == '协力' and o.pick == '指定歌曲':
                from public_vote_page import DIRECT_CONFIRM_LABEL
                o.pick = '直接点确定'
                self.log('一次性「当前谱面」已选歌并提交，后续自动切换为「%s」' % DIRECT_CONFIRM_LABEL)
                pick_cb = getattr(self, 'on_coop_pick_change', None)
                if callable(pick_cb):
                    pick_cb(DIRECT_CONFIRM_LABEL)

        def song_supports_diff(song_id, diff, frame=None):
            """Return True (supported), False (positively unsupported), or None (unknown/defer)."""
            if diff in ('easy', 'normal', 'hard', 'expert'):
                return True
            if diff != 'special':
                return False
            if song_id is None:
                # Defer until the drawn song ID is actually recognized; never drop a
                # user's one-shot SPECIAL reservation prematurely on an unread frame.
                return None
            catalog = getattr(self.vision, '_catalog', None)
            if isinstance(catalog, dict):
                entry = catalog.get(str(int(song_id)))
                if isinstance(entry, dict) and isinstance(entry.get('difficulty'), dict):
                    if '4' not in entry['difficulty']:
                        return False
            if getattr(self.book, 'public_downloads', False) is not True:
                diff_reader = getattr(self.book, 'difficulties', None)
                if callable(diff_reader):
                    avail = diff_reader(int(song_id))
                    if avail is not None and 'special' not in avail:
                        return False
            if frame is not None and coop_flow and button(frame, ['协力难度界面'], ocr=False):
                if not button(frame, ['协力本方已准备'], ocr=False):
                    cur_reader = getattr(self.vision, 'coop_personal_difficulty', None)
                    cur_diff = cur_reader(frame) if callable(cur_reader) else None
                    if cur_diff != 'special' and not button(frame, ['协力SPECIAL', '协力SPECIAL已准备'], ocr=False):
                        return False
            return True

        def sync_round_diff(frame=None, song_id=None):
            nonlocal difficulty_ready, game_diff_dirty, public_difficulty_checked
            if not multiplayer or round_temp_diff_locked:
                return
            peeker = getattr(self, 'peek_temp_diff', None)
            req = str(peeker() or '').strip().lower() if callable(peeker) else ''
            if req not in ('easy', 'normal', 'hard', 'expert', 'special'):
                req = ''
            target = req if (req and req != base_diff) else base_diff
            if target == 'special':
                supported = song_supports_diff(song_id, 'special', frame)
                if supported is None:
                    # Song identity not yet read: defer without mutating o.diff or releasing reservation.
                    return
                if supported is False:
                    self.log('本曲 #%s 无 SPECIAL 难度，自动回退为默认难度 %s' % (song_id, base_diff.upper()))
                    releaser = getattr(self, 'release_temp_diff', None)
                    if callable(releaser):
                        releaser(False, 'no_special')
                    target = base_diff
            if target != o.diff:
                o.diff = target
                selector.o.diff = target
                difficulty_ready = False
                selector.diff_clicked = False
                self._prepared_public_score = None
                if public_live:
                    public_difficulty_checked = False
                if target != base_diff:
                    game_diff_dirty = True
                    self.log('本局应用临时难度 · %s（仅本局生效，结束后自动恢复 %s）' % (
                        target.upper(), base_diff.upper()))
                else:
                    self.log('本局已恢复默认难度 · %s' % base_diff.upper())

        def lock_round_diff():
            nonlocal round_temp_diff_locked, game_diff_dirty
            if not multiplayer or round_temp_diff_locked:
                return
            round_temp_diff_locked = True
            self._round_temp_diff_locked = True
            applied = o.diff if o.diff != base_diff else ''
            if applied:
                game_diff_dirty = True
            locker = getattr(self, 'lock_temp_diff', None)
            if callable(locker):
                locker(applied)

        def reset_round_diff(completed=False):
            nonlocal round_temp_diff_locked, game_diff_dirty, last_accepted_diff, public_difficulty_checked
            if not multiplayer:
                return
            was_locked = round_temp_diff_locked
            was_overridden = (o.diff != base_diff)
            o.diff = base_diff
            selector.o.diff = base_diff
            last_accepted_diff = None
            if (was_overridden or game_diff_dirty) and public_live:
                public_difficulty_checked = False
            if was_locked:
                round_temp_diff_locked = False
                self._round_temp_diff_locked = False
                game_diff_dirty = False
                releaser = getattr(self, 'release_temp_diff', None)
                if callable(releaser):
                    releaser(bool(completed))

        def button(frame, names, ocr=True):
            return self.vision.button(frame, list(names), ocr=ocr and not (fast_page and frame is fast_frame))

        def tap_once(hit, context):
            nonlocal previous_action, previous_context, last_change
            nonlocal ready_song, ready_sent_at
            if previous_context != context:
                previous_action = None
                previous_context = context
            if not hit:
                previous_action = None
                return False
            identity = (context, hit[0], round(hit[1], 2), round(hit[2], 2))
            verify_delivery = public_live and context == 'start'
            if verify_delivery and ready_song == (self.done, sid, o.diff):
                # Original click verification retries a still-visible control
                # on a fresh screenshot. Cancel Ready is a different control.
                if time.monotonic() - ready_sent_at < .1:
                    return False
            elif identity == previous_action:
                return False
            if public_live and (context == 'start' or
                                (context == 'pick' and o.pick in ('直接点确定','不指定歌曲','随机选曲'))):
                if not self.press_public_control(context, sid):
                    previous_action = None
                    return False
            elif streaming_coop and not context.startswith('startup-'):
                if not self.press_coop(frame, hit, context):
                    previous_action = None
                    if context=='start' and getattr(self,'last_coop_press',{}).get('reason') in ('frame_age_expired','fresh_frame_wait_timeout'):
                        # A short capture stall does not invalidate the chart
                        # candidate or consume a delivered-ready attempt. The
                        # normal page loop revalidates it under its own timeout.
                        self.wait(.04)
                    if context == 'room':
                        selector.room_clicked = False
                    if context == 'difficulty':
                        selector.diff_clicked = False
                    return False
            else:
                self.press(hit)
            previous_action = identity
            last_change = time.monotonic()
            if verify_delivery:
                current = (self.done, sid, o.diff)
                ready_song, ready_sent_at = current, last_change
                ready_receipt.mark_clicked()
            return True

        def apply(decision, context):
            nonlocal previous_action, previous_context, last_change
            if decision.kind == 'tap':
                return tap_once(decision.hit, context)
            if decision.kind == 'swipe':
                self.foreground()
                fresh = self.frame()
                if button(fresh, STOP_DIALOG + ['确认购买', '購入確認', '消費確認']):
                    raise RuntimeError('滑动前出现资源消耗页面，已停止')
                if not button(fresh, ['选歌界面', '曲目列表', '筛选', '絞り込み']):
                    self.phase('滑动前页面已改变，等待重新识别')
                    return False
                self.foreground()
                perform(self.device, decision, self.wait)
                self.wait(o.settle)
                previous_action = None
                previous_context = context
                last_change = time.monotonic()
                return True
            self.phase(decision.message)
            return False

        def recover_noncompetitive(reason, closed=False):
            nonlocal restarts, sid, difficulty_ready, start_clicked, state
            nonlocal previous_action, previous_context, last_change, result_counted, result_missing, startup_recovery
            if not (o.auto_restart and o.mode in ('挖矿','组曲') and restarts < 2):
                return False
            if o.mode == '组曲' and selector.completed_count % 3:
                raise RuntimeError('组曲已完成部分歌曲，无法确认重启后的首序；请手动完成本组后重新开始')
            self.wait()
            if not closed:self.foreground()
            self.log(reason+' · 按本次允许异常重启恢复，已完成首数保留')
            if closed:
                if self.game.recovery_surface() != 'launcher_closed':
                    raise RuntimeError('恢复前前台状态变化，已停止')
                self.wait()
                self.game.launch()
            else:self.game.restart()
            self.wait(8)
            restarts += 1
            selector.reset_selection()
            sid, difficulty_ready, start_clicked = None, False, False
            state, result_counted, result_missing = 'route', False, 0
            startup_recovery = True
            previous_action = previous_context = None
            last_change = time.monotonic()
            return True

        def clear_manual_pick(reason='', *, reset_prompted=False):
            nonlocal manual_pick_token, manual_pick_deadline, manual_pick_title_sig, manual_pick_prompted
            if manual_pick_token is not None:
                canceller = getattr(self, 'cancel_manual_song_pick', None)
                if callable(canceller):
                    try:
                        canceller(manual_pick_token, reason)
                    except Exception:
                        pass
            manual_pick_token = None
            self._active_manual_pick_token = None
            manual_pick_deadline = None
            manual_pick_title_sig = None
            if reset_prompted:
                manual_pick_prompted = False

        def recover_coop_bailout(reason, *, force_restart=False):
            nonlocal coop_bailout_restarts, coop_recovery_since, coop_startup_sent_at, startup_recovery
            nonlocal coop_startup_retry_taps, coop_startup_retry_checked_at
            nonlocal sid, difficulty_ready, start_clicked, state, result_counted, result_missing
            nonlocal ready_song, coop_identity_lock, previous_action, previous_context, last_change
            nonlocal vote_attempts, vote_departure_seen, occluded_vote_used, public_pause_since, title_wait_since
            nonlocal public_title_poll_at, public_match_active, public_free_handoff, ready_receipt
            clear_manual_pick('正在重启退房', reset_prompted=True)
            reset_round_diff(completed=False)
            manual = ('手动主动跳车' in str(reason)) or ('手动选择退房重启' in str(reason))
            if not manual and coop_bailout_restarts >= 5:
                if force_restart:
                    # Never leave the game sitting inside the coop room when hitting the safety cap.
                    try:
                        self.device.release()
                        stop_game = getattr(self.game, 'stop', None)
                        if callable(stop_game):
                            stop_game()
                    except Exception:
                        pass
                raise RuntimeError('协力连续跳车或退房重启已达 5 次上限，已安全停止')
            self.wait()
            self.device.release()
            self.foreground()
            from recovery_navigation import load_startup_templates
            load_startup_templates(self.vision, o.region)
            if manual:
                self.log('触发手动主动跳车 · %s · 此局作废（当前已完成 %d 首）' % (reason, self.done))
            else:
                coop_bailout_restarts += 1
                self.log('触发协力退房恢复 · %s · 此局作废（当前已完成 %d 首，连续第 %d/5 次）' %
                         (reason, self.done, coop_bailout_restarts))
            self.room_status('waiting', '正在退房恢复（%s）' % reason)
            from device import DeviceError
            fast_ok = False
            if not force_restart:
                from coop_bailout import fast_coop_bailout
                try:
                    fast_ok = bool(fast_coop_bailout(self))
                except Cancelled:
                    raise
                except (DeviceError, RuntimeError, OSError) as exc:
                    self.log('快捷返回异常 · %s · 回退为重启游戏恢复' % exc)
                    fast_ok = False
            self.wait()
            if not fast_ok:
                self.log('执行关闭并重启游戏恢复（%s）' % ('手动主动跳车' if manual else ('连续第 %d/5 次' % coop_bailout_restarts)))
                self.room_status('waiting', '正在关闭并重启游戏（%s）' % reason)
                setter = getattr(self.game, 'set_auto_restart', None)
                if callable(setter):
                    setter(True)
                try:
                    self.wait()
                    self.game.restart()
                except DeviceError as exc:
                    if '停止游戏后前台已变化' not in str(exc) or not callable(getattr(self.game, 'recovery_surface', None)):
                        raise
                    self.log('强杀后模拟器切回桌面过渡中，短暂等待并确认后拉起游戏')
                    settle_deadline = time.monotonic() + 5.0
                    launched = False
                    while time.monotonic() < settle_deadline:
                        self.wait(.3)
                        surface = self.game.recovery_surface()
                        if surface == 'launcher_closed':
                            self.game.launch()
                            launched = True
                            break
                        if surface == 'game':
                            launched = True
                            break
                    if not launched:
                        raise
                self.wait(8)
            else:
                self.wait(.3)
            selector.reset_selection()
            self._prepared_public_score = None
            sid, difficulty_ready, start_clicked = None, False, False
            ready_song = coop_identity_lock = None
            vote_attempts, vote_departure_seen = 0, False
            occluded_vote_used = False
            public_pause_since = title_wait_since = public_title_poll_at = None
            public_match_active = False
            public_free_handoff = None
            if public_live:
                ready_receipt = ReadyClickVerifier()
                if callable(reset_draw):
                    reset_draw()
            state, result_counted, result_missing = 'route', False, 0
            startup_recovery = True
            coop_recovery_since = time.monotonic()
            coop_startup_sent_at = 0.
            coop_startup_retry_taps = 0
            coop_startup_retry_checked_at = 0.
            previous_action = previous_context = None
            last_change = coop_recovery_since

        while o.count == 0 or self.done < o.count:
            self.wait()
            if coop_recovery_since is not None:
                now = time.monotonic()
                if now - coop_recovery_since > 150:
                    raise TimeoutError('协力跳车重启后超过 150 秒未回到协力流程，已停止')
                fg_reader = getattr(self.game, 'current_foreground', None)
                if callable(fg_reader) and fg_reader() != self.game.package:
                    self.phase('等待重启后的游戏回到前台')
                    self.wait(.5)
                    continue
                last_change = now
            if o.auto_restart and o.mode in ('挖矿','组曲'):
                surface_reader=getattr(self.game,'recovery_surface',None)
                if callable(surface_reader):
                    surface=surface_reader()
                    if surface == 'launcher_closed':
                        if recover_noncompetitive('目标游戏已关闭，当前为系统桌面',closed=True):continue
                        raise RuntimeError('自动启动恢复次数已用尽，已停止')
                    if surface != 'game':
                        raise RuntimeError('当前为其他应用或前台无法确认，未启动或重启游戏')
            if public_free_handoff is not None:
                frame=public_free_handoff
                public_free_handoff=None
            elif streaming_coop and state == 'played':
                frame = self.frame_latest(timeout=0.10)[0]
            else:
                frame = self.frame(fast=True) if streaming_coop else self.frame()
            if (o.region == 'cn' and hasattr(frame, 'size')
                    and callable(getattr(self.vision, '_prepare', None))
                    and callable(getattr(self.vision, '_to_screen', None))):
                px_retry = self.vision._prepare(frame)
                if getattr(px_retry, 'shape', None) == (720, 1280, 3):
                    from settlement_popups import has_modal_candidate, network_retry_popup_scan
                    if has_modal_candidate(px_retry):
                        now_retry = time.monotonic()
                        ocr_reader = self.vision if type(self.vision).__name__ == 'Vision' else None
                        retry_hit = network_retry_popup_scan(px_retry, ocr=ocr_reader)
                        if retry_hit is not None:
                            if retry_hit[1] is None:
                                self.wait(.12)
                                continue
                            if now_retry - last_net_retry_at >= .85:
                                self.wait()
                                self.foreground()
                                fresh_retry_frame = self.frame(fast=True) if streaming_coop else self.frame()
                                fresh_px = (self.vision._prepare(fresh_retry_frame)
                                            if hasattr(fresh_retry_frame, 'size') else None)
                                confirmed = (network_retry_popup_scan(fresh_px, ocr=ocr_reader)
                                             if getattr(fresh_px, 'shape', None) == (720, 1280, 3) else None)
                                if confirmed is not None and confirmed[1] is not None:
                                    self.wait()
                                    rx, ry = self.vision._to_screen(confirmed[1][0] / 1280, confirmed[1][1] / 720)
                                    self.device.tap(rx, ry, hold_seconds=.045)
                                    consecutive_net_retries += 1
                                    sent_now = time.monotonic()
                                    last_net_retry_at = sent_now
                                    if consecutive_net_retries <= 60:
                                        last_change = sent_now
                                    if coop_recovery_since is not None:
                                        coop_startup_sent_at = sent_now
                                        coop_startup_retry_checked_at = sent_now
                                        public_interrupt.note_retry_sent(sent_now)
                                    self.log('识别到连接失败弹窗，点击「重试」（连续第 %d 次）' % consecutive_net_retries)
                                    self.wait(.45)
                                    continue
                            else:
                                self.wait(.12)
                                continue
                    else:
                        consecutive_net_retries = 0
            if (o.mode == '协力' and o.region == 'cn'
                    and o.room in ('自由房间','新手房间','常规房间','高手房间','首席房间','传说房间')
                    and state == 'route' and public_interrupt.dismiss(self,frame)):
                # Original interruption branch returns to room without a completed live.
                clear_manual_pick('房间已中断返回', reset_prompted=True)
                reset_round_diff(completed=False)
                selector.reset_selection()
                self._prepared_public_score = None
                sid, difficulty_ready, start_clicked = None, False, False
                ready_song = coop_identity_lock = None
                previous_action = previous_context = None
                vote_attempts, vote_departure_seen = 0, False
                occluded_vote_used = False
                one_shot_vote_pending = False
                public_pause_since = title_wait_since = public_title_poll_at = None
                public_match_active = False
                public_free_handoff = None
                if public_live:
                    ready_receipt = ReadyClickVerifier()
                    if callable(reset_draw):reset_draw()
                last_change = time.monotonic()
                if coop_recovery_since is not None and public_interrupt.last_dismiss_label == '网络错误重试':
                    coop_startup_sent_at = last_change
                    coop_startup_retry_checked_at = last_change
                continue
            fast_page = None
            fast_frame = frame
            fast_recognizer = getattr(self.vision,'coop_fast_page',None)
            awaiting_public_pause = (public_live and state == 'route' and start_clicked
                                     and difficulty_ready and sid is not None)
            # AutoBangDream tests the pause control itself. Check it first:
            # a missed loading frame or an unrelated page classification must
            # never delay arming after a room has readied.
            if awaiting_public_pause:
                if public_pause_since is None:
                    public_pause_since = time.monotonic()
                if time.monotonic()-public_pause_since >= 300:
                    self._prepared_public_score = None
                    raise RuntimeError('公开协力等待暂停按钮已达300秒；本地安全停止，未下发谱面')
            else:
                public_pause_since = None
            pause_reader = getattr(self.vision, 'cooperative_pause', None)
            public_pause_hit = (pause_reader(frame) if callable(pause_reader) else
                                self.vision.button(frame, ['协力暂停','暂停'], ocr=False)) if awaiting_public_pause else None
            if awaiting_public_pause and public_pause_hit:
                self.room_status('recognized', '已看到协力暂停按钮，正在检测首拍', sid)
                self.phase('已看到协力暂停按钮，开始连续观察首拍')
                from coop_bailout import CoopTeammateBailout
                try:
                    lock_round_diff()
                    self.play(sid)
                except CoopTeammateBailout as exc:
                    recover_coop_bailout(str(exc))
                    continue
                reset_round_diff(completed=True)
                state = 'played'
                result_counted = False
                previous_action = previous_context = None
                last_change = time.monotonic()
                continue
            if coop_flow and callable(fast_recognizer):
                fast_page = fast_recognizer(frame)
                if fast_page == 'vote' and o.pick in ('不指定歌曲', '随机选曲'):
                    vote_check_names = ['协力随机选曲', '随机选曲'] if o.pick == '随机选曲' else ['不指定歌曲']
                    if not self.vision.button(frame, vote_check_names, ocr=False):
                        fast_page = None
                self.vision._navigation_template_frame = frame if fast_page else None
            if awaiting_public_pause:
                from public_room_entry import quick_public_room
                if quick_public_room(self,frame):
                    # _coop_detect_pause_and_play returns back_to_room on any
                    # cooperative room tier. A roulette animation is not one.
                    selector.reset_selection()
                    reset_round_diff(completed=False)
                    self._prepared_public_score = None
                    sid, difficulty_ready, start_clicked = None, False, False
                    ready_song = coop_identity_lock = None
                    public_pause_since = title_wait_since = public_title_poll_at = None
                    previous_action = previous_context = None
                    vote_attempts, vote_departure_seen = 0, False
                    occluded_vote_used = False
                    title_wait_since = public_title_poll_at = None
                    if callable(reset_draw):
                        reset_draw()
                    ready_receipt = ReadyClickVerifier()
                    public_free_handoff = frame
                    public_match_active = False
                    last_change = time.monotonic()
                    self.room_status('waiting', '已离开上一间房，等待本次抽选')
                    self.log('准备后已回到公开选房，清除前一房间的谱面，重新匹配')
                    continue
                if fast_page == 'difficulty':
                    receipt = ready_receipt.observe(self.vision, frame, time.monotonic())
                    if receipt.status != 'retry':
                        self.phase('本方已准备，等待协力暂停按钮')
                        self.wait(1.)
                        continue
                    if self.press_public_control('start', sid):
                        self.wait(1.)
                        continue
                    start_clicked = difficulty_ready = False
                else:
                    self.room_status('waiting', '本方已准备，正在检测协力暂停按钮', sid)
                    self.wait(1.)
                    continue
            if not fast_page and o.mode=='协力' and o.region=='cn' and not awaiting_public_pause:
                from public_room_entry import quick_public_room
                if quick_public_room(self,frame):
                    fast_page='room'
                    self.vision._navigation_template_frame=frame
            if (public_live and state == 'route' and
                    fast_page in ('recruitment','vote','roulette','difficulty')):
                public_match_active=True
            if fast_page in ('roulette', 'difficulty', 'download'):
                commit_one_shot_coop_pick()
            if fast_page in ('vote','room','recruitment'):
                ready_song=None
                if fast_page in ('room', 'recruitment'):
                    one_shot_vote_pending = False
            if fast_page in ('vote','room','recruitment','roulette','download'):
                if manual_pick_token is not None or manual_pick_prompted:
                    clear_manual_pick('已离开准备页', reset_prompted=True)
            if public_live and state == 'route' and fast_page == 'vote' and o.pick in ('直接点确定','不指定歌曲','随机选曲'):
                if vote_departure_seen:
                    reset_round_diff(completed=False)
                    selector.reset_selection()
                    sid, difficulty_ready, start_clicked = None, False, False
                    coop_identity_lock = None
                    previous_action = previous_context = None
                    vote_departure_seen, vote_attempts = False, 0
                    occluded_vote_used = False
                    ready_receipt = ReadyClickVerifier()
                    self._prepared_public_score = None
                    if callable(reset_draw):
                        reset_draw()
                if not selector.pick_clicked or time.monotonic() - vote_sent_at >= (0.45 if occluded_vote_used else .1):
                    from public_vote_page import OCCLUDED_VOTE_CONFIRM_SCORE
                    hit = public_vote_action(self.vision, frame, o.pick, page_known=True)
                    previous_action = None
                    is_occluded = bool(hit and hit[0] == '协力投票确定' and len(hit) >= 4 and hit[3] == OCCLUDED_VOTE_CONFIRM_SCORE)
                    if tap_once(hit, 'pick'):
                        if is_occluded and not occluded_vote_used:
                            self.log('选歌页确定按钮疑似被右下角加载提示遮挡，按固定位置点击确定')
                        occluded_vote_used = is_occluded
                        selector.pick_clicked = True
                        vote_attempts += 1
                        vote_sent_at = time.monotonic()
                        self.room_status('waiting', '已投票，等待房间抽选')
                self.wait(.1)
                continue
            if public_match_active and state == 'route' and not fast_page:
                if public_live and (manual_pick_token is not None or manual_pick_deadline is not None):
                    pick_decision = None
                    if manual_pick_token is not None and callable(getattr(self, 'poll_manual_song_pick', None)):
                        pick_decision = self.poll_manual_song_pick(manual_pick_token)
                        if pick_decision is not None and pick_decision[0] == 'restart':
                            clear_manual_pick('已选择立即重启退房', reset_prompted=True)
                            recover_coop_bailout('准备页曲名未识别（手动选择退房重启）', force_restart=True)
                            continue
                        if pick_decision is not None and pick_decision[0] == 'pick' and pick_decision[1] is not None:
                            same_title = getattr(self.vision, 'public_draw_same_title', None)
                            if manual_pick_title_sig is not None and callable(same_title) and same_title(frame, manual_pick_title_sig):
                                binder = getattr(self.vision, 'bind_manual_public_draw', None)
                                try:
                                    bound = binder(frame, pick_decision[1], difficulty=o.diff, learn=True) if callable(binder) else {'song_id': int(pick_decision[1]), 'learned': False}
                                except ValueError as exc:
                                    self.log('手动定位失败 · %s' % exc)
                                    clear_manual_pick('所选曲目无效', reset_prompted=True)
                                else:
                                    clear_manual_pick('已完成手动定位', reset_prompted=True)
                                    public_title_poll_at = None
                                    self.log('已手动定位本局曲目 · #%d%s' % (
                                        int(pick_decision[1]),
                                        '（已记住该曲名图，下次自动识别）' if bound.get('learned') else '（仅本局生效）',
                                    ))
                                continue
                            # Do not discard a fresh user pick on a transient blank frame; wait briefly for prep frame.
                            if manual_pick_deadline is None or time.monotonic() < manual_pick_deadline + 1.5:
                                self.wait(.04)
                                continue
                    if manual_pick_deadline is not None and time.monotonic() >= manual_pick_deadline:
                        clear_manual_pick('15 秒未定位，自动关闭游戏重启', reset_prompted=True)
                        recover_coop_bailout('准备页曲名 15 秒未定位，关闭游戏退房重启', force_restart=True)
                        continue
                # Recruitment, vote, draw and preparation have dedicated visual
                # markers. While the room animates, a blind full-screen text
                # pass can finish several seconds after the next button appeared.
                self.phase('等待房间显示投票、准备或选房画面')
                self.wait(.04)
                continue
            if (not fast_page and coop_result_reader is not None
                    and callable(getattr(coop_result_reader,'quick',None))
                    and coop_result_reader.quick(frame)):
                fast_page='coop_result'
                self.vision._navigation_template_frame=frame
            played_px = None
            played_modal = False
            allow_played_ocr = True
            if streaming_coop and state == 'played' and hasattr(frame, 'size'):
                from settlement_popups import has_modal_candidate
                played_px = self.vision._prepare(frame)
                played_modal = has_modal_candidate(played_px)
                now_played = time.monotonic()
                allow_played_ocr = played_modal or (now_played - played_ocr_at >= 1.5)
                if allow_played_ocr:
                    played_ocr_at = now_played
            # Resource dialogs and interrupted performances take precedence over
            # every route, result and generic-looking confirmation button.
            blocked = button(frame, STOP_DIALOG + ['星石不足', '确认购买', '購入確認', '消費確認'], ocr=allow_played_ocr)
            if blocked:
                # The original convoy instructions require the player to refill,
                # press Continue, and confirm returning to the room themselves.
                # Keep this task alive without sending any input to that dialog.
                if (o.mode == '车队' and state == 'route'
                        and button(frame, MANUAL_CONVOY_REFILL)
                        and not button(frame, PURCHASE_DIALOG)):
                    manual_convoy_refill = True
                    self.phase('车队补火等待：请手动补火、继续演出并确定回房；原任务保持等待')
                    self.wait(.12)
                    continue
                raise RuntimeError('检测到补给或资源消耗页面，请手动处理后继续')
            if manual_convoy_refill:
                # A disappearing modal alone is not evidence that the player
                # has finished. Never click generic Continue/OK confirmations.
                if button(frame, ['没血了', '生命值用尽', '演出暂停了', '演出失败', 'LIVE FAILED']):
                    raise RuntimeError('检测到演出失败或中断，未计入完成次数')
                returned = button(frame, ['协力私人招募', '私人房间', '协力投票界面',
                                           '选曲方式', '歌曲投票', '不指定歌曲',
                                           '协力难度界面', '匹配歌曲', '准备完毕',
                                           '协力准备完毕'], ocr=False)
                if not returned:
                    if button(frame, PAUSE, ocr=False):
                        raise RuntimeError('手动补火期间已进入演出，本局交回手动，未自动接奏')
                    if button(frame, ['房间列表', '选择房间'], ocr=False):
                        raise RuntimeError('车队已返回公开选房页，停止私人房间演出')
                    self.wait(.12)
                    continue
                manual_convoy_refill = False
                # Re-read the current song and difficulty before any ready
                # input; preserve completed-round accounting and vote state.
                start_clicked = difficulty_ready = False
                coop_identity_lock = None
                previous_action = previous_context = None
                selector.diff_clicked = False
                last_change = time.monotonic()
                self.phase('已确认返回车队页面，重新核对本局歌曲与难度后继续')
            if state in ('played', 'result') and hasattr(frame, 'size'):
                from settlement_popups import settlement_popup_scan
                if o.mode == '协力' and o.region == 'cn':
                    from settlement_popups import public_settlement_popup_scan as settlement_popup_scan
                popup = settlement_popup_scan(self.vision._prepare(frame))
                if popup is None:
                    settlement_popup_since = None
                if popup is not None:
                    now = time.monotonic()
                    if settlement_popup_since is None:
                        settlement_popup_since = now
                    if now - settlement_popup_since > 60:
                        raise TimeoutError('结算弹窗持续一分钟未消失，保留当前画面停止')
                    label, point = popup
                    self.room_status('reading', '结算弹窗 · ' + label, sid)
                    if point is None:
                        self.phase('结算弹窗等待按钮亮起 · ' + label)
                        self.wait(.16)
                        continue
                    self.wait()
                    self.foreground()
                    fresh = self.frame(fast=True)
                    if settlement_popup_scan(self.vision._prepare(fresh)) == popup:
                        x, y = self.vision._to_screen(point[0] / 1280, point[1] / 720)
                        self.device.tap(x, y, hold_seconds=.045)
                        self.log('结算弹窗 · ' + label)
                        previous_action = previous_context = None
                        last_change = time.monotonic()
                    self.wait(.16)
                    continue

            failed = button(frame, ['没血了', '生命值用尽', '演出暂停了', '演出失败', 'LIVE FAILED'], ocr=allow_played_ocr)
            if (fast_page or (streaming_coop and state == 'played')) and callable(getattr(self.vision,'play_failed',None)):
                failed = failed or self.vision.play_failed(frame)
            if failed:
                if recover_noncompetitive('检测到演出失败或中断'):
                    continue
                raise RuntimeError('检测到演出失败或中断，未计入完成次数')
            if startup_recovery:
                startup_hit=button(frame,['恢复标题开始','恢复登录下一步','恢复大厅演出'],ocr=False)
                if not startup_hit and o.region=='jp':
                    from recovery_navigation import japanese_title_control
                    startup_hit=japanese_title_control(self.vision,frame)
                if not startup_hit and coop_recovery_since is not None and o.region=='cn' and hasattr(frame,'size'):
                    from coop_bailout import coop_startup_action
                    now_rec = time.monotonic()
                    retry_ready = (
                        coop_startup_retry_taps < 40
                        and (coop_startup_sent_at == 0.0 or now_rec - coop_startup_sent_at >= 2.5)
                        and (coop_startup_retry_checked_at == 0.0 or now_rec - coop_startup_retry_checked_at >= 1.5)
                    )
                    startup_hit=coop_startup_action(self.vision,frame,allow_retry=retry_ready)
                    if retry_ready:
                        coop_startup_retry_checked_at = now_rec
                if startup_hit:
                    if coop_recovery_since is not None and time.monotonic()-coop_startup_sent_at>=3.0:
                        previous_action=None
                    if tap_once(startup_hit,'startup-'+startup_hit[0]):
                        sent_now = time.monotonic()
                        coop_startup_sent_at = sent_now
                        if startup_hit[0] in ('恢复网络重试', '恢复返回确认'):
                            coop_startup_retry_taps += 1
                            public_interrupt.note_retry_sent(sent_now)
                    self.wait(.2)
                    continue
                if (button(frame,['选歌界面','曲目列表','歌曲详情','组曲选歌','组曲配置']+list(routes['entry']))
                        or (coop_recovery_since is not None and fast_page=='room')):
                    startup_recovery=False
                    if coop_recovery_since is not None:
                        coop_recovery_since=None
                        self.log('重启恢复已完成，重新进入协力流程')
            if o.mode=='车队' and button(frame,['房间列表','选择房间'],ocr=False):
                raise RuntimeError('车队已返回公开选房页，停止私人房间演出')
            if fast_page in ('roulette','download'):
                if fast_page == 'roulette':
                    self.room_status('recognizing', '歌曲抽选中，等待公布本局曲目')
                recruitment_since=None
                recruitment_ready_frames=0
                now=time.monotonic()
                if coop_passive_since is None:coop_passive_since=now
                if not public_live and now-coop_passive_since>120:
                    raise TimeoutError(o.mode+'抽选或资源加载等待超过两分钟，未点击未知页面')
                last_change=now
                self.phase('等待%s抽选结果'%o.mode if fast_page=='roulette' else '等待其他成员资源加载完成')
                self.wait(.12)
                continue
            coop_passive_since=None
            if o.mode == '车队' and state=='route' and button(frame, ['协力私人招募'], ocr=False):
                last_change = time.monotonic()
                self.room_status('waiting', '已进入私人房间，等待房主开始')
                self.phase('已在私人房间，等待房主开始')
                self.wait(.15)
                continue
            recruitment_reader=getattr(self.vision,'recognize_coop_recruitment',None)
            preparation_footer = getattr(self.vision, 'coop_preparation_footer_present', None)
            recruitment = (recruitment_reader(frame) if o.mode == '协力' and state == 'route'
                           and fast_page in (None, 'recruitment') and callable(recruitment_reader)
                           and not (callable(preparation_footer) and preparation_footer(frame)) else None)
            if recruitment is not None:
                self.room_status('waiting', '招募中，等待其他成员加入')
                if public_live:
                    # No original public-room evidence for a peer-count or
                    # elapsed-time condition that presses Start on this page.
                    last_change = time.monotonic()
                    self.phase('正在招募，等待游戏进入投票')
                    self.wait(.1)
                    continue
                now=time.monotonic()
                if recruitment_since is None:recruitment_since=now
                # A recognized recruitment wait is healthy, including an empty
                # lobby. It must not consume the generic stalled-page timeout.
                last_change=now
                recruitment_ready_frames=recruitment_ready_frames+1 if recruitment.get('start_enabled') and recruitment.get('other_players',0)>0 else 0
                if recruitment_ready_frames>=2 and (free_public or now-recruitment_since>=30):
                    tap_once(recruitment.get('hit'),'coop_recruitment_start')
                else:
                    self.phase('等待协力招募；仅有其他玩家且立刻开始按钮亮起后继续')
                self.wait(.3)
                continue
            recruitment_since=None
            recruitment_ready_frames=0
            if not (public_live and public_match_active) and time.monotonic() - last_change > 100:
                if recover_noncompetitive('界面长时间没有明确进展'):
                    continue
                if o.auto_restart and restarts < 2 and state == 'route' and o.mode in ('挖矿', '清 CP', '组曲'):
                    self.foreground()
                    self.game.restart()
                    self.wait(8)
                    restarts += 1
                    sid, difficulty_ready = None, False
                    start_clicked = False
                    selector.current_song = None
                    selector.clicked_song = None
                    selector.diff_clicked = False
                    previous_action = previous_context = None
                    last_change = time.monotonic()
                    continue
                raise TimeoutError('界面没有明确进展，已停止；请核对页面或录制对应上下文模板')

            if coop_result_reader is not None and hasattr(frame, 'size'):
                result_marker = None
            else:
                result_marker = button(frame, ['演出结果', '演出结算', 'LIVE RESULT', '组曲演出结果', '结算确定'])
            coop_result=None
            if coop_result_reader is not None and (state in ('played','result') or not fast_page or fast_page=='coop_result'):
                if allow_played_ocr:
                    coop_result=coop_result_reader.read(frame,in_result=state in ('played','result'))
                else:
                    coop_result=coop_result_reader.read(frame,in_result=state in ('played','result'),allow_ocr=False)
            previous_achievement = False
            if (streaming_coop and o.mode == '协力' and state == 'route' and not public_match_active
                    and not coop_result and fast_page in (None,'coop_result') and hasattr(frame,'size')):
                from public_room_return import PublicRoomReturn
                if public_return is None:
                    public_return = PublicRoomReturn(self, coop_result_reader)
                previous_achievement = public_return.can_resume_reward(self.vision._prepare(frame))
            early_group_anim = (
                streaming_coop and state == 'played' and not played_modal
                and coop_result is None and played_px is not None
                and coop_result_reader is not None and coop_result_reader._has_rank_text(played_px)
            )
            if (coop_result and coop_result['kind']=='group_animation') or early_group_anim:
                self.phase(o.mode+'团体成绩仍在动画中，快进跳过动画并等待下一步亮起')
                if callable(getattr(self.vision, '_to_screen', None)):
                    self.device.tap(*self.vision._to_screen(1279 / 1280, 719 / 720), hold_seconds=.012)
                self.wait(.05)
                continue
            if state=='route' and (previous_achievement or (coop_result and coop_result['startup_safe'])):
                # A user's preceding live is recovery context, never one of
                # this invocation's automatically completed performances.
                state='result';result_counted=False;result_missing=0
                selector.reset_selection()
                sid,difficulty_ready,start_clicked=None,False,False
                previous_action=previous_context=None
                last_change=time.monotonic()
                self.log('恢复%s结算导航 · 前局不计本次自动完成数'%o.mode)
            if coop_result_reader is not None and hasattr(frame,'size'):
                result_marker=coop_result if coop_result and coop_result['confirmed'] else None
            if state == 'played':
                native_return = None
                if o.mode == '挖矿' or (coop_flow and o.region == 'jp'):
                    import original_modes
                    if original_modes.available(self):
                        native_return = {'挖矿':'mining', '协力':'jp_public', '车队':'jp_team'}[o.mode]
                if not result_marker and not native_return:
                    self.phase('已完成触控，等待明确演出结算页面')
                    self.wait(.06 if streaming_coop else .15)
                    continue
                if not result_counted:
                    if native_return:
                        original_modes.run_mode(self, native_return)
                        selector.completed(sid)
                        self.done += 1
                        self.log('%s结算 · 已完成 %d 首' % (o.mode, self.done))
                        if (o.count and self.done >= o.count) or selector.exhausted:
                            return
                        state, sid, difficulty_ready, start_clicked = 'route', None, False, False
                        result_counted, result_missing = False, 0
                        coop_identity_lock = None
                        vote_attempts, vote_departure_seen = 0, False
                        previous_action = previous_context = None
                        last_change = time.monotonic()
                        continue
                    selector.completed(sid)
                    vote_attempts = 0
                    vote_departure_seen = False
                    self.done += 1
                    coop_bailout_restarts = 0
                    result_counted = True
                    self.log('确认结算 · 已完成 %d 首' % self.done)
                    recorder=getattr(self,'result_recorder',None)
                    if recorder is not None:recorder.confirmed()
                    if o.count and self.done >= o.count:
                        if o.mode == '协力':
                            if streaming_coop:
                                from public_room_return import PublicRoomReturn
                                self.room_status('reading', '次数已完成，等待协力结算退出', sid)
                                self.phase('公开协力次数已完成 · 确认结算退出')
                                if public_return is None:
                                    public_return = PublicRoomReturn(self, coop_result_reader)
                                public_return._result_sid = sid
                                public_return.finish_run()
                                self.room_status('waiting', '已退出公开协力', sid)
                            else:
                                self.room_status('waiting', '次数已完成，请手动确认结算退出协力', sid)
                        if o.mode == '车队':
                            if (coop_result_reader is not None
                                    and callable(getattr(self.vision, '_prepare', None))
                                    and callable(getattr(self.vision, '_to_screen', None))):
                                from convoy_return import ConvoyReturn
                                self.room_status('reading', '次数已完成，等待退出车队', sid)
                                self.phase('车队次数已完成 · 结算后退出车队')
                                ConvoyReturn(self, coop_result_reader).leave_room()
                                self.room_status('waiting', '已退出车队', sid)
                            else:
                                detail = '次数已完成，请在“再进行一次演出”弹窗手动选择否退出车队'
                                self.phase(detail)
                                self.room_status('waiting', detail, sid)
                        return
                    if selector.exhausted:
                        self.phase('挖矿 ID 队列已全部完成')
                        return
                state = 'result'
                sid, difficulty_ready = None, False
                start_clicked = False
                coop_identity_lock = None
                result_missing = 0
                previous_action = previous_context = None
                last_change = time.monotonic()
            if state == 'result' and streaming_coop and (coop_result or previous_achievement) and hasattr(frame,'size'):
                if o.mode == '车队':
                    from convoy_return import ConvoyReturn
                    self.phase('车队结算 · 等待同房续演')
                    ConvoyReturn(self, coop_result_reader).stay_in_room()
                    self.log('已确认留在车队，等待房主或下一局投票')
                else:
                    from public_room_return import PublicRoomReturn
                    self.phase('公开协力结算 · 返回选房重新匹配')
                    if public_return is None:
                        public_return = PublicRoomReturn(self, coop_result_reader)
                    self.room_status('reading', '正在推进结算，等待再次演出重新匹配', sid)
                    public_free_handoff = public_return.return_to_room_selection()
                    public_match_active = public_free_handoff is not None
                    self._prepared_public_score = None
                    if public_live:
                        ready_song = None
                        ready_receipt = ReadyClickVerifier()
                        if callable(reset_draw):
                            reset_draw()
                    self.log('已到下一局的投票页' if public_match_active else
                             '已确认回到公开选房页，开始下一局匹配')
                selector.reset_selection()
                sid, difficulty_ready, start_clicked = None, False, False
                coop_identity_lock = None
                vote_attempts, vote_departure_seen = 0, False
                state, result_counted, result_missing = 'route', False, 0
                self.room_status('waiting', '上一局已结算，等待下一局匹配或投票')
                previous_action = previous_context = None
                last_change = time.monotonic()
                continue
            if state == 'result' and (result_marker or coop_result):
                # Each label is valid only while an explicit result marker is
                # present. Never use generic 确定/决定 on other screens.
                result_missing = 0
                result_names = ['结算确定', '下一步', '下一步2', '奖励确定', '组曲下一步']
                if multiplayer:
                    result_names += ['返回房间']
                elif o.mode == '清 CP':
                    result_names += ['再次演出']
                else:
                    result_names += ['返回选歌', '返回曲目列表']
                result_hit=coop_result.get('hit') if coop_result else button(frame,result_names)
                tap_once(result_hit, 'result-'+repr(coop_result['signature']) if coop_result else 'result')
                self.wait(.12)
                continue
            if state == 'result':
                if coop_result_reader is not None:
                    route_proof=fast_page in ('room','vote','recruitment') or button(frame,
                        ['协力私人招募','私人房间','车队模式'] if o.mode=='车队' else ['房间列表','选择房间','协力演出','公开房间'],ocr=False)
                    if not route_proof:
                        result_missing=0
                        self.phase(o.mode+'结算中等待已知结果页或明确返回页，未点击未知页面')
                        self.wait(.15)
                        continue
                result_missing += 1
                if result_missing < 2:
                    self.wait(.12)
                    continue
                state = 'route'
                result_counted = False
                previous_action = previous_context = None
                last_change = time.monotonic()
                self.wait(.12)
                continue

            # The shipped multiplayer template is the ready control itself;
            # page-title aliases are not present on every supported layout.
            # Establish this context before song-list and pause candidates so a
            # matched song is never mistaken for the locally requested song.
            matched_page = fast_page == 'difficulty' or (multiplayer and button(frame, [
                '匹配歌曲','匹配完成','选定歌曲','协力演出准备','对邦演出准备','团队演出准备',
                '协力难度界面','协力准备完毕','准备完毕']))
            pause = None if fast_page in ('vote','difficulty') else button(frame, PAUSE, ocr=False)
            if pause and (matched_page or button(frame, ['歌曲详情', '演出准备', '难度选择', '难度选择界面', '挑战演出准备', '选歌界面', '曲目列表'])):
                self.phase('准备页仍在画面，忽略暂停图标候选')
                pause = None
            if pause:
                if sid is None or not difficulty_ready or not start_clicked:
                    raise RuntimeError('进入演出前未确认实际歌曲和难度，已停止')
                from live_sync import LivePhaseUnhealthy
                from coop_bailout import CoopTeammateBailout
                try:
                    lock_round_diff()
                    self.play(sid)
                except CoopTeammateBailout as exc:
                    recover_coop_bailout(str(exc))
                    continue
                except (LivePhaseUnhealthy,TimeoutError):
                    self.wait()
                    self.device.release()
                    if o.auto_restart and o.mode in ('挖矿','组曲'):
                        surface_reader=getattr(self.game,'recovery_surface',None)
                        surface=surface_reader() if callable(surface_reader) else 'other'
                        if surface=='launcher_closed' and recover_noncompetitive('演出期间游戏已关闭',closed=True):continue
                        if surface=='game':
                            failed_frame=self.frame()
                            if button(failed_frame,['没血了','生命值用尽','演出暂停了','演出失败','LIVE FAILED']) and not button(failed_frame,STOP_DIALOG):
                                if recover_noncompetitive('演出期间确认失败或暂停'):continue
                    raise
                reset_round_diff(completed=True)
                state = 'played'
                result_counted = False
                previous_action = previous_context = None
                last_change = time.monotonic()
                continue

            # CN song lists contain the selected jacket and difficulty controls
            # on the same page. Resolve that layout before generic details.
            if not matched_page and (fast_page == 'vote' or button(frame, ['选歌界面', '曲目列表', '筛选', '絞り込み'])):
                if coop_flow:
                    if public_live and o.pick in ('直接点确定','不指定歌曲','随机选曲'):
                        # The voted song is unknown until the draw. Only the
                        # dedicated voting control may submit either choice.
                        self.phase('等待协力投票按钮')
                        self.wait(.1)
                        continue
                    if coop_identity_lock is not None:
                        coop_identity_lock=None
                        reset_round_diff(completed=False)
                        sid,difficulty_ready,start_clicked=None,False,False
                        selector.reset_selection()
                        vote_attempts = 0
                        one_shot_vote_pending = False
                        self.log('已进入新的%s投票页，清除上个房间的准备状态'%o.mode)
                    # Voting never establishes the song that will be played.
                    self.room_status('recognizing', '房间正在投票，等待抽选实际曲目')
                    # The room may draw another participant's vote instead.
                    if selector.pick_clicked:
                        # A sent tap does not prove the server accepted our vote.
                        if vote_attempts >= 2 or time.monotonic() - vote_sent_at < .85:
                            self.phase('已尝试投票，等待游戏离开选歌页')
                            self.wait(.08)
                            continue
                        selector.pick_clicked = False
                        previous_action = None
                    if o.pick == '不指定歌曲':
                        if tap_once(button(frame, ['不指定歌曲']), 'pick'):
                            selector.pick_clicked = True
                            vote_attempts += 1
                            vote_sent_at = time.monotonic()
                    elif o.pick == '随机选曲':
                        if tap_once(button(frame, ['协力随机选曲', '随机选曲']), 'pick'):
                            selector.pick_clicked = True
                            vote_attempts += 1
                            vote_sent_at = time.monotonic()
                    elif o.pick == '直接点确定':
                        has_vote_ui = bool(button(frame,['协力投票界面'],ocr=False))
                        confirm_names=(['协力投票确定'] if has_vote_ui
                                       else ['选曲确定','歌曲选择','选曲决定'])
                        confirm_hit = button(frame,confirm_names)
                        if confirm_hit is None and has_vote_ui:
                            from public_vote_page import occluded_vote_confirm_hit
                            confirm_hit = occluded_vote_confirm_hit(self.vision, frame, page_known=(fast_page == 'vote'))
                            if confirm_hit is not None:
                                self.log('选歌页确定按钮疑似被右下角加载提示遮挡，按固定位置点击确定')
                        if tap_once(confirm_hit,'pick'):
                            selector.pick_clicked=True
                            vote_attempts+=1
                            vote_sent_at=time.monotonic()
                    else:
                        known_ids = [song.id for song in self.book.search('')]
                        identified = selected_song_on_list(frame, self.vision, known_ids, o.region)
                        vote_selected = identified and selector.adopt_current(identified[0], confirmed=True)
                        decision = None if vote_selected else selector.step(frame, self.vision, 'song_list')
                        if vote_selected or decision.kind == 'ready':
                            vote_buttons = ['选曲确定', '歌曲选择', '选曲决定']
                            has_vote_ui = bool(button(frame, ['协力投票界面'], ocr=False))
                            if has_vote_ui:
                                vote_buttons.insert(0, '协力投票确定')
                            vote_hit = button(frame, vote_buttons)
                            if vote_hit is None and has_vote_ui:
                                from public_vote_page import occluded_vote_confirm_hit
                                vote_hit = occluded_vote_confirm_hit(self.vision, frame, page_known=(fast_page == 'vote'))
                                if vote_hit is not None:
                                    self.log('选歌页确定按钮疑似被右下角加载提示遮挡，按固定位置点击确定')
                            if tap_once(vote_hit, 'vote_confirm'):
                                selector.pick_clicked = True
                                vote_attempts += 1
                                vote_sent_at = time.monotonic()
                                self.log('已尝试投票 · 歌曲 #%s；等待游戏抽选' % o.song)
                                if o.mode == '协力' and o.pick == '指定歌曲':
                                    one_shot_vote_pending = True
                        else:
                            apply(decision, 'song_list')
                    self.wait(.12)
                    continue
                known_ids = [song.id for song in self.book.search('')]
                identified = selected_song_on_list(frame, self.vision, known_ids, o.region)
                if identified and selector.adopt_current(identified[0], confirmed=True):
                    sid = selector.current_song
                    decision = selector.step(frame, self.vision, 'difficulty')
                    if decision.kind == 'ready':
                        difficulty_ready = True
                        tap_once(button(frame, ['选曲确定', '歌曲选择', '选曲决定']), 'song_confirm')
                    else:
                        apply(decision, 'difficulty')
                else:
                    decision = selector.step(frame, self.vision, 'song_list')
                    if selector.exhausted:
                        self.phase('挖矿 ID 队列已全部完成')
                        return
                    if decision.kind == 'ready':
                        sid = selector.current_song
                        # Some older layouts put difficulty on the following
                        # page. A selected-difficulty badge means this page
                        # must be verified before confirming the song.
                        if button(frame, ['难度选择界面', '难度选择', o.diff + '已选中']):
                            choice = selector.step(frame, self.vision, 'difficulty')
                            if choice.kind == 'ready':
                                difficulty_ready = True
                                tap_once(button(frame, ['选曲确定', '歌曲选择', '选曲决定']), 'song_confirm')
                            else:
                                apply(choice, 'difficulty')
                        else:
                            tap_once(button(frame, ['歌曲选择', '选曲决定', '选曲确定']), 'song_confirm')
                    else:
                        apply(decision, 'song_list')
                self.wait(.12)
                continue

            # Identity recognition is allowed on a single selected/matched-song
            # page, never on a multi-song list or arbitrary full-screen image.
            details_page = button(frame, ['歌曲详情', '演出准备', '难度选择', '难度选择界面', '挑战演出准备'])
            if matched_page or details_page:
                if coop_flow and matched_page and not vote_departure_seen:
                    if manual_pick_token is not None or manual_pick_prompted:
                        clear_manual_pick('进入新准备页', reset_prompted=True)
                    room_number += 1
                    title_wait_since, title_samples = None, 0
                    public_title_poll_at = None
                    self.room_status('recognizing', '正在读取准备页的歌曲和本方难度')
                    self.log('已观察到%s准备页 · 本程序发送投票 %d 次' % (o.mode,vote_attempts))
                    vote_departure_seen = True
                personal_reader=getattr(self.vision,'coop_personal_difficulty',None)
                personal_difficulty=personal_reader(frame) if coop_flow and callable(personal_reader) else None
                if not public_live and not start_clicked and not round_temp_diff_locked:
                    sync_round_diff(frame=frame, song_id=sid)
                if not public_live and not start_clicked and not round_temp_diff_locked and personal_difficulty is not None and personal_difficulty!=o.diff:
                    diff_btn = button(frame,['协力'+o.diff.upper()],ocr=False)
                    if o.diff == 'special' and diff_btn is None and o.diff != base_diff:
                        self.log('当前准备页未见 SPECIAL 难度按钮，自动回退为默认难度 %s' % base_diff.upper())
                        o.diff = base_diff
                        selector.o.diff = base_diff
                        difficulty_ready = False
                        selector.diff_clicked = False
                        self._prepared_public_score = None
                        last_accepted_diff = None
                        game_diff_dirty = True
                        releaser = getattr(self, 'release_temp_diff', None)
                        if callable(releaser):
                            releaser(False, 'no_special')
                        self.wait(.12)
                        continue
                    self.room_status('recognizing', '正在选择本方难度 ' + o.diff.upper())
                    # Difficulty is a personal choice even before the title can
                    # be read. This never authorizes ready/start or playback.
                    difficulty_ready=start_clicked=False
                    coop_identity_lock=None
                    tap_once(diff_btn,'difficulty')
                    self.phase('先选择本方 %s，下一帧再确认实际歌曲和已选难度' % o.diff.upper())
                    self.wait(.12)
                    continue
                if public_live:
                    now = time.monotonic()
                    if title_wait_since is None:
                        title_wait_since = now
                    has_manual_pick = (
                        bool(matched_page and o.region == 'cn')
                        and callable(getattr(self, 'request_manual_song_pick', None))
                        and callable(getattr(self, 'poll_manual_song_pick', None))
                    )
                    if manual_pick_token is not None:
                        pick_decision = self.poll_manual_song_pick(manual_pick_token)
                        if pick_decision is not None:
                            action_kind, chosen_sid = pick_decision
                            if action_kind == 'restart':
                                clear_manual_pick('已选择立即重启退房', reset_prompted=True)
                                recover_coop_bailout('准备页曲名未识别（手动选择退房重启）', force_restart=True)
                                continue
                            if action_kind == 'pick' and chosen_sid is not None:
                                same_title = getattr(self.vision, 'public_draw_same_title', None)
                                hash_reader = getattr(self.vision, 'public_draw_title_hash', None)
                                title_still_matches = True
                                if manual_pick_title_sig is not None:
                                    if callable(same_title):
                                        title_still_matches = bool(same_title(frame, manual_pick_title_sig))
                                    elif callable(hash_reader):
                                        title_still_matches = (hash_reader(frame) == manual_pick_title_sig)
                                if not title_still_matches:
                                    self.log('手动定位确认时准备页曲名画面已变化，取消绑定并重新识别')
                                    clear_manual_pick('页面曲名已变化', reset_prompted=True)
                                    title_wait_since = now
                                    public_title_poll_at = None
                                    continue
                                binder = getattr(self.vision, 'bind_manual_public_draw', None)
                                try:
                                    bound = binder(frame, chosen_sid, difficulty=o.diff, learn=True) if callable(binder) else {'song_id': int(chosen_sid), 'learned': False}
                                except ValueError as exc:
                                    self.log('手动定位失败 · %s' % exc)
                                    clear_manual_pick('所选曲目无效', reset_prompted=True)
                                    title_wait_since = now
                                    public_title_poll_at = None
                                    continue
                                clear_manual_pick('已完成手动定位', reset_prompted=True)
                                public_title_poll_at = None
                                self.log('已手动定位本局曲目 · #%d%s' % (
                                    int(chosen_sid),
                                    '（已记住该曲名图，下次自动识别）' if bound.get('learned') else '（仅本局生效）',
                                ))
                        elif manual_pick_deadline is not None and now >= manual_pick_deadline:
                            clear_manual_pick('15 秒未定位，自动关闭游戏重启', reset_prompted=True)
                            recover_coop_bailout('准备页曲名 15 秒未定位，关闭游戏退房重启', force_restart=True)
                            continue
                    elif manual_pick_prompted and manual_pick_deadline is not None and now >= manual_pick_deadline:
                        clear_manual_pick('15 秒未定位，自动关闭游戏重启', reset_prompted=True)
                        recover_coop_bailout('准备页曲名 15 秒未定位，关闭游戏退房重启', force_restart=True)
                        continue
                    if not has_manual_pick and now-title_wait_since >= 15:
                        self._prepared_public_score = None
                        sid, difficulty_ready, start_clicked = None, False, False
                        raise RuntimeError('公开协力准备页识曲已达15秒；本地安全停止，未下发旧谱面')
                    if manual_pick_token is None and public_title_poll_at is not None and now-public_title_poll_at < .5:
                        self.wait(.5-(now-public_title_poll_at))
                        continue
                    if manual_pick_token is not None and public_title_poll_at is not None and now-public_title_poll_at < .5:
                        # While manual dialog is open, poll UI choice responsively every 0.12s without spamming OCR.
                        self.wait(.12)
                        continue
                    public_title_poll_at = now
                preparation_reader=getattr(self.vision, 'recognize_public_draw' if public_live else 'recognize_coop_preparation', None)
                preparation=None
                if coop_flow and callable(preparation_reader) and (fast_page == 'difficulty' or button(frame,['协力难度界面'],ocr=False)):
                    preparation=preparation_reader(frame)
                    identified=(preparation['song_id'],preparation['score']) if preparation else None
                elif public_live:
                    # Public matches only read the actual draw on the preparation page.
                    identified = None
                else:
                    identified = self.vision.song(frame)
                # A blocking OCR call can cross the deadline after the precheck.
                # Reject its result before accepting identity or preparing any chart.
                if public_live and manual_pick_token is None and not has_manual_pick and time.monotonic()-title_wait_since >= 15:
                    self._prepared_public_score = None
                    sid, difficulty_ready, start_clicked = None, False, False
                    raise RuntimeError('公开协力准备页识曲已达15秒；本地安全停止，未下发旧谱面')
                if public_live and not identified and has_manual_pick and not manual_pick_prompted and time.monotonic() - title_wait_since >= 17.5:
                    clear_manual_pick('准备页曲名超时未定位，自动关闭游戏重启', reset_prompted=True)
                    recover_coop_bailout('准备页曲名 15 秒未定位，关闭游戏退房重启', force_restart=True)
                    continue
                if public_live and not identified and manual_pick_deadline is not None and time.monotonic() >= manual_pick_deadline:
                    # Re-check whether the user clicked confirm right during a slow OCR pass.
                    late_decision = (self.poll_manual_song_pick(manual_pick_token)
                                     if manual_pick_token is not None and callable(getattr(self, 'poll_manual_song_pick', None)) else None)
                    if late_decision is None or late_decision[0] == 'restart':
                        clear_manual_pick('15 秒未定位，自动关闭游戏重启', reset_prompted=True)
                        recover_coop_bailout('准备页曲名 15 秒未定位，关闭游戏退房重启', force_restart=True)
                        continue
                    # Otherwise fall into the next quick iteration to apply the user's pick.
                    self.wait(.02)
                    continue
                if identified:
                    if manual_pick_token is not None or manual_pick_prompted:
                        clear_manual_pick('后台已自动识别曲目', reset_prompted=True)
                    actual = identified[0]
                    if coop_flow and title_wait_since is not None:
                        if not public_live or title_samples:
                            self.log('准备页已读清 · #%s · 等待 %.1f 秒' % (actual,time.monotonic()-title_wait_since))
                        title_wait_since = None
                    if public_live:
                        public_title_poll_at = None
                        title_samples = 0
                    if matched_page and matched_required:
                        if not start_clicked:
                            sync_round_diff(frame=frame, song_id=actual)
                        if selector.matched_song != actual or selector.current_song != actual or last_accepted_diff != o.diff:
                            self.room_status('recognized', '已读出房间曲目，正在准备谱面', actual)
                            if coop_flow:
                                self.log('准备页已识别实际抽选 #%s，核对本地谱面' % actual)
                            difficulty_ready = False
                            start_clicked = False
                            coop_identity_lock=None
                            # Auto-song private convoys also draw charts absent
                            # from a fresh public install; acquire the actual
                            # observed song before Selector checks availability.
                            if coop_flow and o.region == 'cn' and getattr(self.book, 'public_downloads', False) is True:
                                self._prepared_public_score = None
                                chart_started = time.monotonic()
                                self.book.ensure_available_chart(actual, o.diff, self.stop)
                                self.log('实际抽选 #%s %s 谱面可用 · 核对耗时 %.2f 秒' %
                                         (actual, o.diff.upper(), time.monotonic()-chart_started))
                            selector.accept_matched(actual, confirmed=True)
                            last_accepted_diff = o.diff
                            if coop_flow:
                                self.log('%s房间实际歌曲 · #%s %s；以本次抽选曲目演奏' % (o.mode,actual, o.diff.upper()))
                    elif not selector.adopt_current(actual, confirmed=True):
                        self.phase('当前选中歌曲不是计划下一首，返回选歌后继续')
                        tap_once(button(frame, ['返回选歌', '重新选曲']), 'wrong_song')
                        self.wait(.12)
                        continue
                    sid = selector.current_song
                    if coop_flow and sid is not None:
                        if coop_bailout_enabled or _may_inject_random_great(o.profile):
                            self._skill_schedule(self.book,sid)
                        self.room_status('recognized', '已确认房间曲目，正在核对就绪状态', sid)
                else:
                    continuity=getattr(self.vision,'coop_identity_continues',None)
                    if (coop_flow and not public_live and sid is not None and difficulty_ready and start_clicked
                            and callable(continuity) and continuity(frame,coop_identity_lock,o.diff)):
                        self.phase('本方已准备，保留同一曲目和难度的确认，等待加载')
                        self.wait(.12)
                        continue
                    sid, difficulty_ready, start_clicked = None, False, False
                    coop_identity_lock=None
                    selector.current_song = None
                    selector.diff_clicked = False
                if sid is None:
                    detail = '准备页曲名尚未读清，继续检测'
                    if coop_flow and matched_page and o.region == 'cn':
                        now = time.monotonic()
                        if title_wait_since is None:
                            title_wait_since = now
                        if title_samples == 0 or (title_samples == 1 and now-title_wait_since >= 1.2):
                            title_samples += 1
                            self._save_unread_footer(frame, room_number, title_samples)
                            diagnostic = (getattr(self.vision, '_public_draw_diagnostics', {}).get('stage', '')
                                          if public_live else getattr(self.vision, 'coop_read_detail', ''))
                            if isinstance(diagnostic,str) and diagnostic:
                                self.log('准备页识曲诊断 · ' + diagnostic)
                        diagnostics = getattr(self.vision, '_public_draw_diagnostics' if public_live else 'coop_recognition_diagnostics', {})
                        if isinstance(diagnostics, dict) and diagnostics.get('stage') == 'personal_difficulty':
                            detail = '正在读取本方已选难度'
                        elif isinstance(diagnostics, dict) and diagnostics.get('candidates'):
                            detail = '已读到候选曲名，正在核对等级和曲目'
                        if (public_live and manual_pick_token is None and not manual_pick_prompted
                                and callable(getattr(self, 'request_manual_song_pick', None))
                                and callable(getattr(self, 'poll_manual_song_pick', None))
                                and now - title_wait_since >= 2.0):
                            sig_reader = getattr(self.vision, 'public_draw_title_signature', None)
                            hash_reader = getattr(self.vision, 'public_draw_title_hash', None)
                            manual_pick_title_sig = (sig_reader(frame) if callable(sig_reader)
                                                     else (hash_reader(frame) if callable(hash_reader) else None))
                            try:
                                manual_pick_token = self.request_manual_song_pick(frame, o.diff, 15.0)
                            except Exception as exc:
                                self.log('创建手动定曲弹窗失败（15 秒超时将自动关闭游戏重启） · %s' % exc)
                                manual_pick_token = None
                            self._active_manual_pick_token = manual_pick_token
                            if manual_pick_token is not None:
                                manual_pick_prompted = True
                                manual_pick_deadline = time.monotonic() + 15.0
                                self.log('准备页曲名未能自动确证，已弹出手动定位框（15 秒内未定位将自动关闭游戏退房重启）')
                                detail = '等待手动定位曲目（15 秒超时将关闭游戏重启）'
                            else:
                                # Fallback to 15s restart even if popup payload couldn't be created.
                                manual_pick_prompted = True
                                manual_pick_deadline = time.monotonic() + 15.0
                        elif public_live and manual_pick_token is not None:
                            detail = '等待手动定位曲目（15 秒超时将关闭游戏重启）'
                    self.room_status('recognizing', detail)
                    self.phase('等待单曲详情中的明确歌曲识别')
                    self.wait(.12 if manual_pick_token is not None else (.5 if public_live else .12))
                    continue
                if public_live and preparation and hasattr(frame, 'size'):
                    from coop_ready_controls import should_attempt_difficulty
                    if should_attempt_difficulty(public_difficulty_checked, preparation.get('difficulty'), o.diff):
                        # An attempt, not a confirmation; preserve across rounds.
                        # Visible wrong difficulty permits a local safety correction.
                        public_difficulty_checked = True
                        selection = difficulty_action(self.vision, frame, o.diff)
                        if selection.status == 'select':
                            current_frame = frame
                            for n in range(selection.taps):
                                if n:
                                    self.wait(selection.interval)
                                    current_frame = self.frame(fast=True)
                                    selection = difficulty_action(self.vision, current_frame, o.diff)
                                if selection.status != 'select' or not self.press_coop(current_frame, selection.hit, 'difficulty'):
                                    break
                            continue
                    if preparation.get('difficulty') != o.diff:
                        self.phase('已识别房间歌曲，等待本方目标难度确认')
                        self.wait(.1)
                        continue
                    switch = performance_3d_action(self.vision, frame)
                    if switch.status == 'turn_off':
                        self.press_coop(frame, switch.hit, 'difficulty')
                        self.wait(.1)
                        continue
                    if switch.status == 'ambiguous':
                        self.wait(.1)
                        continue
                decision = (Decision('ready',sid,message='实际歌曲和本方难度已确认')
                            if preparation and preparation['difficulty']==o.diff
                            else selector.step(frame, self.vision, 'difficulty'))
                if decision.kind == 'ready':
                    difficulty_ready = True
                    if public_live and callable(getattr(self.book, 'events', None)):
                        self.prepare_public_score(sid)
                    # A user may already have readied before this worker saw
                    # the page. Only the observed multiplayer difficulty
                    # layout and its bottom-right cancel control prove that.
                    if coop_flow and button(frame, ['协力难度界面'], ocr=False):
                        ready_control = button(frame, ['协力准备完毕', '准备完毕'], ocr=False)
                        cancel_ready = None if ready_control else button(frame, ['协力本方已准备'], ocr=False)
                        if cancel_ready and .78 < cancel_ready[1] < .98 and .76 < cancel_ready[2] < .96:
                            start_clicked = True
                            lock_round_diff()
                            if public_live:
                                ready_receipt.mark_clicked()
                            signature=getattr(self.vision,'coop_identity_signature',None)
                            if not public_live and callable(signature):coop_identity_lock=signature(frame)
                            self.phase('已核对实际歌曲及难度，本方已准备，等待其他成员')
                            self.wait(.12)
                            continue
                    starts = ['演出开始', '开始演出', '进入演出']
                    if multiplayer:
                        starts = ['协力准备完毕', '准备完毕']
                    elif o.mode == '清 CP':
                        starts = ['cp确定', '挑战演出开始'] + starts
                    elif o.mode == '组曲':
                        starts = ['开始' + ('第一', '第二', '第三')[self.done % 3] + '首']
                    if tap_once(button(frame, starts), 'start'):
                        start_clicked = True
                        lock_round_diff()
                        commit_one_shot_coop_pick()
                        signature=getattr(self.vision,'coop_identity_signature',None)
                        if coop_flow and not public_live and callable(signature):coop_identity_lock=signature(frame)
                else:
                    apply(decision, 'difficulty')
                self.wait(.12)
                continue

            if o.mode == '组曲' and button(frame, ['组曲选歌', '组曲配置', '选择第一首', '选择第二首', '选择第三首']):
                decision = selector.step(frame, self.vision, 'suite')
                if decision.hit and decision.hit[0].startswith('开始') and (sid != selector.target_id or not difficulty_ready):
                    self.phase('组曲开始前仍需歌曲及难度确认')
                else:
                    acted = apply(decision, 'suite')
                    if acted and decision.hit and decision.hit[0].startswith('开始'):
                        start_clicked = True
                self.wait(.12)
                continue
            if multiplayer and (fast_page == 'room' or
                                button(frame, ['房间列表', '选择房间'] + ([] if coop_flow else [o.room]))):
                if o.mode == '对邦':
                    names=(['活动歌曲','イベント楽曲ルーム'] if o.versus_room=='活动歌曲'
                           else ['自由选曲','みんなで選曲ルーム'])
                    tap_once(button(frame,names),'versus-room')
                    self.wait(.12)
                    continue
                if o.mode == '5v5' and o.pick == '车队模式':
                    raise RuntimeError('5v5车队模式需要手动进入车队房间，未进入公开选房')
                if o.mode == '车队':
                    raise RuntimeError('已返回公开选房页，本次私人房间演出已停止')
                if coop_flow and (selector.pick_clicked or selector.matched_song is not None or manual_pick_token is not None or manual_pick_prompted or round_temp_diff_locked):
                    clear_manual_pick('已返回房间列表', reset_prompted=True)
                    reset_round_diff(completed=False)
                    self.room_status('waiting', '已返回选房页，等待新房间的抽选')
                    # A disbanded room can return straight to the room carousel before results.
                    selector.reset_selection()
                    vote_attempts = 0
                    one_shot_vote_pending = False
                    vote_departure_seen = False
                    occluded_vote_used = False
                    sid, difficulty_ready, start_clicked = None, False, False
                    coop_identity_lock=None
                    if public_live:
                        ready_song = None
                        ready_receipt = ReadyClickVerifier()
                        self._prepared_public_score = None
                        if callable(reset_draw):
                            reset_draw()
                    previous_action = previous_context = None
                    self.log('已返回房间列表，清除上个房间的投票和准备状态')
                if o.mode=='协力' and o.region=='cn':
                    from public_room_entry import PublicRoomEntry, eligible, recognize_public_room
                    from public_room_interrupt import _find_centered_white_modal
                    if eligible(self, frame) and recognize_public_room(self.vision, frame) is None:
                        # Top-left '选择房间' header is visible (or fast_page='room' matched
                        # a sliding card in its wider ROI), while fixed center ROOM_ROI is
                        # still transitioning or occluded by a modal. Dismiss modal or let
                        # auto_refill run, and wait smoothly instead of crashing inside PublicRoomEntry.
                        if public_interrupt.dismiss(self, frame, force=True):
                            public_match_active = False
                            ready_song = None
                            last_change = time.monotonic()
                            continue
                        if o.auto_refill:
                            from live_boost_refill import ensure_live_boost
                            if ensure_live_boost(self, initial_frame=frame, require_header=True):
                                public_free_handoff = self.frame()
                                last_change = time.monotonic()
                                continue
                        pixels = self.vision._prepare(frame) if hasattr(frame, 'size') else None
                        has_modal = (pixels is not None and pixels.shape[:2] == (720, 1280)
                                     and _find_centered_white_modal(pixels) is not None)
                        self.phase('选房页中央被弹窗遮挡，等待处理或恢复' if has_modal else '选房页仍在过渡，等待中心房名清晰')
                        self.wait(.25)
                        continue
                    if o.auto_refill:
                        from live_boost_refill import ensure_live_boost
                        if ensure_live_boost(self, initial_frame=frame, require_header=True):
                            # A settled lobby may have no new H.264 packet after
                            # the receipt. Take one current still for matching.
                            frame = self.frame()
                            last_change = time.monotonic()
                            if eligible(self, frame) and recognize_public_room(self.vision, frame) is None:
                                self.phase('补火后选房页仍在过渡，等待中心房名清晰')
                                self.wait(.25)
                                continue
                    if eligible(self,frame):
                        entry_runner = PublicRoomEntry(self,frame)
                        public_free_handoff = entry_runner.run()
                        if entry_runner.interrupted:
                            public_interrupt.reset_throttle()
                            public_match_active = False
                        else:
                            public_match_active = public_live
                        previous_action=previous_context=None
                        last_change=time.monotonic()
                        continue
                decision = selector.step(frame, self.vision, 'room')
                if decision.kind == 'ready':
                    tap_once(button(frame, ['进入房间', '房间决定']), 'room_enter')
                else:
                    apply(decision, 'room')
                self.wait(.12)
                continue
            if multiplayer and button(frame, ['选曲方式', '歌曲投票', '不指定歌曲', '协力随机选曲', '车队模式', '单人匹配']):
                if public_live and o.pick in ('直接点确定','不指定歌曲','随机选曲'):
                    self.phase('等待协力投票按钮')
                    self.wait(.1)
                    continue
                apply(selector.step(frame, self.vision, 'pick'), 'pick')
                self.wait(.12)
                continue
            if multiplayer and button(frame, ['匹配中', '等待其他玩家', '通信中']):
                commit_one_shot_coop_pick()
                last_change=time.monotonic()
                self.phase('等待匹配或其他玩家，尚未确认实际歌曲')
                self.wait(.15)
                continue
            entry = list(routes['entry'])
            if o.mode == '对邦':
                names=(['活动歌曲','イベント楽曲ルーム'] if o.versus_room=='活动歌曲'
                       else ['自由选曲','みんなで選曲ルーム'])
                hit=button(frame,names)
                if hit:
                    tap_once(hit,'versus-room')
                    self.wait(.12)
                    continue
            if o.mode == '5v5' and o.pick != '车队模式':
                entry += ['单人匹配']
            # Only the selected mode's entry controls are candidates here.
            hit = button(frame, entry) if entry else None
            if not tap_once(hit, 'entry'):
                self.phase('等待当前模式的明确界面，未点击通用确认')
            self.wait(.12)
