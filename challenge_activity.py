"""Evidence-gated CN challenge activity, explicit user song/difficulty/CP tier.
No implicit tier, no generic confirmation, no star continue, no unknown recovery.
Legacy #789/200 recovery remains in challenge_streak; this is a separate runner.
"""
from pathlib import Path
import copy,hashlib,json,re,time
import cv2,numpy as np
from PIL import Image
from challenge_streak import ChallengeObserver,ChallengeError,PACKAGE,_json
from engine import Runner,Cancelled
from songbook import DIFFICULTIES,bestdori_hit_nodes


def _normal(value):return '' if value is None else re.sub(r'[^\w]','',str(value)).casefold()


class _InsufficientCP(Exception):
    """A verified game refusal is a normal terminal state, not a navigation error."""
    def __init__(self,proof):
        super().__init__('挑战点数不足')
        self.proof=proof

def resume_manual_cp_if_visible(runner, output_root):
    """Single-song entry on a preserved failure. All dialog choices belong to the player."""
    import math
    from challenge_streak import latest_paid_session
    from phase_acquisition import FrozenPosition
    device=runner.device
    if runner.o.region!='cn' or device.phone or getattr(device,'_av',None) is None:
        return False
    current=runner.frame(True)
    if not isinstance(current,Image.Image) or current.size!=(1280,720):
        return False
    b=ChallengeObserver(runner.vision)
    fail=('loss_failed_title','loss_failed_message','loss_failed_exit','loss_failed_continue')
    if not b.all(current,*fail):
        return False
    directory=latest_paid_session(output_root,device.serial)
    if directory is None:
        raise ChallengeError('当前是生命耗尽页，找不到对应的中断记录')
    summary=json.loads((directory/'summary.json').read_text(encoding='utf-8-sig'))
    interruption=summary.get('interrupted_playback') or {}
    chart_time=interruption.get('failure_chart_seconds')
    if (not summary.get('pending') or summary.get('activity')!='cp_challenge' or
            (summary.get('song'),summary.get('difficulty'),summary.get('serial')) !=
            (runner.o.song,runner.o.diff,device.serial) or interruption.get('reason')!='life_failed' or
            not isinstance(chart_time,(float,int)) or not math.isfinite(chart_time) or chart_time<0):
        raise ChallengeError('这次生命耗尽没有匹配的歌曲、难度和中断位置')
    with Image.open(directory/'last.png') as saved:
        if saved.size!=current.size or not b.all(saved,*fail):
            raise ChallengeError('中断记录缺少对应的失败画面')
        # Compare score and unobstructed playfield as well as the generic modal.
        for box in ((24,56,212,100),(80,105,1199,200),(40,520,1240,640)):
            diff=np.asarray(saved.convert('RGB').crop(box),dtype=float)-np.asarray(current.crop(box),dtype=float)
            if np.abs(diff).mean()>5:
                raise ChallengeError('当前得分或冻结的音符与中断记录不符')
    def state(frame):
        if b.matches(frame,'loss_failed_title') and b.matches(frame,'loss_failed_continue'):
            return 'dialog'
        if (b.all(frame,'loss_confirm_title','loss_confirm_exit') or
                b.all(frame,'header','selection_confirm') or b.all(frame,'loss_home_live','loss_home_nav')):
            return 'left'
        return 'watch'
    runner.activity_failure_detector=lambda frame:b.all(frame,*fail)
    runner.log('已接上中断记录，请在游戏内自行选择复活或退出')
    runner.play(runner.o.song,resume_from=lambda _:FrozenPosition(chart_time,state))
    runner.done=1
    return True

class CPActivityObserver:
    def __init__(self,vision,book,song,difficulty,cost):
        if type(cost) is not int or cost<=0 or cost>1000000:raise ChallengeError('请明确选择游戏中可见的CP消耗档位')
        if type(song) is not int or song<=0 or difficulty not in DIFFICULTIES:raise ChallengeError('活动曲目或难度无效')
        self.base=ChallengeObserver(vision);self.vision=vision;self.book=book;self.song=song;self.diff=difficulty;self.cost=cost
        meta=book._metadata[str(song)];self.level=meta['difficulty'][str(DIFFICULTIES.index(difficulty))]['playLevel']
        all_titles={}
        for sid,info in book._metadata.items():
            for title in info.get('musicTitle',[]):
                if title:all_titles.setdefault(_normal(title),set()).add(int(sid))
        self.titles={_normal(t) for t in meta.get('musicTitle',[]) if t and all_titles.get(_normal(t))=={song}}
        if not self.titles:raise ChallengeError('曲名在当前曲库中不唯一，不能自动确认活动身份')
        from judgment_count import judgment_count
        self.context=None;self.expected_notes=judgment_count(book,song,difficulty)
        self._selection_identity = None
        self.known=None
        try:
            if song==789 and difficulty=='expert':self.known=self.base
            else:
                from challenge_song import SongChallengeObserver
                root=Path(__file__).parent/'presets/cn/challenge_songs'/('%s-%s'%(song,difficulty))
                if root.is_dir():self.known=SongChallengeObserver(vision,root,book)
        except (OSError,ValueError,ChallengeError):self.known=None
        if self.expected_notes is None and self.known:self.expected_notes=self.known.manifest.get('expected_notes')

    def text(self,image,box):
        if self.base._number_ocr is None:
            from rapidocr_onnxruntime import RapidOCR
            self.base._number_ocr=RapidOCR(intra_op_num_threads=1,inter_op_num_threads=1)
        crop=np.asarray(image.convert('RGB').crop(box));crop=cv2.resize(crop,None,fx=2,fy=2,interpolation=cv2.INTER_LINEAR)
        result,_=self.base._number_ocr(crop,use_det=False,use_cls=False)
        if not result or len(result)!=1 or len(result[0])!=2 or result[0][1]<.93:return None
        return str(result[0][0]).strip()

    def kind(self,image):
        b=self.base
        image=b.rgb(image)
        if b.all(image,'cost_title','cost_confirm'):return 'cost'
        if b.all(image,'header','final_title','final_start'):return 'final'
        if b.all(image,'header','selection_confirm'):return 'selection'
        if b.all(image,'result_header','result_labels'):return 'result'
        if b.all(image,'overview_header','overview_rewards','overview_details'):return 'overview'
        if b.all(image,'result_header','exp_labels','exp_next'):return 'exp'
        if b.all(image,'result_header','points_labels','points_retry'):return 'points'
        return 'unknown'

    def identity(self,image,page):
        if page=='selection':
            # Reuse a successful identity only while all of its identifying
            # pixels still match. These areas omit the account and CP counters.
            digest = hashlib.blake2b(digest_size=16)
            for box in ((0,0,520,116),(190,300,590,395),(672,112,1010,449),
                        (625,492,1240,620),(1180,437,1250,493)):
                digest.update(image.crop(box).tobytes())
            identity = digest.digest()
            if identity == self._selection_identity:
                return True
            if self.known and self.known.all(image,'header','selection_confirm','selection_song','selection_expert'):
                hsv = cv2.cvtColor(np.asarray(image)[500:578], cv2.COLOR_RGB2HSV)
                selected = [diff for diff,x in zip(DIFFICULTIES,(725,838,945,1050,1168))
                            if (hsv[:,x-37:x+37,1]>100).mean()>.26]
                if selected == [self.diff] and self.base.number(image,(1198,449,1243,486),.93)==self.level:
                    self._selection_identity = identity
                    return True
            method=getattr(self.vision,'recognize_selected_chart',None)
            if callable(method):
                value=method(image,self.book,region='cn')
                if value is None:return False
                valid = value.get('mode')=='challenge' and (value.get('song_id'),value.get('difficulty'),value.get('level'))==(self.song,self.diff,self.level)
                if valid:self._selection_identity=identity
                return valid
            from selection import selected_song_on_list
            selected=selected_song_on_list(image,self.vision,(self.song,),'cn')
            if not selected or selected[0]!=self.song:return False
            # Reviewed five-difficulty layout: exactly one colored selected icon.
            hsv=cv2.cvtColor(np.asarray(image.convert('RGB')),cv2.COLOR_RGB2HSV)
            centers=(725,838,945,1050,1168)
            chosen=[DIFFICULTIES[i] for i,x in enumerate(centers) if (hsv[500:578,x-37:x+37,1]>100).mean()>.26]
            level=self.base.number(image,(1198,449,1243,486),.93)
            return chosen==[self.diff] and level==self.level
        if page=='cost':
            if self.context is None:return False
            a=np.asarray(image.convert('L'))
            return all(float(cv2.matchTemplate(a[y:Y,x:X],ref,cv2.TM_CCOEFF_NORMED)[0,0])>=.97 for (x,y,X,Y),ref in self.context)
        if page=='final':
            song_ok=self.known is not None and self.known.matches(image,'final_song')
            if not song_ok:song_ok=_normal(self.text(image,(220,542,960,578))) in self.titles
            diff=self.text(image,(112,562,212,591));level=self.text(image,(218,582,291,612))
            return bool(song_ok and _normal(diff)==self.diff and _normal(level) in ('lv'+str(self.level),str(self.level)))
        if page in ('result','overview','exp','points'):
            known=self.known is not None and self.known.matches(image,'result_song') and self.known.matches(image,'result_expert')
            return bool(known or (_normal(self.text(image,(250,25,970,61))) in self.titles and _normal(self.text(image,(142,26,239,55)))==self.diff))
        return False

    def bind_selection(self,image):
        if self.kind(image)!='selection' or not self.identity(image,'selection'):raise ChallengeError('当前活动选中歌曲/难度/等级不符，未点击')
        a=np.asarray(image.convert('L'));self.context=[(box,a[box[1]:box[3],box[0]:box[2]].copy()) for box in ((950,125,1000,430),(210,315,330,390))]

    def tiers(self,image):
        if self.kind(image)!='cost':return None
        choices=[];selected=[]
        a=np.asarray(image.convert('RGB'))
        for row in range(4):
            dy=row*73
            value=self.base.number(image,(487,195+dy,559,234+dy),.93)
            if type(value) is not int or value<=0:return None
            choices.append(value)
            hsv=cv2.cvtColor(a[198+dy:229+dy,862:891],cv2.COLOR_RGB2HSV)
            if ((hsv[:,:,0]>155)&(hsv[:,:,1]>100)&(hsv[:,:,2]>130)).mean()>.2:selected.append(row)
        if len(set(choices))!=4 or choices!=sorted(choices) or len(selected)!=1:return None
        return {'values':choices,'selected':choices[selected[0]],'rows':dict(zip(choices,range(4)))}

    def final_cost(self,image):
        # Wide enough for the four-digit visible tier; includes no CP icon or suffix.
        return self.base.number(image,(1050,541,1120,574),.93)

    def insufficient_cost(self,image):
        """Read the explicit CN refusal at the chosen tier, never the balance HUD."""
        if self.kind(image)!='cost':return None
        box=(520,528,770,568)
        a=np.asarray(image.convert('RGB').crop(box)).astype('int16')
        red=(a[:,:,0]>180)&(a[:,:,0]-a[:,:,1]>60)&(a[:,:,0]-a[:,:,2]>35)
        if red.mean()<.025 or _normal(self.text(image,box))!='挑战点数不足':return None
        tiers=self.tiers(image)
        if tiers is None or tiers['selected']!=self.cost:return None
        # A live round has a bound identity. At initial entry this read-only
        # refusal can also stop safely on an already-open CP dialog.
        if self.context is not None and not self.identity(image,'cost'):return None
        return dict(message='挑战点数不足',selected_cost=self.cost,source='game_message')
    def result(self,image):
        if self.kind(image)!='result' or not self.identity(image,'result'):return None
        values={}
        for key,box in self.base.manifest['result_count_boxes'].items():
            value=self.base.number(image,box)
            if value is None and self.base.zero_proof(image,key,box):value=0
            if type(value) is not int or value<0:return None
            values[key]=value
        total=sum(values.values());combo=self.base.number(image,self.base.manifest['max_combo_box'])
        if total<=0 or type(combo) is not int or not 0<=combo<=total:return None
        if self.expected_notes is not None and total!=self.expected_notes:return None
        ap=values['perfect']==total and combo==total and all(values[k]==0 for k in ('great','good','bad','miss'))
        if self.expected_notes is None:
            # Unknown hidden-node counts cannot become an AP proof merely from OCR.
            return {"counts":values,"max_combo":combo,"ap":None,"notes":None,"observed_total":total,"result_verified":False}
        return {'counts':values,'max_combo':combo,'ap':ap,'notes':total}


def _preflight_activity_book(book,options):
    """Freeze and compile exactly the book which will be passed to the paid round."""
    from engine import ssm_schedule,check_horizontal_reach,playback_book_for_song
    round_book=playback_book_for_song(book,int(options.song),options.diff)
    validate=getattr(type(round_book),'validate_playback_options',None)
    if callable(validate):validate(round_book,options)
    compiled=round_book.events(int(options.song),options.diff)
    if not compiled or any(not 0<=event.finger<10 for event in compiled):raise ChallengeError('本曲谱面为空或触点容量无效，未进入消费流程')
    controls=(getattr(options,'tap_hold_ms',25),getattr(options,'slide_settle_ms',0),getattr(options,'slide_head_hold_ms',0),getattr(options,'slide_release_ms',4))
    verifier=getattr(type(round_book),'validated_micro_execution',None)
    micro=verifier(round_book,int(options.song),options.diff,options.region,compiled) if callable(verifier) else None
    profile='AP' if micro is not None else getattr(options,'profile','AP')
    upstream=None if micro is not None else ssm_schedule(round_book,int(options.song),options,profile)
    schedule=compiled
    if upstream is None and profile=='AP' and controls!=(25,0,0,4):
        from engine import playing_events
        from songbook import retime_gestures
        schedule=retime_gestures(playing_events(compiled,'AP',0),controls[0],slide_settle_ms=controls[1],slide_head_hold_ms=controls[2],slide_release_ms=controls[3])
    if upstream is None and hasattr(options,'center') and hasattr(options,'gap'):
        check_horizontal_reach(schedule,options.center,options.gap)
    return round_book


def run_cp_activity(device,book,vision,game,options,stop,log,offset,count,cost,output_dir,on_result=None,*,observer=None,drain=False,authorized_balance=None):
    """Play the chosen tier/count using game readiness, without balance OCR.

    authorized_balance is accepted only for old callers and deliberately ignored.
    spent is a selected-tier estimate of submitted starts, never an accounting proof.
    """
    if type(cost) is not int or not 0<cost<=1000000 or type(drain) is not bool:raise ChallengeError('CP档位或持续选择无效')
    if options.region not in ('cn','jp') or device.phone:raise ChallengeError('当前CP活动仅支持国服/日服模拟器')
    if type(count) is not int or count<0 or (count==0 and not drain):raise ChallengeError('请选择有限首数；持续模式须单独明确选择')
    # Compile locally before any activity navigation or paid input.
    prepared_round_book=_preflight_activity_book(book,options)
    if observer is None:
        if options.region=='jp':
            from challenge_jp import JPActivityObserver
            observer=JPActivityObserver(vision,book,int(options.song),options.diff,cost)
        else:observer=CPActivityObserver(vision,book,int(options.song),options.diff,cost)
    from game_control import PACKAGES
    package=PACKAGES[options.region]
    output=Path(output_dir);output.mkdir(parents=True,exist_ok=True)
    result=dict(song=int(options.song),difficulty=options.diff,cost=cost,activity='cp_challenge',serial=getattr(device,'serial',None),rounds=0,spent=0,submitted_starts=0,gameplay_started=0,gameplay_completed=0,accounting='not_requested',spent_basis='selected_cost_per_submitted_start_not_balance_verified',status='running',path=str(output.resolve()),results=[],drain=bool(drain),goal=0,streak=0,pending=False,start_uncertain=False)
    current=None
    runner=None
    playback_sequence=None
    capture_stage='navigation'
    current_time=None
    recovery_enabled=getattr(options,'auto_restart',False) is True
    recovery_count=0
    class RecoveredSelection(Exception):pass
    if recovery_enabled:
        from recovery_navigation import load_startup_templates
        load_startup_templates(vision,options.region)
    def save():_json(output/'summary.json',result)
    def wait(t=0):
        if stop.wait(t):raise Cancelled()
    def title_hit(image):
        hit=vision.button(image,['恢复标题开始'],ocr=False)
        if not hit and options.region=='jp' and observer.kind(image)=='unknown':
            from recovery_navigation import japanese_title_control
            from PIL import ImageDraw
            masked=image.copy();draw=ImageDraw.Draw(masked)
            # Same excluded HUD and tier-balance rectangles as JP observer.
            draw.rectangle((1000,0,1279,180),fill='black')
            draw.rectangle((680,100,1000,180),fill='black')
            hit=japanese_title_control(vision,masked)
        return hit
    def recover_safe(closed=False):
        nonlocal current,recovery_count
        if not recovery_enabled:return False
        if result['pending'] or result['start_uncertain']:
            raise ChallengeError('本局开始已提交但结算尚未确认，保留局进度；可能已消耗CP，禁止自动重启或重开')
        if recovery_count>=2:raise ChallengeError('活动安全恢复已达到两次上限，保留进度停止')
        reader=getattr(game,'recovery_surface',None)
        if not callable(reader):raise ChallengeError('无法核对启动器与目标游戏，未自动恢复')
        surface=reader()
        if surface != ('launcher_closed' if closed else 'game'):
            raise ChallengeError('恢复前前台已变化，未启动或重启游戏')
        wait();device.release()
        recovery_count+=1;result['recoveries']=recovery_count
        result['recovery_stage']='unsubmitted' if not result['rounds'] else 'settled'
        save()
        if closed:game.launch()
        else:game.restart()
        wait(.5)
        deadline=time.monotonic()+120;clicked=set()
        while time.monotonic()<deadline:
            wait()
            if reader()!='game':raise ChallengeError('活动恢复中切到其他应用或前台不明，已停止')
            current=device.frame();observer.base.rgb(current)
            if observer.kind(current)=='selection' and observer.identity(current,'selection'):
                observer.bind_selection(current);result['return_status']='selection_ready';save()
                raise RecoveredSelection()
            # Only recorded startup controls/entry aliases. Never full-screen
            # balance OCR, generic OK, stamina, download or purchase controls.
            names=['恢复标题开始','恢复登录下一步','恢复大厅演出','cp入口','挑战演出'] if options.region=='cn' else ['恢复标题开始','恢复登录下一步','恢复大厅演出','チャレンジライブ']
            hit=vision.button(current,names,ocr=False) or title_hit(current)
            if hit and hit[0] not in clicked:
                wait()
                if reader()!='game':raise ChallengeError('恢复点击前游戏失去前台，未点击')
                device.tap(hit[1],hit[2]);clicked.add(hit[0])
            wait(.18)
        raise ChallengeError('活动恢复尚未确认原曲目/难度的选曲页，保留进度停止')
    settlement_context = False
    def capture_menu():
        # The active video is sufficient to return through known menus after
        # recording the result. Keep the existing lossless captures for the
        # two judgment readings, tier selection and final confirmation.
        fast = getattr(device, 'frame_fast', None)
        if settlement_context and not result['pending'] and callable(fast):
            from device import DeviceError
            try:
                image = fast(timeout=.5)
                if image.size == (1280,720):
                    return image
            except DeviceError as exc:
                if '超时' not in str(exc):
                    raise
            except TimeoutError:
                pass
        return device.frame()

    def frame():
        nonlocal current,current_time
        wait()
        if game.current_foreground()!=package:
            reader=getattr(game,'recovery_surface',None)
            if recovery_enabled and callable(reader) and reader()=='launcher_closed':recover_safe(closed=True)
            raise ChallengeError('活动失去游戏前台，未点击')
        current=capture_menu();observer.base.rgb(current)
        current_time=time.perf_counter()
        if recovery_enabled and title_hit(current):
            recover_safe()
        if settlement_context:
            from settlement_popups import drain_settlement_popups
            def capture_popup():
                nonlocal current,current_time
                image=capture_menu();observer.base.rgb(image)
                current=image;current_time=time.perf_counter()
                return image
            def check_popup():
                wait()
                if game.current_foreground()!=package:raise ChallengeError('结算弹窗点击前游戏失去前台，未点击')
            def popup_click(point):
                x,y=vision._to_screen(point[0]/1280,point[1]/720)
                device.tap(x,y)
            current=drain_settlement_popups(current,capture=capture_popup,wait=wait,
                check=check_popup,normalize=lambda image:vision._prepare(image) if callable(getattr(vision,"_prepare",None)) else image,
                click=popup_click,log=log,error=ChallengeError)
        return current
    def ready(page,previous=(),timeout=12):
        pages=(page,) if isinstance(page,str) else tuple(page)
        refused=None;refusal_stable=0
        end=time.monotonic()+timeout;stable=0;last=None;other=None;other_stable=0
        while time.monotonic()<end:
            image=frame();kind=observer.kind(image)
            result['waiting_for']=list(pages);result['observed_page']=kind
            refusal_reader=getattr(observer,'insufficient_cost',None)
            proof=(refusal_reader(image) if options.region=='cn' and kind=='cost'
                   and set(pages)<={'selection','cost','final'} and not result['pending']
                   and not result['start_uncertain'] and callable(refusal_reader) else None)
            if proof is not None:
                refusal_stable=refusal_stable+1 if proof==refused else 1
                refused=proof
                if refusal_stable>=2:raise _InsufficientCP(proof)
                wait(.18)
                continue
            refused=None;refusal_stable=0
            if kind in pages and observer.identity(image,kind):
                if kind == 'selection' and settlement_context and not result['pending']:
                    # The preceding result is already recorded. The original
                    # CP loop ends settlement as soon as the song list returns.
                    # The next button is checked against a fresh frame in tap.
                    return image
                signature=(kind,observer.tiers(image) if kind=='cost' else observer.final_cost(image) if kind=='final' else True)
                if signature==last:stable+=1
                else:last=signature;stable=1
                if stable>=2:return image
            elif kind not in (*pages,'unknown',*previous):
                other_stable=other_stable+1 if other==kind else 1;other=kind
                stable=0;last=None
                if other_stable>=2:raise ChallengeError('出现其他活动页面（等待 %s，实际 %s），未点击'%('/'.join(pages),kind))
            else:stable=0;last=None
            if kind in (*pages,'unknown',*previous):other=None;other_stable=0
            wait(.18)
        raise ChallengeError('活动页面/身份/按钮未稳定，未重复点击')
    def tap(image,page,x,y,submitted=None,already_on=()):
        fresh=frame()
        actual_page=observer.kind(fresh)
        if actual_page in already_on and observer.identity(fresh,actual_page):
            return fresh
        if actual_page!=page or not observer.identity(fresh,page):raise ChallengeError('点击前活动身份改变')
        if page=='final' and observer.final_cost(fresh)!=cost:raise ChallengeError('最终页消耗不是用户选择档位，未开局')
        if page=='final':result['start_uncertain']=True;save()
        if hasattr(observer,'point'):x,y=observer.point(fresh,page,x,y)
        device.tap(x/1280,y/720)
        if submitted:submitted()
        if not already_on:
            wait(.4)

    def advance_settlement(image,page,x,y,destinations):
        # If an animation has already advanced, consume the actual screen.
        # Only the result-return path can use this after counts were recorded.
        arrived=tap(image,page,x,y,already_on=destinations)
        return arrived if arrived is not None else ready(destinations,(page,))
    try:
        save()
        returned_selection = None
        while drain or result['rounds']<count:
            try:
                round_book=prepared_round_book if prepared_round_book is not None else _preflight_activity_book(book,options)
                prepared_round_book=None
                prefix='round-%03d'%(result['rounds']+1)
                if returned_selection is None:
                    image=ready('selection')
                    observer.bind_selection(image)
                else:
                    image, returned_selection = returned_selection, None
                log('活动准备 · 已确认选曲，正在选择 CP 档位')
                image.save(output/(prefix+'-selection.png'))
                tap(image,'selection',1070,648);image=ready('cost',('selection',));tiers=observer.tiers(image)
                if tiers is None or cost not in tiers['values']:
                    result['status']='selected_tier_unavailable';result['reason']='所选CP档位在当前游戏中不可用，未确认';break
                if tiers['selected']!=cost:
                    tap(image,'cost',876,213+73*tiers['rows'][cost]);image=ready('cost');tiers=observer.tiers(image)
                if tiers is None or tiers['selected']!=cost:
                    result['status']='selected_tier_unavailable';result['reason']='所选CP档位未成为当前选项，未确认';break
                # Re-read actual visible values and selection immediately before confirming.
                fresh=frame();actual=observer.tiers(fresh)
                if not observer.identity(fresh,'cost') or actual!=tiers:raise ChallengeError('消费选项改变，未确认')
                fresh.save(output/(prefix+'-cost.png'))
                _json(output/(prefix+'-cost.json'),dict(song=options.song,difficulty=options.diff,cost=cost,tiers=actual))
                tap(fresh,'cost',770,620);image=ready('final',('cost',))
                log('活动准备 · 正在确认演出难度和所选档位')
                if observer.final_cost(image)!=cost:raise ChallengeError('最终页不是所选CP消耗')
                number=result['rounds']+1;prefix='round-%03d'%number
                image.save(output/(prefix+'-before.png'));_json(output/(prefix+'-before.json'),dict(song=options.song,difficulty=options.diff,cost=cost,tiers=tiers,verified=['challenge','song','difficulty','level','selected_cost','start']))
                def charged():
                    result['spent']+=cost;result['submitted_starts']+=1;result['pending']=True;result['start_uncertain']=False;save()
                runner=None
                playback_sequence=getattr(device, '_sequence', None)
                capture_stage='final_confirmation'
                tap(image,'final',1130,619,charged)
                capture_stage='playback'
                playing_seen=False
                def runner_log(message):
                    nonlocal playing_seen
                    if str(message).startswith('正在演奏') and not playing_seen:
                        # The start submission is already durable. Persist the
                        # first successful batch with completion or interruption
                        # so disk I/O cannot delay the following chart inputs.
                        playing_seen=True;result['gameplay_started']+=1
                    log(message)
                runner = Runner(device,round_book,vision,game,options,stop,runner_log,offset)
                runner.activity_frame_baseline=playback_sequence
                if options.region=='cn' and isinstance(getattr(observer,'base',None),ChallengeObserver):
                    runner.activity_failure_detector=lambda picture: observer.base.all(
                        picture,'loss_failed_title','loss_failed_message','loss_failed_exit','loss_failed_continue')
                from skill_records import run_recorded_round
                skill_record = run_recorded_round(runner)
                result['gameplay_completed']+=1;save()
                capture_stage='settlement'
                current=None;current_time=None
                settlement_context=True
                log('读取结算 · 等待演出结果页')
                if options.region=='jp':
                    image=ready(('overview','result'),('unknown',),timeout=70)
                    if observer.kind(image)=='overview':
                        tap(image,'overview',1070,647);image=ready('result',('overview',))
                else:
                    image=ready('overview',('unknown',),timeout=70);tap(image,'overview',1070,647);image=ready('result',('overview',))
                log('读取结算 · 正在读取本局判定')
                first=observer.result(image);wait(.3);image=frame();proof=observer.result(image)
                if first is None or proof!=first:raise ChallengeError('本曲活动结算计数不可靠，保留已消费记录并停止')
                path=output/(prefix+'-result.png');image.save(path)
                record={**proof,'song':options.song,'difficulty':options.diff,'round':number,'cost':cost,'spent':result['spent'],'accounting':'not_requested','path':str(path.resolve()),'status':'result','streak':0,'goal':0}
                submitted_plan = getattr(runner, 'completed_micro', None)
                if isinstance(submitted_plan, dict):
                    record['micro'] = copy.deepcopy(submitted_plan)
                if skill_record is not None:
                    from skill_records import describe
                    record['skill_record'] = skill_record
                    log('第 %d 局技能顺序 · %s' % (number, describe(skill_record).replace('\n',' · ')))
                result['rounds']=number;result['results'].append(record);_json(path.with_suffix('.json'),record);save()
                if on_result:on_result(copy.deepcopy(record))
                if proof.get('result_verified') is False:
                    raise ChallengeError('本曲官方判定总数未核实，OCR读数仅作未确认记录；未继续开下一局')
                result.update(pending=False,return_status='returning');save()
                log('活动返回 · 判定已记录，返回选曲页')
                # Navigate back through recognized result pages; no balance is read.
                # Readiness and identity, rather than an accounting delta, gate the next start.
                import original_modes
                if original_modes.available(runner):
                    runner.run_directory = output
                    image = original_modes.run_mode(runner, 'cp', selection=observer)
                else:
                    image=advance_settlement(image,'result',1070,647,('exp','points','selection'))
                if observer.kind(image)=='exp':
                    log('活动返回 · 正在通过经验结算')
                    image=advance_settlement(image,'exp',1070,647,('points','selection'))
                if observer.kind(image)=='points':
                    log('活动返回 · 活动点数已显示，正在返回选曲页')
                    image=advance_settlement(image,'points',817,647,('selection',))
                observer.bind_selection(image)
                returned_selection = image
                result.update(return_status='selection_ready');save()
                settlement_context=False
                if drain or number<count:
                    log('活动准备 · 已回到选曲页，准备下一局')
            except RecoveredSelection:
                returned_selection = None
                settlement_context=False
                continue
        else:result['status']='done'
        if result['status']=='running':result['status']='done'
    except _InsufficientCP as exc:
        path=output/'cp-insufficient.png'
        current.save(path)
        result.update(status='insufficient_cp',return_status='insufficient_cp',
            reason='已正常结束：游戏提示挑战点数不足，无法按所选 %s CP 再开一局；已完成 %s 首。'%(cost,result['rounds']),
            terminal_evidence={**exc.proof,'path':str(path.resolve()),'verified_frames':2})
        _json(output/'cp-insufficient.json',result['terminal_evidence'])
        log(result['reason'])
    except Cancelled:result['status']='cancelled'
    except Exception as exc:
        message=('开始提交结果未知，可能已消费所选%s CP；本次停止，不自动重试开局。'%cost) if result['start_uncertain'] else str(exc)
        if result['pending'] and not result['start_uncertain']:
            message='本局开始已提交但结算尚未确认，可能已消耗CP；保留局进度，不自动重启或重开。'+str(exc)
        finished=not drain and result['rounds']>=count and not result['pending'] and result.get('return_status')=='returning'
        result.update(status='done' if finished else 'stopped',reason=message)
        if result.get('return_status')=='returning':result['return_status']='stopped'
        if finished:return result
        if result['start_uncertain'] or result['pending']:raise ChallengeError(message) from exc
        raise
    finally:
        if result['pending'] or result['start_uncertain']:
            interrupted = getattr(runner, 'interrupted_playback', None)
            if isinstance(interrupted, dict):
                result['interrupted_playback'] = interrupted
            if capture_stage=='playback':
                reader=getattr(runner,'interruption_frame_evidence',None)
                evidence=reader() if callable(reader) else dict(status='missing',source='playback_video',image=None)
                current=evidence.pop('image',None)
            else:
                evidence=dict(status='captured' if current is not None else 'missing',
                    source=capture_stage,frame_time=current_time,
                    time_semantics='host capture completed QPC; not decoded frame timestamp')
            result['last_frame']=evidence
            if current is None:(output/'last.png').unlink(missing_ok=True)
        device.release()
        if current is not None:current.save(output/'last.png')
        save()
    return result
