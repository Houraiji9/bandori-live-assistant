"""JP challenge observer: semantic OCR gates, never CN page-template approval.

1280x720 only. Public Japanese labels are allowlisted, never fuzzy matched.
No balance OCR/automatic recovery; low-confidence or unknown layouts stop.
Live Japanese screenshots have not yet been validated on a device.
"""
import re
import cv2
import numpy as np
from PIL import ImageDraw
from challenge_activity import CPActivityObserver, _normal
from challenge_streak import ChallengeError


class JPActivityObserver(CPActivityObserver):
    LABELS = {
        'confirm': ('決定', '確認', 'OK'),
        'selection': ('決定', 'バンド選択'),
        'final': ('ライブ開始',),
        'next': ('次へ',),
        'retry': ('もう一度', '楽曲選択へ'),
    }

    def __init__(self, vision, book, song, difficulty, cost):
        super().__init__(vision, book, song, difficulty, cost)
        self.known = None  # CN-specific song/result crops never approve JP.
        from judgment_count import judgment_count
        self.expected_notes = judgment_count(book, song, difficulty)

    def tokens(self, image):
        self.base.rgb(image)
        # Do not pass the account/CP balance HUD to OCR. The tier dialog's
        # upper balance is masked as well; only its choice rows are examined.
        picture = image.copy()
        draw = ImageDraw.Draw(picture)
        draw.rectangle((1000, 0, 1279, 180), fill='black')
        draw.rectangle((680, 100, 1000, 180), fill='black')
        return [(str(t),float(x)*1280,float(y)*720,float(c))
                for t,x,y,c in self.vision.texts(picture) if c >= .95]

    def hits(self, image, labels, box):
        x,y,X,Y=box
        wanted={_normal(value) for value in labels}
        return [(t,a,b,c) for t,a,b,c in self.tokens(image)
                if _normal(t) in wanted and x<a<X and y<b<Y]

    def control(self, image, key):
        hits=self.hits(image,self.LABELS[key],(450,560,1260,710))
        # A generic OK elsewhere cannot authorize a lower-right control.
        if len(hits)!=1:raise ChallengeError('日服活动按钮缺失或有歧义，未点击：'+key)
        return hits[0][1:3]

    def has(self, image, labels, box):
        return bool(self.hits(image,labels,box))

    def kind(self, image):
        self.base.rgb(image)
        top=(20,10,1000,125)
        cost=self.has(image,('チャレンジP消費設定','チャレンジP消費選択','消費チャレンジP設定'),top)
        if cost and self.has(image,self.LABELS['confirm'],(450,560,1260,710)):return 'cost'
        challenge=self.has(image,('チャレンジライブ',),top)
        if challenge and self.has(image,('ライブ準備','バンド確認','バンド編成'),(20,10,1000,180)) and self.has(image,self.LABELS['final'],(450,560,1260,710)):return 'final'
        if challenge and self.has(image,('楽曲選択',),top) and self.has(image,self.LABELS['selection'],(450,560,1260,710)):return 'selection'
        judgments=all(self.has(image,(label,),(20,140,1230,610)) for label in ('PERFECT','GREAT','GOOD','BAD','MISS'))
        result_header=self.has(image,('リザルト','ライブ結果','LIVERESULT','LIVERESULTS','RESULT'),top)
        if result_header and judgments and self.has(image,self.LABELS['next'],(450,560,1260,710)):return 'result'
        if self.has(image,('ライブ報酬','獲得報酬'),top) and self.has(image,self.LABELS['next'],(450,560,1260,710)):return 'overview'
        if result_header and self.has(image,('獲得EXP','ランクEXP','メンバーEXP'),(20,150,1200,560)) and self.has(image,self.LABELS['next'],(450,560,1260,710)):return 'exp'
        if result_header and self.has(image,('獲得イベントP','イベントP','イベントポイント'),(20,150,1200,560)) and self.has(image,self.LABELS['retry'],(450,560,1260,710)):return 'points'
        return 'unknown'

    def identity(self, image, page):
        if page=='selection':
            method=getattr(self.vision,'recognize_selected_chart',None)
            if not callable(method):return False
            picture=image.copy();ImageDraw.Draw(picture).rectangle((1000,0,1279,180),fill='black')
            value=method(picture,self.book,region='jp')
            return bool(value and value.get('mode')=='challenge' and
                        (value.get('song_id'),value.get('difficulty'),value.get('level'))==(self.song,self.diff,self.level))
        if page=='cost':return super().identity(image,page)
        if page not in ('final','result','overview','exp','points'):return False
        # The selected song and difficulty must remain visible on every
        # result/return page. Do not carry old identity across missing text.
        tokens=self.tokens(image)
        song={_normal(t) for t,x,y,c in tokens if 100<x<1000 and (y<130 if page!='final' else 430<y<620)} & self.titles
        diff={_normal(t) for t,x,y,c in tokens if 60<x<1100 and (y<130 if page!='final' else 430<y<620) and _normal(t) in ('easy','normal','hard','expert','special')}
        if not song or diff!={self.diff}:return False
        if page=='final':
            levels={int(match.group(1)) for t,x,y,c in tokens if 60<x<1000 and 430<y<625
                    for match in [re.fullmatch(r'(?:lv)?([0-9]{1,2})',_normal(t))] if match}
            return levels=={self.level}
        return True

    def tiers(self, image):
        if self.kind(image)!='cost':return None
        # The displayed tier values are read only inside choice rows. No
        # account balance is inspected. A single coloured radio proves which
        # displayed row is selected; no default CP value is inferred.
        a=np.asarray(image.convert('RGB'));values=[];selected=[];rows={};centers={}
        entries=sorted([(int(t.strip()),y) for t,x,y,c in self.tokens(image)
                        if re.fullmatch(r'[0-9]{1,6}',t.strip()) and 460<x<590 and 180<y<525],key=lambda v:v[1])
        if not 2<=len(entries)<=5:return None
        if any(entries[i+1][1]-entries[i][1]<35 for i in range(len(entries)-1)):return None
        for row,(value,y) in enumerate(entries):
            if value<=0:return None
            values.append(value);rows[value]=row;centers[value]=y
            hsv=cv2.cvtColor(a[round(y)-15:round(y)+16,862:891],cv2.COLOR_RGB2HSV)
            if ((hsv[:,:,0]>155)&(hsv[:,:,1]>100)&(hsv[:,:,2]>130)).mean()>.2:selected.append(value)
        if len(set(values))!=len(values) or values!=sorted(values) or len(selected)!=1:return None
        self._tier_centers=centers
        return {'values':values,'selected':selected[0],'rows':rows}

    def final_cost(self, image):
        if self.kind(image)!='final':return None
        # Require an adjacent explicit consumption label, never arbitrary
        # digits on a preparation screen or the top-right CP balance.
        tokens=self.tokens(image)
        labels=[(x,y) for t,x,y,c in tokens
                if _normal(t) in {_normal(v) for v in ('消費チャレンジP','消費CP','消費P')}
                and 800<x<1220 and 450<y<610]
        if len(labels)!=1:return None
        x,y=labels[0]
        values=[int(t.strip()) for t,a,b,c in tokens
                if re.fullmatch(r'[0-9]{1,6}',t.strip())
                and 10<a-x<260 and abs(b-y)<18 and a<1260 and 450<b<610]
        return values[0] if len(values)==1 and values[0]>0 else None

    def result(self, image):
        if self.kind(image)!='result' or not self.identity(image,'result'):return None
        tokens=self.tokens(image);counts={}
        for label in ('perfect','great','good','bad','miss'):
            hits=[(x,y) for t,x,y,c in tokens if _normal(t)==label and 20<x<1100 and 140<y<610]
            if len(hits)!=1:return None
            x,y=hits[0]
            # Read the count to the right of its actual label, not a CN ROI.
            readings=[int(t.strip()) for t,a,b,c in tokens if re.fullmatch(r'[0-9]{1,6}',t.strip()) and 15<a-x<400 and abs(b-y)<17]
            if len(readings)!=1:return None
            counts[label]=readings[0]
        combo_labels=[(x,y) for t,x,y,c in tokens if _normal(t)=='maxcombo' and 100<y<620]
        if len(combo_labels)!=1:return None
        x,y=combo_labels[0]
        combos=[int(t.strip()) for t,a,b,c in tokens if re.fullmatch(r'[0-9]{1,6}',t.strip()) and 15<a-x<400 and abs(b-y)<17]
        if len(combos)!=1:return None
        combo=combos[0];total=sum(counts.values())
        if total<=0 or not 0<=combo<=total:return None
        if self.expected_notes is None:return dict(counts=counts,max_combo=combo,ap=None,notes=None,result_verified=False,observed_total=total)
        if total!=self.expected_notes:return None
        return dict(counts=counts,max_combo=combo,ap=counts['perfect']==total and combo==total,notes=total)

    def point(self, image, page, x, y):
        if page=='cost' and x==876 and y in tuple(213+73*row for row in range(5)):
            tiers=self.tiers(image)
            if tiers is None or self.cost not in tiers['rows']:raise ChallengeError('日服消耗档位未识别，未点击')
            return 876,self._tier_centers[self.cost]
        key={'selection':'selection','cost':'confirm','final':'final','overview':'next','result':'next','exp':'next','points':'retry'}.get(page)
        if key is None:raise ChallengeError('未知日服活动页面，未点击')
        return self.control(image,key)
