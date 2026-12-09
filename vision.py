"""Conservative screenshot recognition using readable resources and user crops.
Coordinates returned to callers always refer to the original screenshot.
"""
import base64
import hashlib
import json
import os
import re
import tempfile
from time import monotonic
from pathlib import Path
import cv2
import numpy as np
from PIL import Image, __version__ as pillow_version
from coop_line_recognition import contains_kana, normalize_catalog_title, normalize_kana_title

from runtime_paths import RESOURCE_ROOT
DEFAULT_BASE = RESOURCE_ROOT
_JACKET_CACHE_VERSION = f'1:{pillow_version}:{cv2.__version__}'
_JACKET_SHAPE = (32, 32, 3)
_JACKET_REFRESH_SECONDS = 3
BUTTON_ALIASES = {
    'ok': ['确定','确认','OK','決定'],
    '确定': ['确定','決定'], '确认': ['确认','確認'],
    '下一步': ['下一步','次へ'], '组曲下一步':['下一步','次へ'],
    '关闭':['关闭','閉じる'], '取消':['取消','キャンセル'],
    '再次演出':['再次演出','もう一度'],
    '开始演出':['开始演出','演出开始','ライブ開始'],
    '演出开始':['演出开始','ライブ開始'],
    '准备完毕':['准备完毕','準備完了'],
    '歌曲选择':['歌曲选择','楽曲選択'], '筛选':['筛选','絞り込み'],
    '随机选曲':['随机选曲','ランダム'],
    'ROOM':['ROOM'], '房间':['房间','ルーム'],
    '开房':['创建房间','建立房间','ルーム作成'],
    '创建房间':['创建房间','ルーム作成'],
    '加入房间':['加入房间','ルームに参加'],
    '私人房间':['私人房间','プライベートルーム'],
    '公开房间':['公开房间','フリールーム'],
    '协力演出':['协力演出','協力ライブ'],
    '自由演出':['自由演出','フリーライブ'],
    '演出':['演出','ライブ'], '结果':['结果','リザルト'],
    '返回':['返回','戻る'], '菜单':['菜单','メニュー'],
}


def _rgb(image):
    if isinstance(image,(str,Path)):
        with Image.open(image) as im:return np.asarray(im.convert('RGB')).copy()
    if isinstance(image,Image.Image):return np.asarray(image.convert('RGB'))
    a=np.asarray(image)
    if a.ndim==2:return cv2.cvtColor(a.astype('uint8'),cv2.COLOR_GRAY2RGB)
    if a.ndim!=3 or a.shape[2] not in (3,4):raise ValueError('Expected RGB image')
    return a[:,:,:3].astype('uint8')


def _gray(image):return cv2.cvtColor(_rgb(image),cv2.COLOR_RGB2GRAY)


def _normalize(text):return re.sub(r'[^\w\u3040-\u30ff\u4e00-\u9fff]','',text).casefold()


def _valid_box(box):
    return isinstance(box,(list,tuple)) and len(box)==4 and 0<=box[0]<box[2]<=1 and 0<=box[1]<box[3]<=1


def _jacket_signature(path):
    try:
        stat = path.stat()
        return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]
    except OSError:
        return None


def _read_jacket_cache(path):
    try:
        payload = path.read_bytes()
        checksum, data = payload[:16], payload[16:]
        if checksum != hashlib.blake2b(data, digest_size=16).digest():
            return {}
        version, entries = json.loads(data)
        if version == _JACKET_CACHE_VERSION and isinstance(entries, dict):
            return entries
    except (OSError, ValueError, TypeError):
        pass
    return {}


def _write_jacket_cache(path, entries):
    temporary = None
    try:
        encoded = {key: [signature, base64.b64encode(feature.tobytes()).decode('ascii')]
                   for key, (signature, feature) in entries.items()}
        data = json.dumps((_JACKET_CACHE_VERSION, encoded), separators=(',', ':')).encode('ascii')
        del encoded
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix='.part', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(hashlib.blake2b(data, digest_size=16).digest())
            stream.write(data)
        os.replace(temporary, path)
    except OSError:
        pass  # Recognition also works with a read-only user directory.
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


class Vision:
    def __init__(self,base=DEFAULT_BASE,region='cn',custom=None):
        if region not in ('cn','jp'):raise ValueError('region must be cn or jp')
        self.base,self.region=Path(base),region
        self.custom=Path(custom) if custom else Path(__file__).parent/'templates'
        self.buttons,self.songs,self.button_boxes={},{},{}
        self.jackets,self._titles=[],{}
        self._catalog={}
        self.unreadable=0
        self.content_box=(0.,0.,1.,1.)
        self._load_public_draw_regions()
        self._text_cache_key,self._text_cache_value=None,[]
        self._ocr=None
        self._ocr_initialized=False
        self._coop_recruitment={p.stem:_rgb(p) for p in
            (Path(__file__).parent/'presets'/region/'coop_recruitment').glob('*.png')}
        root=self.base/'templates'/region
        self._load_templates(root/'system',False)
        self._load_templates(root/'music',True)
        self._load_templates(root/'music-ad',True)
        self._load_templates(Path(__file__).parent/'presets'/region/'buttons',False,True)
        self._load_templates(self.custom/'buttons',False,True)
        self._load_templates(self.custom/'songs',True,True)
        self._load_catalog()
        failure=Path(__file__).parent/'presets'/region/'failed'/'live-failed.png'
        self._failed_panel=_gray(failure) if failure.is_file() else None
        # Engine uses mode-specific names for the same verified pause icon.
        for name in ('暂停按钮','协力暂停','组曲暂停'):
            if name not in self.buttons and 'pause' in self.buttons:
                self.buttons[name]=self.buttons['pause']
                if 'pause' in self.button_boxes:self.button_boxes[name]=self.button_boxes['pause']

    def _load_public_draw_regions(self):
        """Read optional original-format regions from this client's user data.

        Values are pixels in prepared content (720 high), never screen pixels.
        No original installation path or original disk snapshot is consulted.
        """
        from runtime_paths import USER_ROOT
        root=USER_ROOT/'识别区域'/self.region
        self._public_draw_regions={}
        self._public_draw_region_errors={}
        for name in ('_ocr_region_manual','_ocr_region','_ocr_region_band'):
            path=root/(name+'.json')
            if not path.is_file():continue
            try:
                value=json.loads(path.read_text(encoding='utf-8-sig'))
                if not isinstance(value,dict):raise ValueError('expected x,y,w,h object')
                rect=tuple(value[key] for key in ('x','y','w','h'))
                if any(type(v) is not int for v in rect) or min(rect[:2])<0 or min(rect[2:])<=0:
                    raise ValueError('expected nonnegative integer origin and positive size')
                self._public_draw_regions[name]=rect
            except (OSError,ValueError,KeyError,TypeError) as error:
                self._public_draw_region_errors[name]=str(error)

    def _public_draw_region(self,names,width,height):
        for name in names:
            rect=self._public_draw_regions.get(name)
            if rect:
                x,y,w,h=rect
                if x+w<=width and y+h<=height:return (x,y,x+w,y+h),name
        return None,None

    def _public_draw_read_band(self,crop):
        """Original-polarity OCR with an explicit empty-result invert fallback."""
        reads=self._run_ocr(crop)
        if not reads:reads=self._run_ocr(255-crop)
        return ' '.join(read[0] for read in reads)

    def cooperative_pause(self,image):
        """Verified CN pause ROI; only normalized 1280x720 content is supported.

        The template is the existing authorized capture, not a decoded original
        distribution asset. Matching follows the verified three-argument call.
        """
        if self.region != 'cn':return None
        a=self._prepare(image)
        if a.shape[:2] != (720,1280):return None
        template=getattr(self,'_cooperative_pause_template',None)
        if template is None:
            template=_gray(Path(__file__).parent/'presets/cn/buttons/暂停.png')
            self._cooperative_pause_template=template
        x,y,w,h=1186,12,92,87
        crop=_gray(a[y:y+h,x:x+w])
        if crop.shape[0]<template.shape[0] or crop.shape[1]<template.shape[1]:return None
        _,score,_,(dx,dy)=cv2.minMaxLoc(cv2.matchTemplate(crop,template,cv2.TM_CCOEFF_NORMED))
        if not np.isfinite(score) or score < .7:return None
        px,py=self._to_screen((x+dx+template.shape[1]/2)/1280,(y+dy+template.shape[0]/2)/720)
        return ('协力暂停',px,py,float(score))

    def play_failed(self,image):
        """Read the title, revival warning and three choices of the game-over dialog."""
        if self._failed_panel is None:return False
        width,height=image.size
        if width<=0 or abs(width/height-16/9)>.04:return False
        # Match independent text and controls in the verified 1280×720 layout.
        for x,y,r,b in ((213,226,387,270),(438,314,841,396),(260,416,1021,486)):
            box=tuple(round(v*s) for v,s in zip((x,y,r,b),(width/1280,height/720)*2))
            crop=image.crop(box).convert('L').resize((r-x,b-y))
            reference=self._failed_panel[y-204:b-204,x-194:r-194]
            if cv2.matchTemplate(np.asarray(crop),reference,cv2.TM_CCOEFF_NORMED)[0,0]<.90:
                return False
        return True

    def _load_templates(self,directory,song,replace=False):
        for p in sorted(directory.glob('*.png')):
            try:
                with p.open('rb') as stream:
                    if stream.read(8)!=b'\x89PNG\r\n\x1a\n':
                        self.unreadable+=1
                        continue
                arr=_gray(p)
            except (OSError,ValueError):
                self.unreadable+=1
                continue
            key=p.stem
            if song:
                m=re.match(r'^(\d+)',key)
                if not m:continue
                key=int(m.group(1))
            target=self.songs if song else self.buttons
            if replace:target[key]=[arr]
            else:target.setdefault(key,[]).append(arr)
            if not song:
                self.button_boxes.pop(key,None)
                try:
                    box=json.loads(p.with_suffix('.json').read_text(encoding='utf-8')).get('box')
                    if _valid_box(box):self.button_boxes[key]=box
                except (OSError,ValueError):pass

    def _load_catalog(self):
        self._coop_preparation_history={}
        self._coop_preparation_cache=None
        try:catalog=json.loads((self.base/'all.5.json').read_text(encoding='utf-8-sig'))
        except (OSError,ValueError):catalog={}
        from runtime_paths import PUBLIC_LIBRARY, USER_ROOT, RESOURCE_ROOT
        if PUBLIC_LIBRARY and self.base == RESOURCE_ROOT:
            try:
                overlay = json.loads((USER_ROOT/'曲库'/'all.5.json').read_text(encoding='utf-8-sig'))
                if isinstance(overlay,dict):catalog.update(overlay)
            except (OSError, ValueError):
                pass
        self._catalog=catalog
        from public_draw_recognition import TitleIndex
        self._public_title_index=TitleIndex(catalog)
        self._public_title_index_catalog=catalog
        self._public_draw_cache=None
        self._coop_titles={}
        self._coop_kana_titles={}
        try:self._bands=json.loads((self.base/'all.1.json').read_text(encoding='utf-8-sig'))
        except (OSError,ValueError):self._bands={}
        mapped={}
        for sid,entry in catalog.items():
            if not str(sid).isdigit() or not isinstance(entry,dict):continue
            for jacket in entry.get('jacketImage',[]):
                if jacket:mapped.setdefault(jacket,set()).add(int(sid))
            for title in entry.get('musicTitle',[]):
                if title and _normalize(title):
                    self._coop_titles.setdefault(normalize_catalog_title(title),set()).add(int(sid))
                    if contains_kana(title):
                        kana=normalize_kana_title(title)
                        if len(kana)>=2:
                            self._coop_kana_titles.setdefault(kana,set()).add(int(sid))
                if title and len(_normalize(title))>=3:
                    self._titles.setdefault(_normalize(title),set()).add(int(sid))
        self._jacket_ids = {name: next(iter(ids)) for name, ids in mapped.items() if len(ids) == 1}
        self._jacket_root = self.base/'assets/star/forassetbundle/startapp/musicjacket'
        cache_key = hashlib.blake2b(os.fsencode(os.path.normcase(os.path.abspath(self._jacket_root))),
                                   digest_size=16).hexdigest()
        self._jacket_cache_path = USER_ROOT/'cache'/'jackets'/f'{cache_key}.bin'
        self._jacket_entries = {}
        self._jacket_sources = None
        self._jacket_retry = False
        self._jacket_refresh_at = 0
        self._refresh_jackets()

    def _refresh_jackets(self):
        now = monotonic()
        if now < self._jacket_refresh_at:
            return
        self._jacket_refresh_at = now + _JACKET_REFRESH_SECONDS
        sources = [(path, _jacket_signature(path)) for path in self._jacket_root.glob('*/*/jacket.png')
                   if path.parent.name in self._jacket_ids]
        if sources == self._jacket_sources and not self._jacket_retry:
            return
        disk = _read_jacket_cache(self._jacket_cache_path) if self._jacket_sources is None else {}
        previous_count = len(self._jacket_entries) + len(disk)
        changed = retry = False
        jackets, entries = [], {}
        for path, signature in sources:
            key = path.relative_to(self._jacket_root).as_posix()
            current = self._jacket_entries.get(key)
            feature = None
            if current is not None and current[0] == signature:
                feature = current[1]
            else:
                cached = disk.pop(key, None)
                if (signature is not None and isinstance(cached, list) and len(cached) == 2
                        and cached[0] == signature and isinstance(cached[1], str)):
                    try:
                        data = base64.b64decode(cached[1], validate=True)
                        feature = np.frombuffer(data, dtype=np.uint8).reshape(_JACKET_SHAPE).copy()
                    except ValueError:
                        pass
            if feature is None:
                try:
                    feature = cv2.resize(_rgb(path), _JACKET_SHAPE[:2])
                except (OSError, ValueError):
                    retry = True
                    continue
                if signature is None:
                    jackets.append((self._jacket_ids[path.parent.name], feature))
                    retry = True
                    continue
                if signature != _jacket_signature(path):
                    retry = True
                    continue
                changed = True
            entries[key] = (signature, feature)
            jackets.append((self._jacket_ids[path.parent.name], feature))
        self.jackets = jackets
        self._jacket_sources = sources
        self._jacket_retry = retry
        if changed or len(entries) != previous_count:
            _write_jacket_cache(self._jacket_cache_path, entries)
        self._jacket_entries = entries

    @property
    def available_buttons(self):return sorted(self.buttons)

    def calibrate_content(self,box=None):
        """Explicit normalized original-screenshot xyxy. None resets full frame.

        Auto detection never changes calibration: caller must inspect/approve the
        returned proposal. Do not calibrate during loading or a mostly black song.
        """
        box=(0.,0.,1.,1.) if box is None else box
        if not _valid_box(box):raise ValueError('Invalid content box')
        self.content_box=tuple(float(v) for v in box)
        self._text_cache_key=None

    @staticmethod
    def detect_content_box(image):
        """Propose symmetric near-black bars around a 16:9 landscape region.

        Returns None for uncertain/asymmetric bars. This cannot infer a game's
        actual viewport from a dark scene and must not silently crop a live frame.
        """
        a=_rgb(image);h,w=a.shape[:2]
        if w<=h:return None
        if abs(w/h-16/9)<.025:return (0.,0.,1.,1.)
        occupied=(a.max(axis=2)>12)
        rows=np.flatnonzero(occupied.mean(axis=1)>.04)
        cols=np.flatnonzero(occupied.mean(axis=0)>.04)
        if not len(rows) or not len(cols):return None
        l,r=int(cols[0]),int(cols[-1])+1;t,b=int(rows[0]),int(rows[-1])+1
        if abs(l-(w-r))>max(3,w*.01) or abs(t-(h-b))>max(3,h*.01):return None
        if (r-l)*(b-t)<w*h*.5 or abs((r-l)/(b-t)-16/9)>.04:return None
        return (l/w,t/h,r/w,b/h)

    def _prepare(self,image):
        a=_rgb(image);h,w=a.shape[:2];l,t,r,b=self.content_box
        crop=a[round(t*h):round(b*h),round(l*w):round(r*w)]
        if not crop.size:raise ValueError('Empty calibrated content')
        # Preserve geometry: standard content height, with variable width for
        # native ultrawide game layouts. Their own templates may be necessary.
        factor=720/crop.shape[0]
        return cv2.resize(crop,(round(crop.shape[1]*factor),720),interpolation=cv2.INTER_AREA)

    def _to_screen(self,x,y):
        l,t,r,b=self.content_box
        return l+x*(r-l),t+y*(b-t)

    def coop_control_still_visible(self, before, live, hit, context):
        """Compare the actionable part of the original frame to the latest video frame."""
        expected_page = {'pick':'vote', 'vote_confirm':'vote', 'difficulty':'difficulty', 'start':'difficulty'}.get(context)
        if expected_page and self.coop_fast_page(before) == expected_page and self.coop_fast_page(live) != expected_page:
            return False
        first, second = self._prepare(before), self._prepare(live)
        if first.shape != second.shape:
            return False
        height, width = first.shape[:2]
        left, top, right, bottom = self.content_box
        x = round(width * (hit[1] - left) / (right - left))
        y = round(height * (hit[2] - top) / (bottom - top))
        boxes = [(x - 44, y - 15, x + 44, y + 15)]
        def reference_box(l,t,r,b):
            return (round(l*width/1280),round(t*height/720),round(r*width/1280),round(b*height/720))

        if context in ('pick', 'vote_confirm'):
            if not self.button(live, ['协力投票界面'], ocr=False):
                return False
            from public_vote_page import OCCLUDED_VOTE_CONFIRM_SCORE, occluded_vote_confirm_page
            occluded_confirm = (hit[0] == '协力投票确定' and len(hit) >= 4 and hit[3] == OCCLUDED_VOTE_CONFIRM_SCORE)
            if context == 'pick' and not self.button(live, [hit[0]], ocr=False):
                if not (occluded_confirm and self.coop_fast_page(live) == 'vote' and occluded_vote_confirm_page(second)):
                    return False
            if context == 'vote_confirm' or occluded_confirm:
                boxes.append(reference_box(195, 302, 566, 390))
            if occluded_confirm:
                if not occluded_vote_confirm_page(second):
                    return False
                # Bottom-right Loading spinner can animate over the confirm box;
                # compare the unoccluded voting title anchor plus selected song row.
                boxes[0] = reference_box(114, 52, 270, 86)
        elif context in ('start', 'difficulty'):
            if not self.button(live, ['协力难度界面'], ocr=False):
                return False
            if context == 'start':
                if not self.button(live, [hit[0]], ocr=False):
                    return False
                # A different short title can change less than 2% of the
                # white footer. Verify the lettering and Lv separately.
                for bounds in [(102,540,559,578), (102,578,192,609)]:
                    l,t,r,b=reference_box(*bounds)
                    old=cv2.cvtColor(first[t:b,l:r],cv2.COLOR_RGB2GRAY)<150
                    new=cv2.cvtColor(second[t:b,l:r],cv2.COLOR_RGB2GRAY)<150
                    union=int((old|new).sum())
                    if union < 12:
                        return False
                    if (old&new).sum()/union < .985:
                        original=self.recognize_coop_preparation(before)
                        current=self.recognize_coop_preparation(live)
                        if not original or not current or any(original[k]!=current[k] for k in ('song_id','difficulty','level')):
                            return False
                        break
                boxes.append(reference_box(570,544,905,608))
        elif context == 'room_enter':
            if not self.button(live, ['选择房间'], ocr=False):
                return False
            boxes.append(reference_box(550,207,735,322))
        for l,t,r,b in boxes:
            l,t,r,b=max(0,l),max(0,t),min(width,r),min(height,b)
            old,new=first[t:b,l:r],second[t:b,l:r]
            if old.size == 0 or old.std() < 7 or np.abs(old.astype('int16') - new).mean() > 12:
                return False
        return True

    def coop_fast_page(self,image):
        """Player-independent local controls and labels; no whole-screen OCR.

        Absolute pixel distance rejects a dimmed underlying page. Central white
        dialog geometry independently excludes overlays that leave controls intact.
        Passive roulette/download states authorize no input.
        """
        if self.region!='cn':return None
        a=self._prepare(image)
        if a.shape[:2]!=(720,1280):return None
        gray=cv2.cvtColor(a,cv2.COLOR_RGB2GRAY);h,w=gray.shape
        def exact(name):
            box=self.button_boxes.get(name)
            if not box:return False
            l,t,r,b=box;crop=gray[round(t*h):round(b*h),round(l*w):round(r*w)]
            for template in self.buttons.get(name,[]):
                th,tw=template.shape
                if th>crop.shape[0] or tw>crop.shape[1] or template.std()<3:continue
                score,_,point,_=cv2.minMaxLoc(cv2.matchTemplate(crop,template,cv2.TM_SQDIFF_NORMED))
                if score>.018:continue
                x,y=point
                if np.abs(crop[y:y+th,x:x+tw].astype('float32')-template).mean()<12:return True
            return False
        # Center content intentionally contains other players, so never compare
        # their portraits or names to a recorded room.
        center=cv2.resize(a[130:600,150:1150],(500,235),interpolation=cv2.INTER_AREA)
        bright=((center.min(axis=2)>225)&(np.ptp(center,axis=2)<35)).astype('uint8')
        _,_,stats,_=cv2.connectedComponentsWithStats(bright,8)
        modal=False
        for x,y,rw,rh,area in stats[1:]:
            x=150+2*x;y=130+2*y;rw*=2;rh*=2;area*=4
            if (150<x and 130<y<480 and x+rw<1150 and y+rh<600
                and rw>=110 and rh>=65 and rw/rh>=1.3 and area/(rw*rh)>.78):
                modal=True;break
        # A small white dialog can join an already-white card, destroying its
        # connected-component rectangle. Pair independent horizontal boundaries
        # and require both white interior and a real side discontinuity.
        roi=a[180:500,250:1030]
        white=(roi.min(axis=2)>245).astype('uint8')
        edges=(white[1:]!=white[:-1]).astype('uint8')
        edges=cv2.morphologyEx(edges,cv2.MORPH_OPEN,np.ones((1,60),dtype='uint8'))
        _,_,lines,_=cv2.connectedComponentsWithStats(edges,8)
        lines=[tuple(map(int,s[:4])) for s in lines[1:] if s[2]>=80 and s[3]<=4]
        for x,y,rw,rh in lines:
            if modal:break
            for X,Y,RW,RH in lines:
                height=Y-y;left=max(x,X);right=min(x+rw,X+RW);width=right-left
                if not (55<=height<=260 and width>=80 and width>=height*1.1):continue
                patch=white[y+3:Y-2,left+3:right-2]
                if not patch.size or patch.mean()<.97:continue
                for edge in (left,right-1):
                    if edge<3 or edge+3>=roi.shape[1]:continue
                    inside=roi[y+3:Y-2,edge+2 if edge==left else edge-2].astype('float32')
                    outside=roi[y+3:Y-2,edge-2 if edge==left else edge+2].astype('float32')
                    if (np.abs(inside-outside).mean(axis=1)>25).mean()>.6:
                        modal=True;break
                if modal:break
        vote_control=exact('协力投票界面')
        vote_page=vote_control and exact('协力投票确定')
        if vote_control and not vote_page:
            # Either empty favorites (disabled confirm) or an active song-selection
            # page whose bottom-right 确定 button is covered by a network Loading
            # overlay (which still accepts taps on the underlying button). Both
            # independently require the un-dimmed top-left 选择乐曲 title anchor,
            # and modal overlays remain rejected below.
            from public_vote_page import empty_favorites_vote_page, occluded_vote_confirm_page
            vote_page=empty_favorites_vote_page(a) or occluded_vote_confirm_page(a)
        if vote_page:
            # This gap between the song list and player cards is background,
            # independent of the selected song and of every participant.
            gap=a[180:500,620:875]
            white=(gap.min(axis=2)>245).astype('uint8')
            _,_,pieces,_=cv2.connectedComponentsWithStats(white,8)
            modal=modal or any(rw>65 and rh>55 and area/(rw*rh)>.8
                              for x,y,rw,rh,area in pieces[1:])
        else:
            # Central dialogs interrupt the fixed narrow gaps between seats;
            # artwork inside each seat is deliberately never compared.
            for x in (314,529,744,959):
                white=(a[150:500,x:x+4].min(axis=2)>245).mean(axis=1)>.9
                runs=np.convolve(white.astype('int16'),np.ones(55,dtype='int16'),'valid')
                if len(runs) and runs.max()>=53:modal=True;break
        if exact('coop-roulette-label') and exact('coop-roulette-banner'):
            return 'roulette'
        if modal:return None
        if exact('coop-download-label'):
            return 'download'
        footer_labels=sum(any(exact('coop-footer-'+name+'-'+state)
                              for state in ('enabled','disabled'))
                          for name in ('normal','hard','expert'))
        if footer_labels>=2:
            return 'difficulty'
        if (exact('coop-easy-label') and exact('协力难度界面')
            and (exact('协力EASY') or exact('协力NORMAL')
                 or exact('协力HARD') or exact('协力EXPERT') or exact('协力SPECIAL'))):
            return 'difficulty'
        if vote_page:
            return 'vote'
        if self.recognize_coop_recruitment(image) is not None:
            return 'recruitment'
        if exact('选择房间') and exact('房间决定') and (
            exact('传说房间已选中') or exact('自由房间已选中')):
            return 'room'
        return None

    def coop_preparation_footer_present(self,image):
        """Veto a room-reset guess while the independent difficulty footer stays.

        This proves only that preparation controls remain, not song identity or
        permission to click. Ready/cancel animations and player stickers are
        deliberately excluded. Genuine recruitment/download pages lack these
        three footer labels.
        """
        if self.region!='cn':return False
        a=self._prepare(image)
        if a.shape[:2]!=(720,1280):return False
        labels=0
        for name in ('normal','hard','expert'):
            if self.button(image,['coop-footer-'+name+'-'+state for state in ('enabled','disabled')],ocr=False):
                labels+=1
        return labels>=2

    def recognize_coop_recruitment(self,image):
        """Five numbered seats, no nickname matching; only a lit leader control.

        Occupancy is conservative visible character artwork in other seats.
        Unknown/monochrome cards can keep waiting, never create occupancy.
        """
        refs=self._coop_recruitment
        if not all(name in refs for name in ['gutters','start-label']+['seat-%d'%i for i in range(1,6)]):return None
        a=self._prepare(image)
        if a.shape[:2]!=(720,1280):return None
        seats=0
        for i,x in enumerate((114,329,544,759,974),1):
            # Empty-seat and occupied-seat headers differ by one pixel in the
            # recorded layout. Search only this fixed badge neighborhood.
            crop=a[59:93,x-4:x+40];ref=refs['seat-%d'%i]
            score,_,point,_=cv2.minMaxLoc(cv2.matchTemplate(crop,ref,cv2.TM_SQDIFF_NORMED))
            px,py=point;sample=crop[py:py+ref.shape[0],px:px+ref.shape[1]]
            seats+=score<.01 and float(np.abs(sample.astype('float32')-ref).mean())<=13
        if seats<4:return None
        # A central dialog can leave all five header badges and the footer
        # intact. It must not hide any of the four uninterrupted seat gutters.
        gutters=np.concatenate([a[120:500,x:x+4] for x in (314,529,744,959)],axis=1)
        delta=np.abs(gutters.astype('float32')-refs['gutters']).mean(axis=2)
        gap_changes=[float(delta[y:y+20].mean()) for y in range(0,380,20)]
        if any(change>10 for change in gap_changes):
            # Decorative titles/borders slightly intrude into these four-pixel
            # gaps. A bounded empty placeholder and intact white-gap checks
            # can still prove the lobby. They never authorize start by
            # themselves: the independent label, lit panel and occupied peer
            # checks below must all pass on this same frame.
            if max(gap_changes)>20:return None
            if any(self.button(image,[name],ocr=False) for name in
                   ('协力难度界面','协力投票界面','coop-download-label')):return None
            empty=0
            for x in (110,325,540,755,970):
                patch=a[120:320,x+10:x+180].astype('float32')
                if (220<patch.mean()<235 and 5<patch.std()<18
                        and (patch.max(axis=2)-patch.min(axis=2)).mean()<10):empty+=1
            if not empty:return None
            for x in (314,529,744,959):
                white=(a[150:500,x:x+4].min(axis=2)>245).mean(axis=1)>.9
                runs=np.convolve(white.astype('int16'),np.ones(55,dtype='int16'),'valid')
                if len(runs) and runs.max()>=53:return None
        hsv=cv2.cvtColor(a,cv2.COLOR_RGB2HSV)
        occupied=[]
        for x in (110,325,540,755,970):
            card=hsv[110:325,x:x+190]
            saturation=card[:,:,1]
            # Pastel character art can miss the old highly-saturated-pixel
            # quota. Require broad real color AND varied texture instead;
            # empty silhouettes and monochrome/flat unknowns remain absent.
            pastel=(float((saturation>35).mean())>.40
                    and float(saturation.std())>20 and float(card[:,:,2].std())>25)
            occupied.append(float((saturation>80).mean())>.25 or pastel)
        label=a[632:666,985:1118];ref=refs['start-label']
        text_ok=float(cv2.matchTemplate(cv2.cvtColor(label,cv2.COLOR_RGB2GRAY),
            cv2.cvtColor(ref,cv2.COLOR_RGB2GRAY),cv2.TM_CCOEFF_NORMED)[0,0])>.96
        panel=hsv[625:670,940:1170]
        lit=float(((panel[:,:,0]>154)&(panel[:,:,0]<179)&
                   (panel[:,:,1]>150)&(panel[:,:,2]>170)).mean())>.65
        can_start=bool(text_ok and lit and any(occupied[1:]))
        return {'other_players':sum(occupied[1:]),'start_enabled':can_start,
                'hit':('立刻开始',1050/1280,647/720,1.) if can_start else None}

    @staticmethod
    def _match(frame,templates,reject_ambiguous=False):
        best=None
        for template in templates:
            for scale in (1.,.85,.95,1.05,1.15):
                h,w=template.shape;w,h=max(2,round(w*scale)),max(2,round(h*scale))
                if h>frame.shape[0] or w>frame.shape[1]:continue
                scaled=cv2.resize(template,(w,h))
                if scaled.std()<3:continue
                scores=cv2.matchTemplate(frame,scaled,cv2.TM_CCOEFF_NORMED)
                _,score,_,point=cv2.minMaxLoc(scores)
                if reject_ambiguous and score>=.90:
                    remaining=scores.copy()
                    px,py=point
                    remaining[max(0,py-h//2):py+h//2+1,max(0,px-w//2):px+w//2+1]=-1
                    if remaining.max()>=max(.90,score-.02):
                        return None
                if np.isfinite(score) and (best is None or score>best[0]):
                    best=float(score),point[0]+w/2,point[1]+h/2
        return best

    def button(self,image,names,ocr=True):
        if image is getattr(self,'_navigation_template_frame',None):ocr=False
        a=self._prepare(image);frame=_gray(a);h,w=frame.shape
        hits=[]
        for name in names:
            box=self.button_boxes.get(name)
            if box:
                l,t,r,b=box;crop=frame[round(t*h):round(b*h),round(l*w):round(r*w)]
                if not crop.size:continue
                hit=self._match(crop,self.buttons.get(name,[]),reject_ambiguous=True)
                if hit:hit=(hit[0],hit[1]+round(l*w),hit[2]+round(t*h))
            else:hit=self._match(frame,self.buttons.get(name,[]),reject_ambiguous=True)
            if hit and hit[0]>=.90:
                x,y=self._to_screen(hit[1]/w,hit[2]/h)
                hits.append((name,x,y,hit[0]))
        if not ocr or all(n in ('pause','暂停','暂停按钮','协力暂停','组曲暂停') for n in names):return hits[0] if hits else None
        if hits and hits[0][0]==names[0]:return hits[0]
        texts=self.texts(image)
        for name in names:
            template_hit=next((hit for hit in hits if hit[0]==name),None)
            if template_hit:return template_hit
            matches=[(name,x,y,score) for text,x,y,score in texts
                     if any(_normalize(v)==_normalize(text) for v in BUTTON_ALIASES.get(name,[name]))]
            # Candidate order is workflow priority. Repeated same-name widgets
            # still require a regional template and must never be picked at random.
            if len(matches)==1:return matches[0]
            if len(matches)>1:return None
        return None

    def _ensure_ocr(self):
        if not self._ocr_initialized:
            self._ocr_initialized=True
            try:
                from rapidocr_onnxruntime import RapidOCR
                if self.region=='jp':
                    model=Path(__file__).parent/'presets/cn/coop_ocr/japan_PP-OCRv4_rec_mobile.onnx'
                    if not model.is_file():raise OSError('Bundled Japanese OCR recognition model missing')
                    self._ocr=RapidOCR(rec_model_path=str(model))
                else:
                    # Leave CPU time for the emulator and the touch scheduler.
                    self._ocr=RapidOCR(intra_op_num_threads=4, inter_op_num_threads=1)
            except (ImportError,RuntimeError,OSError):self._ocr=None
        return self._ocr

    def _run_ocr_roi(self,a,*,min_score=.35):
        ocr=self._ensure_ocr()
        if ocr is None:return []
        try:result,_=ocr(a)
        except Exception:return []
        h,w=a.shape[:2];out=[]
        for box,text,score in result or []:
            if float(score)>=min_score:
                points=np.asarray(box)
                out.append((str(text),float(points[:,0].mean()/w),float(points[:,1].mean()/h),float(score)))
        return out

    def _run_ocr(self,a):
        ocr=self._ensure_ocr()
        if ocr is None:return []
        try:result,_=ocr(a)
        except Exception:return []
        h,w=a.shape[:2];out=[]
        for box,text,score in result or []:
            if float(score)>=.8:
                points=np.asarray(box)
                x,y=self._to_screen(float(points[:,0].mean()/w),float(points[:,1].mean()/h))
                out.append((str(text),x,y,float(score)))
        return out

    def texts(self,image):
        a=self._prepare(image)
        key=hashlib.blake2b(a.tobytes(),digest_size=16).digest()
        if key!=self._text_cache_key:
            self._text_cache_value=self._run_ocr(a)
            self._text_cache_key=key
        return list(self._text_cache_value)

    def _jacket_hits(self,a):
        self._refresh_jackets()
        jackets = self.jackets
        scale=min(1.,800/a.shape[1]);small=cv2.resize(a,None,fx=scale,fy=scale)
        contours,_=cv2.findContours(cv2.Canny(_gray(small),50,120),cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)
        crops=[a] if abs(a.shape[0]/a.shape[1]-1)<.05 else []
        for contour in contours:
            x,y,w,h=cv2.boundingRect(contour)
            if min(w,h)>=40 and .94<w/h<1.06 and max(w,h)<small.shape[0]*.85:
                crops.append(small[y:y+h,x:x+w])
        hits={}
        for crop in crops:
            descriptor=cv2.resize(crop,(32,32)).astype('float32')
            for sid,ref in jackets:
                score=1-float(np.abs(descriptor-ref.astype('float32')).mean())/128
                if score>=.90:hits[sid]=max(hits.get(sid,0),score)
        return hits

    def recognize_coop_room(self,image):
        """Confirm the central lifted card against its unique pink page dot."""
        if self.region!='cn' or not self.button(image,['选择房间'],ocr=False):return None
        if not self.button(image,['房间决定'],ocr=False):return None
        a=self._prepare(image);h,w=a.shape[:2]
        if abs(w/h-16/9)>.035:return None
        hsv=cv2.cvtColor(a,cv2.COLOR_RGB2HSV)
        dots=[]
        for index,x in enumerate((587,622,657,692)):
            patch=hsv[round(558*h/720):round(571*h/720),round((x-6)*w/1280):round((x+7)*w/1280)]
            if patch.size and ((patch[:,:,0]>154)&(patch[:,:,0]<179)&(patch[:,:,1]>120)).mean()>.45:dots.append(index)
        if len(dots)!=1:return None
        # The observed game has four public rooms, in this exact page order.
        room=('自由房间','新手房间','首席房间','传说房间')[dots[0]]
        edges=cv2.Canny(cv2.cvtColor(a,cv2.COLOR_RGB2GRAY),80,180)
        contours,_=cv2.findContours(edges,cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)
        lifted=False
        for contour in contours:
            poly=cv2.approxPolyDP(contour,.02*cv2.arcLength(contour,True),True)
            if len(poly)!=4:continue
            x,y,bw,bh=cv2.boundingRect(poly)
            if .37*w<x<.42*w and .19*h<y<.23*h and .22*w<bw<.27*w and .49*h<bh<.58*h:
                lifted=True;break
        if not lifted:return None
        if self.button(image,[room+'已选中'],ocr=False):return room
        crop=a[round(.32*h):round(.45*h),round(.46*w):round(.55*w)]
        key=hashlib.blake2b(crop.tobytes(),digest_size=16).digest()
        cached=getattr(self,'_coop_room_cache',None)
        if cached and cached[0]==key:return cached[1] if cached[1]==room else None
        words=self._run_ocr(crop)
        label=''.join(_normalize(text) for text,x,y,score in sorted(words,key=lambda hit:hit[2]) if score>=.92)
        selected=room if label==_normalize(room) else None
        self._coop_room_cache=(key,selected)
        return selected

    def recognize_coop_vote(self,image):
        """Read only the highlighted voting row; never other visible songs.

        A known voting control establishes the layout. Pink row geometry,
        unique catalog title and its band must agree before returning an ID.
        The small row OCR cache is separate from full-screen OCR/navigation.
        """
        if self.region != 'cn' or not self.button(image,['协力投票界面'],ocr=False):
            return None
        a=self._prepare(image);h,w=a.shape[:2]
        if abs(w/h-16/9)>.035:return None
        x1,x2=round(.15*w),round(.45*w)
        y1,y2=round(.18*h),round(.82*h)
        panel=a[y1:y2,x1:x2]
        hsv=cv2.cvtColor(panel,cv2.COLOR_RGB2HSV)
        pink=(hsv[:,:,0]>154)&(hsv[:,:,0]<179)&(hsv[:,:,1]>100)&(hsv[:,:,2]>115)
        rows=np.flatnonzero(pink.mean(axis=1)>.55)
        groups=np.split(rows,np.where(np.diff(rows)>1)[0]+1)
        bands=[g for g in groups if len(g)>=round(.06*h)]
        if len(bands)!=1:return None
        band=bands[0]
        crop=panel[max(0,int(band[0])-2):min(len(panel),int(band[-1])+3)]
        key=hashlib.blake2b(crop.tobytes(),digest_size=16).digest()
        cached=getattr(self,'_coop_vote_cache',None)
        if cached and cached[0]==key:return cached[1]
        texts=self._run_ocr(crop)
        identities={sid for text,x,y,score in texts if score>=.92
                    for sid in self._titles.get(_normalize(text),set())}
        result=None
        if len(identities)==1:
            sid=next(iter(identities))
            meta=self._catalog.get(str(sid),{})
            names={_normalize(v) for v in self._bands.get(str(meta.get('bandId')),{}).get('bandName',[]) if v}
            title_scores=[score for text,x,y,score in texts if score>=.92 and sid in self._titles.get(_normalize(text),set())]
            band_scores=[score for text,x,y,score in texts if score>=.92 and _normalize(text) in names]
            if title_scores and band_scores:result=(sid,min(max(title_scores),max(band_scores)))
        self._coop_vote_cache=(key,result)
        return result

    def coop_personal_difficulty(self,image):
        """Read our lower controls independently of actual song identity."""
        if self.region!='cn' or not self.button(image,['协力难度界面'],ocr=False):return None
        a=self._prepare(image);h,w=a.shape[:2]
        if abs(w/h-16/9)>.035:return None
        hsv=cv2.cvtColor(a,cv2.COLOR_RGB2HSV)
        selected=[]
        for difficulty,x in zip(('easy','normal','hard','expert','special'),(.47,.536,.603,.669,.742)):
            patch=hsv[round(.762*h):round(.813*h),round((x-.017)*w):round((x+.017)*w)]
            if not patch.size:continue
            coloured=(patch[:,:,1]>110)&(patch[:,:,2]>110)
            if coloured.mean()<=.55:continue
            hue=patch[:,:,0]
            expected={'easy':(hue>=100)&(hue<=125),
                      'normal':(hue>=40)&(hue<=90),
                      'hard':(hue>=15)&(hue<=39),
                      'expert':(hue<=12)|(hue>=175),
                      'special':(hue>=128)&(hue<=174)}[difficulty]
            if expected[coloured].mean()<.85:continue
            if not self.button(image,['协力'+difficulty.upper(),'协力'+difficulty.upper()+'已准备'],ocr=False):continue
            selected.append(difficulty)
        return selected[0] if len(selected)==1 else None

    def coop_identity_signature(self,image):
        """Visual continuity of a title/Lv that the caller already identified."""
        if not self.button(image,['协力难度界面'],ocr=False):return None
        a=self._prepare(image);h,w=a.shape[:2]
        crop=cv2.cvtColor(a[round(.75*h):round(.846*h),round(.08*w):round(.437*w)],cv2.COLOR_RGB2GRAY)
        return crop<150

    def coop_identity_continues(self,image,signature,difficulty):
        if signature is None or self.coop_personal_difficulty(image)!=difficulty:return False
        if not self.button(image,['协力本方已准备'],ocr=False):return False
        current=self.coop_identity_signature(image)
        if current is None or current.shape!=signature.shape:return False
        union=(current|signature).sum()
        return bool(union>=12 and (current&signature).sum()/union>=.985)

    @staticmethod
    def _coop_title_line(image):
        """Keep the title's text rows, excluding lower movie/SP icon fringes."""
        gray=cv2.cvtColor(image,cv2.COLOR_RGB2GRAY)
        rows=np.flatnonzero((gray<150).sum(axis=1)>=2)
        if not len(rows):return None
        bands=np.split(rows,np.flatnonzero(np.diff(rows)>2)+1)
        bands=[band for band in bands if band[-1]-band[0]>=7]
        if len(bands)!=1:return None
        band=bands[0]
        return image[max(0,int(band[0])-2):min(len(image),int(band[-1])+3)]

    def prepare_coop_recognition(self):
        """Optional idle-time warmup; no screenshot, input, or network access."""
        from coop_line_recognition import RecognitionOnly
        if not hasattr(self,'_coop_level_ocr'):
            try:self._coop_level_ocr=RecognitionOnly()
            except (ImportError,RuntimeError,OSError,ValueError):self._coop_level_ocr=None
        if not hasattr(self,'_coop_japanese_ocr'):
            model=Path(__file__).parent/'presets/cn/coop_ocr/japan_PP-OCRv4_rec_mobile.onnx'
            try:self._coop_japanese_ocr=RecognitionOnly(model) if model.is_file() else None
            except (ImportError,RuntimeError,OSError,ValueError):self._coop_japanese_ocr=None
        return dict(level=self._coop_level_ocr is not None,title=self._coop_japanese_ocr is not None)

    def _read_coop_japanese_title(self,title_image):
        """Recognition-only Japanese fallback on tightly bounded actual title."""
        title_image=self._coop_title_line(title_image)
        if title_image is None:return None
        gray=cv2.cvtColor(title_image,cv2.COLOR_RGB2GRAY)
        yy,xx=np.where(gray<150)
        if len(xx)<12:return None
        crop=title_image[max(0,int(yy.min())-3):min(len(gray),int(yy.max())+4),
                         max(0,int(xx.min())-3):min(gray.shape[1],int(xx.max())+4)]
        if not hasattr(self,'_coop_japanese_ocr'):
            self._coop_japanese_ocr=None
            model=Path(__file__).parent/'presets/cn/coop_ocr/japan_PP-OCRv4_rec_mobile.onnx'
            if model.is_file():
                try:
                    from coop_line_recognition import RecognitionOnly
                    self._coop_japanese_ocr=RecognitionOnly(model)
                except (ImportError,RuntimeError,OSError,ValueError):pass
        if self._coop_japanese_ocr is None:return None
        try:
            result,_=self._coop_japanese_ocr(crop,use_det=False,use_cls=False)
        except (RuntimeError,OSError,ValueError):return None
        if result and len(result)==1:
            from coop_line_recognition import exact_catalog_line
            text,confidence=result[0]
            titles=getattr(self,'_coop_titles',self._titles)
            self._record_coop_title_read('japanese',text,confidence,titles)
            if exact_catalog_line(text,float(confidence),titles,normalize_catalog_title,allow_ambiguous=True):
                return text,float(confidence)
        # A tightly clipped short line is stretched to the recognizer's fixed
        # height, while an oversized 16px border shrinks normal kana into small
        # kana (e.g. アイウエ -> アィウエ). Try balanced padding (5px vertical,
        # 10px horizontal) before the historical 16px fallback.
        whole_line=title_image[:,int(xx.min()):int(xx.max())+1]
        for engine_name,vpad,hpad in (('japanese_balanced',5,10),('japanese_padded',16,16)):
            padded=cv2.copyMakeBorder(whole_line,vpad,vpad,hpad,hpad,cv2.BORDER_CONSTANT,value=(255,255,255))
            try:result,_=self._coop_japanese_ocr(padded,use_det=False,use_cls=False)
            except (RuntimeError,OSError,ValueError):return None
            if result and len(result)==1:
                from coop_line_recognition import exact_catalog_line
                text,confidence=result[0]
                titles=getattr(self,'_coop_titles',self._titles)
                self._record_coop_title_read(engine_name,text,confidence,titles)
                if exact_catalog_line(text,float(confidence),titles,normalize_catalog_title,allow_ambiguous=True):
                    return text,float(confidence)
        return None

    def _read_coop_level_line(self,level_image):
        """Recognition-only Latin Lv text, with its own small image boundary."""
        gray=cv2.cvtColor(level_image,cv2.COLOR_RGB2GRAY);yy,xx=np.where(gray<150)
        if len(xx)<12:return None
        crop=level_image[max(0,int(yy.min())-3):min(len(gray),int(yy.max())+4),
                         max(0,int(xx.min())-3):min(gray.shape[1],int(xx.max())+4)]
        if not hasattr(self,'_coop_level_ocr'):
            self._coop_level_ocr=None
            try:
                from coop_line_recognition import RecognitionOnly
                self._coop_level_ocr=RecognitionOnly()
            except (ImportError,RuntimeError,OSError,ValueError):pass
        if self._coop_level_ocr is None:return None
        try:result,_=self._coop_level_ocr(crop,use_det=False,use_cls=False)
        except (RuntimeError,OSError,ValueError):return None
        if result and len(result)==1 and hasattr(self,'_coop_recognition_diagnostics'):
            self._coop_recognition_diagnostics['level_read']=dict(text=str(result[0][0])[:24],confidence=float(result[0][1]))
        if result and len(result)==1 and result[0][1]>=.96:
            match=re.fullmatch(r'lv(\d+)',_normalize(result[0][0]))
            if match:return int(match[1]),float(result[0][1])
        return None

    def _read_coop_short_title(self,title_image):
        """One full Chinese/Latin line using the already loaded Lv recognizer.

        Keep the historical method name for callers; width no longer restricts
        it to short titles. Exact catalog proof and independent Lv are required.
        """
        line=self._coop_title_line(title_image)
        if line is None:return None
        gray=cv2.cvtColor(line,cv2.COLOR_RGB2GRAY);yy,xx=np.where(gray<150)
        if len(xx)<12:return None
        crop=line[:,max(0,int(xx.min())-10):min(line.shape[1],int(xx.max())+11)]
        if not hasattr(self,'_coop_level_ocr'):self.prepare_coop_recognition()
        if self._coop_level_ocr is None:return None
        try:result,_=self._coop_level_ocr(crop,use_det=False,use_cls=False)
        except (RuntimeError,OSError,ValueError):return None
        if result and len(result)==1:
            from coop_line_recognition import exact_catalog_line
            text,confidence=result[0]
            titles=getattr(self,'_coop_titles',self._titles)
            self._record_coop_title_read('multilingual',text,confidence,titles)
            # Retain the original .96 confidence gate for this recognizer.
            if float(confidence)>=.96 and exact_catalog_line(text,float(confidence),titles,normalize_catalog_title,allow_ambiguous=True):
                return text,float(confidence)
        return None

    @property
    def coop_recognition_diagnostics(self):
        """Small local-log payload, without pixels, paths or network activity."""
        import copy
        return copy.deepcopy(getattr(self,'_coop_recognition_diagnostics',{}))

    @property
    def coop_read_detail(self):
        """Bounded single line for the engine's local failure log."""
        state=self.coop_recognition_diagnostics
        reads='; '.join('%s:%s(%.3f)#%s' % (item['engine'],
            item['text'].replace('\r',' ').replace('\n',' ')[:64],item['confidence'],
            ','.join(map(str,item['candidates']))) for item in state.get('reads',[])[:4])
        level_read=state.get('level_read',{})
        level_raw=(' rawLv=%s(%.3f)' % (level_read['text'].replace('\r',' ').replace('\n',' '),
                   level_read['confidence'])) if level_read else ''
        return ('stage=%s diff=%s candidates=%s Lv=%s%s %s' % (
            state.get('stage','not_read'),state.get('difficulty','unread'),
            state.get('candidates',[]),state.get('level',state.get('levels','unread')),level_raw,reads))[:360]

    def _record_coop_title_read(self,engine,text,confidence,titles):
        state=getattr(self,'_coop_recognition_diagnostics',None)
        if state is None:return
        ids=titles.get(normalize_catalog_title(text),set())
        state.setdefault('reads',[]).append(dict(engine=engine,text=str(text)[:96],
            confidence=float(confidence),candidates=sorted(ids)[:8]))

    def enable_coop_title_cache(self,directory):
        """Explicit UI opt-in. Ordinary/offline Vision instances never write."""
        self.coop_title_cache_dir=Path(directory)
        if hasattr(self,'_coop_title_templates'):del self._coop_title_templates
        if hasattr(self,'_public_user_title_templates'):del self._public_user_title_templates

    def _get_public_user_title_templates(self):
        cache_dir=getattr(self,'coop_title_cache_dir',None)
        if cache_dir is None:return None
        if not hasattr(self,'_public_user_title_templates'):
            try:
                from coop_title_templates import CoopTitleTemplates
                self._public_user_title_templates=CoopTitleTemplates(None,user_dir=cache_dir)
            except (ImportError,OSError,ValueError):self._public_user_title_templates=None
        return self._public_user_title_templates

    def _get_coop_title_templates(self):
        if not hasattr(self,'_coop_title_templates'):
            try:
                from coop_title_templates import CoopTitleTemplates
                self._coop_title_templates=CoopTitleTemplates(
                    Path(__file__).parent/'presets'/self.region/'coop_titles',
                    user_dir=getattr(self,'coop_title_cache_dir',None))
            except (ImportError,OSError,ValueError):self._coop_title_templates=None
        return self._coop_title_templates

    def _learn_coop_title(self,crop,title,score):
        if score<.98 or getattr(self,'coop_title_cache_dir',None) is None:return
        templates=self._get_coop_title_templates()
        if templates is not None:
            try:templates.remember(crop,normalize_catalog_title(title))
            except (OSError,ValueError):pass  # Optional cache cannot stop play.

    def reset_public_draw(self):
        """Invalidate public draw identity when leaving/changing a room."""
        self._public_draw_cache=None
        self._manual_public_draw=None

    def public_draw_title_signature(self,image):
        """Grayscale title-strip snapshot of the canonical CN preparation footer."""
        a=self._prepare(image);h,w=a.shape[:2]
        if (h,w)!=(720,1280):return None
        title=a[round(.75*h):round(.803*h),round(.08*w):round(.437*w)]
        return cv2.cvtColor(title,cv2.COLOR_RGB2GRAY).copy()

    def public_draw_same_title(self,image,signature):
        """Compare footer title pixels while tolerating minor H.264 jitter and ±1px wobble."""
        if signature is None:return False
        current=self.public_draw_title_signature(image)
        if current is None or current.shape!=signature.shape:return False
        if np.array_equal(current,signature):return True
        h,w=current.shape
        if h<6 or w<10:return False
        # Search +-1px shift via matchTemplate on the 1px-inset core patch.
        core=current[1:h-1,1:w-1]
        res=cv2.matchTemplate(signature,core,cv2.TM_CCOEFF_NORMED)
        _,cc,_,loc=cv2.minMaxLoc(res)
        if float(cc)<.97:return False
        sx,sy=loc  # signature[sy:sy+h-2, sx:sx+w-2] aligns with current[1:h-1, 1:w-1]
        ref_aligned=signature[sy:sy+h-2,sx:sx+w-2]
        ref_ink=ref_aligned<150;cur_ink=core<150
        union_mask=ref_ink|cur_ink
        union=int(union_mask.sum())
        if union<12:return False
        iou=float((ref_ink&cur_ink).sum())/union
        if iou<.94:return False
        ink_diff=float(np.abs(core[union_mask].astype(np.float32)-ref_aligned[union_mask].astype(np.float32)).mean())
        return bool(ink_diff<=18.0)

    def public_draw_title_hash(self,image):
        """Hash of the canonical CN preparation footer title crop."""
        a=self._prepare(image);h,w=a.shape[:2]
        if (h,w)!=(720,1280):return None
        title=a[round(.75*h):round(.803*h),round(.08*w):round(.437*w)]
        return hashlib.blake2b(title.tobytes(),digest_size=16).digest()

    def bind_manual_public_draw(self,image,song_id,*,difficulty=None,learn=True):
        """Bind a user-confirmed song ID strictly to this frame's footer title pixels.

        When ``learn=True`` and user title cache is opted in, persists the cropped
        title lettering so future rounds recognize the same song automatically,
        provided the on-screen difficulty and observed Lv corroborate the song.
        """
        sid=int(song_id)
        entry=self._catalog.get(str(sid))
        if not isinstance(entry,dict):
            raise ValueError('曲库中未找到曲目 #%s' % sid)
        a=self._prepare(image);h,w=a.shape[:2]
        if (h,w)!=(720,1280):
            raise ValueError('仅支持国服 1280×720 准备页手动定曲')
        title_crop=a[round(.75*h):round(.803*h),round(.08*w):round(.437*w)]
        level_crop=a[round(.803*h):round(.846*h),round(.08*w):round(.15*w)]
        title_sig=cv2.cvtColor(title_crop,cv2.COLOR_RGB2GRAY).copy()
        title_hash=hashlib.blake2b(title_crop.tobytes(),digest_size=16).digest()
        self._manual_public_draw=(title_sig,sid)
        self._public_draw_cache=None
        learned=False
        if learn and getattr(self,'coop_title_cache_dir',None) is not None:
            # Always compare the footer's visible Lv against the ON-SCREEN difficulty first!
            screen_diff=self.coop_personal_difficulty(image)
            obs_diff=screen_diff if screen_diff in ('easy','normal','hard','expert','special') else (
                difficulty if difficulty in ('easy','normal','hard','expert','special') else None
            )
            obs_level=self._read_coop_level_line(level_crop)
            level_ok=False
            if obs_diff is not None:
                code=str(('easy','normal','hard','expert','special').index(obs_diff))
                diff_info=entry.get('difficulty',{}).get(code)
                actual_lv=diff_info.get('playLevel') if isinstance(diff_info,dict) else None
                if isinstance(diff_info,dict):
                    if obs_level is None:
                        level_ok=True
                    elif type(actual_lv) is int and actual_lv==obs_level[0]:
                        level_ok=True
            if level_ok:
                titles=entry.get('musicTitle',[])
                preferred=titles[3] if len(titles)>3 and titles[3] else next((t for t in titles if t),'')
                norm_key=normalize_catalog_title(preferred)
                templates=self._get_public_user_title_templates()
                if norm_key and templates is not None:
                    try:
                        learned=bool(templates.remember(title_crop,norm_key,overwrite=True))
                        if learned and hasattr(self,'_coop_title_templates'):
                            del self._coop_title_templates
                    except (OSError,ValueError):
                        learned=False
        return dict(song_id=sid,title_hash=title_hash,learned=learned)

    def public_draw_manual_candidates(self,image,book=None,difficulty=None,limit=12):
        """Build crop PNG bytes and ranked song candidates for manual confirmation popup."""
        import io
        from public_draw_recognition import similarity
        a=self._prepare(image);h,w=a.shape[:2]
        if (h,w)!=(720,1280):return None
        footer_crop=a[round(.75*h):round(.846*h),round(.08*w):round(.437*w)]
        level_crop=a[round(.803*h):round(.846*h),round(.08*w):round(.15*w)]
        buf=io.BytesIO()
        Image.fromarray(footer_crop).save(buf,format='PNG')
        diag=getattr(self,'_public_draw_diagnostics',{}) or {}
        obs_diff=difficulty or diag.get('difficulty') or self.coop_personal_difficulty(image)
        obs_level=diag.get('level')
        if obs_level is None:
            lv=self._read_coop_level_line(level_crop)
            obs_level=lv[0] if lv else None
        ocr_texts=[]
        diag_ids=set()
        for item in diag.get('reads',()):
            txt=str(item.get('text','')).strip()
            if txt and txt not in ocr_texts:ocr_texts.append(txt)
            diag_ids.update(int(x) for x in item.get('candidates',()) if str(x).isdigit())
        top_two_scores={int(item['song_id']):float(item.get('score',0.)) for item in diag.get('top_two',()) if str(item.get('song_id','')).isdigit()}
        norm_reads=[normalize_catalog_title(t) for t in ocr_texts if normalize_catalog_title(t)]
        kana_reads=[normalize_kana_title(t) for t in ocr_texts if contains_kana(t) and len(normalize_kana_title(t))>=2]
        diff_code=str(('easy','normal','hard','expert','special').index(obs_diff)) if obs_diff in ('easy','normal','hard','expert','special') else None
        scored=[]
        for raw_sid,entry in self._catalog.items():
            if not str(raw_sid).isdigit() or not isinstance(entry,dict):continue
            sid=int(raw_sid)
            diff_meta=entry.get('difficulty',{}).get(diff_code,{}) if diff_code is not None else {}
            play_level=diff_meta.get('playLevel') if isinstance(diff_meta,dict) else None
            if diff_code is not None and isinstance(entry.get('difficulty'),dict) and diff_code not in entry['difficulty']:
                continue
            titles=[t for t in entry.get('musicTitle',[]) if t]
            if not titles:continue
            display_title=entry.get('musicTitle',[])[3] if len(entry.get('musicTitle',[]))>3 and entry.get('musicTitle',[])[3] else titles[0]
            band_names=self._bands.get(str(entry.get('bandId')),{}).get('bandName',[])
            band_name=band_names[3] if isinstance(band_names,list) and len(band_names)>3 and band_names[3] else (band_names[0] if isinstance(band_names,list) and band_names else '')
            score=0.
            reasons=[]
            if sid in diag_ids:
                score+=1.2
                reasons.append('OCR候选')
            if sid in top_two_scores and top_two_scores[sid]>=.55:
                score+=top_two_scores[sid]
                reasons.append('模板相近')
            best_sim=0.
            for t in titles:
                nt=normalize_catalog_title(t)
                if not nt:continue
                for nr in norm_reads:
                    if nr==nt:best_sim=1.
                    else:
                        best_sim=max(best_sim,similarity(nr,nt))
                        if len(nt)<=4 and len(nr)==len(nt):
                            overlap=sum(a_c==b_c for a_c,b_c in zip(nr,nt))/len(nt)
                            best_sim=max(best_sim,overlap*0.85)
                if contains_kana(t):
                    kt=normalize_kana_title(t)
                    for kr in kana_reads:
                        best_sim=max(best_sim,1. if kr==kt else similarity(kr,kt))
            if best_sim>=.35:
                score+=best_sim
                if 'OCR候选' not in reasons and best_sim>=.5:reasons.append('曲名相近')
            if obs_level is not None and play_level==obs_level:
                score+=.45
                reasons.append('Lv.%d'%obs_level)
            if score>=.45:
                scored.append((score,sid,dict(song_id=sid,title=display_title,band=band_name,
                                              level=play_level,diff=obs_diff or '',score=round(score,3),
                                              reason=' · '.join(reasons))))
        scored.sort(key=lambda item:(-item[0],item[1]))
        return dict(
            crop_png=buf.getvalue(),
            ocr_texts=ocr_texts[:4],
            difficulty=obs_diff or '',
            level=obs_level,
            stage=str(diag.get('stage') or ''),
            title_hash=hashlib.blake2b(a[round(.75*h):round(.803*h),round(.08*w):round(.437*w)].tobytes(),digest_size=16).digest(),
            candidates=[item[2] for item in scored[:limit]],
        )

    @staticmethod
    def _public_draw_read_padded(line,vpad,hpad,models):
        padded=cv2.copyMakeBorder(line,vpad,vpad,hpad,hpad,cv2.BORDER_CONSTANT,value=(255,255,255))
        reads=[]
        for model in models:
            if model is None:continue
            try:result,_=model(padded,use_det=False,use_cls=False)
            except (RuntimeError,OSError,ValueError):continue
            if result and len(result)==1 and str(result[0][0]).strip():
                reads.append((str(result[0][0]),float(result[0][1])))
        return reads

    def _public_draw_read_title(self,crop):
        """Same recognition models, raw whole-line output; no old decision gates.

        Uses balanced padding (5px vertical, 10px horizontal) so 25px-tall
        footer text keeps PP-OCRv4's expected glyph scale and avoids shrinking
        normal kana into small kana (e.g. アイウエ -> アィウエ). Retries the
        historical 16px border on the Japanese recognizer only when no primary
        read matches the catalog.
        """
        self.prepare_coop_recognition()
        line=self._coop_title_line(crop)
        if line is None:return []
        gray=cv2.cvtColor(line,cv2.COLOR_RGB2GRAY)
        yy,xx=np.where(gray<150)
        if len(xx)<2:return []
        tight=line[:,int(xx.min()):int(xx.max())+1]
        jp_reads=self._public_draw_read_padded(tight,5,10,(self._coop_japanese_ocr,))
        ch_reads=self._public_draw_read_padded(tight,5,10,(self._coop_level_ocr,))
        reads=jp_reads+ch_reads
        engines=['japanese']*len(jp_reads)+['multilingual']*len(ch_reads)
        index=getattr(self,'_public_title_index',None)
        if (self._coop_japanese_ocr is not None and index is not None
                and not any(index.candidates(text) for text,_ in reads)):
            jp_pad=self._public_draw_read_padded(tight,16,16,(self._coop_japanese_ocr,))
            reads.extend(jp_pad)
            engines.extend(['japanese']*len(jp_pad))
        self._public_draw_last_engines=engines
        return reads

    def recognize_public_draw(self,image):
        """Template top-two -> title OCR -> visible band disambiguation.

        In the known CN footer, an exact duplicate title can also be resolved
        by the selected difficulty and its independently observed chart level.
        """
        from public_draw_recognition import load_ad_templates,rank_templates,exact_template_ids,evaluate_ad_templates,title_candidates,disambiguate_band
        a=self._prepare(image);h,w=a.shape[:2]
        # Local recording-derived preparation footer, not the original's
        # disk-only manual ROI snapshot (whose runtime validity is unproven).
        footer_title_box=(round(.08*w),round(.75*h),round(.437*w),round(.803*h))
        title_box=footer_title_box
        configured,title_source=self._public_draw_region(('_ocr_region_manual','_ocr_region'),w,h)
        if configured:title_box=configured
        l,t,r,b=title_box
        title=a[t:b,l:r]
        band_box=getattr(self,'public_draw_band_box',None)
        configured_band,band_source=self._public_draw_region(('_ocr_region_band',),w,h)
        if configured_band:
            x,y,r,b=configured_band
            band_box=(x/w,y/h,r/w,b/h)
        band=None
        if _valid_box(band_box):
            l,t,r,b=band_box
            band=a[round(t*h):round(b*h),round(l*w):round(r*w)]
        # Identity pixels, rather than animated teammates, key the current
        # page cache. The caller resets this cache on room/page transitions.
        difficulty=self.coop_personal_difficulty(image)
        level_crop=a[round(.803*h):round(.846*h),round(.08*w):round(.15*w)]
        title_hash=hashlib.blake2b(title.tobytes(),digest_size=16).digest()
        manual=getattr(self,'_manual_public_draw',None)
        if manual is not None and self.public_draw_same_title(image,manual[0]):
            result=dict(song_id=manual[1],score=1.,difficulty=difficulty)
            self._public_draw_diagnostics=dict(stage='confirmed_manual',song_id=manual[1],difficulty=difficulty)
            return result
        key=(title_hash,difficulty,
             hashlib.blake2b(level_crop.tobytes(),digest_size=16).digest(),
             id(self._catalog),id(self._bands),tuple(band_box) if band is not None else None,
             hashlib.blake2b(band.tobytes(),digest_size=16).digest() if band is not None else None)
        cached=getattr(self,'_public_draw_cache',None)
        if cached and cached[0]==key and cached[1] is not None:return dict(cached[1])
        diagnostics=dict(stage='template',template_threshold=.80,
                         original_margin=.1,reads=[],title_roi_pixels=title_box,
                         title_roi_source=title_source or 'local recorded preparation footer',
                         band_roi_source=band_source,region_config_errors=dict(self._public_draw_region_errors),
                         text_candidate_threshold=.85,unresolved_policy='no identity')
        if not hasattr(self,'_public_ad_templates'):
            from runtime_paths import BUNDLED_RESOURCES
            folders=[self.base/'templates'/self.region/'music-ad',self.custom/'music-ad']
            # Friends builds keep immutable public seeds inside runtime_assets;
            # mutable catalog/chart caches live under a separate user directory.
            if (BUNDLED_RESOURCES/'public-library.json').is_file():
                folders.append(BUNDLED_RESOURCES/'templates'/self.region/'music-ad')
            self._public_ad_templates=load_ad_templates(dict.fromkeys(folders))
        if self.region=='cn':
            template_hit,ranked=evaluate_ad_templates(title,self._public_ad_templates)
        else:
            template_hit=None
            ranked=rank_templates(title,self._public_ad_templates)
        diagnostics['template_count']=sum(len(refs) for refs in self._public_ad_templates.values())
        diagnostics['template_fallback']='no readable templates' if not self._public_ad_templates else None
        diagnostics['top_two']=[dict(song_id=sid,score=score) for sid,score in ranked[:2]]
        result=None
        if getattr(self,'_public_title_index_catalog',None) is not self._catalog:
            from public_draw_recognition import TitleIndex
            self._public_title_index=TitleIndex(self._catalog)
            self._public_title_index_catalog=self._catalog
        exact_ids=({template_hit[0]} if template_hit else set()) if self.region=='cn' else exact_template_ids(title,self._public_ad_templates)
        aliases=set()
        for template_sid in exact_ids:
            for name in self._catalog.get(str(template_sid),{}).get('musicTitle',[]):
                aliases.update(self._public_title_index.exact.get(normalize_catalog_title(name),set()))
        diagnostics['exact_template_candidates']=sorted(aliases)
        diagnostics['template_acceptance']='CN verified high-width >.9; ordinary .8/.96/.1; whole-title and duplicate guards' if self.region=='cn' else 'unique complete grayscale ROI equality'
        if len(exact_ids)==1 and len(aliases)==1:
            sid=next(iter(aliases))
            result=dict(song_id=sid,score=template_hit[1] if template_hit else 1.,difficulty=difficulty)
            diagnostics['stage']='confirmed_template'
        if result is None and self.region=='cn' and title_box==footer_title_box:
            user_templates=self._get_public_user_title_templates()
            user_hit=user_templates.match(title) if user_templates is not None else None
            if user_hit is not None:
                user_key,user_score=user_hit
                user_ids=self._public_title_index.exact.get(user_key,set())
                learned_sid=None
                if len(user_ids)==1:
                    only_sid=next(iter(user_ids))
                    if difficulty:
                        obs_level=self._read_coop_level_line(level_crop)
                        if obs_level:
                            from coop_line_recognition import resolve_catalog_candidates
                            diagnostics['level']=obs_level[0]
                            learned_sid=resolve_catalog_candidates(user_ids,self._catalog,difficulty,obs_level[0],self.region)
                        else:
                            learned_sid=only_sid
                    else:
                        learned_sid=only_sid
                elif len(user_ids)>1 and difficulty:
                    obs_level=self._read_coop_level_line(level_crop)
                    if obs_level:
                        from coop_line_recognition import resolve_catalog_candidates
                        diagnostics['level']=obs_level[0]
                        learned_sid=resolve_catalog_candidates(user_ids,self._catalog,difficulty,obs_level[0],self.region)
                if learned_sid is not None:
                    result=dict(song_id=learned_sid,score=float(user_score),difficulty=difficulty)
                    diagnostics['stage']='confirmed_learned_template'
        if result is None:
            diagnostics['stage']='title_ocr'
            if getattr(self,'_public_title_index_catalog',None) is not self._catalog:
                from public_draw_recognition import TitleIndex
                self._public_title_index=TitleIndex(self._catalog)
                self._public_title_index_catalog=self._catalog
            candidates={}
            supported=set()
            best_conf={}
            self._public_draw_last_engines=None
            raw_reads=self._public_draw_read_title(title)
            engines=self._public_draw_last_engines if isinstance(self._public_draw_last_engines,list) and len(self._public_draw_last_engines)==len(raw_reads) else [None]*len(raw_reads)
            can_check_lv=bool(self.region=='cn' and difficulty and title_box==footer_title_box)
            for engine_tag,(text,confidence) in zip(engines,raw_reads):
                observed=self._public_title_index.candidates(text)
                diagnostics['reads'].append(dict(text=text,confidence=confidence,candidates=sorted(observed),engine=engine_tag))
                for sid,score in observed.items():
                    candidates[sid]=max(candidates.get(sid,0.),score)
                    best_conf[sid]=max(best_conf.get(sid,0.),float(confidence))
                    if score == 1.0 or (not can_check_lv and confidence >= .96):
                        supported.add(sid)
            sid=next(iter(candidates)) if len(candidates)==1 else None
            if sid is not None and sid not in supported:
                corroborated=False
                if can_check_lv and best_conf.get(sid,0.)>=.85 and candidates.get(sid,0.)>=.85:
                    level=self._read_coop_level_line(level_crop)
                    if level:
                        from coop_line_recognition import resolve_catalog_candidates
                        diagnostics['level']=level[0]
                        if resolve_catalog_candidates({sid},self._catalog,difficulty,level[0],self.region)==sid:
                            corroborated=True
                            diagnostics['stage']='confirmed_fuzzy_level'
                if not corroborated:
                    diagnostics["stage"]="weak_fuzzy_title"
                    sid=None
            if len(candidates)>1:
                # No band is drawn in the known footer. Only an explicitly
                # observed alternate layout may supply this disambiguation ROI.
                if band is not None:
                    band_text=self._public_draw_read_band(band)
                    diagnostics['band_text']=band_text
                    sid=disambiguate_band(candidates,band_text,self._catalog,self._bands)
                diagnostics['stage']='ambiguous_title' if sid is None else 'confirmed_band'
                if (band is None and self.region=='cn' and difficulty and
                        title_box==footer_title_box and any(
                            read['confidence']>=.96 and
                            self._public_title_index.exact.get(normalize_catalog_title(read['text']))==candidates.keys()
                            for read in diagnostics['reads'])):
                    level=self._read_coop_level_line(level_crop)
                    if level:
                        from coop_line_recognition import resolve_catalog_candidates
                        diagnostics['level']=level[0]
                        sid=resolve_catalog_candidates(candidates,self._catalog,difficulty,level[0],self.region)
                        if sid is not None:
                            diagnostics['stage']='confirmed_duplicate_level'
            if not candidates and can_check_lv:
                read_items=[(item.get('engine'),item['text'],item['confidence']) for item in diagnostics['reads']]
                if len(read_items)>=2:
                    level=self._read_coop_level_line(level_crop)
                    if level:
                        from coop_line_recognition import cross_model_complement_candidates
                        diagnostics['level']=level[0]
                        recovered=cross_model_complement_candidates(
                            read_items,self._public_title_index.exact,
                            self._catalog,difficulty,level[0],self.region)
                        if recovered is not None:
                            sid,_,comp_score=recovered
                            candidates={sid:min(comp_score,level[1])}
                            supported.add(sid)
                            diagnostics['stage']='confirmed_cross_model'
            if sid is not None:
                result=dict(song_id=sid,score=candidates[sid],difficulty=difficulty)
                if len(candidates)==1 and diagnostics['stage']=='title_ocr':diagnostics['stage']='confirmed_title'
        self._public_draw_diagnostics=diagnostics
        self._public_draw_cache=(key,dict(result)) if result else None
        return result

    def recognize_coop_preparation(self,image):
        """Read actual drawn title/level below the five player cards only."""
        self._coop_recognition_diagnostics=dict(stage='personal_difficulty',reads=[])
        difficulty=self.coop_personal_difficulty(image)
        if difficulty is None:return None
        self._coop_recognition_diagnostics.update(stage='title',difficulty=difficulty)
        a=self._prepare(image);h,w=a.shape[:2]
        crop=a[round(.75*h):round(.846*h),round(.08*w):round(.437*w)]
        key=(difficulty,hashlib.blake2b(crop.tobytes(),digest_size=16).digest())
        cached=getattr(self,'_coop_preparation_cache',None)
        if cached and cached[0]==key:
            if len(cached)>2:self._coop_recognition_diagnostics=cached[2].copy()
            self._coop_recognition_diagnostics['cache']=True
            return cached[1]
        history=getattr(self,'_coop_preparation_history',{})
        if key in history:
            self._coop_preparation_cache=(key,history[key])
            self._coop_recognition_diagnostics.update(stage='confirmed',cache=True,
                candidates=[history[key]['song_id']],level=history[key]['level'])
            return history[key]
        titles=getattr(self,'_coop_titles',self._titles)
        title_crop=a[round(.75*h):round(.803*h),round(.08*w):round(.437*w)]
        level_crop=a[round(.803*h):round(.846*h),round(.08*w):round(.15*w)]
        templates=self._get_coop_title_templates()
        template_hit=templates.match(title_crop) if templates is not None else None
        if template_hit:
            template_title,template_score=template_hit
            template_ids=titles.get(normalize_catalog_title(template_title),set())
            self._record_coop_title_read('template',template_title,template_score,titles)
            if template_ids:
                template_level=self._read_coop_level_line(level_crop)
                if template_level:
                    from coop_line_recognition import resolve_catalog_candidates
                    sid=resolve_catalog_candidates(template_ids,self._catalog,difficulty,template_level[0],self.region)
                    if sid is not None:
                        result=dict(song_id=sid,difficulty=difficulty,level=template_level[0],
                                    score=min(template_score,template_level[1]))
                        self._coop_recognition_diagnostics.update(stage='confirmed_template',
                            candidates=sorted(template_ids)[:8],level=template_level[0])
                        self._coop_preparation_cache=(key,result,self.coop_recognition_diagnostics)
                        self._remember_coop_preparation(key,result)
                        return result
        # Both reads are recognition-only on independent single lines. A
        # confident unique title and exact Lv can bypass text detection.
        fast_title=self._read_coop_japanese_title(title_crop)
        fast_ids=titles.get(normalize_catalog_title(fast_title[0]),set()) if fast_title else set()
        if not fast_ids:
            short_title=self._read_coop_short_title(title_crop)
            short_ids=titles.get(normalize_catalog_title(short_title[0]),set()) if short_title else set()
            if short_ids:fast_title,fast_ids=short_title,short_ids
        fast_kana=False
        if not fast_ids and titles is getattr(self,'_coop_titles',None):
            from coop_line_recognition import exact_catalog_line
            kana_titles=getattr(self,'_coop_kana_titles',{})
            kana_norm=lambda value:normalize_kana_title(value,normalize_catalog_title)
            best_kana=None
            for item in self._coop_recognition_diagnostics.get('reads',()):
                if item.get('engine') not in ('japanese','japanese_balanced','japanese_padded'):
                    continue
                text,confidence=item['text'],float(item['confidence'])
                if not contains_kana(text):continue
                key_kana=kana_norm(text)
                if len(key_kana)<2:continue
                if exact_catalog_line(text,confidence,kana_titles,kana_norm,allow_ambiguous=True):
                    ids=kana_titles.get(key_kana,set())
                    if ids and (best_kana is None or confidence>best_kana[1]):
                        best_kana=(text,confidence,ids)
            if best_kana is not None:
                fast_title=(best_kana[0],best_kana[1])
                fast_ids=best_kana[2]
                fast_kana=True
        if fast_ids:
            self._coop_recognition_diagnostics.update(stage='level',candidates=sorted(fast_ids)[:8])
            fast_level=self._read_coop_level_line(level_crop)
            if fast_level:
                from coop_line_recognition import resolve_catalog_candidates
                level=fast_level[0]
                sid=resolve_catalog_candidates(fast_ids,self._catalog,difficulty,level,self.region)
                code=str(('easy','normal','hard','expert','special').index(difficulty))
                result=None
                if sid is not None:
                    result=dict(song_id=sid,difficulty=difficulty,level=level,score=min(fast_title[1],fast_level[1]))
                self._coop_recognition_diagnostics.update(
                    stage=('confirmed_kana' if fast_kana else 'confirmed') if result else 'catalog_conflict',
                    level=level)
                self._coop_preparation_cache=(key,result,self.coop_recognition_diagnostics)
                if result is not None:
                    self._remember_coop_preparation(key,result)
                    if not fast_kana:
                        self._learn_coop_title(title_crop,fast_title[0],min(fast_title[1],fast_level[1]))
                return result
        texts=self._run_ocr(crop)
        for text,x,y,score in [item for item in texts if item[2]<.62][:2]:
            self._record_coop_title_read('detector',text,score,titles)
        identities=set()
        # A long English title can be split into overlapping OCR boxes (the
        # captured HOWLING / GAMBITION repeats the final G). Join only exact
        # shared characters; never fuzzy-match a different title.
        self._coop_recognition_diagnostics['stage']='detector_fallback'
        fragments=sorted((x,normalize_catalog_title(text),score) for text,x,y,score in texts
                         if score>=.92 and y<.62 and not _normalize(text).startswith('lv'))
        combined={''}
        for x,fragment,score in fragments:
            joined=set()
            for prefix in combined:
                joined.add(prefix+fragment)
                for overlap in range(1,min(3,len(prefix),len(fragment))+1):
                    if prefix[-overlap:]==fragment[:overlap]:joined.add(prefix+fragment[overlap:])
            combined=joined
        for title in combined:identities.update(titles.get(title,set()))
        japanese=None
        if not identities:
            japanese=fast_title
            if japanese:identities.update(titles.get(normalize_catalog_title(japanese[0]),set()))
        levels={int(match[1]) for text,x,y,score in texts if score>=.9
                for match in [re.fullmatch(r'lv(\d+)',_normalize(text))] if match}
        result=None
        if identities and len(levels)==1:
            from coop_line_recognition import resolve_catalog_candidates
            level=next(iter(levels))
            sid=resolve_catalog_candidates(identities,self._catalog,difficulty,level,self.region)
            code=str(('easy','normal','hard','expert','special').index(difficulty))
            if sid is not None:
                confidence=japanese[1] if japanese else min(score for x,text,score in fragments) if fragments else 0.
                result=dict(song_id=sid,difficulty=difficulty,level=level,score=confidence)
        complementary=False
        if result is None and not identities:
            # Exact complete-line and detector proofs have both failed. Only
            # complementary independent substitutions may reach this branch.
            from coop_line_recognition import complementary_catalog_lines
            observed_level=self._read_coop_level_line(level_crop)
            if observed_level and (not levels or levels=={observed_level[0]}):
                recovered=complementary_catalog_lines(self._coop_recognition_diagnostics['reads'],
                    titles,self._catalog,difficulty,observed_level[0],self.region)
                if recovered:
                    sid,title=recovered
                    comp_confs=[read['confidence'] for read in self._coop_recognition_diagnostics['reads']
                                if read['engine'] in ('japanese','multilingual')]
                    result=dict(song_id=sid,difficulty=difficulty,level=observed_level[0],
                        score=min([observed_level[1]]+comp_confs))
                    complementary=True
                    identities={sid};levels={observed_level[0]}
                else:
                    from coop_line_recognition import cross_model_complement_candidates
                    read_items=[('japanese' if str(read.get('engine','')).startswith('japanese') else 'multilingual',
                                 read['text'],read['confidence'])
                                for read in self._coop_recognition_diagnostics['reads']
                                if read.get('engine') in ('japanese','japanese_balanced','japanese_padded','multilingual','detector')]
                    recovered_cross=cross_model_complement_candidates(
                        read_items,titles,self._catalog,difficulty,observed_level[0],self.region)
                    if recovered_cross:
                        sid,title,comp_score=recovered_cross
                        result=dict(song_id=sid,difficulty=difficulty,level=observed_level[0],
                            score=min(observed_level[1],comp_score))
                        complementary=True
                        identities={sid};levels={observed_level[0]}
        self._coop_recognition_diagnostics.update(stage='confirmed' if result else
            ('title_unconfirmed' if not identities else 'level_unconfirmed' if len(levels)!=1 else 'catalog_conflict'),
            candidates=sorted(identities)[:8],levels=sorted(levels)[:8])
        if complementary:self._coop_recognition_diagnostics['stage']='confirmed_complementary'
        self._coop_preparation_cache=(key,result,self.coop_recognition_diagnostics)
        if result is not None:
            self._remember_coop_preparation(key,result)
            proved_titles={title for title in combined if sid in titles.get(title,set())}
            level_confidence=min((score for text,x,y,score in texts
                if re.fullmatch(r'lv(\d+)',_normalize(text))),default=0.)
            if len(proved_titles)==1 and not complementary:
                self._learn_coop_title(title_crop,next(iter(proved_titles)),min(result['score'],level_confidence))
        return result

    def _remember_coop_preparation(self,key,result):
        # Exact bounded footer pixels only, never fuzzy title/portrait reuse.
        history=getattr(self,'_coop_preparation_history',{})
        history[key]=result
        while len(history)>8:history.pop(next(iter(history)))
        self._coop_preparation_history=history

    def song(self,image,manual=False):
        selected=self.recognize_selection(image)
        if selected:return selected['song_id'],selected['score']
        if any(_normalize(text) in {'选择乐曲','歌曲选择','楽曲選択'} for text,x,y,score in self.texts(image)):
            return None  # A failed selected-card check must not choose a list row.
        # Every independently visible song must agree. A list of several songs
        # is not evidence of selection; manual=True does not bypass this check.
        a=self._prepare(image);frame=_gray(a)
        hits=self._jacket_hits(a)
        for sid,templates in self.songs.items():
            hit=self._match(frame,templates)
            if hit and hit[0]>=.90:hits[sid]=max(hits.get(sid,0),hit[0])
        if len(hits)>1:return None
        # OCR may contain additional song titles even if only one jacket matched.
        ocr_ids={}
        for text,x,y,score in self.texts(image):
            ids=self._titles.get(_normalize(text),set())
            if len(ids)==1 and score>=.90:
                sid=next(iter(ids));ocr_ids[sid]=max(ocr_ids.get(sid,0),score)
        if len(set(hits)|set(ocr_ids))>1:return None
        hits.update(ocr_ids)
        return next(iter(hits.items())) if len(hits)==1 else None

    def recognize_selection(self,image,diagnostics=None):
        """Identify the selected CN/JP song-list card, never an arbitrary row.

        Require a known song-list heading and mode, selected difficulty and
        matching level. Use the large jacket when it matches, or corroborate
        the highlighted title and band when a regional cover is unavailable.
        Ambiguous identities do not authorize touch or a mode change.
        """
        if diagnostics is not None:diagnostics.clear()
        a=self._prepare(image);h,w=a.shape[:2]
        if abs(w/h-16/9)>.035:return None
        l,t,r,b=self.content_box
        texts=[(text,(x-l)/(r-l),(y-t)/(b-t),score) for text,x,y,score in self.texts(image)]
        heading=any(_normalize(text) in {'选择乐曲','歌曲选择','楽曲選択'} and x<.4 and y<.16 and score>=.9 for text,x,y,score in texts)
        if not heading:return None
        modes={'挑战演出':'challenge','チャレンジライブ':'challenge','自由演出':'free','单人演出':'free','フリーライブ':'free','协力演出':'multi','協力ライブ':'multi','排练':'practice','リハーサル':'practice'}
        visible_modes={mode for text,x,y,score in texts for label,mode in modes.items() if _normalize(text)==_normalize(label) and x<.4 and y<.16 and score>=.9}
        if len(visible_modes)!=1:return None
        labels={'easy':'easy','normal':'normal','hard':'hard','expert':'expert','special':'special'}
        choices=[]
        hsv=cv2.cvtColor(a,cv2.COLOR_RGB2HSV)
        for text,x,y,score in texts:
            key=labels.get(_normalize(text))
            if key is None or not(.45<x<.95 and .65<y<.88 and score>=.9):continue
            x1,x2=round((x-.026)*w),round((x+.026)*w)
            y1,y2=round((y-.085)*h),round((y-.035)*h)
            patch=hsv[max(0,y1):min(h,y2),max(0,x1):min(w,x2)]
            if patch.size:
                colour=float(((patch[:,:,1]>115)&(patch[:,:,2]>90)).mean())
                choices.append((colour,key))
        choices.sort(reverse=True)
        if not choices or choices[0][0]<.45 or (len(choices)>1 and choices[0][0]-choices[1][0]<.25):return None
        difficulty=choices[0][1]
        # This calibrated layout is shared by the supplied genuine song-list
        # captures. It deliberately excludes other list rows and account/HUD.
        self._refresh_jackets()
        jackets = self.jackets
        refs=np.asarray([ref for sid,ref in jackets],dtype=np.float32)
        scores={}
        layouts=[(0,0,320),(-2,0,320),(2,0,320),(0,-2,320),(0,2,320),(0,0,316),(0,0,324)]
        # Normal song selection has a 2..4px shifted art edge and a separate
        # white ranking footer, unlike the challenge-page purple border.
        layouts += [(dx,dy,size) for dx,dy in ((2,0),(3,0),(3,1),(4,2)) for size in (320,322,324)]
        for dx,dy,size in layouts if jackets else ():
            cx=840+dx;cy=280+dy;half=size/2
            crop=a[round((cy-half)*h/720):round((cy+half)*h/720),round((cx-half)*w/1280):round((cx+half)*w/1280)]
            if not crop.size:continue
            descriptor=cv2.resize(crop,(32,32)).astype(np.float32)
            values=1-np.abs(refs-descriptor).mean(axis=(1,2,3))/128
            for index in np.flatnonzero(values>=.80):
                sid=jackets[int(index)][0];scores[sid]=max(scores.get(sid,0.),float(values[index]))
        ranked=sorted(scores.items(),key=lambda pair:pair[1],reverse=True)
        code=str(['easy','normal','hard','expert','special'].index(difficulty))
        levels={int(_normalize(text)) for text,x,y,confidence in texts if _normalize(text).isdigit() and .90<x<.99 and .59<y<.71 and confidence>=.9}
        if len(levels)!=1:return None
        level=next(iter(levels))
        # Only a title in the highlighted pink row can contradict the jacket.
        # OCR that reads an unfamiliar glyph supplies no identity evidence.
        selected_ids=set()
        for text,x,y,confidence in texts:
            if .17<x<.45 and .42<y<.51 and confidence>=.85:
                selected_ids.update(self._titles.get(_normalize(text),set()))
        # Limited-event editions may have byte-identical art but distinct title
        # prefixes/SP levels. Never collapse them to the first asset's ID.
        if not ranked or ranked[0][1]<.90:
            # Some CN covers differ completely from the local asset. Accept a
            # unique title only inside the highlighted row, with its band,
            # play level, difficulty and selection-page mode independently read.
            if len(selected_ids)!=1:return None
            sid=next(iter(selected_ids))
            meta=self._catalog.get(str(sid),{})
            if meta.get('difficulty',{}).get(code,{}).get('playLevel')!=level:return None
            panel=hsv[round(.424*h):round(.536*h),round(.163*w):round(.432*w)]
            pink=(panel[:,:,0]>154)&(panel[:,:,0]<179)&(panel[:,:,1]>100)&(panel[:,:,2]>115)
            if not pink.size or pink.mean()<.45:return None
            names={_normalize(v) for v in self._bands.get(str(meta.get('bandId')),{}).get('bandName',[]) if v}
            title_scores=[c for text,x,y,c in texts if .17<x<.45 and .44<y<.503 and c>=.92 and sid in self._titles.get(_normalize(text),())]
            band_scores=[c for text,x,y,c in texts if .17<x<.45 and .502<y<.542 and c>=.92 and _normalize(text) in names]
            if not title_scores or not band_scores:return None
            score=min(max(title_scores),max(band_scores))
            return dict(song_id=sid,difficulty=difficulty,mode=next(iter(visible_modes)),level=level,
                        score=score,confidence=score,confidence_kind='ocr_title_and_band',page='song_selection',
                        evidence=['selection heading','highlighted title and band','coloured difficulty','catalog level'])
        contenders=[(sid,score) for sid,score in ranked if score>=.90 and ranked[0][1]-score<.10]
        if selected_ids and contenders and selected_ids.isdisjoint(sid for sid,score in contenders):
            if diagnostics is not None:
                def title(sid):
                    names=self._catalog.get(str(sid),{}).get('musicTitle',[])
                    preferred=3 if self.region=='cn' else 0
                    return (names[preferred] if len(names)>preferred and names[preferred] else next((name for name in names if name),''))
                diagnostics.update(code='selected_title_jacket_conflict',
                    screen_titles=sorted({text for text,x,y,c in texts if .17<x<.45 and .42<y<.51 and c>=.85 and self._titles.get(_normalize(text),set())}),
                    screen_song_ids=sorted(selected_ids),
                    jacket_songs=[dict(song_id=sid,title=title(sid)) for sid,score in contenders])
            # This is the same rejection the existing identity intersection
            # would perform below. Report it without relaxing any threshold.
            return None
        contenders=[(sid,score) for sid,score in contenders if self._catalog.get(str(sid),{}).get('difficulty',{}).get(code,{}).get('playLevel')==level]
        if selected_ids:contenders=[(sid,score) for sid,score in contenders if selected_ids=={sid}]
        if len(contenders)!=1:return None
        sid,score=contenders[0]
        return dict(song_id=int(sid),difficulty=difficulty,mode=next(iter(visible_modes)),
                    level=level,score=score,confidence=score,confidence_kind='template_similarity',page='song_selection',
                    evidence=['selection heading','main jacket corroborated by selected title/level','coloured difficulty','catalog level'])

    def recognize_selected_chart(self,image,book=None,region=None,diagnostics=None):
        """Structured identity, optional gate and caller-owned per-frame reason.

        diagnostics is cleared on every call, including wrong-region/failed
        frames. No sticky last-error state or different recognition threshold.
        """
        if diagnostics is not None:diagnostics.clear()
        if region is not None and region!=self.region:return None
        result=self.recognize_selection(image,diagnostics=diagnostics)
        if result is None:return None
        if book is not None:
            if result['difficulty'] not in book.difficulties(result['song_id']):return None
            metadata=book._metadata.get(str(result['song_id']),{})
            code=str(['easy','normal','hard','expert','special'].index(result['difficulty']))
            if metadata.get('difficulty',{}).get(code,{}).get('playLevel')!=result['level']:return None
        return result

    def _record(self,image,box,folder,name):
        if not re.fullmatch(r'[\w\-\u4e00-\u9fff]+',str(name)):raise ValueError('Invalid template name')
        if not _valid_box(box):raise ValueError('box must be normalized xyxy')
        # Recording box refers to original screenshot, then transforms to content.
        l,t,r,b=self.content_box
        if not (l<=box[0]<box[2]<=r and t<=box[1]<box[3]<=b):raise ValueError('Crop lies outside calibrated content')
        normalized=((box[0]-l)/(r-l),(box[1]-t)/(b-t),(box[2]-l)/(r-l),(box[3]-t)/(b-t))
        a=self._prepare(image);h,w=a.shape[:2]
        x1,y1,x2,y2=[round(v*s) for v,s in zip(normalized,(w,h,w,h))]
        crop=a[y1:y2,x1:x2]
        if min(crop.shape[:2])<4 or _gray(crop).std()<3:raise ValueError('Crop needs visible distinctive detail')
        path=self.custom/folder/(str(name)+'.png');path.parent.mkdir(parents=True,exist_ok=True)
        Image.fromarray(crop).save(path)
        if folder=='buttons':
            path.with_suffix('.json').write_text(json.dumps({'box':normalized}),encoding='utf-8')
            self.button_boxes[name]=normalized
        target=self.buttons if folder=='buttons' else self.songs
        target[name]=[_gray(crop)]
        return path

    def record_button(self,image,name,box):return self._record(image,box,'buttons',name)

    def record_song(self,image,song_id,box):
        if isinstance(song_id,bool) or int(song_id)<=0:raise ValueError('song_id must be positive')
        return self._record(image,box,'songs',int(song_id))

    def sync_detector(self,lanes,y,sensitivity=.3,**kwargs):
        return SyncDetector(lanes,y,sensitivity,**kwargs)

    def note_detector(self,lanes,y,sensitivity):
        # Lane coordinates already refer to the original screenshot, matching taps.
        return NoteDetector(lanes,y,sensitivity)

class NoteDetector:
    """Arm after 5 stable frames, then latch once a localized moving note arrives.

    Calibration must be fed while the lane is empty, before the first note.
    Call reset for each song. Static starting UI and global flashes cannot trigger.
    sensitivity: 0..1, higher means easier triggering. No timing prediction.
    """
    def __init__(self, lanes, y, sensitivity=.5):
        if not lanes or any(not 0 < x < 1 for x in lanes) or not 0 < y < 1:
            raise ValueError('lanes and y must be normalized within (0,1)')
        if not 0 <= sensitivity <= 1:
            raise ValueError('sensitivity must be within [0,1]')
        self.lanes, self.y, self.sensitivity = list(lanes), y, sensitivity
        self.reset()

    def reset(self):
        self.previous = self.baseline = None
        self.stable = self.pending = 0
        self.armed = self.triggered = False

    def feed(self, image):
        if self.triggered:
            return False
        frame = _gray(image).astype('float32')
        h,w = frame.shape
        if self.previous is None or self.previous.shape != frame.shape:
            self.reset()
            self.previous = frame
            self.baseline = frame.copy()
            return False
        motion = np.abs(frame-self.previous)
        # Global transitions must settle and calibrate again.
        if float((motion > 25).mean()) > .30:
            self.reset()
            self.previous = frame
            self.baseline = frame.copy()
            return False
        patches=[]
        for lane in self.lanes:
            x,y = round(lane*w), round(self.y*h)
            rx,ry = max(3,round(w*.016)),max(3,round(h*.018))
            patches.append((slice(max(0,y-ry),min(h,y+ry)),slice(max(0,x-rx),min(w,x+rx))))
        moving = max(float(motion[p].mean()) for p in patches)
        if not self.armed:
            self.stable = self.stable+1 if moving < 4 else 0
            self.baseline = frame.copy()
            self.armed = self.stable >= 5
        else:
            threshold = 34-24*self.sensitivity
            changed = max(float(np.abs(frame[p]-self.baseline[p]).mean()) for p in patches)
            self.pending = self.pending+1 if changed > threshold else 0
            if self.pending >= 2 and moving > 1.5:
                self.triggered = True
        self.previous = frame
        return self.triggered



def load_recognizer(base=DEFAULT_BASE,region='cn',custom=None):
    return Vision(base,region,custom)

load=load_recognizer

class SyncDetector:
    """Track colored note bars in perspective lanes; predict judgment crossing.

    feed_at timestamps must use the same monotonic clock as playback, and refer
    to frame acquisition (not the start of an arbitrarily slow screenshot call).
    No screen-difference trigger is used. Missing/ambiguous tracks yield None.
    y is the touch/judgment target; detect_y moves the observation band and
    gates when a prediction may be emitted. Defaults .795/.3 preserve the
    tested cyan skin. Keep detect_y at or above .55*y and no higher than y.
    Sensitivity makes small changes to brightness, stripe coverage, and fit
    tolerance; it does not alter timestamps, speed, or the required frame count.
    palette='extended' explicitly adds pink/yellow hue masks, retaining all
    motion checks. This fallback and green first-hold sync are not game-verified;
    keep 'cyan' for the tested skin and stop safely when no prediction appears.
    """
    def __init__(self,lanes,y,sensitivity=.3,vanish=(.5,.035),horizon=.05,detect_y=.795,palette="cyan"):
        if not lanes or not 0<y<1 or any(not 0<x<1 for x in lanes):
            raise ValueError('Expected normalized original-screen lane coordinates')
        if not 0<=sensitivity<=1 or not 0<detect_y<1:
            raise ValueError('sensitivity must be [0,1], detect_y within (0,1)')
        if palette not in ('cyan','extended'):raise ValueError('Unsupported note palette')
        self.lanes=list(lanes);self.y=float(y);self.sensitivity=float(sensitivity)
        self.detect_y=float(detect_y);self.palette=palette
        # .795/.3 preserve the real-device validated observation band exactly.
        shift=self.detect_y-.795
        self.observation_band=(max(self.y*.25,self.y*.55+shift),
                               min(self.y*1.02,self.y*.99+shift))
        self.brightness_threshold=round(175-20*(self.sensitivity-.3))
        self.white_threshold=round(225-10*(self.sensitivity-.3))
        self.bar_fraction=.72-.10*(self.sensitivity-.3)
        self.residual_limit=.012+.004*(self.sensitivity-.3)
        self.vanish=vanish;self.horizon=float(horizon)
        self.reset()

    def reset(self):
        self.tracks={};self.last_time=None;self.triggered=False
        self.last_candidates=[];self.last_prediction=None

    def _lane_strips(self, width, height):
        # These pixel locations depend on calibration and image size only.
        # Sample the exact same integer pixels in a single NumPy pass per lane.
        key = (width, height, self.observation_band, self.y, self.vanish, tuple(self.lanes))
        if getattr(self, '_strip_key', None) == key:
            return self._strips
        start, stop = (round(height * y) for y in self.observation_band)
        rows = np.arange(start, stop)
        vx, vy = self.vanish
        factors = [(py/height-vy)/(self.y-vy) for py in range(start, stop)]
        radii = np.array([max(4, round(width*.032*factor)) for factor in factors], dtype=int)
        strips = []
        for endpoint in self.lanes:
            centers = np.array([round((vx+(endpoint-vx)*factor)*width) for factor in factors], dtype=int)
            left = np.maximum(0, centers-radii)
            right = np.minimum(width, centers+radii+1)
            widths = right-left
            offsets = np.arange(max(0, widths.max(initial=0)))
            columns = np.clip(left[:, None] + offsets, 0, width-1)
            strips.append((rows, centers, widths, columns, offsets < widths[:, None]))
        self._strip_key, self._strips = key, strips
        return strips

    def candidates(self,image):
        a=_rgb(image);h,w=a.shape[:2]
        hsv=cv2.cvtColor(a,cv2.COLOR_RGB2HSV)
        # Thin cyan/green note bars. Bright scenery alone is insufficient.
        mask=cv2.inRange(hsv,np.array([35,65,self.brightness_threshold],dtype=np.uint8),np.array([105,255,255],dtype=np.uint8))
        if self.palette=='extended':
            # Explicit opt-in for unvalidated pink/yellow skins; never weaken
            # temporal/perspective evidence or fall back to screen differences.
            for low,high in ((15,34),(130,179)):
                mask |= cv2.inRange(hsv,np.array([low,65,self.brightness_threshold],dtype=np.uint8),np.array([high,255,255],dtype=np.uint8))
        colored=mask>0
        kernel=np.ones((1,max(3,round(w*.012))),np.uint8)
        mask=cv2.morphologyEx(mask,cv2.MORPH_OPEN,kernel)
        count,labels,stats,centers=cv2.connectedComponentsWithStats(mask)
        out=[]
        vx,vy=self.vanish
        for i in range(1,count):
            x,y,bw,bh,area=stats[i];cx,cy=centers[i];yn=cy/h
            if not self.y*.25<yn<self.y*1.02:continue
            if bw<max(8,w*.012) or bw>w*.24 or bh>max(8,h*.018) or bw/max(1,bh)<5:continue
            # Perspective projects each expected judgment position toward the
            # fixed vanishing point. Track only notes near those paths.
            factor=(yn-vy)/(self.y-vy)
            expected=[vx+(lane-vx)*factor for lane in self.lanes]
            lane=min(range(len(expected)),key=lambda j:abs(cx/w-expected[j]))
            if abs(cx/w-expected[lane])>max(.018,.034*factor):continue
            # Note widths grow with depth. Reject stage lines and tiny specks.
            if not max(7,w*.07*factor)<bw<w*.22*max(.18,factor):continue
            out.append((lane,float(yn),float(cx/w),float(bw/w)))
        # Local lane strips survive white cores joining the oval/hold effects.
        bright=((hsv[:,:,2]>self.white_threshold)&(hsv[:,:,1]<75)) | (mask>0)
        start, stop = (round(h * y) for y in self.observation_band)
        clear_rows = bright[start:stop].mean(axis=1) <= .40
        for lane, (rows, centers_x, widths, columns, valid) in enumerate(self._lane_strips(w, h)):
            bright_count = (bright[rows[:, None], columns] & valid).sum(axis=1)
            color_count = (colored[rows[:, None], columns] & valid).sum(axis=1)
            good = (widths >= 8) & clear_rows
            good &= bright_count / np.maximum(widths, 1) > self.bar_fraction
            good &= color_count / np.maximum(widths, 1) > .10
            for i in np.flatnonzero(good):
                out.append((lane, float(rows[i])/h, float(centers_x[i])/w, float(widths[i])/w))
        # Upper/lower colored rims of one bar can form two components.
        merged=[]
        for item in sorted(out,key=lambda q:(q[0],q[1])):
            if merged and item[0]==merged[-1][0] and abs(item[1]-merged[-1][1])<.012:
                prev=merged[-1];merged[-1]=(item[0],(item[1]+prev[1])/2,(item[2]+prev[2])/2,max(item[3],prev[3]))
            else:merged.append(item)
        return merged

    def feed_at(self,image,capture_time):
        if self.triggered:return None
        now=float(capture_time)
        if not np.isfinite(now):raise ValueError('Finite monotonic timestamp required')
        if self.last_time is not None and now<=self.last_time:return None
        if self.last_time is not None and now-self.last_time>.25:self.tracks={}
        self.last_time=now
        candidates=self.candidates(image);self.last_candidates=candidates
        predictions=[];updated={}
        # Follow the nearest-to-judgment bar for each expected first-note lane.
        for lane in range(len(self.lanes)):
            found=[c for c in candidates if c[0]==lane]
            history=self.tracks.get(lane,[])
            if not found:
                if history and now-history[-1][0]<.18:updated[lane]=history
                continue
            if history:
                dt=now-history[-1][0]
                viable=[c for c in found if .001<c[1]-history[-1][1]<min(.35,max(.10,dt*12.0))]
                stationary=[c for c in found if abs(c[1]-history[-1][1])<=.002]
                if viable:
                    target=min(viable,key=lambda c:abs(c[1]-history[-1][1]))
                elif stationary and dt<.15:
                    # Video consumers can observe one decoded frame repeatedly.
                    # Keep motion history without treating a duplicate as motion
                    # or erasing three-frame evidence at every repeated frame.
                    updated[lane]=history
                    continue
                elif dt<.18:
                    updated[lane]=history
                    continue
                else:
                    history=[];target=max(found,key=lambda c:c[1])
            else:target=max(found,key=lambda c:c[1])
            history=(history+[(now,target[1])])[-5:];updated[lane]=history
            if len(history)<3 or history[-1][0]-history[0][0]<.025:continue
            times=np.array([p[0]-now for p in history]);ys=np.array([p[1] for p in history])
            velocity,intercept=np.polyfit(times,ys,1)
            if not .12<velocity<12.0:continue
            residual=float(np.max(np.abs(ys-(velocity*times+intercept))))
            if residual>self.residual_limit:continue
            if history[-1][1]<max(self.y*.25,self.detect_y-.10):continue
            remaining=(self.y-intercept)/velocity
            if not -.025<=remaining<=self.horizon:continue
            # Estimate acceleration only with enough samples. Accept a local
            # quadratic when it fits and stays physically monotonic.
            if len(history)>=4:
                acc,speed,pos=np.polyfit(times,ys,2)
                roots=np.roots([acc,speed,pos-self.y]) if abs(acc)>.01 else []
                valid=[float(r.real) for r in roots if abs(r.imag)<1e-6 and -.025<=r.real<=self.horizon and speed+2*acc*r.real>.12]
                if valid:remaining=min(valid,key=abs)
            predictions.append(now+remaining)
        self.tracks=updated
        if predictions:
            self.triggered=True;self.last_prediction=min(predictions)
            return self.last_prediction
        return None

    def feed(self,image):
        import time
        return self.feed_at(image,time.perf_counter()) is not None
