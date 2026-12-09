"""Independent per-region/song/difficulty millisecond settings; no device I/O."""
import json
import math
import os
from pathlib import Path
import tempfile

DIFFICULTIES=('easy','normal','hard','expert','special')
MAX_DELAY_MS=1000.


def key(song_id,difficulty,region):
    if isinstance(song_id,bool) or not isinstance(song_id,int) or song_id<=0:
        raise ValueError('歌曲ID必须为正整数')
    if difficulty not in DIFFICULTIES or region not in ('cn','jp'):
        raise ValueError('单曲偏移的区服或难度无效')
    return region,song_id,difficulty


def value(delay_ms):
    if isinstance(delay_ms,bool) or not isinstance(delay_ms,(int,float)) or not math.isfinite(delay_ms) or abs(delay_ms)>MAX_DELAY_MS:
        raise ValueError('单曲偏移须为±1000ms内的有限数值，正值延后、负值提前')
    return float(delay_ms)


def _object(pairs):
    result={}
    for name,item in pairs:
        if name in result:raise ValueError('单曲偏移文件含重复字段')
        result[name]=item
    return result


def load(path):
    if path is None or not Path(path).exists():return {}
    path=Path(path)
    if path.stat().st_size>2_000_000:raise ValueError('单曲偏移文件过大')
    data=json.loads(path.read_text(encoding='utf-8-sig'),object_pairs_hook=_object)
    if not isinstance(data,dict) or data.get('schema')!=1 or data.get('unit')!='milliseconds' or data.get('sign')!='positive_delays':
        raise ValueError('单曲偏移文件的版本、单位或正负含义不明确')
    entries=data.get('entries')
    if not isinstance(entries,list) or len(entries)>10000:raise ValueError('单曲偏移条目无效')
    result={}
    for entry in entries:
        if not isinstance(entry,dict):raise ValueError('单曲偏移条目无效')
        identity=key(entry.get('song_id'),entry.get('difficulty'),entry.get('region'))
        if identity in result:raise ValueError('单曲偏移文件含重复曲目难度')
        result[identity]=value(entry.get('delay_ms'))
    return result


def save_one(path,song_id,difficulty,region,delay_ms):
    """Merge one entry, atomically persist, and return a validated new mapping.

    A corrupt existing file is never silently replaced. Zero removes only this
    exact key; other difficulties/regions and global settings remain independent.
    """
    identity=key(song_id,difficulty,region);number=value(delay_ms)
    path=Path(path);mapping=load(path)
    if number==0:mapping.pop(identity,None)
    else:mapping[identity]=number
    data=dict(schema=1,unit='milliseconds',sign='positive_delays',entries=[
        dict(region=r,song_id=s,difficulty=d,delay_ms=n) for (r,s,d),n in sorted(mapping.items())])
    content=json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False).encode('utf8')
    path.parent.mkdir(parents=True,exist_ok=True)
    descriptor,temporary=tempfile.mkstemp(prefix=path.name+'.',suffix='.tmp',dir=str(path.parent))
    try:
        with os.fdopen(descriptor,'wb') as stream:
            stream.write(content);stream.flush();os.fsync(stream.fileno())
        os.replace(temporary,path)
    finally:
        if os.path.exists(temporary):os.unlink(temporary)
    return mapping
