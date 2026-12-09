"""Evidence-bound identity profiles for additional CN challenge songs.

No route, input, device, or paid-start actions. Unseen/unreviewed pages remain
unknown. All crops are from explicitly reviewed real frames; common templates
are reused only after matching that same ROI on a reviewed target-song frame.
"""
from dataclasses import dataclass,asdict
from pathlib import Path
import copy,hashlib,json
import cv2
import numpy as np
from PIL import Image
from songbook import DIFFICULTIES,read_chart
from challenge_streak import ChallengeObserver,ChallengeError,PRESETS

IDENTITY_KEYS={'selection_song','selection_jacket','selection_level','cost_song','cost_jacket',
               'cost_difficulty','cost_level','final_song','final_expert','final_level',
               'result_song','result_expert','overview_song'}
PAGE_KEYS={
 'selection':('header','selection_song','selection_jacket','selection_expert','selection_level','selection_confirm'),
 'cost':('cost_title','cost_row200','cost_radio200','cost_confirm','cost_song','cost_jacket','cost_difficulty','cost_level'),
 'final':('header','final_title','final_song','final_expert','final_level','final_cost200','final_start'),
 'result':('result_header','result_song','result_expert','result_labels'),
 'overview':('overview_header','overview_song','result_expert','overview_rewards','overview_details'),
 'exp':('result_header','result_song','result_expert','exp_labels','exp_next'),
 'points':('result_header','result_song','result_expert','points_labels','points_retry')}


def _sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# Explicit alternate wire encodings, not a general "same ID" exception.
# 2026-11-15: live https://bestdori.com/api/charts/{id}/expert.json matched
# normalized JSON in verification/portable-seed-20261115-022841 exactly;
# visible hit totals also matched the reviewed target profiles (856 / 637).
# SSMC generated from the common JSON rows reproduced every Touch event.
VERIFIED_PUBLIC_ENCODINGS = {
    (448, 'expert'): {
        'reviewed_ssmc': 'ecd67bbcd6bef0fa9ca96ac1ca7aa5aaaa585470fa665240f37854a31b5e2c7d',
        'json': '35ca0324405b6af66d7dbd5a2c498df8f10fade69b489fa4565e9e15a79cd912',
        'generated_ssmc': '19654d44ac1a117442be0b6edd84b74af24e0148397b3d077760f4331aa8e3f9'},
    (570, 'expert'): {
        'reviewed_ssmc': '51a90adee6c87af31725acef7350e5b1424e1e5af1c4d81cad50ec367deccb46',
        'json': 'e52ca383c1fa427c1348e046d3f46f1205036310fd2bd88e11d4128bc50eedab',
        'generated_ssmc': 'f4e276a0b591ca1cb255a825270a5bc31c8fda7ebdf3afc7050486b23cd19c9a'},
}


def _verified_public_encoding(book, current, target):
    evidence = VERIFIED_PUBLIC_ENCODINGS.get((current.song_id, current.diff))
    if (evidence is None or target.get('chart_sha256') != evidence['reviewed_ssmc'] or
            current.chart_sha256 != evidence['generated_ssmc']):
        return False
    getter = getattr(type(book), 'official_chart_path', None)
    source = getter(book, current.song_id, current.diff) if getter else None
    if source is None:return False
    try:
        raw = json.loads(Path(source).read_text('utf-8-sig'))
        normalized = json.dumps(raw, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
        return hashlib.sha256(normalized).hexdigest() == evidence['json']
    except (OSError, ValueError, TypeError):
        return False

@dataclass(frozen=True)
class TargetSpec:
    song_id:int
    diff:str
    title:str
    level:int
    expected_notes:int
    chart_sha256:str
    chart_path:str
    @classmethod
    def from_book(cls,book,song_id,diff):
        if type(song_id) is not int or song_id<=0 or diff not in DIFFICULTIES:raise ChallengeError('Invalid target identity')
        path=getattr(book,'_charts',{}).get((song_id,diff))
        if path is None:
            getter = getattr(type(book), 'upstream_chart_path', None)
            if getter is not None:path = getter(book, song_id, diff)
        if path is None:raise ChallengeError('Target requires a real local SSMC chart')
        read_chart(path);meta=book._metadata[str(song_id)]
        from judgment_count import judgment_count
        notes=judgment_count(book,song_id,diff)
        if notes is None:raise ChallengeError('Target judgment total is unknown; SSMC rows are not judgment counts')
        level=meta.get('difficulty',{}).get(str(DIFFICULTIES.index(diff)),{}).get('playLevel')
        if type(level) is not int or level<=0:raise ChallengeError('Target level metadata is unknown')
        titles=[x for x in meta.get('musicTitle',[])[3:4] if x] or [x for x in meta.get('musicTitle',[]) if x]
        if not titles:raise ChallengeError('Target title metadata is unknown')
        return cls(song_id,diff,titles[0],level,notes,_sha(path),str(Path(path).resolve()))

@dataclass(frozen=True)
class ReviewedFrame:
    path:object
    song_id:int
    diff:str
    page:str
    reviewed_by:str
    note:str
    expected_sha256:str=''
    def read(self,target):
        if (self.song_id,self.diff)!=(target.song_id,target.diff) or self.page not in PAGE_KEYS:
            raise ChallengeError('Reviewed capture target/page does not match profile')
        if not self.reviewed_by.strip() or not self.note.strip():raise ChallengeError('Human review identity and note are required')
        digest=_sha(self.path)
        if self.expected_sha256 and self.expected_sha256!=digest:raise ChallengeError('Reviewed frame hash changed')
        with Image.open(self.path) as image:a=np.asarray(image.convert('RGB')).copy()
        if a.shape!=(720,1280,3):raise ChallengeError('Only reviewed 1280x720 frames are supported')
        return a,{'path':str(Path(self.path).resolve()),'sha256':digest,'page':self.page,
                  'reviewed_by':self.reviewed_by,'note':self.note}

@dataclass(frozen=True)
class IdentityROI:
    frame:ReviewedFrame
    box:tuple
    threshold:float=.95


def _box(box):
    if len(box)!=4 or any(type(v) is not int for v in box):raise ChallengeError('ROI must be integer xyxy')
    x,y,X,Y=box
    if not 0<=x<X<=1280 or not 0<=y<Y<=720:raise ChallengeError('ROI is outside frame')
    return x,y,X,Y


def _score(a,template,box):
    x,y,X,Y=box;crop=cv2.cvtColor(a[y:Y,x:X],cv2.COLOR_RGB2GRAY)
    if crop.shape!=template.shape or template.std()<3:return -1.
    value=float(cv2.matchTemplate(crop,template,cv2.TM_CCOEFF_NORMED)[0,0])
    return value if np.isfinite(value) else -1.


def build_song_profile(target,identity_rois,shared_evidence,output_dir,*,base_root=PRESETS,zero_fields=()):
    """Build self-contained crops; shared_evidence maps base key->ReviewedFrame.

    identity_rois maps target-specific keys to IdentityROI. Only pages for which
    all actual reviewed-frame checks succeed are enabled. No inferred result,
    title-font conversion, level substitution, or unobserved-page generation.
    zero_fields is an explicit reviewed assertion of complete '0000' fields on a
    provided result frame, further checked against existing four-zero glyphs.
    """
    root=Path(output_dir);root.mkdir(parents=True,exist_ok=True)
    base=ChallengeObserver(None,base_root)
    manifest={'schema':1,'resolution':[1280,720],'song':target.song_id,'difficulty':target.diff,
              'target':asdict(target),'cost':200,'expected_notes':target.expected_notes,'templates':{},
              'result_count_boxes':copy.deepcopy(base.manifest['result_count_boxes']),
              'max_combo_box':copy.deepcopy(base.manifest['max_combo_box']),'zero_count_glyphs':{},
              'enabled_pages':[],'reviewed_frames':[],'unavailable_pages':{},'shared_estimates':[]}
    reviewed={};frames={};templates={}
    def source(frame):
        key=(str(frame.path),frame.page)
        if key not in frames:
            a,evidence=frame.read(target);frames[key]=a;reviewed[key]=evidence
        return frames[key],reviewed[key]
    def save(key,a,box,evidence,kind,threshold=.95,extra=None):
        x,y,X,Y=_box(tuple(box));crop=a[y:Y,x:X]
        if cv2.cvtColor(crop,cv2.COLOR_RGB2GRAY).std()<3:raise ChallengeError('Flat/unidentifiable ROI: '+key)
        filename=key+'.png';Image.fromarray(crop).save(root/filename)
        item={'box':list(box),'file':filename,'threshold':threshold,'file_sha256':_sha(root/filename),
              'source':evidence,'evidence_kind':kind}
        if extra:item.update(extra)
        manifest['templates'][key]=item;templates[key]=cv2.cvtColor(crop,cv2.COLOR_RGB2GRAY)
    for key,roi in identity_rois.items():
        if key not in IDENTITY_KEYS:raise ChallengeError('Not a target identity ROI: '+key)
        if not .90<=roi.threshold<=1:raise ChallengeError('Identity threshold must be >=.90')
        a,evidence=source(roi.frame);save(key,a,roi.box,evidence,'target-specific',roi.threshold)
    for key,frame in shared_evidence.items():
        if key in IDENTITY_KEYS or key not in base.manifest['templates']:raise ChallengeError('Invalid common-template key: '+key)
        a,evidence=source(frame);item=base.manifest['templates'][key];score=_score(a,base.templates[key],item['box'])
        threshold=item.get('threshold',.95)
        if score<threshold:raise ChallengeError('Common ROI not verified on target frame: %s (%.4f)'%(key,score))
        # Store the existing checked template itself, not variable personal data.
        base_file=Path(base.root)/item['file'];filename=key+'.png'
        (root/filename).write_bytes(base_file.read_bytes())
        manifest['templates'][key]={'box':list(item['box']),'file':filename,'threshold':threshold,
            'file_sha256':_sha(root/filename),'source':evidence,'evidence_kind':'verified-shared',
            'shared_from_song':base.manifest.get('song'),'shared_template_sha256':_sha(base_file),'match_score':score}
        manifest['shared_estimates'].append({'key':key,'verified_match_score':score,'not_unseen_page_inference':True})
        templates[key]=base.templates[key]
    for page,keys in PAGE_KEYS.items():
        witnesses=[(frames[k],v) for k,v in reviewed.items() if v['page']==page]
        missing=[key for key in keys if key not in templates]
        if missing:manifest['unavailable_pages'][page]={'missing_keys':missing};continue
        if not witnesses:manifest['unavailable_pages'][page]={'reason':'no reviewed actual page'};continue
        ok=any(all(_score(a,templates[key],manifest['templates'][key]['box'])>=manifest['templates'][key]['threshold'] for key in keys) for a,v in witnesses)
        if ok:manifest['enabled_pages'].append(page)
        else:manifest['unavailable_pages'][page]={'reason':'complete identity/context not verified together'}
    result_sources=[frames[k] for k,v in reviewed.items() if v['page']=='result']
    if zero_fields and not result_sources:raise ChallengeError('Cannot claim zero glyphs without reviewed result frame')
    for key in zero_fields:
        if key not in ('great','good','bad','miss'):raise ChallengeError('Invalid zero field')
        box=manifest['result_count_boxes'][key];reference=base.zero_glyphs.get(key)
        if reference is None or _score(result_sources[0],reference,box)<.985:
            raise ChallengeError('Complete reviewed 0000 glyph does not match: '+key)
        x,y,X,Y=box;filename='zero_'+key+'.png';Image.fromarray(result_sources[0][y:Y,x:X]).save(root/filename)
        manifest['zero_count_glyphs'][key]={'box':box,'file':filename,'file_sha256':_sha(root/filename),
                                          'evidence':'explicitly reviewed four-zero field, matched baseline glyph'}
    manifest['reviewed_frames']=list(reviewed.values())
    temporary=root/'manifest.json.tmp';temporary.write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8');temporary.replace(root/'manifest.json')
    return SongChallengeObserver(None,root)


class SongChallengeObserver(ChallengeObserver):
    """Read-only target observer; never opens the protected #789 paid runner."""
    def __init__(self,vision,root,book=None):
        root=Path(root);data=json.loads((root/'manifest.json').read_text(encoding='utf-8'))
        if data.get('schema')!=1 or data.get('resolution')!=[1280,720]:raise ChallengeError('Invalid song profile')
        target=data.get('target',{})
        if (data.get('song')!=target.get('song_id') or data.get('difficulty')!=target.get('diff')
                or data.get('expected_notes')!=target.get('expected_notes') or data.get('cost')!=200
                or type(data.get('expected_notes')) is not int or data['expected_notes']<=0):
            raise ChallengeError('Profile metadata/count identity is inconsistent')
        if not isinstance(data.get('enabled_pages'),list) or any(page not in PAGE_KEYS for page in data['enabled_pages']):
            raise ChallengeError('Invalid enabled page list')
        for item in list(data.get('templates',{}).values())+list(data.get('zero_count_glyphs',{}).values()):
            if 'threshold' in item and not .90<=item['threshold']<=1:raise ChallengeError('Unverified profile matching threshold')
            path=(root/item['file']).resolve()
            if not path.is_relative_to(root.resolve()) or _sha(path)!=item.get('file_sha256'):raise ChallengeError('Profile crop missing/changed')
        if book is not None:
            current=TargetSpec.from_book(book,data['song'],data['difficulty'])
            target=data['target']
            if (any(getattr(current,key)!=target[key] for key in ('song_id','diff','level','expected_notes')) or
                    current.chart_sha256 != target['chart_sha256'] and not _verified_public_encoding(book, current, target)):
                raise ChallengeError('Profile target metadata/chart changed')
        super().__init__(vision,root)
    def page(self,image):
        for page in ('cost','final','selection','result','overview','exp','points'):
            if page in self.manifest['enabled_pages'] and self.all(image,*PAGE_KEYS[page]):return page
        return 'unknown'
    def identity(self):return copy.deepcopy(self.manifest['target'])
