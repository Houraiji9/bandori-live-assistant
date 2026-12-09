"""Conservative CN MuMu practice-only consecutive ALL PERFECT loop.

No launching, purchasing, public-room navigation, or result-button blind clicks.
UI must explicitly confirm the prepared target through options.streak_confirmed
when the current title/difficulty cannot both be read unambiguously.
"""
import json
import re
import time
from dataclasses import replace
from pathlib import Path
import cv2
import numpy as np
from PIL import Image
from engine import Runner, Cancelled, MODES

ASSETS=Path(__file__).parent/'presets/cn/practice_streak'


def _norm(value):return re.sub(r'[^\w\u3040-\u30ff\u4e00-\u9fff]','',str(value)).casefold()


class PracticeReader:
    def __init__(self,vision):
        self.vision=vision
        self.templates={p.stem:np.asarray(Image.open(p).convert('L')) for p in ASSETS.glob('*.png')}
        if not all(k in self.templates for k in ('start','next','again','detail','ap','zero','practice_notice')):
            raise RuntimeError('缺少单人排练识别素材')
        from challenge_streak import ChallengeObserver
        self.numbers=ChallengeObserver(None)  # Reuse only the bounded numeric OCR, never its paid route.

    def canvas(self,frame):
        a=self.vision._prepare(frame)
        if abs(a.shape[1]/a.shape[0]-16/9)>.025:
            raise RuntimeError('连续排练要求校准后的16:9游戏内容区域')
        return cv2.resize(a,(1280,720))

    def hit(self,frame,name):
        a=self.canvas(frame);gray=cv2.cvtColor(a,cv2.COLOR_RGB2GRAY)
        regions={'start':(.77,.74,.99,.97),'next':(.65,.8,.93,.97),
                 'again':(.52,.8,.74,.97),'detail':(.74,.48,.91,.56),
                 'ap':(.72,.58,.94,.68),'practice_notice':(.58,.66,.91,.78)}
        l,t,r,b=regions[name];x,y=round(l*1280),round(t*720)
        crop=gray[y:round(b*720),x:round(r*1280)];template=self.templates[name]
        best=None
        for scale in (.95,1.,1.05):
            th,tw=template.shape;tw,th=round(tw*scale),round(th*scale)
            if th>crop.shape[0] or tw>crop.shape[1]:continue
            scores=cv2.matchTemplate(crop,cv2.resize(template,(tw,th)),cv2.TM_CCOEFF_NORMED)
            _,score,_,point=cv2.minMaxLoc(scores)
            if score>=.91 and (best is None or score>best[3]):
                sx,sy=self.vision._to_screen((x+point[0]+tw/2)/1280,(y+point[1]+th/2)/720)
                best=(name,sx,sy,float(score))
        return best

    def prepared_target(self,frame,book,options):
        if not self.hit(frame,'start'):return False
        # A deliberate UI confirmation names this exact options target. The
        # prepared-start marker is still mandatory, even with that confirmation.
        if getattr(options,'streak_confirmed',False):return True
        matches=[s for s in book.search(str(options.song),True) if s.id==options.song]
        if len(matches)!=1:return False
        a=self.canvas(frame)
        texts=self.vision.texts(a[535:612,100:780])
        combined=' '.join(v[0] for v in texts)
        diff={'easy':'EASY','normal':'NORMAL','hard':'HARD','expert':'EXPERT','special':'SPECIAL'}[options.diff]
        return _norm(matches[0].title) in _norm(combined) and diff.casefold() in combined.casefold()

    def bind_target(self,frame):
        a=self.canvas(frame)
        self.initial_title=self._title_shape(a,False)
        self.initial_difficulty=self._difficulty_shape(a,False)
        if self.initial_title is None or self.initial_difficulty is None:
            raise RuntimeError('无法建立首轮曲名/难度视觉基准')

    @staticmethod
    def _title_shape(a,result):
        crop=a[18:59,215:970] if result else a[540:578,215:970]
        mask=(cv2.cvtColor(crop,cv2.COLOR_RGB2GRAY)<110).astype('uint8')*255
        ys,xs=np.where(mask>0)
        if len(xs)<35:return None
        shape=cv2.resize(mask[ys.min():ys.max()+1,xs.min():xs.max()+1],(420,36),interpolation=cv2.INTER_AREA)
        # Prepared/result title fonts rasterize at slightly different sizes.
        # Smooth one-pixel threshold/resize edges rather than weakening the
        # identity cutoff (HELL! or HELL? EASY measured .815 -> .847).
        return cv2.GaussianBlur(shape,(3,3),.8)

    @staticmethod
    def _difficulty_shape(a,result):
        crop=a[26:56,108:207] if result else a[558:592,108:213]
        hsv=cv2.cvtColor(crop,cv2.COLOR_RGB2HSV)
        ys,xs=np.where((hsv[:,:,1]>100)&(hsv[:,:,2]>130))
        if len(xs)<100:return None
        # Keep the colored label and its white glyph holes together.
        sub=crop[ys.min():ys.max()+1,xs.min():xs.max()+1]
        return cv2.resize(sub,(110,32),interpolation=cv2.INTER_AREA)

    def same_target(self,frame,result=False):
        a=self.canvas(frame)
        title=self._title_shape(a,result);difficulty=self._difficulty_shape(a,result)
        if title is None or difficulty is None:return False
        title_score=float(cv2.matchTemplate(title,self.initial_title,cv2.TM_CCOEFF_NORMED)[0,0])
        diff_error=float(np.abs(difficulty.astype('float32')-self.initial_difficulty.astype('float32')).mean())
        return title_score>.82 and diff_error<28

    def stable_panel(self,frame):
        return cv2.cvtColor(self.canvas(frame)[278:477,675:1169],cv2.COLOR_RGB2GRAY)

    def result(self,frame):
        if not self.hit(frame,'detail') or not self.hit(frame,'again') or not self.hit(frame,'practice_notice'):return None
        canvas=self.canvas(frame)
        gray=cv2.cvtColor(canvas,cv2.COLOR_RGB2GRAY)
        boxes={'perfect':(846,280,930,314),'great':(846,320,930,354),
               'good':(846,360,930,394),'bad':(846,400,930,434),'miss':(846,440,930,474)}
        counts={}
        template=self.templates['zero']
        def four_zero_shape(value):
            mask=(value<235).astype('uint8')
            total,labels,stats,_=cv2.connectedComponentsWithStats(mask)
            digits=[index for index in range(1,total) if stats[index,cv2.CC_STAT_HEIGHT]>=10 and stats[index,cv2.CC_STAT_WIDTH]>=6 and stats[index,cv2.CC_STAT_AREA]>=40]
            if len(digits)!=4:return None
            clean=np.isin(labels,digits).astype('uint8')*255
            ys,xs=np.where(clean)
            return cv2.resize(clean[ys.min():ys.max()+1,xs.min():xs.max()+1],(96,32),interpolation=cv2.INTER_AREA)
        reference=four_zero_shape(template)
        def read(box):
            value=self.numbers.number(canvas,box)
            x,y,X,Y=box;crop=gray[y:Y,x:X]
            zero=False
            actual=four_zero_shape(crop)
            if reference is not None and actual is not None:
                score=float(cv2.matchTemplate(actual,reference,cv2.TM_CCOEFF_NORMED)[0,0])
                error=float(np.abs(actual.astype('float32')-reference.astype('float32')).mean())
                zero=bool(np.isfinite(score) and score>=.97 and error<=8)
                if crop.shape[0]>=template.shape[0] and crop.shape[1]>=template.shape[1]:
                    _,raw_score,_,point=cv2.minMaxLoc(cv2.matchTemplate(crop,template,cv2.TM_CCOEFF_NORMED))
                    px,py=point;h,w=template.shape
                    raw_error=float(np.abs(crop[py:py+h,px:px+w].astype('float32')-template.astype('float32')).mean())
                    zero=zero or bool(np.isfinite(raw_score) and raw_score>=.985 and raw_error<=8)
            # A complete visible 0000 glyph is explicit evidence; unreadable
            # fields remain None and are never silently converted to zero.
            if zero:return 0 if value in (None,0) else None
            if value==0 and not zero:return None
            return value
        for key,box in boxes.items():counts[key]=read(box)
        combo=read((1026,389,1116,423))
        ap=bool(self.hit(frame,'ap'))
        if ap and all(counts[key]==0 for key in ('great','good','bad','miss')):
            return {'ap':True,'counts':counts,'max_combo':combo}
        if not ap and any(counts[key] is not None and counts[key]>0 for key in ('great','good','bad','miss')):
            return {'ap':False,'counts':counts,'max_combo':combo}
        return None


def run_streak(device,book,vision,game,options,stop,log,offset,goal,output_dir,on_result):
    """Return summary dict; on_result(dict) once per counted result.

    Payload: status='result', round, ap, streak, goal, path, counts.
    Unknown screens/focus loss raise without inventing a result. User stop returns
    status='stopped'. A goal-complete run leaves the result detail screen visible.
    """
    if isinstance(goal,bool) or int(goal)!=goal or goal<1:raise ValueError('连续AP目标必须是正整数')
    if options.region!='cn' or device.phone or options.mode!=MODES[0]:
        raise ValueError('连续AP仅适用于国服MuMu单人排练')
    if options.profile!='AP' or options.jitter:
        raise ValueError('连续AP要求AP判定和零随机偏移')
    options.validate()
    output=Path(output_dir);output.mkdir(parents=True,exist_ok=True)
    reader=PracticeReader(vision)
    streak=round_number=0
    summary={'status':'running','rounds':0,'streak':0,'goal':int(goal),'results':[]}

    def check():
        if stop.is_set():raise Cancelled()
        if game.current_foreground()!=game.package:raise RuntimeError('游戏失去前台，连续排练已停止')

    settlement_context=False
    def frame():
        check();current=device.frame()
        if settlement_context:
            from settlement_popups import drain_settlement_popups
            def capture_popup():
                return device.frame()
            check_popup=check
            def popup_click(point):
                x,y=vision._to_screen(point[0]/1280,point[1]/720)
                device.tap(x,y)
            current=drain_settlement_popups(current,capture=capture_popup,wait=wait,
                check=check_popup,normalize=lambda image:vision._prepare(image) if callable(getattr(vision,"_prepare",None)) else image,
                click=popup_click,log=log,error=RuntimeError)
        return current

    def wait(seconds):
        if stop.wait(seconds):raise Cancelled()

    def click(hit):
        if not hit:raise RuntimeError('未核实排练按钮，已停止')
        check();device.tap(hit[1],hit[2]);wait(max(.15,options.settle))

    def wait_prepared(timeout=30):
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            current=frame()
            if reader.prepared_target(current,book,options):return current
            wait(.2)
        raise RuntimeError('未确认排练准备页及目标曲目/难度；请先准备并明确确认后再开始')

    try:
        prepared=wait_prepared(3)
        reader.bind_target(prepared)
        while streak<int(goal):
            round_number+=1
            # Recheck the exact visible start control before every round.
            check()
            if not reader.same_target(prepared):raise RuntimeError('排练准备页的曲名或难度已改变，已停止')
            click(reader.hit(prepared,'start'))
            run_options=replace(options,count=1,auto_restart=False)
            Runner(device,book,vision,game,run_options,stop,log,offset).run()
            settlement_context=True
            deadline=time.monotonic()+60
            stable=None;stable_hits=0;clicked_overview=False;stable_since=None;previous_panel=None
            current=None;result=None
            while time.monotonic()<deadline:
                current=frame();observed=reader.result(current)
                if observed is not None:
                    if not reader.same_target(current,True):raise RuntimeError('结算曲名或难度与首轮目标不符，已停止')
                    signature=observed['ap'];panel=reader.stable_panel(current)
                    unchanged=previous_panel is not None and float(np.abs(panel.astype('float32')-previous_panel.astype('float32')).mean())<1.2
                    if signature==stable and unchanged:
                        stable_hits+=1
                    else:
                        stable_hits=1;stable_since=time.monotonic()
                    stable=signature;previous_panel=panel
                    if stable_hits>=3 and time.monotonic()-stable_since>=.75:result=observed;break
                else:
                    stable=None;stable_hits=0;stable_since=None;previous_panel=None
                    # Only known overview's next control is clicked, once.
                    next_hit=reader.hit(current,'next')
                    if next_hit and not clicked_overview and reader.same_target(current,True):
                        click(next_hit);clicked_overview=True
                wait(.25)
            if result is None:raise RuntimeError('结算画面未知或未稳定，未计数并停止')
            # A reward may arrive after the stable result frames. Clear it and
            # re-prove the same result before saving or claiming this round.
            current=frame()
            if reader.result(current)!=result or not reader.same_target(current,True):
                raise RuntimeError('计数前结算或目标已改变，未计数并停止')
            destination=output/('round_%04d_%d.png'%(round_number,time.time_ns()))
            Image.fromarray(np.asarray(current)).save(destination)
            streak=streak+1 if result['ap'] else 0
            payload={'status':'result','round':round_number,'ap':result['ap'],'streak':streak,
                     'goal':int(goal),'path':str(destination.resolve()),'counts':result['counts'],
                     'max_combo':result.get('max_combo')}
            destination.with_suffix('.json').write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding='utf-8')
            summary.update(rounds=round_number,streak=streak)
            summary['results'].append(payload)
            if on_result:on_result(dict(payload))
            log('第%d轮 %s，连续AP %d/%d'%(round_number,'ALL PERFECT' if result['ap'] else '非AP',streak,goal))
            if not result['ap']:
                summary['status']='needs_fix'
                summary['reason']='出现非 AP，修正后重新开始验收'
                return summary
            if streak>=int(goal):break
            # The result has already been counted. It is never reconsidered;
            # return via the verified practice-only retry control then require
            # a fresh prepared page/start before entering another play cycle.
            current=frame()
            if reader.result(current)!=result or not reader.same_target(current,True):
                raise RuntimeError('再次排练前结算或目标已改变，已停止')
            click(reader.hit(current,'again'))
            prepared=wait_prepared()
            settlement_context=False
        summary['status']='complete'
        return summary
    except Cancelled:
        summary['status']='stopped'
        return summary
    except Exception as exc:
        summary['status']='error'
        summary['error']=str(exc)
        raise
    finally:
        device.release()
        (output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
