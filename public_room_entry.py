"""Select the observed center room using AutoBangDream documented arrow taps."""
import time
import hashlib
from functools import lru_cache
from pathlib import Path
import cv2
import numpy as np
from PIL import Image
from captured_controls import matches_capture
from vendor.maabangdream.cooperative_flow import CooperativeLiveFlow as CooperativeTemplates


# Statically verified AutoBangDream CN room order and shared ROI.
ROOM_TIERS = {'自由房间': 'free', '新手房间': 'beginner',
              '首席房间': 'chief', '传说房间': 'legend'}
ROOM_MATCH_ORDER = ('传说房间', '自由房间', '新手房间', '首席房间')
ROOM_ROI = (597, 230, 100, 100)
ROOM_THRESHOLD = .7


class _Entered(Exception):pass


@lru_cache(maxsize=1)
def _match_wait_template():
    with Image.open(Path(__file__).parent/'vendor/maabangdream/public_room_match_wait.png') as im:
        return cv2.cvtColor(np.asarray(im.convert('RGB')),cv2.COLOR_RGB2BGR)

@lru_cache(maxsize=1)
def _guide_template():
    path = Path(__file__).parent / 'vendor/maabangdream/images/sss_guide_close.png'
    with Image.open(path) as image:
        return cv2.cvtColor(np.asarray(image.convert('RGB')), cv2.COLOR_RGB2BGR)


def eligible(runner,image):
    return (runner.o.mode=='协力' and runner.o.region=='cn' and runner.o.room in ROOM_TIERS
            and isinstance(image,Image.Image)
            and callable(getattr(runner.vision,'_prepare',None)))


@lru_cache(maxsize=1)
def _center_room_templates():
    refs={}
    root=Path(__file__).parent/'presets/cn/buttons'
    for name in ROOM_MATCH_ORDER:
        tier=ROOM_TIERS[name]
        with Image.open(root/('public-room-center-'+tier+'.png')) as image:
            # Existing user-captured templates cover (590,228)-(710,330).
            # Crop in memory; preserve the original referenced assets.
            refs[name]=np.asarray(image.convert('L'))[2:102,7:107].copy()
    return refs


@lru_cache(maxsize=1)
def _locked_room_templates():
    root = Path(__file__).parent / 'presets/cn/buttons'
    def load(file):
        with Image.open(root / file) as image:
            return np.array(image.convert('L'))
    titles = {room: load(f'public-room-locked-{ROOM_TIERS[room]}.png')
              for room in ('首席房间', '传说房间')}
    return titles, load('public-room-lit-confirm.png')


def _confirm_button_lit_pixels(pixels):
    if pixels.shape[:2] != (720, 1280):
        return False
    _, confirm = _locked_room_templates()
    button = cv2.cvtColor(pixels[624:673, 967:1100], cv2.COLOR_RGB2GRAY)
    return float(cv2.matchTemplate(button, confirm, cv2.TM_SQDIFF_NORMED)[0, 0]) <= .04


def _room_identity(vision, image):
    """Identify name and whether the account is below the room power requirement."""
    if not isinstance(image, Image.Image):
        return None
    a = vision._prepare(image)
    if a.shape[:2] != (720,1280):
        return None
    x,y,w,h=ROOM_ROI
    crop=cv2.cvtColor(a[y:y+h,x:x+w],cv2.COLOR_RGB2GRAY)
    hits=[]
    for name,ref in _center_room_templates().items():
        # Normalized squared pixel error also rejects a dimmed modal backdrop;
        # correlation alone would retain a perfect score after darkening.
        score=1.-float(cv2.matchTemplate(crop,ref,cv2.TM_SQDIFF_NORMED)[0,0])
        correlation=float(cv2.matchTemplate(crop,ref,cv2.TM_CCOEFF_NORMED)[0,0])
        # Local foreground protection: CCOEFF is brightness invariant, so
        # retain the existing squared-error gate against dimmed modal backdrops.
        # The correlation call itself is the verified three-argument form.
        if correlation < ROOM_THRESHOLD:
            continue
        # These self-captured crops share enough background to cross .7 for
        # other rooms. Keep the prior .90 identity guard locally; using the
        # original ordered first-hit rule would mislabel free as legend.
        if score>=.90 and correlation>=.90:hits.append(name)
    if hits:
        return (hits[0], False) if len(hits) == 1 else None

    # A locked card is dark while the rest of the carousel is still fully lit.
    # Check the fixed confirmation control independently to reject modal backdrops.
    locked, confirm = _locked_room_templates()
    button = cv2.cvtColor(a[624:673,967:1100], cv2.COLOR_RGB2GRAY)
    if cv2.matchTemplate(button, confirm, cv2.TM_SQDIFF_NORMED)[0,0] > .04:
        return None
    candidates = [room for room, ref in locked.items()
                  if cv2.matchTemplate(crop, ref, cv2.TM_CCOEFF_NORMED)[0,0] >= .90
                  and cv2.matchTemplate(crop, ref, cv2.TM_SQDIFF_NORMED)[0,0] <= .10]
    return (candidates[0], True) if len(candidates) == 1 else None


def recognize_public_room(vision, image):
    identity = _room_identity(vision, image)
    return identity[0] if identity else None


def quick_public_room(runner,image):
    return eligible(runner,image) and recognize_public_room(runner.vision,image) is not None


class PublicRoomEntry:
    def __init__(self,runner,initial):
        self.runner=runner;self.vision=runner.vision;self.initial=initial
        self.context=self;self.settings={'room_tier':ROOM_TIERS[runner.o.room]}
        self.entered_image=None;self.last_image=None;self.captures=0
        self.match_cache={}
        self.verified_frame=None
        self.last_input=0.
        self.interrupted=False
        self.templates={'sss_guide_close':_guide_template()}

    def _bgr(self,image):
        a=self.vision._prepare(image)
        if a.shape[:2]!=(720,1280):raise RuntimeError('公开选房布局不是已核验的国服16:9，未点击')
        return cv2.cvtColor(a,cv2.COLOR_RGB2BGR)

    def entered(self,image):
        recognize=getattr(self.vision,'coop_fast_page',None)
        if callable(recognize) and recognize(image) in ('vote','difficulty','recruitment','roulette','download'):
            self.entered_image=image
            return True
        return False

    def room_page(self,image):
        return recognize_public_room(self.vision,image) is not None

    def capture(self, *, allow_cached_after=None):
        self.runner.wait()
        if callable(getattr(type(self.runner), 'frame_latest', None)):
            self.last_image, stamp, _ = self.runner.frame_latest(timeout=.10)
            if self.verified_frame and self.verified_frame[0] > stamp:
                stamp, self.last_image = self.verified_frame
            if stamp < max(self.last_input, allow_cached_after or 0., time.perf_counter()-1.5):
                self.last_image = self.runner.frame(fast=False)
                self.verified_frame = (time.perf_counter(), self.last_image)
        else:
            stream=callable(getattr(self.runner.device,'frame_fast',None))
            self.last_image=self.runner.frame(fast=True) if stream else self.runner.frame()
        self.captures+=1
        return self._bgr(self.last_image)

    def _hand_off_if_interrupted(self, image):
        from public_room_interrupt import interrupt_control
        if interrupt_control(self.vision, image) is not None:
            self.entered_image = image
            self.interrupted = True
            return True
        return False

    def wait_for(self,names,timeout=15):
        if tuple(names)!=('room_search',):raise RuntimeError('公开选房适配器不处理其他导航')
        image=self.initial;self.initial=None
        if image is None:self.capture();image=self.last_image
        self.last_image=image
        if self.entered(image):raise _Entered()
        if not self.room_page(image):
            if self._hand_off_if_interrupted(image):
                raise _Entered()
            raise RuntimeError('未核实公开房间选择页，未点击')
        return 'room_search',self._bgr(image)

    def _confirm_button_lit(self, image):
        if not isinstance(image, Image.Image):
            return False
        pixels = self.vision._prepare(image)
        return _confirm_button_lit_pixels(pixels)

    def _fresh_room(self):
        self.runner.foreground()
        self.capture(allow_cached_after=time.perf_counter())
        if self.entered(self.last_image):raise _Entered()
        if not self.room_page(self.last_image):
            if self._hand_off_if_interrupted(self.last_image):
                raise _Entered()
            raise RuntimeError('公开选房输入前页面改变，未点击')
        return self._bgr(self.last_image)

    def click(self,point):
        self._fresh_room()
        identity = _room_identity(self.vision, self.last_image)
        if not identity or identity[0] != self.runner.o.room:
            raise RuntimeError('中心房名与目标不一致，未开始匹配')
        if identity[1]:
            raise RuntimeError('当前乐队综合能力不足，无法进入' + self.runner.o.room)
        if not self._confirm_button_lit(self.last_image):
            self.runner.phase('选房页仍在加载中，等待确定按钮可用')
            return False
        self.runner.wait()
        x,y=self.vision._to_screen(point[0]/1280,point[1]/720)
        self.runner.device.tap(x,y,hold_seconds=.045)
        self.last_input=time.perf_counter()
        self.runner.phase('已核对%s，开始匹配' % self.runner.o.room)
        return True

    def select_normal_room(self):
        self.wait_for(('room_search',))
        deadline=time.monotonic()+30
        order=list(ROOM_TIERS)
        while time.monotonic()<deadline:
            identity=_room_identity(self.vision,self.last_image)
            current=identity[0] if identity else None
            if current==self.runner.o.room:
                if identity[1]:
                    self.click((1050,650))
                    return
                if not self._confirm_button_lit(self.last_image):
                    self.runner.phase('选房页仍在加载中，等待确定按钮可用')
                    self.runner.wait(.15)
                    self.capture()
                    if self.entered(self.last_image):raise _Entered()
                    continue
                if not self.click((1050,650)):
                    self.runner.wait(.15)
                    continue
                self.verify_room_entry('公开房间匹配后未进入房间',confirm_point=(1050,650))
                return
            self._fresh_room()
            current=recognize_public_room(self.vision,self.last_image)
            if current==self.runner.o.room:continue
            point=(900,360) if order.index(current)<order.index(self.runner.o.room) else (300,360)
            self.runner.wait()
            x,y=self.vision._to_screen(point[0]/1280,point[1]/720)
            self.runner.device.tap(x,y,hold_seconds=.045)
            self.last_input=time.perf_counter()
            self.runner.wait(1.)
            self.capture()
            if self.entered(self.last_image):raise _Entered()
            if not self.room_page(self.last_image):
                if self._hand_off_if_interrupted(self.last_image):
                    raise _Entered()
                raise RuntimeError('切房后未看清中心房名，未重复点击')
        raise RuntimeError('公开房间切换超时，保留现场')

    def close_sss_guide(self):
        def guide(image):
            return CooperativeTemplates.template_box(self,self._bgr(image),'sss_guide_close',.93)
        if self.last_image is None or not guide(self.last_image):
            return
        self.runner.foreground()
        self.capture()
        box = guide(self.last_image)
        if box:
            x,y,w,h=box
            x,y=self.vision._to_screen((x+w/2)/1280,(y+h/2)/720)
            self.runner.wait()
            self.runner.device.tap(x,y,hold_seconds=.045)
            self.last_input=time.perf_counter()
            self.runner.wait(.35)

    def verify_room_entry(self,failure_reason,*,confirm_point=None):
        started=time.monotonic()
        deadline=started+30
        last_click_at=started
        last_click_perf=time.perf_counter()
        matching_seen=False
        retries=0
        stale_room_frames=0
        saved_wait=False
        last_interrupt_check=started
        unknown_since=None
        while True:
            now=time.monotonic()
            if now>=deadline:
                if confirm_point is None:
                    break
                if not saved_wait:
                    directory=getattr(self.runner,'run_directory',None)
                    if isinstance(directory,(str,Path)) and isinstance(self.last_image,Image.Image):
                        try:self.last_image.save(Path(directory)/'匹配等待画面.png')
                        except OSError as exc:self.runner.log('匹配画面留存失败 · '+str(exc))
                # Always inspect for an error/disband modal before failing on room_page.
                self.runner.foreground()
                if self._hand_off_if_interrupted(self.last_image):
                    return
                # A clean carousel after a confirmed search has ended or all
                # retries failed is distinct from an unknown in-flight page.
                if ((matching_seen or retries>=5) and self.room_page(self.last_image)
                        and self._confirm_button_lit(self.last_image)):
                    break
                if not saved_wait:
                    self.runner.log('匹配已提交，30 秒尚未观察到入房；继续等待投票或准备页')
                    saved_wait=True
                deadline=now+30
            a=self.capture(allow_cached_after=last_click_perf)
            if self.entered(self.last_image):return
            known_page=False
            if self.matching(a):
                known_page=True
                matching_seen=True
                stale_room_frames=0
                deadline=time.monotonic()+30
                self.runner.phase('已确认正在寻找公开房间，继续等待；不取消匹配')
            elif confirm_point is not None and not matching_seen and retries < 5:
                # Poor network can show a transient bottom-right loading overlay
                # right after returning to room selection, swallowing the first
                # Confirm tap. Only retry once the unobstructed target room and
                # lit Confirm button persist cleanly with no matchmaking seen.
                identity=_room_identity(self.vision,self.last_image)
                known_page=identity is not None
                if identity==(self.runner.o.room,False) and self._confirm_button_lit(self.last_image):
                    stale_room_frames+=1
                    now=time.monotonic()
                    if stale_room_frames>=2 and now-last_click_at>=1.8:
                        if self.click(confirm_point):
                            retries+=1
                            last_click_at=time.monotonic()
                            last_click_perf=time.perf_counter()
                            deadline=last_click_at+30
                            stale_room_frames=0
                            self.runner.log('仍停留在公开选房页（可能受网络加载遮挡未点上），重试点击确定（第 %d 次）' % retries)
                        else:
                            stale_room_frames=0
                else:
                    stale_room_frames=0
                    if now-last_interrupt_check>=1.0:
                        last_interrupt_check=now
                        if self._hand_off_if_interrupted(self.last_image):
                            return
            else:
                if confirm_point is not None:
                    known_page=self.room_page(self.last_image)
                if now-last_interrupt_check>=1.0:
                    last_interrupt_check=now
                    if self._hand_off_if_interrupted(self.last_image):
                        return
            if confirm_point is not None:
                if known_page:
                    unknown_since=None
                elif unknown_since is None:
                    unknown_since=now
                elif now-unknown_since>=90:
                    self.runner.foreground()
                    if self._hand_off_if_interrupted(self.last_image):
                        return
                    raise RuntimeError(failure_reason+'；连续 90 秒未识别匹配画面，请核对现场')
            # Never cancel matchmaking or click on unknown/dimmed overlays.
            # The first known lobby/vote frame belongs immediately to Runner.
            self.runner.wait(.08)
        raise RuntimeError(failure_reason+'；保留现场，不重复发起匹配')

    def matching(self,bgr):
        # CN warning text below the spinner varies by game version. The title
        # and search message describe this state directly and authorize no tap.
        gray=cv2.cvtColor(bgr,cv2.COLOR_BGR2GRAY)
        if (matches_capture(gray,'match_wait/title.png',419,176)
                and matches_capture(gray,'match_wait/search.png',554,240)):
            return True
        ref=_match_wait_template();h,w=ref.shape[:2]
        crop=bgr[418:434+h,440:456+w]
        if crop.shape[0]<h or crop.shape[1]<w:return False
        if cv2.minMaxLoc(cv2.matchTemplate(crop,ref,cv2.TM_CCOEFF_NORMED))[1]<.93:return False
        # The upstream warning alone is not the matchmaking title. Corroborate
        # both title and body locally; never OCR the whole screen or cancel.
        roi=cv2.cvtColor(bgr[180:418,330:970],cv2.COLOR_BGR2RGB)
        key=hashlib.blake2b(roi.tobytes(),digest_size=16).digest()
        if key not in self.match_cache:
            words=''.join(''.join(c for c in text if c.isalnum()) for text,x,y,score in self.vision._run_ocr(roi) if score>=.93)
            self.match_cache[key]='匹配中' in words and ('寻找房间' in words or '搜索房间' in words)
            if len(self.match_cache)>16:self.match_cache={key:self.match_cache[key]}
        return self.match_cache[key]

    def run(self):
        try:self.select_normal_room()
        except _Entered:pass
        if self.entered_image is None:raise RuntimeError('未观察到明确入房标志，未继续选曲')
        if self.interrupted:
            self.runner.log('匹配期间识别到游戏中断提示，交回协力流程处理')
        else:
            self.runner.log('已进入%s，开始观察歌曲投票' % self.runner.o.room)
        return self.entered_image
