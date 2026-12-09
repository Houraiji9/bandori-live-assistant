"""Reuse the installed RapidOCR recognizer without unused detection sessions."""
from copy import deepcopy
import re
import unicodedata


def normalize_catalog_title(text):
    """Width/compatibility glyphs and punctuation only; never repair letters.

    NFKC joins half-width kana/voicing and full-width Latin glyphs. No phonetic,
    edit-distance, prefix, simplified/traditional or visually similar mapping.
    """
    return re.sub(r'[^\w\u3040-\u30ff\u4e00-\u9fff]', '',
                  unicodedata.normalize('NFKC', str(text))).replace('_', '').casefold()


_KANA_CHAR_RE = re.compile(r'[\u3041-\u3096\u30a1-\u30fa]')
_KANA_ICHI_RE = re.compile(r'(?<=[\u3041-\u3096\u30a1-\u30fa])一(?![\u4e00-\u9fff])')
_SMALL_TO_LARGE_KANA = str.maketrans(
    'ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮヵヶ',
    'あいうえおつやゆよわアイウエオツヤユヨワカケ',
)
_IDENTICAL_KANA = str.maketrans('ヘベペリ', 'へべぺり')


def contains_kana(text):
    return bool(_KANA_CHAR_RE.search(str(text)))


def normalize_kana_title(text, base_normalize=normalize_catalog_title):
    """Typographic kana canonicalization for OCR fallback only.

    Folds visually confusable kana forms that PP-OCRv4 swaps on small footer
    lines: small vs large kana (イ/ィ, い/ぃ, っ/つ), visually identical
    hiragana/katakana pairs (へ/ヘ, べ/ベ, ぺ/ペ, り/リ), prolonged sound mark ー
    (including kana-adjacent 一 misreads), and ・. Callers still enforce unique
    resolution and never guess across ambiguous titles.
    """
    value = _KANA_ICHI_RE.sub('', str(text))
    value = base_normalize(value)
    value = _KANA_ICHI_RE.sub('', value).replace('ー', '').replace('・', '')
    return value.translate(_SMALL_TO_LARGE_KANA).translate(_IDENTICAL_KANA)


def exact_catalog_line(text, confidence, titles, normalize, *, allow_ambiguous=False):
    """Accept a whole OCR line, never a fragment or fuzzy song-name guess.

    Long varied strings can be proved by an exact, unique catalog entry even
    when their average per-character confidence is lower. Short/repetitive
    strings retain the high-confidence requirement. The caller also verifies Lv.
    """
    normalized=normalize(text)
    ids=titles.get(normalized,set())
    if not ids or (len(ids)!=1 and not allow_ambiguous):return False
    return confidence>=.96 or (confidence>=.90 and len(normalized)>=12 and len(set(normalized))>=6)


def resolve_catalog_candidates(ids, catalog, difficulty, level, region, *, verified_release=None):
    """Only visible Lv and explicit regional release facts eliminate candidates.

    Missing metadata remains a possible conflict, never proof of unavailability.
    A unique remaining candidate still must have the observed difficulty/Lv.
    """
    if region not in ('cn','jp') or difficulty not in ('easy','normal','hard','expert','special'):
        return None
    code=str(('easy','normal','hard','expert','special').index(difficulty))
    remaining=set()
    for sid in ids:
        entry=catalog.get(str(sid),{})
        if isinstance(entry.get('difficulty'),dict) and code not in entry['difficulty']:
            continue
        actual=entry.get('difficulty',{}).get(code,{}).get('playLevel')
        if type(actual) is int and actual!=level:continue
        # Bestdori publishedAt is incomplete: real CN #793 frames exist while
        # its CN date is null. It cannot prove unavailability. Only independently
        # verified, region-scoped release facts may exclude a candidate.
        if verified_release is not None and verified_release.get((region,sid)) is False:
            continue
        remaining.add(sid)
    if len(remaining)!=1:return None
    sid=next(iter(remaining))
    return sid if catalog.get(str(sid),{}).get('difficulty',{}).get(code,{}).get('playLevel')==level else None


def complementary_catalog_lines(reads,titles,catalog,difficulty,level,region):
    """Two independent whole lines may each repair one different substitution.

    Never insert/delete text or accept two models making the same error. Every
    candidate character must appear at that position in at least one reading.
    The second-best full title must be at least two total substitutions farther.
    This is deliberately stricter than ordinary edit-distance matching.
    """
    models={item['engine']:item for item in reads if item.get('engine') in ('japanese','multilingual')}
    if set(models)!=set(('japanese','multilingual')):return None
    a,b=(models[name] for name in ('japanese','multilingual'))
    if min(a['confidence'],b['confidence'])<.96:return None
    a,b=normalize_catalog_title(a['text']),normalize_catalog_title(b['text'])
    if len(a)!=len(b) or len(a)<12 or min(len(set(a)),len(set(b)))<6:return None
    if sum(x!=y for x,y in zip(a,b))!=2:return None
    ranked=[]
    for title,ids in titles.items():
        if len(title)!=len(a):continue
        left=[i for i,(x,y) in enumerate(zip(a,title)) if x!=y]
        right=[i for i,(x,y) in enumerate(zip(b,title)) if x!=y]
        ranked.append((len(left)+len(right),title,ids,left,right))
    ranked.sort(key=lambda item:(item[0],item[1]))
    if not ranked:return None
    distance,title,ids,left,right=ranked[0]
    if distance!=2 or len(left)!=1 or len(right)!=1 or left==right:return None
    if len(ranked)>1 and ranked[1][0]<distance+2:return None
    # Insertions/deletions can never *recover* a title here, but a nearby
    # longer/shorter or shifted competitor must still veto an ambiguous proof.
    def near_distance(left,right):
        if abs(len(left)-len(right))>2:return 3
        previous=list(range(len(right)+1))
        for i,x in enumerate(left,1):
            current=[i]
            for j,y in enumerate(right,1):
                current.append(min(current[-1]+1,previous[j]+1,previous[j-1]+(x!=y)))
            if min(current)>2:return 3
            previous=current
        return min(previous[-1],3)
    for other in titles:
        if other==title or abs(len(other)-len(a))>=2:continue
        if near_distance(a,other)+near_distance(b,other)<4:return None
    sid=resolve_catalog_candidates(ids,catalog,difficulty,level,region)
    return (sid,title) if sid is not None else None


def cross_model_complement_candidates(reads, titles, catalog, difficulty, level, region):
    """Resolve cross-script titles where one OCR model lacks a kanji and the other misreads a JP glyph.

    Example: CN #526 '燦々' (Lv.28) — Japanese PP-OCRv4 lacks '燦' ('燎々'/'紫々'),
    while Chinese PP-OCRv4 reads '燦' accurately and misreads '々' as '勺' ('燦勺').
    Requires:
    - Two distinct normalized whole-line reads of equal length >= 2 from distinct engines
      (when engine tags are supplied),
    - max confidence >= 0.85 and min confidence >= 0.50,
    - Every character of the catalog title present at that exact index in either read,
      strictly combining characters from both reads (neither read alone matches),
    - For length >= 4, at least ceil(len/2) positions must agree across both models,
    - Strictly ONE unique normalized catalog title across the grid before Lv check,
    - Exact unique resolution by observed (difficulty, playLevel) via resolve_catalog_candidates.
    """
    normalized = []
    for item in reads:
        if len(item) == 3:
            engine, text, confidence = item
        else:
            engine, text, confidence = None, item[0], item[1]
        norm = normalize_catalog_title(text)
        conf = float(confidence)
        if len(norm) >= 2 and conf >= .50:
            normalized.append((engine, norm, conf))
    if len(normalized) < 2:
        return None
    matched_titles = {}
    for i, (eng_a, a, conf_a) in enumerate(normalized):
        for eng_b, b, conf_b in normalized[i + 1:]:
            if eng_a is not None and eng_b is not None and eng_a == eng_b:
                continue
            if a == b or len(a) != len(b):
                continue
            if max(conf_a, conf_b) < .85:
                continue
            if len(a) >= 4 and sum(x == y for x, y in zip(a, b)) < (len(a) + 1) // 2:
                continue
            pair_score = min(conf_a, conf_b)
            for title, ids in titles.items():
                if len(title) != len(a) or title == a or title == b:
                    continue
                if all(c in (x, y) for c, x, y in zip(title, a, b)):
                    prev = matched_titles.get(title)
                    if prev is None or pair_score > prev[1]:
                        matched_titles[title] = (ids, pair_score)
    if len(matched_titles) != 1:
        return None
    winner_title, (ids, winner_score) = next(iter(matched_titles.items()))
    sid = resolve_catalog_candidates(ids, catalog, difficulty, level, region)
    if sid is None:
        return None
    return sid, winner_title, winner_score


class RecognitionOnly:
    def __init__(self,model_path=None):
        from rapidocr_onnxruntime.main import DEFAULT_CFG_PATH,RapidOCR
        from rapidocr_onnxruntime.utils import read_yaml,update_model_path
        from rapidocr_onnxruntime.ch_ppocr_rec import TextRecognizer
        full=update_model_path(read_yaml(DEFAULT_CFG_PATH))
        config=deepcopy(full['Rec'])
        config.update(intra_op_num_threads=1,inter_op_num_threads=1)
        if model_path is not None:config['model_path']=str(model_path)
        self.recognizer=TextRecognizer(config)
        self.min_side_len=full['Global']['min_side_len']
        self.max_side_len=full['Global']['max_side_len']
        self._preprocess=lambda image:RapidOCR.preprocess(self,image)[0]

    def __call__(self,image,*,use_det=False,use_cls=False):
        if use_det or use_cls:raise ValueError('RecognitionOnly cannot detect or classify')
        return self.recognizer(self._preprocess(image))
