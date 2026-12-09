"""Public-room draw identity, following the documented manual-recognition order.

Only readable PNG music-ad templates are loaded. Grayscale originals use
TM_CCOEFF_NORMED sliding matching. CN AD selection uses the statically verified
high-width branch and ordinary .8/.96/.1 gates, with local whole-title guards.
"""
from pathlib import Path
import re
import cv2
import numpy as np
from PIL import Image
from coop_line_recognition import contains_kana, normalize_catalog_title, normalize_kana_title


def similarity(a,b):
    if a==b:return 1.
    if not a or not b or min(len(a),len(b))/max(len(a),len(b))<.35:return 0.
    previous=list(range(len(b)+1))
    for i,x in enumerate(a,1):
        current=[i]
        for j,y in enumerate(b,1):
            current.append(min(current[-1]+1,previous[j]+1,previous[j-1]+(x!=y)))
        previous=current
    return 1.-previous[-1]/max(len(a),len(b))


class TitleIndex:
    """One immutable normalized alias index per catalog revision."""
    def __init__(self,catalog):
        self.exact={};self.by_length={}
        self.kana_exact={};self.kana_by_length={}
        for sid,entry in catalog.items():
            if not str(sid).isdigit() or not isinstance(entry,dict):continue
            for title in entry.get('musicTitle',[]):
                if not title:continue
                normalized=normalize_catalog_title(title)
                if normalized:self.exact.setdefault(normalized,set()).add(int(sid))
                if contains_kana(title):
                    kana=normalize_kana_title(title)
                    if len(kana)>=2:self.kana_exact.setdefault(kana,set()).add(int(sid))
        for title,ids in self.exact.items():self.by_length.setdefault(len(title),[]).append((title,ids))
        for title,ids in self.kana_exact.items():self.kana_by_length.setdefault(len(title),[]).append((title,ids))

    @staticmethod
    def _match_index(query,by_length):
        if not query:return {}
        scores={}
        for length,entries in by_length.items():
            if abs(length-len(query))>.15*max(length,len(query)):continue
            for title,ids in entries:
                score=1. if title==query else similarity(query,title)
                if score>=.85:
                    for sid in ids:scores[sid]=max(scores.get(sid,0.),score)
        return scores

    def candidates(self,text):
        query=normalize_catalog_title(text)
        if not query:return {}
        # Exact aliases still include nearby competitors, so an OCR-perfect
        # title cannot hide a near-name conflict requiring band evidence.
        scores=self._match_index(query,self.by_length)
        if contains_kana(text):
            kquery=normalize_kana_title(text)
            if len(kquery)>=2:
                kscores=self._match_index(kquery,self.kana_by_length)
                if not scores:
                    scores=kscores
                else:
                    # Promote typographic kana-exact matches (e.g. ッ/ツ, ィ/イ, ー/一)
                    # without losing competing exact/fuzzy candidates.
                    for sid,score in kscores.items():
                        if score==1. or sid in scores:
                            scores[sid]=max(scores.get(sid,0.),score)
        return scores


def title_candidates(text,catalog):
    return TitleIndex(catalog).candidates(text)


def disambiguate_band(candidates,text,catalog,bands):
    query=normalize_catalog_title(text)
    if not query:return None
    # Verified band score: bidirectional containment .9, otherwise normalized
    # Levenshtein; .6 acceptance. Safety difference: tied identities remain
    # unresolved instead of inheriting catalog order or random choice.
    scores={}
    for sid in candidates:
        entry=bands.get(str(catalog[str(sid)].get('bandId')), {})
        names=entry.get('bandName',[])
        if isinstance(names,str):names=[names]
        values=[]
        for name in names:
            name=normalize_catalog_title(name)
            if name:values.append(.9 if query in name or name in query else similarity(query,name))
        if values:scores[sid]=max(values)
    if not scores:return None
    best=max(scores.values())
    hits=[sid for sid,score in scores.items() if score==best]
    return hits[0] if best>=.6 and len(hits)==1 else None



def load_ad_templates(folders):
    result={}
    for folder in folders:
        for path in sorted(Path(folder).glob('*.png')):
            match=re.match(r'^(\d+)',path.stem)
            if not match:continue
            try:
                if path.read_bytes()[:8]!=b'\x89PNG\r\n\x1a\n':continue
                with Image.open(path) as image:ref=np.array(image.convert('L'))
                if min(ref.shape)<2 or ref.std()<1:continue
                result.setdefault(int(match[1]),[]).append(ref)
            except (OSError,ValueError):continue
    return result


def rank_templates(crop,templates):
    line=cv2.cvtColor(crop,cv2.COLOR_RGB2GRAY) if crop.ndim==3 else crop
    scores={}
    for sid,refs in templates.items():
        for ref in refs:
            h,w=ref.shape
            if h>line.shape[0] or w>line.shape[1]:continue
            score=float(cv2.matchTemplate(line,ref,cv2.TM_CCOEFF_NORMED).max())
            if np.isfinite(score):scores[sid]=max(scores.get(sid,-1.),score)
    return sorted(scores.items(),key=lambda item:(-item[1],item[0]))


def exact_template_ids(crop,templates):
    """Only identical complete ROI pixels permit the conservative OCR bypass."""
    gray=cv2.cvtColor(crop,cv2.COLOR_RGB2GRAY) if crop.ndim==3 else crop
    return {sid for sid,refs in templates.items()
            if any(ref.shape==gray.shape and np.array_equal(ref,gray) for ref in refs)}


def select_ad_template(crop,templates,threshold=.8):
    return evaluate_ad_templates(crop,templates,threshold)[0]


def evaluate_ad_templates(crop,templates,threshold=.8):
    """Verified selection in actual iteration order; no score/ID sorting.

    Local safety guards retain existing substring and duplicate-pixel negatives.
    They are not claims about the original SongMatcher's preprocessing.
    """
    gray=cv2.cvtColor(crop,cv2.COLOR_RGB2GRAY) if crop.ndim==3 else crop
    yy,xx=np.where(gray<150)
    bbox=(int(xx.min()),int(yy.min()),int(xx.max()),int(yy.max())) if len(xx) else None
    scores={};eligible={};high=None;high_width=-1
    for sid,refs in templates.items():
        for ref in refs:
            h,w=ref.shape
            if h>gray.shape[0] or w>gray.shape[1]:continue
            response=cv2.matchTemplate(gray,ref,cv2.TM_CCOEFF_NORMED)
            _,score,_,(x,y)=cv2.minMaxLoc(response)
            if not np.isfinite(score):continue
            scores[sid]=max(scores.get(sid,-1.),score)
            # Do not accept a genuine short substring embedded in a long title.
            if bbox is None or not (x<=bbox[0] and y<=bbox[1] and x+w>bbox[2] and y+h>bbox[3]):continue
            eligible[sid]=max(eligible.get(sid,-1.),score)
            if score>.9 and w>high_width:
                high_width=w;high=(sid,score,ref)
    ranked=sorted(scores.items(),key=lambda item:(-item[1],item[0]))
    # Local/seed copies of one identity cannot consume its own runner-up slot.
    # Original enumeration details remain unproven; this is local deduplication.
    ordered=sorted(eligible.items(),key=lambda item:-item[1])
    best_id,best=ordered[0] if ordered else (None,-1.)
    second=ordered[1][1] if len(ordered)>1 else -1.
    hit=high if high is not None else ((best_id,best,None) if
        best>=threshold and (best>=.96 or best-second>=.1) else None)
    if hit is None:return None,ranked
    sid,score,ref=hit
    if ref is not None and any(other!=sid and any(
            candidate.shape==ref.shape and np.array_equal(candidate,ref)
            for candidate in refs) for other,refs in templates.items()):return None,ranked
    return (sid,score),ranked
