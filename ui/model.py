"""界面使用的数据模型、运行阶段、模式定义与状态仓库。

规则：
* 后端（正式程序或预览用 SampleBackend）只通过事件把这些数据类交给界面；
  界面只读它们，用户操作一律调用 Backend 方法，不直接改仓库里的数据。
* 运行阶段统一用 Phase。正式程序各流程的 status 字符串用 ``phase_from_status``
  按来源换算，不同模块的同名 status 含义不同（见设计方案「状态模型」）。
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from .micro import MicroState


# ---------------------------------------------------------------- 运行阶段
class Phase(Enum):
    # key, 中文标签, 语气, 是否运行中
    IDLE = ('idle', '待机', 'neutral', False)
    PREPARING = ('preparing', '准备中', 'info', True)
    WAITING = ('waiting', '等待', 'info', True)
    PLAYING = ('playing', '演出中', 'accent', True)
    READING = ('reading', '读取结算', 'info', True)
    STOPPING = ('stopping', '正在停止', 'warning', True)
    DONE = ('done', '已完成', 'success', False)
    GOAL = ('goal', '达标', 'success', False)
    NEEDS_FIX = ('needs_fix', '需要修复', 'warning', False)
    INSUFFICIENT = ('insufficient', '余额不足', 'neutral', False)
    STOPPED = ('stopped', '用户停止', 'neutral', False)
    ERROR = ('error', '异常停止', 'danger', False)

    @property
    def key(self) -> str:
        return self.value[0]

    @property
    def label(self) -> str:
        return self.value[1]

    @property
    def tone(self) -> str:
        return self.value[2]

    @property
    def active(self) -> bool:
        return self.value[3]


# 正式程序 status → Phase。键是 (来源, status)。来源：practice / challenge / perform。
_STATUS = {
    ('practice', 'running'): Phase.PLAYING,
    ('practice', 'needs_fix'): Phase.NEEDS_FIX,
    ('practice', 'complete'): Phase.GOAL,
    ('practice', 'stopped'): Phase.STOPPED,      # practice_streak: Cancelled → stopped
    ('practice', 'error'): Phase.ERROR,
    ('activity','running'):Phase.PLAYING,
    ('activity','done'):Phase.DONE,
    ('activity','insufficient_cp'):Phase.INSUFFICIENT,
    ('activity','cancelled'):Phase.STOPPED,
    ('activity','stopped'):Phase.ERROR,
    ('challenge', 'running'): Phase.PLAYING,
    ('challenge', 'needs_fix'): Phase.NEEDS_FIX,
    ('challenge', 'goal_reached'): Phase.GOAL,
    ('challenge', 'reconciled'): Phase.DONE,
    ('challenge', 'insufficient_cp'): Phase.INSUFFICIENT,
    ('challenge', 'cancelled'): Phase.STOPPED,   # challenge_streak: Cancelled → cancelled
    ('challenge', 'stopped'): Phase.ERROR,       # challenge_streak: 异常 → stopped + reason
}


def phase_from_status(source: str, status: str) -> Phase:
    return _STATUS.get((source, status), Phase.ERROR)


# ---------------------------------------------------------------- 设备
@dataclass
class DeviceInfo:
    serial: str
    name: str
    kind: str                 # 'emulator' | 'phone'
    resolution: str
    state: str                # '可连接' | '未授权' | '离线' | '已连接'


@dataclass
class DeviceState:
    source: str = 'MuMu 模拟器'          # 'MuMu 模拟器' | '安卓手机'
    status: str = 'disconnected'          # disconnected | scanning | connecting | connected | error
    device: Optional[DeviceInfo] = None
    region: str = 'cn'                    # 'cn' | 'jp'
    game: str = 'unknown'                 # unknown | not_running | starting | foreground | background
    game_region: Optional[str] = None
    transport: str = 'scrcpy'
    touch: str = 'minitouch'
    connected_at: Optional[float] = None
    message: str = ''
    scanned: List[DeviceInfo] = field(default_factory=list)

    @property
    def connected(self) -> bool:
        return self.status == 'connected' and self.device is not None

    @property
    def is_phone(self) -> bool:
        return self.source == '安卓手机'


REGION_NAMES = {'cn': '国服', 'jp': '日服'}


# ---------------------------------------------------------------- 曲库
@dataclass
class Difficulty:
    key: str                  # easy | normal | hard | expert | special
    level: Optional[int]
    notes: Optional[int]      # 判定数；未知为 None
    local: bool               # 本地是否已有谱面


@dataclass
class Song:
    id: int
    title: str
    band: str
    diffs: List[Difficulty]

    def diff(self, key: str) -> Optional[Difficulty]:
        return next((d for d in self.diffs if d.key == key), None)


@dataclass
class ChartRef:
    song: Song
    diff: str
    source: str = '本地 SSMC'

    @property
    def difficulty(self) -> Optional[Difficulty]:
        return self.song.diff(self.diff)

    @property
    def diff_label(self) -> str:
        d = self.difficulty
        return '%s %s' % (self.diff.upper(), d.level if d and d.level else '—')

    @property
    def notes(self) -> Optional[int]:
        d = self.difficulty
        return d.notes if d else None


@dataclass
class CatalogInfo:
    songs: int
    charts: int
    updated: str
    busy: str = ''            # 非空表示正在更新/下载/识别


# ---------------------------------------------------------------- 运行
@dataclass
class RunState:
    kind: str = 'none'        # none | perform | ap | cp
    phase: Phase = Phase.IDLE
    mode: str = ''            # perform: 模式名；ap: 路线名；cp: '连续清 CP'
    route: str = ''           # ap: practice | challenge
    round: int = 0            # 当前局 / 首
    total: int = 0            # perform 的自动首数，0 = 连续
    streak: int = 0
    goal: int = 0
    detail: str = ''          # 一句话说明当前在做什么
    reason: str = ''          # 停止 / 失败 / 异常原因
    started_at: Optional[float] = None
    ended_at: Optional[float] = None
    offset_ms: int = 0
    progress: float = 0.0     # 当前曲目进度 0–1
    live_chart: Optional[ChartRef] = None  # 当前房间确认的谱面，独立于用户上次选曲
    live_status: str = ''
    live_detail: str = ''
    temp_ap: bool = False     # 匹配模式赛前预约或本局生效中的「仅本局临时 AP」
    temp_ap_locked: bool = False  # 本曲谱面已编译锁定（含等待首音符与演奏中），禁止修改临时 AP
    temp_diff: str = ''       # 匹配模式选歌/赛前预约或本局生效中的「仅本局临时难度」（easy/normal/hard/expert/special，空=默认）
    temp_diff_locked: bool = False  # 本局难度已锁定（已点准备或演奏中），禁止修改临时难度
    refill: Optional[Dict[str, Any]] = None  # 本场实时补火累计（boost/small_cans/large_cans/stars/pending/transactions）
    manual_bailout_pending: bool = False     # 国服协力监管时用户已点击主动跳车，等待执行中断退房


@dataclass
class RoundResult:
    round: int
    time: str
    source: str               # 'AP 验收' | '清 CP' | '演出'
    song_id: int
    title: str
    diff: str
    level: int
    notes: int
    perfect: int = 0
    great: int = 0
    good: int = 0
    bad: int = 0
    miss: int = 0
    max_combo: int = 0
    ap: Optional[bool] = None         # None = 未读到结算
    streak: int = 0
    cost: int = 0
    balance_before: Optional[int] = None
    balance_after: Optional[int] = None
    reconciled: Optional[bool] = None  # None = 不涉及点数
    status: str = 'complete'           # complete | failed | interrupted
    note: str = ''
    screenshot: str = ''
    preview: bool = False
    skill_record: Optional[Dict[str, Any]] = None


@dataclass
class Session:
    id: str
    title: str
    kind: str                 # ap | cp | perform
    path: str
    phase: Phase
    reason: str = ''
    rounds: List[RoundResult] = field(default_factory=list)
    resumable: bool = False   # 有已扣点但未计入的一局，可继续核对
    refill: Optional[Dict[str, Any]] = None  # 该场次补火汇总与明细


@dataclass
class CpLedger:
    balance_start: Optional[int] = None     # 本次开始时的余额
    cost: int = 200
    started_rounds: int = 0
    verified_rounds: int = 0
    balance_latest: Optional[int] = None    # 最近一次核对过的余额
    checked_at: str = ''
    pending_round: Optional[int] = None     # 已开局、尚未核对的局
    end_reason: str = ''
    spent_uncertain: bool = False

    @property
    def spent(self) -> Optional[int]:
        return None if self.spent_uncertain else self.started_rounds * self.cost

    @property
    def verified_spent(self) -> int:
        return self.verified_rounds * self.cost


@dataclass
class LogEntry:
    time: str
    level: str                # info | ok | warn | error
    text: str
    stage: str = ''
    detail: str = ''
    hint: str = ''
    file: str = ''


@dataclass
class Template:
    name: str
    kind: str                 # 按钮 | 歌曲识别区
    region: str               # cn | jp
    rect: tuple = (0, 0, 0, 0)


# ---------------------------------------------------------------- 模式与选项
RANDOM_JUDGMENT_LABEL = '随机（AP / 少GR / 末键MISS）'
JUDGMENTS = ('AP', 'FC · 少量 GREAT', 'FC · 较多 GREAT', '末键 MISS', '末键 MISS · 少量 GREAT', '末键 MISS · 较多 GREAT', RANDOM_JUDGMENT_LABEL)
ROOMS = ('自由房间', '新手房间', '常规房间', '高手房间', '传说房间', '首席房间')
BOOST_REFILL_METHODS = ('小火罐', '大火罐', '100星石')
REFILL_MODES = ('coop', 'medley', 'versus', 'v5')
TEMP_DIFF_CHOICES = ('easy', 'normal', 'hard', 'expert', 'special')


@dataclass(frozen=True)
class ModeDef:
    key: str
    label: str
    desc: str
    prep: str
    options: tuple
    region: Optional[str] = None      # 需要的区服
    phone_ok: bool = False
    needs_chart: bool = True          # False：歌曲由游戏决定，靠自动识曲
    tag: str = ''
    engine_mode: str = ''             # 正式程序 engine.MODES 中的名称


MODES = (
    ModeDef('single', '单曲', '手动开演后，由助手接奏。',
            '在电脑上连接模拟器或安卓真机。模拟器可从准备页开始；安卓真机请等游戏出现暂停图标后，在电脑上点开始。',
            ('judgment',), phone_ok=True, engine_mode='单曲 / 排练'),
    ModeDef('practice', '单人排练', '自动排练并按首数循环，不耗 CP。',
            '在游戏中选好同一首歌与难度，切换到显示「排练开始」的准备页。',
            ('count', 'judgment', 'speed'), engine_mode='单曲 / 排练'),
    ModeDef('mining', '挖矿', '自由演出连续打歌，可排歌曲队列。',
            '在自由演出歌单设好筛选和用火量。助手从当前可见曲目继续，或按挖矿队列选歌。',
            ('count', 'judgment', 'speed', 'mining_diff', 'mining_queue', 'auto_restart'), needs_chart=False, engine_mode='挖矿'),
    ModeDef('challenge', '挑战演出', '活动挑战：选 CP 档位与首数。',
            '在活动演出页选择同一曲目、难度、实际CP消耗与首数；没有可靠画面证据不会开局。',
            ('count', 'judgment', 'speed', 'auto_restart'), tag='通用流程', engine_mode='清 CP'),
    ModeDef('coop', '协力', '按所选房间匹配协力演出。',
            '先设好用火量，在助手中选择房间、难度和首数。',
            ('count', 'judgment', 'speed', 'room', 'coop_diff', 'coop_pick', 'coop_bailout',
             'coop_bailout_skill', 'coop_bailout_score', 'coop_bailout_min_score', 'coop_bailout_short',
             'auto_refill', 'refill_method', 'refill_amount'), needs_chart=False, engine_mode='协力'),
    ModeDef('convoy', '车队', '房间内循环，可识别匹配到的歌。',
            '先与队友进入同一私人房间，设好用火量，选择队员难度与投票方式。由房主开始演出。',
            ('count', 'judgment', 'speed', 'convoy_preset', 'convoy_diff', 'pick', 'auto_song'), needs_chart=False, engine_mode='车队'),
    ModeDef('versus', '对邦', '选择活动歌曲房或自由选曲房。',
            '国服活动入口名为「竞演演出」。选好房型与难度，活动开放时可开始。',
            ('count', 'judgment', 'speed', 'versus_diff', 'versus_room', 'versus_pick', 'auto_refill', 'refill_method', 'refill_amount'), needs_chart=False, engine_mode='对邦'),
    ModeDef('medley', '组曲', '同曲三首一组，可设第三首末键。',
            '在游戏设好收藏筛选和同曲三首 EXPERT。选择同一首歌，轮数填 1 会打完三首。',
            ('count', 'judgment', 'medley_preset', 'third_key', 'auto_restart', 'auto_refill', 'refill_method', 'refill_amount'), engine_mode='组曲'),
    ModeDef('v5', '5v5', '单人匹配或车队，需要国服。',
            '选择国服。单人匹配与车队模式须先进入各自入口。',
            ('count', 'judgment', 'speed', 'v5_diff', 'match', 'auto_refill', 'refill_method', 'refill_amount'), region='cn', needs_chart=False, tag='国服', engine_mode='5v5'),
)
MODE_BY_KEY = {m.key: m for m in MODES}
MATCH_MODES = ('coop', 'convoy', 'versus', 'v5')
FIXED_CHARTS = {'SAVIOR OF SONG · #306 EX':306, 'EXIST · #325 EX':325, "Jumpin' · #170 EX":170}
MODE_PRESETS = {'medley': ('当前曲目 · EX', *tuple(FIXED_CHARTS)[:2]),
                'convoy': ('按当前选曲设置', *FIXED_CHARTS)}

DEFAULT_OPTIONS: Dict[str, Any] = dict(
    mode='single', count=1, judgment='AP', speed='高能', room='传说房间', pick='不指定歌曲',
    auto_song=True, convoy_diff='沿用当前谱面', convoy_preset=MODE_PRESETS['convoy'][0], medley_preset=MODE_PRESETS['medley'][0],
    match='单人匹配', mining_queue='', auto_restart=False, coop_bailout=False,
    coop_bailout_skill=True, coop_bailout_score=False, coop_bailout_min_score=1500, coop_bailout_short=True,
    auto_refill=False, refill_method='小火罐', refill_amount=10, third_key='正常打完',
    mining_diff='沿用当前谱面', v5_diff='沿用当前谱面', versus_diff='沿用当前谱面',
    versus_room='自由选曲', versus_pick='不指定歌曲',
    ap_route='practice', ap_goal=1, cp_confirmed=False, activity_type='', cp_cost=None, activity_count=1,
)


# ---------------------------------------------------------------- 仓库
class Store:
    """界面状态仓库。``apply`` 写入并通知订阅者；页面在 ``refresh`` 里读取。"""

    TOPICS = ('device', 'chart', 'catalog', 'songs', 'run', 'rounds', 'sessions', 'cp',
              'logs', 'settings', 'templates', 'frame', 'resumable', 'micro', 'activity_pending', 'chart_recognized')

    def __init__(self) -> None:
        self.device = DeviceState()
        self.chart: Optional[ChartRef] = None
        self.chart_recognized = None  # one-shot {revision,song_id,difficulty} UI focus intent
        self.catalog: Optional[CatalogInfo] = None
        self.run = RunState()
        self.rounds: List[RoundResult] = []          # 当前（或最近一次）运行的逐局结果
        self.sessions: List[Session] = []            # 记录目录列表，最新在前
        self.cp = CpLedger()
        self.logs: List[LogEntry] = []
        self.settings: Dict[str, Any] = {}
        self.saved_settings: Dict[str, Any] = {}
        self.templates: List[Template] = []
        self.frame: Any = None                       # PIL.Image 或 None（预览画面）
        self.resumable: Optional[Session] = None
        self.activity_pending = None
        self.micro = MicroState()                    # 微操方案列表与当前启用的方案
        self.options: Dict[str, Any] = dict(DEFAULT_OPTIONS)   # 界面自有的选项，不经后端
        self._subs: Dict[str, List[Callable[[], None]]] = {}

    def on(self, topics: str, fn: Callable[[], None]) -> None:
        for topic in topics.split():
            self._subs.setdefault(topic, []).append(fn)

    def clear_subscribers(self) -> None:
        self._subs.clear()

    def apply(self, topic: str, value: Any) -> None:
        if topic == 'log':
            self.logs.append(value)
            if len(self.logs) > 2000:
                del self.logs[:500]
            topic = 'logs'
        elif topic == 'round':
            self.rounds = [r for r in self.rounds if r.round != value.round] + [value]
            self.rounds.sort(key=lambda r: r.round)
            topic = 'rounds'
        elif topic == 'settings':
            self.settings = dict(value)
            self.saved_settings = dict(value)
        else:
            setattr(self, topic, copy.copy(value) if isinstance(value, list) else value)
        self.notify(topic)

    def notify(self, topic: str) -> None:
        for fn in list(self._subs.get(topic, ())) + list(self._subs.get('*', ())):
            try:
                fn()
            except Exception as exc:  # 一个页面出错不能拖垮整个窗口
                import traceback
                traceback.print_exc()
                print('refresh failed for', topic, exc)
