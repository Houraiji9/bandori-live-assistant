"""Bounded background recording; original settlement clicks never wait for OCR."""
import queue
import re
import threading
import time
from pathlib import Path
from PIL import Image
import cv2
import numpy as np
from challenge_streak import ChallengeObserver, _json
from coop_results import CoopResultReader


class CoopRecords:
    def __init__(self,directory,vision,metadata,publish,log):
        self.directory=Path(directory)
        self.metadata,self.publish,self.log=metadata,publish,log
        self.reader=CoopResultReader(vision)
        self.numbers=ChallengeObserver(vision)
        self.zeros = [self._zero_shape(cv2.cvtColor(self.reader.templates[key][0], cv2.COLOR_RGB2GRAY))
                      for key in ('personal-zero', 'personal-zero-bad')]
        self.frames=queue.Queue(maxsize=2)
        self.lock=threading.RLock()
        self.current=None
        self.thread=threading.Thread(target=self._work,name='coop-result-writer',daemon=True)
        self.thread.start()

    def begin(self,sid,diff,number):
        self.frames.join()
        with self.lock:
            self.current=dict(self.metadata(sid,diff),round=number,created_at=time.time(),
                ap=None,counts={},result_verified=False,status='awaiting_result',
                note='已完成触控，等待个人成绩；未读取的判定不填零')
            self._save()

    def before_play(self):
        self.frames.join()
        with self.lock:self.current=None

    def confirmed(self):
        with self.lock:
            if self.current is not None:
                self.current['settled']=True
                if not self.current.get('result_verified'):
                    self.current.update(status='unread',note='已确认本局结算，个人判定尚未读到')
                self._save()

    def observe(self,frame):
        if self.current is None or self.current.get('result_verified'):return
        try:self.frames.put_nowait((self.current,frame))
        except queue.Full:pass

    def _save(self):
        _json(self.directory/('round-%04d-result.json'%self.current['round']),self.current)
        self.publish(dict(self.current))

    def read_personal(self,image):
        a=self.reader.vision._prepare(image)
        # The animated rank ribbon changes with S/SS and is not score identity.
        # This observer runs only after our chart; require labels + member footer.
        if not all(self.reader._match(a,key) for key in ('personal-labels','personal-members')):return None
        boxes={key:(831,y,910,y+34) for key,y in zip(('perfect','great','good','bad','miss'),(311,351,391,431,471))}
        counts={key:self.numbers.number(a,box) for key,box in boxes.items()}
        for key,(x,y,X,Y) in boxes.items():
            if counts[key] not in (None,0):continue
            gray = cv2.cvtColor(a[y:Y,x:X], cv2.COLOR_RGB2GRAY)
            evidence = self.numbers._number_evidence.get(boxes[key], {})
            counts[key] = 0 if self._confirmed_zero(gray, evidence) else None
        return a,counts,self.numbers.number(a,(1003,419,1087,452))

    def _confirmed_zero(self, gray, evidence):
        readable = evidence.get('readable', set())
        exact = evidence.get('zero_support', False)
        if readable - {0} or (not exact and 0 not in readable):
            return False
        shape = self._zero_shape(gray)
        if shape is None:
            return False
        four_zeros = self._four_zero_glyphs(gray)
        if exact and four_zeros:
            return True
        # When OCR drops faint leading zeros, require both the four individual
        # glyphs and a close match to a captured four-zero field.
        if not exact and not four_zeros:
            return False
        return any(ref is not None
                   and cv2.matchTemplate(shape, ref, cv2.TM_CCOEFF_NORMED)[0, 0] >= .97
                   and cv2.absdiff(shape, ref).mean() <= 8 for ref in self.zeros)

    @staticmethod
    def _four_zero_glyphs(gray):
        # Check the four complete centred oval counters independently of OCR.
        total,labels,stats,_=cv2.connectedComponentsWithStats((gray<235).astype('uint8'))
        digits=[i for i in range(1,total) if stats[i,cv2.CC_STAT_HEIGHT]>=10 and stats[i,cv2.CC_STAT_WIDTH]>=6 and stats[i,cv2.CC_STAT_AREA]>=40]
        if len(digits)!=4:return False
        for i in digits:
            x,y,w,h,_=stats[i]
            mask=(labels[y:y+h,x:x+w]==i).astype('uint8')*255
            contours,hierarchy=cv2.findContours(mask,cv2.RETR_CCOMP,cv2.CHAIN_APPROX_SIMPLE)
            holes=[c for c,node in zip(contours,hierarchy[0]) if node[3]>=0]
            if len(holes)!=1:return False
            X,Y,W,H=cv2.boundingRect(holes[0])
            if not (.35<=w/h<=.9 and H/h>=.45 and W/w>=.2
                    and abs((X+W/2)/w-.5)<.13 and abs((Y+H/2)/h-.5)<.13):return False
        return True

    @staticmethod
    def _zero_shape(gray):
        total,labels,stats,_=cv2.connectedComponentsWithStats((gray<235).astype('uint8'))
        digits=[i for i in range(1,total) if stats[i,cv2.CC_STAT_HEIGHT]>=10 and stats[i,cv2.CC_STAT_WIDTH]>=6 and stats[i,cv2.CC_STAT_AREA]>=40]
        if len(digits)!=4:return None
        clean=np.isin(labels,digits).astype('uint8')*255
        ys,xs=np.where(clean)
        return cv2.resize(clean[ys.min():ys.max()+1,xs.min():xs.max()+1],(96,32),interpolation=cv2.INTER_AREA)

    def _work(self):
        while True:
            job=self.frames.get()
            try:
                if job is None:return
                target,image=job
                result=self.read_personal(image)
                if result is None:continue
                a,counts,combo=result
                with self.lock:
                    if target is not self.current or target.get('result_verified'):continue
                    values=list(counts.values())
                    total=sum(values) if all(type(v) is int and v>=0 for v in values) else 0
                    expected=target.get('notes')
                    valid=total>0 and (expected is None or total==expected) and type(combo) is int and 0<=combo<=total
                    path=self.directory/('round-%04d-result.png'%target['round'])
                    Image.fromarray(a).save(path)
                    target.update(path=str(path.resolve()),counts=counts,max_combo=combo,
                        ap=(counts['perfect']==total and combo==total) if valid else None,
                        result_verified=valid,status='complete' if valid else 'unread',
                        note='' if valid else '个人成绩已截图，部分数字未可靠识别，请查看截图')
                    self._save()
            except Exception as exc:self.log('协力成绩保存失败 · '+str(exc))
            finally:self.frames.task_done()

    def close(self):
        self.frames.put(None)
        self.frames.join()
        self.thread.join()


def legacy_rounds(directory,meta):
    """Restore only log-proven rounds and actual played IDs, never judgments."""
    if meta.get('mode') not in ('coop','convoy'):return []
    try:lines=(Path(directory)/'run.log').read_text(encoding='utf-8').splitlines()
    except OSError:return []
    sid=None;result=[]
    for line in lines:
        song=re.search(r'正在演奏\s*·\s*#(\d+)',line)
        if song:sid=int(song[1])
        done=re.search(r'(?:确认结算|协力结算|车队结算)\s*·\s*已完成\s*(\d+)\s*首',line)
        if done:
            result.append(dict(round=int(done[1]),song=sid,difficulty=meta.get('difficulty',''),
                title='#%s'%sid if sid is not None else '曲名未记录',time=line[:8],
                ap=None,counts={},result_verified=False,status='unread',
                note='从旧版日志恢复的已完成演出；当时未保存判定和截图'))
            sid=None
    return result
