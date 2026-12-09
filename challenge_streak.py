"""Narrow verified CN/MuMu challenge loop: #789 EXPERT, exactly 200 CP.

No generic confirmation buttons or unknown-screen recovery. Templates come
from known 1280x720 screens; unavailable result/route evidence stops safely.
CP and judgment numbers require two equal high-confidence ROI OCR readings.
"""
from dataclasses import replace
from pathlib import Path
import json
import re
import time
import cv2
import numpy as np
from PIL import Image

from engine import Runner, Cancelled


class ChallengeError(RuntimeError):
    pass


PRESETS = Path(__file__).parent/'presets'/'cn'/'challenge_789'
PACKAGE = 'com.bilibili.star.bili'


def _json(path, value):
    temporary = path.with_suffix(path.suffix+'.tmp')
    temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    temporary.replace(path)


class ChallengeObserver:
    def __init__(self, vision, root=PRESETS):
        self.vision = vision
        self.root = Path(root)
        self.manifest = json.loads((self.root/'manifest.json').read_text(encoding='utf-8'))
        loss_manifest=self.root/'loss'/'manifest.json'
        if loss_manifest.is_file():
            self.manifest['templates'].update(json.loads(loss_manifest.read_text(encoding='utf-8'))['templates'])
        self.templates = {}
        self._number_ocr = None
        self._number_evidence = {}
        self.zero_glyphs = {}
        for key,item in self.manifest.get('zero_count_glyphs',{}).items():
            with Image.open(self.root/item['file']) as picture:
                self.zero_glyphs[key]=np.asarray(picture.convert('L')).copy()
        for key, item in self.manifest['templates'].items():
            try:
                with Image.open(self.root/item['file']) as picture:
                    self.templates[key] = np.asarray(picture.convert('L')).copy()
            except OSError as exc:
                raise ChallengeError('挑战模板缺失：'+key) from exc

    @staticmethod
    def rgb(image):
        result = np.asarray(image.convert('RGB') if isinstance(image,Image.Image) else image)
        if result.shape != (720,1280,3):
            raise ChallengeError('挑战流程仅支持已校验的1280x720画面')
        return result

    def matches(self,image,key):
        if key not in self.templates:
            return False
        a = self.rgb(image)
        item = self.manifest['templates'][key]
        x,y,X,Y = item['box']
        crop = cv2.cvtColor(a[y:Y,x:X],cv2.COLOR_RGB2GRAY)
        template = self.templates[key]
        if crop.shape != template.shape or template.std()<3:
            return False
        score = float(cv2.matchTemplate(crop,template,cv2.TM_CCOEFF_NORMED)[0,0])
        if key.startswith('loss_') and float(np.abs(crop.astype('float32')-template.astype('float32')).mean())>8:
            return False
        return np.isfinite(score) and score >= item.get('threshold',.95)

    def all(self,image,*keys):
        return all(self.matches(image,key) for key in keys)

    def page(self,image):
        if self.all(image,'loss_failed_title','loss_failed_message','loss_failed_exit','loss_failed_continue'):
            return 'life_failed'
        if self.all(image,'loss_confirm_title','loss_confirm_warning','loss_confirm_cancel','loss_confirm_exit'):
            return 'loss_confirm'
        if self.all(image,'loss_home_live','loss_home_nav'):
            return 'loss_home'
        if self.all(image,'loss_menu_title','loss_menu_challenge'):
            return 'loss_menu'
        if self.all(image,'cost_title','cost_row200','cost_confirm'):
            return 'cost'
        if self.all(image,'header','final_title','final_song','final_expert','final_start'):
            return 'final'
        if self.all(image,'header','selection_song','selection_confirm'):
            return 'selection'
        if self.all(image,'result_header','result_song','result_expert','result_labels'):
            return 'result'
        if self.all(image,'overview_header','overview_song','overview_rewards'):
            return 'overview'
        if self.all(image,'result_header','result_song','result_expert','exp_labels','exp_next'):
            return 'exp'
        if self.all(image,'result_header','result_song','result_expert','points_labels','points_retry'):
            return 'points'
        return 'unknown'

    def number(self,image,box,min_confidence=.95,preprocess=True):
        x,y,X,Y = box
        crop = self.rgb(image)[y:Y,x:X]
        # Restrict OCR to this exact number field; never search arbitrary text.
        if self._number_ocr is None:
            from rapidocr_onnxruntime import RapidOCR
            self._number_ocr = RapidOCR(intra_op_num_threads=1,inter_op_num_threads=1)
        gray=cv2.cvtColor(crop,cv2.COLOR_RGB2GRAY)
        variants=[crop]
        if preprocess:
            variants.append(cv2.normalize(gray,None,0,255,cv2.NORM_MINMAX))
            variants.extend(np.where(gray<threshold,0,255).astype('uint8') for threshold in (225,235))
        high,readable=set(),set()
        zero_support=False
        for variant in variants:
            enlarged=cv2.resize(variant,None,fx=2,fy=2,interpolation=cv2.INTER_LINEAR)
            readings,_ = self._number_ocr(enlarged,use_det=False,use_cls=False)
            if not readings or len(readings)!=1 or len(readings[0])!=2:
                continue
            text,confidence=readings[0]
            if re.fullmatch(r'[0-9]{1,8}',str(text).strip()):
                value=int(str(text).strip())
                if str(text).strip()=='0000' and confidence>=.75:zero_support=True
                if confidence>=.8:readable.add(value)
                if confidence>=min_confidence:high.add(value)
        self._number_evidence[tuple(box)]={'zero_support':zero_support,'readable':readable}
        return next(iter(high)) if len(high)==1 and readable==high else None

    def zero_proof(self,image,key,box):
        """A complete four-zero glyph plus low-contrast OCR, never blank=0."""
        reference=self.zero_glyphs.get(key)
        evidence=self._number_evidence.get(tuple(box),{})
        if reference is None or not evidence.get('zero_support') or evidence.get('readable',set())-{0}:
            return False
        x,y,X,Y=box
        actual=cv2.cvtColor(self.rgb(image)[y:Y,x:X],cv2.COLOR_RGB2GRAY)
        if actual.shape!=reference.shape:return False
        def variants(gray):
            return [gray,cv2.normalize(gray,None,0,255,cv2.NORM_MINMAX),
                    np.where(gray<225,0,255).astype('uint8'),
                    np.where(gray<235,0,255).astype('uint8')]
        matched=0
        for candidate,template in zip(variants(actual),variants(reference)):
            if candidate.std()<3 or template.std()<3:continue
            score=float(cv2.matchTemplate(candidate,template,cv2.TM_CCOEFF_NORMED)[0,0])
            if np.isfinite(score) and score>=.985:matched+=1
        return matched>=3

    def balance(self,image,page):
        boxes = {'selection':(1184,135,1258,166),'cost':(760,126,838,158)}
        return self.number(image,boxes[page],.90,False) if page in boxes else None

    def result(self,image):
        if self.page(image) != 'result':
            return None
        boxes = self.manifest.get('result_count_boxes',{})
        if set(boxes) != {'perfect','great','good','bad','miss'}:
            return None
        counts = {}
        for key,box in boxes.items():
            value=self.number(image,box)
            if value is None and self.zero_proof(image,key,box):value=0
            counts[key]=value
        if any(value is None for value in counts.values()) or sum(counts.values())<=0:
            return None
        expected = self.manifest.get('expected_notes')
        if expected is None or sum(counts.values()) != expected:
            return None
        combo_box=self.manifest.get('max_combo_box')
        combo=self.number(image,combo_box) if combo_box else None
        if combo is None or not 0<=combo<=expected:
            return None
        return {'counts':counts,'max_combo':combo,
                'ap':counts['perfect']==expected and combo==expected}


def latest_paid_session(output_root,serial=None):
    """Read-only newest protected paid start, including independent CP drain.

    Before evidence alone is not a paid start. A newer spent>0 session blocks
    older recovery even if its result was complete or it is not resumable.
    Old records without serial are conservatively treated as this device.
    Use start evidence mtime, not a summary rewritten during later accounting.
    """
    def read(path):
        try:
            data=json.loads(Path(path).read_text(encoding='utf-8-sig'))
            return data if isinstance(data,dict) else {}
        except (OSError,ValueError,TypeError):return {}
    newest=None
    for path in Path(output_root).glob('*/*/summary.json'):
        try:
            summary=read(path);meta=read(path.parent/'ui-session.json')
            other=summary.get('serial') or meta.get('serial')
            if serial and other and other!=serial:continue
            spent=summary.get('spent')
            paid=(type(spent) is int and spent>0) or summary.get('start_uncertain') is True
            cost=summary.get('cost',meta.get('cost',200))
            divisor=cost if type(cost) is int and cost>0 else 200
            paid_rounds=max(1,spent//divisor if type(spent) is int else 0) if paid else 0
            if not paid:
                for result_path in path.parent.glob('round-*-result.json'):
                    record=read(result_path);number=record.get('round')
                    if type(number) is not int or number<1:continue
                    before=read(path.parent/('round-%03d-before.json'%number))
                    if type(record.get('spent')) is int and record['spent']>0 and type(before.get('cost')) is int and before['cost']>0:
                        paid=True;paid_rounds=max(paid_rounds,number)
            if not paid:continue
            starts=[]
            for before in path.parent.glob('round-*-before.json'):
                number=re.fullmatch(r'round-(\d+)-before\.json',before.name)
                if number and 1<=int(number[1])<=paid_rounds and before.is_file():starts.append(before.stat().st_mtime_ns)
            stamp=max(starts) if starts else path.stat().st_mtime_ns
            if newest is None or stamp>newest[0]:newest=(stamp,path.parent)
        except OSError:continue  # A concurrently removed record is not evidence.
    return newest[1] if newest else None


def inspect_resume(resume_dir):
    """Read-only discovery of exactly one charged but uncounted round.

    Legacy sessions need no new pending field: spent == 200*(rounds+1),
    matching verified before image/JSON, a result-details stopped image, and
    no result record for that pending round. Ambiguity is refused.
    """
    try:
        directory=Path(resume_dir).resolve()
        summary=json.loads((directory/'summary.json').read_text(encoding='utf-8'))
        if (summary.get('song')!=789 or summary.get('difficulty')!='expert' or summary.get('cost')!=200
                or summary.get('status') not in ('stopped','cancelled','running')
                or not isinstance(summary.get('rounds'),int) or summary['rounds']<0
                or summary.get('spent')!=200*(summary['rounds']+1)
                or not isinstance(summary.get('balance'),int) or summary['balance']<200
                or not isinstance(summary.get('goal'),int) or summary['goal']<1):return None
        pending=summary['rounds']+1
        prefix='round-%03d'%pending
        if (directory/(prefix+'-result.json')).exists() or (directory/'.resume.lock').exists():return None
        before=json.loads((directory/(prefix+'-before.json')).read_text(encoding='utf-8'))
        if (before.get('cost')!=200 or before.get('balance')!=summary['balance'] or
                set(before.get('verified',[]))!={'challenge','song789','expert','200cp','start'}):return None
        observer=ChallengeObserver(None)
        with Image.open(directory/(prefix+'-before.png')) as picture:
            if not observer.all(picture.convert('RGB'),'header','final_title','final_song','final_expert',
                                'final_cost200','final_start'):return None
        with Image.open(directory/'stopped.png') as picture:
            if observer.page(picture.convert('RGB'))!='result':return None
        streak=0
        for number in range(1,pending):
            record=json.loads((directory/('round-%03d-result.json'%number)).read_text(encoding='utf-8'))
            counts=record.get('counts',{})
            if record.get('round')!=number or record.get('spent')!=200*number or record.get('cost')!=200:return None
            if record.get('failure')=='life_depleted':
                before_balance,after_balance=record.get('balance_before'),record.get('balance_after')
                if (record.get('ap') is not False or counts is not None or record.get('status')!='round_failed'
                        or record.get('balance_reconciled') is not True or type(before_balance) is not int
                        or type(after_balance) is not int or before_balance-after_balance!=200):return None
                for suffix,expected in [('-result.png','life_failed'),('-loss-confirm.png','loss_confirm'),('-loss-return-selection.png','selection')]:
                    with Image.open(directory/('round-%03d'%number+suffix)) as picture:
                        picture=picture.convert('RGB')
                        if observer.page(picture)!=expected:return None
                        if expected=='selection' and not observer.all(picture,'selection_expert','loss_level28'):return None
                streak=0
            else:
                if (set(counts)!={'perfect','great','good','bad','miss'}
                        or not all(isinstance(v,int) and v>=0 for v in counts.values())
                        or sum(counts.values())!=880):return None
                ap=counts['perfect']==880 and record.get('max_combo')==880
                if record.get('ap') is not ap:return None
                streak=streak+1 if ap else 0
            if record.get('streak')!=streak:return None
        if summary.get('streak')!=streak:return None
        return {**summary,'path':str(directory),'pending_round':pending,'resumable':True}
    except (OSError,ValueError,KeyError,TypeError,AttributeError,ChallengeError):
        return None


def run_challenge(device,book,vision,game,options,stop,log,offset,goal,output_dir,on_result,*,drain=False,resume_dir=None):
    """Run only approved challenge starts, with per-round image/JSON evidence.

    drain=True continues regardless of AP streak until CP is proved <200.
    Default stops at goal consecutive APs. Unknown pages raise ChallengeError;
    cancellation/insufficient CP return a summary. All cost/balance checks are
    outside Runner's timing path; Runner owns foreground/timer cleanup.
    """
    if (device.phone or options.region!='cn' or options.song!=789 or options.diff!='expert'
            or game.package!=PACKAGE or not isinstance(goal,int) or isinstance(goal,bool) or goal<1):
        raise ChallengeError('本流程仅支持国服MuMu #789 EXPERT、200CP及正整数目标')
    output = Path(output_dir)
    output.mkdir(parents=True,exist_ok=True)
    resume=inspect_resume(resume_dir) if resume_dir is not None else None
    if resume_dir is not None and (resume is None or Path(resume_dir).resolve()!=output.resolve()
            or resume['goal']!=goal or bool(resume.get('drain'))!=bool(drain)):
        raise ChallengeError('恢复目录不符合唯一未计数轮次或目标/模式不一致')
    if resume is None and ((output/'summary.json').exists() or list(output.glob('round-*.json'))):
        raise ChallengeError('请选择新的证据目录，避免覆盖既有轮次')
    observer = ChallengeObserver(vision)
    result = {'song':789,'difficulty':'expert','cost':200,'goal':goal,'drain':bool(drain),
              'rounds':0,'streak':0,'spent':0,'balance':None,'status':'running',
              'path':str(output.resolve()),
              'spent_basis':'200 CP per verified start; checked against next balance'}
    last_image = None
    previous_balance = None
    pending_cost = False
    recovering=resume is not None
    resume_lock=None
    if resume is not None:
        resume_lock=output/'.resume.lock'
        try:
            with resume_lock.open('x',encoding='utf-8') as lock:lock.write('explicit pending-result recovery')
        except FileExistsError as exc:
            raise ChallengeError('此会话已有恢复操作，拒绝重复计数') from exc
        result={key:value for key,value in resume.items() if key not in ('pending_round','resumable')}
        result['status']='running'
        result.pop('reason',None)
        previous_balance=result['balance']
        pending_cost=True

    def wait(seconds=0):
        if stop.wait(seconds):
            raise Cancelled()

    settlement_context=False
    def frame():
        nonlocal last_image
        wait()
        last_image = device.frame()
        observer.rgb(last_image)
        if settlement_context:
            from settlement_popups import drain_settlement_popups
            def capture_popup():
                image=device.frame();observer.rgb(image)
                return image
            def check_popup():
                wait()
                if game.current_foreground()!=PACKAGE:raise ChallengeError('结算弹窗点击前游戏失去前台，未点击')
            def popup_click(point):
                x,y=vision._to_screen(point[0]/1280,point[1]/720)
                device.tap(x,y)
            last_image=drain_settlement_popups(last_image,capture=capture_popup,wait=wait,
                check=check_popup,normalize=lambda image:vision._prepare(image) if callable(getattr(vision,"_prepare",None)) else image,
                click=popup_click,log=log,error=ChallengeError)
        return last_image

    def save_state(name,image,detail=None):
        image.save(output/(name+'.png'))
        if detail is not None:
            _json(output/(name+'.json'),detail)

    def tap(image,page,x,y,after_submit=None):
        wait()
        fresh=frame()
        if observer.page(image)!=page or observer.page(fresh)!=page or game.current_foreground()!=PACKAGE:
            raise ChallengeError('画面或前台改变，未点击')
        if page=='final' and (x,y)==(1130,619) and not observer.all(fresh,'header','final_title',
                'final_song','final_expert','final_cost200','final_start'):
            raise ChallengeError('开始前最终页五项核验失效，未消费')
        device.tap(x/1280,y/720)
        if after_submit is not None:after_submit()
        wait(.4)

    def await_page(expected,previous=(),predicate=None,timeout=8):
        expected=(expected,) if isinstance(expected,str) else tuple(expected)
        previous=(previous,) if isinstance(previous,str) else tuple(previous)
        end=time.monotonic()+timeout
        stable=0
        while time.monotonic()<end:
            image=frame();page=observer.page(image)
            if page in expected and (predicate is None or predicate(image)):
                stable+=1
                if stable>=2:return image
            elif page not in expected+previous+('unknown',):
                raise ChallengeError('出现非预期已知页面，未点击')
            else:stable=0
            wait(.16)
        raise ChallengeError('等待页面和按钮稳定超时，未重复点击')

    def stable_balance(image,page):
        first = observer.balance(image,page)
        wait(.12)
        second_image = frame()
        second = observer.balance(second_image,page) if observer.page(second_image)==page else None
        if first is None or second!=first:
            raise ChallengeError('CP余额OCR不可靠或两次读数不同，未消费')
        return first,second_image

    def reconcile(balance):
        nonlocal previous_balance,pending_cost
        if pending_cost:
            if previous_balance-balance!=200:
                raise ChallengeError('CP余额变化不是200，停止后续消费')
            pending_cost=False
        previous_balance=balance
        result['balance']=balance

    def prepare():
        """Recognize only the known challenge selection/cost/final screens."""
        image=await_page(('selection','cost','final'))
        for _ in range(14):
            page=observer.page(image)
            if page=='selection':
                balance,image=stable_balance(image,page); reconcile(balance)
                if balance<200:return None
                if not observer.matches(image,'selection_expert'):
                    tap(image,page,1047,542)
                    image=await_page('selection',predicate=lambda im:observer.matches(im,'selection_expert'))
                tap(image,page,1070,648)
                image=await_page('cost','selection')
            elif page=='cost':
                balance,image=stable_balance(image,page); reconcile(balance)
                if balance<200:return None
                if not observer.matches(image,'cost_radio200'):
                    tap(image,page,876,213)
                    image=await_page('cost',predicate=lambda im:observer.matches(im,'cost_radio200'))
                    balance,image=stable_balance(image,page); reconcile(balance)
                if not observer.all(image,'cost_title','cost_row200','cost_radio200','cost_confirm'):
                    raise ChallengeError('挑战消费配置未全部通过验证')
                tap(image,page,769,620)
                image=await_page('final','cost')
            elif page=='final':
                # Final page has no owned-CP count. Read it through the exact
                # challenge CP setting dialog before every paid performance.
                if previous_balance is None or pending_cost or not observer.matches(image,'final_cost200'):
                    tap(image,page,854,650)
                    image=await_page('cost','final')
                    continue
                if not observer.all(image,'header','final_title','final_song','final_expert',
                                    'final_cost200','final_start'):
                    raise ChallengeError('最终页未同时确认挑战、歌曲、难度、200消耗及开始按钮')
                return image
            else:
                save_state('unknown-before-start',image,{'page':page})
                raise ChallengeError('未知或其他消费画面，未点击')
        raise ChallengeError('挑战准备流程未能在限定步数内收敛')

    def settle():
        nonlocal settlement_context
        settlement_context=True
        end=time.monotonic()+70
        previous=None
        while time.monotonic()<end:
            image=frame();page=observer.page(image)
            if page=='life_failed':
                return image,{'counts':None,'max_combo':None,'ap':False,'failure':'life_depleted'}
            if page=='overview':
                if not observer.matches(image,'overview_details'):
                    wait(.2);continue
                image=await_page('overview',predicate=lambda im:observer.matches(im,'overview_details'))
                box=observer.manifest['templates']['overview_details']['box']
                tap(image,page,(box[0]+box[2])/2,(box[1]+box[3])/2)
                image=await_page('result','overview')
                continue
            proof=observer.result(image)
            if proof is not None:
                if proof==previous:return image,proof
                previous=proof;wait(.3);continue
            if page=='result':
                previous=None;wait(.3);continue
            # Only wait through a recognized performance/loading transition;
            # unknown screens are recorded and never clicked.
            wait(.3)
        raise ChallengeError('未能确认稳定的本曲结算计数，未计入AP')

    def retry_route(image):
        nonlocal settlement_context
        settlement_context=True
        if observer.page(image)!='result' or not observer.matches(image,'result_retry'):
            raise ChallengeError('缺少本曲结算页的已校验下一步按钮')
        tap(image,'result',1070,647)
        image=await_page('exp','result',lambda im:observer.matches(im,'exp_next'))
        tap(image,'exp',1070,647)
        image=await_page('points','exp',lambda im:observer.matches(im,'points_retry'))
        tap(image,'points',817,647)
        image=await_page('selection','points')
        balance,image=stable_balance(image,'selection')
        reconcile(balance)
        settlement_context=False

    def failure_exit_route(image,number):
        """Only the known free exit, refund warning, and target return route."""
        nonlocal settlement_context
        if not pending_cost or observer.page(image)!='life_failed':
            raise ChallengeError('没有本任务已扣200 CP的生命耗尽证明，未点击')
        prefix='round-%03d'%number
        image=await_page('life_failed')
        tap(image,'life_failed',510,448)  # LEFT: exit; never the 50-star continue.
        image=await_page('loss_confirm','life_failed')
        save_state(prefix+'-loss-confirm',image)
        tap(image,'loss_confirm',770,448)  # Exact free-exit/no-CP-refund warning.
        image=await_page(('loss_home','selection'),'loss_confirm')
        if observer.page(image)=='loss_home':
            tap(image,'loss_home',1170,646)
            image=await_page('loss_menu','loss_home')
            tap(image,'loss_menu',803,290)
            image=await_page('selection','loss_menu')
        if not observer.matches(image,'selection_expert'):
            tap(image,'selection',1047,542)
            image=await_page('selection',predicate=lambda im:observer.matches(im,'selection_expert'))
        if not observer.all(image,'header','selection_song','selection_expert','loss_level28'):
            raise ChallengeError('失败退出后未重新确认同曲789 EXPERT Lv28，停止')
        balance,image=stable_balance(image,'selection')
        reconcile(balance)
        save_state(prefix+'-loss-return-selection',image,{'balance_after':balance,'verified':['song789','expert','level28','cp_delta200']})
        settlement_context=False

    def count_result(image,proof,number,balance_before=None,skill_record=None):
        prefix='round-%03d'%number
        if (output/(prefix+'-result.json')).exists():
            raise ChallengeError('本轮结算已记录，拒绝重复计数')
        result['rounds']+=1
        result['streak']=result['streak']+1 if proof['ap'] else 0
        record={**proof,'round':number,'spent':result['spent'],'streak':result['streak'],
                'goal':goal,'path':str((output/(prefix+'-result.png')).resolve()),
                'status':'round_failed' if proof.get('failure') else 'round_complete','balance_before':previous_balance if balance_before is None else balance_before,
                'cost':200,'balance_reconciled':False}
        if skill_record is not None:
            from skill_records import describe
            record['skill_record'] = skill_record
            log('第 %d 局技能顺序 · %s' % (number, describe(skill_record).replace('\n',' · ')))
        save_state(prefix+'-result',image,record)
        _json(output/'summary.json',result)
        if on_result is not None:on_result(dict(record))
        return record

    try:
        if game.current_foreground()!=PACKAGE:
            raise ChallengeError('所选国服游戏不在前台')
        if resume is not None:
            # Recovery must begin on the selected saved result details. Never
            # navigate or pay before proving this already charged result twice.
            with Image.open(output/'stopped.png') as saved:
                saved=saved.convert('RGB')
                saved_proof=observer.result(saved)
                saved_score=observer.number(saved,(1033,193,1175,231))
            image=await_page('result')
            proof=observer.result(image)
            wait(.3)
            second=frame()
            if (saved_proof is None or saved_score is None or proof!=saved_proof or
                    observer.result(second)!=proof or
                    observer.number(image,(1033,193,1175,231))!=saved_score or
                    observer.number(second,(1033,193,1175,231))!=saved_score):
                raise ChallengeError('当前结算与指定未计数会话不一致，未点击或开局')
            number=resume['pending_round']
            # Identical AP scores can recur. Navigate only through rewards,
            # without starting a performance, and verify the actual CP delta
            # before attributing this screen to a previously interrupted run.
            charged_balance=previous_balance
            retry_route(second)
            record=count_result(second,proof,number,balance_before=charged_balance)
            recovering=False
            log('已核对当前余额与上次开局相差 200 CP，恢复了原结算')
            record['balance_reconciled']=True;record['balance_after']=result['balance']
            _json(output/('round-%03d-result.json'%number),record)
            if not drain and not proof['ap']:
                result['status']='needs_fix';result['reason']='本局非AP，停止等待修复；未开下一局'
                return result
            if not drain and result['streak']>=goal:
                result['status']='goal_reached'
                return result
            result['status']='reconciled'
            result['reason']='已核对此前一局并停止；未开启新局，未新增消费'
            return result
        while True:
            ready=prepare()
            if ready is None:
                result['status']='insufficient_cp'
                log('CP余额已确认不足200，停止消费')
                break
            number=result['rounds']+1
            prefix='round-%03d'%number
            save_state(prefix+'-before',ready,{'balance':previous_balance,'cost':200,
                'verified':['challenge','song789','expert','200cp','start']})
            def submitted():
                nonlocal pending_cost
                pending_cost=True;result['spent']+=200
                _json(output/'summary.json',result)
            tap(ready,'final',1130,619,after_submit=submitted)
            runner=Runner(device,book,vision,game,replace(options,mode='单曲 / 排练',count=1),
                          stop,log,offset)
            skill_record = None
            try:
                from skill_records import run_recorded_round
                skill_record = run_recorded_round(runner)
            except Cancelled:
                raise
            except Exception:
                image=frame()
                if observer.page(image)!='life_failed':raise
                proof={'counts':None,'max_combo':None,'ap':False,'failure':'life_depleted'}
            else:
                image,proof=settle()
            record=count_result(image,proof,number,skill_record=skill_record)
            if proof.get('failure')=='life_depleted':
                log('本局生命耗尽，记非AP并清零连胜；仅选择免费退出，不续关')
                try:
                    failure_exit_route(image,number)
                except ChallengeError as exc:
                    if drain:raise
                    result['status']='needs_fix';result['reason']='生命耗尽，停止等待修复；安全退回未完成：'+str(exc)
                    break
                record['balance_reconciled']=True;record['balance_after']=result['balance']
                _json(output/(prefix+'-result.json'),record)
                _json(output/'summary.json',result)
                if not drain:
                    result['status']='needs_fix';result['reason']='本局生命耗尽，已免费退出并核对200 CP；停止等待修复'
                    break
                continue
            if not drain and not proof['ap']:
                result['status']='needs_fix';result['reason']='本局非AP，停止等待修复；未开下一局'
                break
            if not drain and result['streak']>=goal:
                result['status']='goal_reached'
                break
            retry_route(image)
            record['balance_reconciled']=True
            record['balance_after']=result['balance']
            _json(output/(prefix+'-result.json'),record)
    except Cancelled:
        result['status']='cancelled'
        if not recovering and pending_cost and last_image is not None and observer.page(last_image)=='result':
            save_state('stopped',last_image)
    except Exception as exc:
        result['status']='stopped'
        result['reason']=str(exc)
        if last_image is not None:save_state('resume-stopped' if recovering else 'stopped',last_image)
        _json(output/'summary.json',result)
        raise
    finally:
        try:
            device.release()
        finally:
            try:_json(output/'summary.json',result)
            finally:
                if resume_lock is not None:resume_lock.unlink(missing_ok=True)
    return result
