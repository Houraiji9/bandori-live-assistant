"""Bounded cooperative result navigation; no device access or inferred scores.

The public online_live settlement flow supplies the ROI/context pattern. This
reader deliberately requires explicit cooperative/group wording for recovery.
Unknown rewards and dialogs are kept for inspection, never generically accepted.
"""
import hashlib
import json
import re
from pathlib import Path
import cv2
import numpy as np
from PIL import Image


def _text(value):return re.sub(r'[^\w\u3040-\u30ff\u4e00-\u9fff]','',value).casefold()


class CoopResultReader:
    def __init__(self,vision,mode='协力'):
        self.vision=vision;self.mode=mode;self.cache={};self.last=None;self.stable=0
        self.templates={}
        for p in (Path(__file__).parent/'presets/cn/coop_results').glob('*.png'):
            with Image.open(p) as im:rgb=np.asarray(im.convert('RGB')).copy()
            self.templates[p.stem]=(rgb,json.loads(p.with_suffix('.json').read_text(encoding='utf8'))['roi'])
        self.rank_lettering=None
        # White MULTI SCORE RANK lettering survives changes in hue and shine.
        # Keep its shape and location without using the animated colored rim.
        if 'group-rank' in self.templates:
            ribbon,(left,top,right,bottom)=self.templates['group-rank']
            lettering=ribbon[:18,10:-10].min(axis=2)
            self.rank_lettering=(lettering,(left+10,top,right-10,bottom-ribbon.shape[0]+18))

    def _has_rank_text(self,a):
        if self.rank_lettering is None:return False
        text,(x,y,X,Y)=self.rank_lettering
        brightness=a[y:Y,x:X].min(axis=2)
        correlation=cv2.matchTemplate(brightness,text,cv2.TM_CCOEFF_NORMED)
        return cv2.minMaxLoc(correlation)[1] >= .87

    def _match(self,a,name):
        if name not in self.templates:return None
        ref,box=self.templates[name];x,y,X,Y=box;crop=a[y:Y,x:X]
        score,_,point,_=cv2.minMaxLoc(cv2.matchTemplate(crop,ref,cv2.TM_SQDIFF_NORMED))
        if score>.018:return None
        px,py=point;h,w=ref.shape[:2]
        if np.abs(crop[py:py+h,px:px+w].astype('float32')-ref).mean()>12:return None
        sx,sy=self.vision._to_screen((x+px+w/2)/1280,(y+py+h/2)/720)
        return (name,sx,sy,1.-score)

    @staticmethod
    def _has_central_white_panel(a):
        roi=a[170:570,240:1060];white=(roi.min(axis=2)>230).astype('uint8')
        _,_,stats,_=cv2.connectedComponentsWithStats(white,8)
        if any(w>280 and h>110 and area/(w*h)>.8 for x,y,w,h,area in stats[1:]):return True
        return float(cv2.boxFilter(white.astype('float32'),-1,(240,100)).max())>.96

    def group_result(self,a):
        def all_markers(*names):return all(self._match(a,name) for name in names)
        def page(kind,button='next',confirmed=False):
            hit=self._match(a,button)
            if hit:hit=('确定' if button=='event-confirm' else '下一步',*hit[1:])
            return dict(kind=kind,startup_safe=True,confirmed=confirmed,hit=hit,
                        signature=('captured_coop_'+kind,()))
        if all_markers('repeat-title','repeat-body','repeat-no','repeat-yes','repeat-mask'):
            hit=self._match(a,'repeat-yes') if self.mode=='车队' else None
            if hit:hit=('是',*hit[1:])
            return dict(kind='convoy_repeat',startup_safe=self.mode=='车队',
                        confirmed=False,hit=hit,requires_convoy=True,
                        signature=('captured_same_private_room_confirmation',()))
        if all_markers('personal-labels','personal-members','personal-rank'):
            return page('personal',confirmed=True)
        if all_markers('exp-level','exp-member','exp-character','exp-band','exp-rank'):
            return page('experience')
        if all_markers('event-basic','event-score','event-gain','event-rank'):
            return page('event','event-confirm')
        if (all_markers('group-total','reward-label')
                and not self._has_central_white_panel(a)
                and not any(self._match(a,m) for m in ('event-basic','event-score','event-gain'))):
            reward=page('reward')
            if self._match(a,'group-rank') or self._has_rank_text(a):
                # A shining SS ribbon can also match event-rank. Require Next for that variant.
                if reward['hit'] or not self._match(a,'event-rank'):
                    return reward
                return None
        if not all(self._match(a,name) for name in ('group-total','badge-1')):return None
        # The stage has no central white dialog panel in the captured layout.
        if self._has_central_white_panel(a):return None
        if not self._match(a,'group-rank') or not self._match(a,'badge-2'):
            return dict(kind='group_animation',startup_safe=False,confirmed=False,
                        hit=None,signature=('captured_multi_score_animation',()))
        hit=self._match(a,'next')
        if hit:hit=('下一步',*hit[1:])
        return dict(kind='group',startup_safe=True,confirmed=True,
                    hit=hit,signature=('captured_multi_score_result',()))

    def quick(self,image):
        if not isinstance(image,Image.Image):return False
        a=self.vision._prepare(image)
        return a.shape[:2]==(720,1280) and self.group_result(a) is not None

    def _read(self,a,box):
        x,y,X,Y=box;crop=a[y:Y,x:X]
        key=(box,hashlib.blake2b(crop.tobytes(),digest_size=16).digest())
        if key in self.cache:return self.cache[key]
        l,t,r,b=getattr(self.vision,'content_box',(0,0,1,1))
        rows=[]
        for text,px,py,score in self.vision._run_ocr(crop):
            if score<.93:continue
            # _run_ocr returns normalized coordinates through content calibration.
            px=(px-l)/(r-l);py=(py-t)/(b-t)
            sx,sy=self.vision._to_screen((x+px*(X-x))/a.shape[1],(y+py*(Y-y))/a.shape[0])
            rows.append((str(text),sx,sy,float(score)))
        if len(self.cache)>24:self.cache.clear()
        self.cache[key]=rows;return rows

    @staticmethod
    def classify(header,body,footer,in_result=False):
        title=''.join(_text(row[0]) for row in header)
        words={_text(row[0]) for row in body}
        cooperative=('协力' in title or '協力' in title)
        group=any(word in title for word in ('团体结果','团队结果','团体演出结果','团队演出结果','協力ライブ結果'))
        personal=any(word in title for word in ('个人演出结果','个人结果','个人成绩'))
        result_word=any(word in title for word in ('结果','成绩','結算','结算','リザルト'))
        labels={'great','good','bad','miss'}<=words
        explicit=bool(group or cooperative and result_word)
        if not explicit and not (in_result and (personal or result_word or labels)):
            return None
        # Only a unique exact footer in this established result context can act.
        allowed={'下一步','确定','确认','关闭','返回房间','次へ','戻る'}
        actions=[row for row in footer if _text(row[0]) in allowed and .72<row[1]<.99 and .81<row[2]<.99]
        hit=actions[0] if len(actions)==1 else None
        stable_words=tuple(sorted(word for word in words if not any(c.isdigit() for c in word)))
        return dict(kind='group' if group else 'personal',startup_safe=explicit,
                    confirmed=bool(group or labels),hit=hit,
                    signature=(title,stable_words))

    def read(self,image,in_result=False,*,allow_ocr=True):
        def unknown():
            self.last=None;self.stable=0;return None
        if not isinstance(image,Image.Image) or not callable(getattr(self.vision,'_run_ocr',None)):return unknown()
        a=self.vision._prepare(image)
        if a.shape[:2]!=(720,1280):return unknown()
        group=self.group_result(a)
        if group is not None:return self._finish(group,a)
        if not allow_ocr:return unknown()
        # Most live/selection pages have colorful cards here. Avoid running
        # recognition on them merely to search for a possible result.
        top=a[0:140,100:1150]
        if not in_result and (cv2.cvtColor(top,cv2.COLOR_RGB2HSV)[:,:,1]<55).mean()<.60:return unknown()
        header=self._read(a,(80,0,1180,160))
        title=''.join(_text(row[0]) for row in header)
        if not in_result and not any(word in title for word in ('协力','協力','团体','团队')):return unknown()
        body=self._read(a,(620,230,1200,535))
        # A visible interruption/reward is not an automatic result footer.
        content=''.join(_text(row[0]) for row in body)
        if any(word in content for word in ('是否','购买','消耗','通信','连接失败','等级提升','获得奖励')):return unknown()
        footer=self._read(a,(920,590,1270,715))
        result=self.classify(header,body,footer,in_result)
        return self._finish(result,a)

    def _finish(self,result,a):
        if result is None:self.last=None;self.stable=0;return None
        hit=result['hit']
        observation=(result['signature'],None if hit is None else (hit[0],round(hit[1],2),round(hit[2],2)))
        self.stable=self.stable+1 if observation==self.last else 1;self.last=observation
        if hit is not None:
            l,t,r,b=getattr(self.vision,'content_box',(0,0,1,1))
            x=round((hit[1]-l)/(r-l)*1280);y=round((hit[2]-t)/(b-t)*720)
            patch=a[max(0,y-15):min(720,y+15),max(0,x-60):min(1280,x+60)]
            hsv=cv2.cvtColor(patch,cv2.COLOR_RGB2HSV)
            bright=float((hsv[:,:,2]>215).mean())>.60
            if self.stable<2 or not bright:result['hit']=None
        return result
