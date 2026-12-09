"""Bestdori optimizer offsets: signed 60 Hz frame units, never milliseconds.
Official public ToolSongOptimizer.83867b14.js: time = note.time + offset / 60.
"""
from __future__ import annotations

import re
import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

# note 类型 → (中文名, Bestdori 默认搜索范围，单位 BD 帧；不保证 PERFECT)
NOTE_KINDS: Dict[str, Tuple[str, Tuple[float, float]]] = {
    'tap': ('单键', (-8.5, 8.5)),
    'flick': ('粉键', (-8.5, 8.5)),
    'directional': ('方向滑键', (-8.5, 8.5)),
    'long_start': ('长压起始键', (-8.5, 8.5)),
    'long_end': ('长压结束键', (-9.5, 9.5)),
    'long_flick': ('长压粉键', (-9.5, 9.5)),
    'slide_start': ('滑条起始键', (-8.5, 12.5)),
    'slide_tick': ('滑条中键', (0.0, 12.5)),
    'slide_end': ('滑条结束键', (-8.5, 12.5)),
    'slide_flick': ('滑条粉键', (0.0, 6.5)),
}
OFFSET_UNIT = 'bestdori_frame_60'
SEMANTICS = 'bestdori-83867b14-v1'
OPTIMIZER_URL = 'https://bestdori.com/tool/songoptimizer'


@dataclass
class ChartNote:
    index: int            # 1 起的判定序号（与 Bestdori 一致）
    time_s: float         # 谱面时间（秒）
    kind: str             # NOTE_KINDS 的键
    lane: int = 0         # 1–7


@dataclass
class NoteOffset:
    index: int
    offset_ms: float  # Legacy field name only: value is BD 60 Hz frames.

    @property
    def offset_frames(self):return self.offset_ms
    @property
    def seconds(self):return self.offset_ms/60
    @property
    def milliseconds(self):return self.offset_ms*1000/60


@dataclass
class SlideHold:
    index: int
    hold_lane: float  # Touch coordinates, from 0 to 6.


@dataclass
class MicroPlan:
    id: str
    name: str
    song_id: int
    diff: str
    notes_total: int                      # 方案对应谱面的判定数，用于核对
    offsets: List[NoteOffset] = field(default_factory=list)
    score: Optional[int] = None           # Bestdori 预计分数
    power: Optional[int] = None           # 乐团总合力
    skill_order: str = ''                 # 技能发动次序，如 4>1>5>2>3>3
    step: float = 0.5                     # 最小阶数
    source: str = 'Bestdori 歌曲最佳化'
    created: str = ''
    preview: bool = False
    unit: str = OFFSET_UNIT
    semantics: str = SEMANTICS
    slide_holds: List[SlideHold] = field(default_factory=list)

    def offset_map(self) -> Dict[int, float]:
        return {o.index: o.offset_ms for o in self.offsets}


@dataclass
class MicroState:
    plans: List[MicroPlan] = field(default_factory=list)
    active: Optional[str] = None          # 演出时应用的方案 id；None = 不应用

    def active_plan(self) -> Optional[MicroPlan]:
        return next((p for p in self.plans if p.id == self.active), None)


_OFFSET = re.compile(r'([+\-−]?\s*\d+(?:\.\d+)?)\s*@\s*(\d+)')
_SCORE = re.compile(r'分数\s*([\d\s,，]+)')
_POWER = re.compile(r'(?:乐团总合力|综合力)\s*([\d\s,，]+)')
_ORDER = re.compile(r'技能发动次序\s*([\d>\s]+)')


def _digits(text: str) -> Optional[int]:
    d = re.sub(r'\D', '', text)
    return int(d) if d else None


def parse_optimizer_text(text: str) -> Tuple[List[NoteOffset], Dict[str, object]]:
    """解析从 Bestdori 结果区复制的文字。返回 (偏移列表, {score, power, skill_order})。

    同一 index 出现多次时以最后一次为准；结果按 index 排序。
    """
    seen: Dict[int, float] = {}
    for raw, idx in _OFFSET.findall(text):
        value = float(raw.replace('−', '-').replace(' ', ''))
        seen[int(idx)] = value
    offsets = [NoteOffset(i, seen[i]) for i in sorted(seen)]
    meta: Dict[str, object] = {}
    m = _SCORE.search(text)
    if m:
        meta['score'] = _digits(m.group(1).split('\n')[0])
    m = _POWER.search(text)
    if m:
        meta['power'] = _digits(m.group(1).split('\n')[0])
    m = _ORDER.search(text)
    if m:
        meta['skill_order'] = re.sub(r'\s', '', m.group(1))
    return offsets, meta


def check_plan(plan: MicroPlan, song_id: Optional[int], diff: Optional[str], notes: List[ChartNote],
               jitter_ms: float) -> List[Tuple[str, str]]:
    """应用前核对 → [(语气, 文字)]。语气 danger 表示不能应用。"""
    out: List[Tuple[str, str]] = []
    if song_id != plan.song_id or diff != plan.diff:
        out.append(('warning', '方案属于 #%d %s；其他歌曲或难度会用原谱' % (plan.song_id, plan.diff.upper())))
    else:
        out.append(('success', '谱面一致：#%d %s' % (plan.song_id, plan.diff.upper())))
    if notes and len(notes) != plan.notes_total:
        out.append(('danger', '判定数对不上：方案 %d / 本地 %d' % (plan.notes_total, len(notes))))
    elif notes:
        out.append(('success', '判定数一致：%d' % len(notes)))
    by_index = {n.index: n for n in notes}
    bad = []
    for o in plan.offsets:
        n = by_index.get(o.index)
        if n is None:
            bad.append('#%d 不存在' % o.index)
            continue
        lo, hi = NOTE_KINDS.get(n.kind, ('', (-8.5, 8.5)))[1]
        if not lo <= o.offset_ms <= hi:
            bad.append('#%d %+g BD帧 超出%s范围' % (o.index, o.offset_ms, NOTE_KINDS.get(n.kind, (n.kind,))[0]))
    if bad:
        out.append(('danger', '有 %d 处偏移不可用：%s' % (len(bad), '；'.join(bad[:3]) + ('…' if len(bad) > 3 else ''))))
    elif notes:
        out.append(('success', '%d 处偏移都在范围内' % len(plan.offsets)))
    if not isinstance(jitter_ms,(int,float)) or not math.isfinite(jitter_ms):
        out.append(('danger','触摸抖动不是有效数值，无法启用'))
    elif jitter_ms:
        out.append(('danger', '触摸抖动为 ±%g ms，设为 0 后才能启用' % jitter_ms))
    out.append(('info', '数值处于搜索范围不代表已验证 AP；Bestdori原值每单位=1/60秒；搜索可能包含非PERFECT判定，实际效果须用免费排练验收'))
    return out


def micro_toggle_enabled(plan,active_id,song_id,diff,notes,jitter_ms):
    """Danger blocks enabling only; the selected active plan can always turn off."""
    if plan is None:return False
    if active_id==plan.id:return True
    if plan.preview or plan.unit!=OFFSET_UNIT or plan.semantics!=SEMANTICS:return False
    if song_id!=plan.song_id or diff!=plan.diff or not notes:return False
    return not any(tone=='danger' for tone,_ in check_plan(plan,song_id,diff,notes,jitter_ms))
