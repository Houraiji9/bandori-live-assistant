"""预览用后端：只有示例数据和模拟流程，不连接设备、不读写游戏、不消耗点数。

* 所有示例成绩都标 ``preview=True``，界面会显示「预览数据」。
* 「预览场景」用于逐个查看界面状态；点开始会跑一段加速的模拟流程。
"""
from __future__ import annotations

import dataclasses
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .backend import Backend, Rect
from .micro import ChartNote, MicroPlan, MicroState, NoteOffset
from .model import (CatalogInfo, ChartRef, CpLedger, DeviceInfo, DeviceState, Difficulty, LogEntry, MODE_BY_KEY,
                    Phase, RoundResult, RunState, Session, Song, Template)

# ---------------------------------------------------------------- 示例曲库
_RAW = [
    (1, 'Yes! BanG_Dream!', "Poppin'Party", (5, 10, 17, 22, 26)),
    (24, 'ときめきエクスペリエンス！', "Poppin'Party", (8, 13, 18, 25, 26)),
    (45, '夢みるSunflower', "Poppin'Party", (7, 13, 19, 25)),
    (128, '六兆年と一夜物語', 'Roselia', (8, 14, 23, 29, 29)),
    (273, '[原曲] final phase', 'コラボレーション', (7, 12, 21, 25)),
    (325, 'EXIST', 'RAISE A SUILEN', (7, 13, 20, 26)),
    (462, 'シル・ヴ・プレジデント', 'ハロー、ハッピーワールド！×P丸様。', (7, 14, 21, 25)),
    (508, 'ファイトソング', 'Roselia', (7, 12, 23, 26)),
    (610, '逆光', 'Afterglow', (6, 12, 19, 26)),
    (700, 'Against the Light', 'Afterglow', (9, 15, 23, 27)),
    (783, 'COMIC PANIC!!!(パラレルver.)', 'PINKISH!!!!', (11, 15, 21, 26, 28)),
    (786, 'ときめきエクスペリエンス！ (月島まりなver.)', '月島まりな', (7, 13, 20, 25, 26)),
    (789, 'WHAT AN EXPLOSION', 'RAISE A SUILEN', (8, 15, 24, 28)),
    (791, '絶対零度', 'RAISE A SUILEN', (9, 15, 24, 28)),
    (800, 'ほれぼれっ☆すまいるゴール！', 'ハロー、ハッピーワールド！', (7, 14, 20, 25)),
    (810, '好き・スキ・だいすき〜ズっ！', 'ハロー、ハッピーワールド！', (8, 14, 20, 25)),
]
_KNOWN_NOTES = {(789, 'expert'): 880, (24, 'expert'): 508, (783, 'special'): 819}
_NOT_LOCAL = {(791, 'expert'), (810, 'expert'), (800, 'hard'), (128, 'special')}
_KEYS = ('easy', 'normal', 'hard', 'expert', 'special')


def _songs() -> List[Song]:
    out = []
    for sid, title, band, levels in _RAW:
        diffs = []
        for key, level in zip(_KEYS, levels):
            notes = _KNOWN_NOTES.get((sid, key), int(round(40 + level * level * 0.85 + level * 6)))
            diffs.append(Difficulty(key, level, notes, (sid, key) not in _NOT_LOCAL))
        out.append(Song(sid, title, band, diffs))
    return out


SCENARIOS: Dict[str, str] = {
    '待机 · 已连接': 'device',
    '未连接设备': 'device',
    'AP 验收 · 演出中 3/5': 'ap',
    'AP 验收 · 需要修复': 'ap',
    'AP 验收 · 达标停止': 'ap',
    '清 CP · 已开局待核对': 'cp',
    '清 CP · 余额不足结束': 'cp',
    '结算读取中断 · 可继续核对': 'results',
    '挖矿 · 运行中': 'perform',
    '用户停止': 'perform',
    '异常停止': 'logs',
}

AP_DIR = r'本地数据\挑战演出\预览-20261114-081205'
CP_DIR = r'本地数据\挑战演出\预览-20261114-083010-清CP'
PRACTICE_DIR = r'本地数据\排练验收\预览-20261114-070244'
ROUTES = {'practice': '单人排练', 'challenge': '挑战演出 · 200 CP'}


def _clock(base: str, add_s: int) -> str:
    h, m, s = (int(x) for x in base.split(':'))
    total = h * 3600 + m * 60 + s + add_s
    return '%02d:%02d:%02d' % (total // 3600 % 24, total // 60 % 60, total % 60)


class SampleBackend(Backend):
    is_preview = True

    def __init__(self) -> None:
        super().__init__()
        self.songs = _songs()
        self.by_id = {s.id: s for s in self.songs}
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.RLock()
        self.offset = 0
        self.balance = 94262
        self.region_rect: Rect = (0, 0, 1280, 720)
        self.settings: Dict[str, Any] = dict(
            center='.5', gap='.1154', touch_y='.821', detect_y='.795', sensitivity='.3', delay_ms='-12',
            tap_hold_ms='45', slide_settle_ms='16', slide_head_hold_ms='12', slide_release_ms='22', jitter='0',
            backend='minitouch', live_sync=False, theme='浅色')
        self.device = DeviceState()
        self.run = RunState()
        self.cp = CpLedger()
        self.sessions: List[Session] = []
        self.rounds: List[RoundResult] = []
        self.chart: Optional[ChartRef] = None
        self.micro = self._sample_micro()
        self.templates = [Template('暂停', '按钮', 'cn', (1216, 8, 52, 52)), Template('下一步', '按钮', 'cn', (1040, 640, 210, 64)),
                          Template('final_cost200', '按钮', 'cn', (820, 560, 300, 70)), Template('挑战演出', '按钮', 'cn', (90, 300, 260, 120)),
                          Template('cp入口', '按钮', 'cn', (960, 180, 240, 90)), Template('演出结果', '按钮', 'jp', (40, 30, 300, 70)),
                          Template('选曲曲名', '歌曲识别区', 'cn', (300, 92, 560, 54))]

    # ================================================================ 工具
    def _now(self) -> str:
        return time.strftime('%H:%M:%S')

    def log(self, level: str, text: str, stage: str = '', detail: str = '', hint: str = '', file: str = '',
            at: Optional[str] = None) -> None:
        self.emit('log', LogEntry(at or self._now(), level, text, stage, detail, hint, file))

    def _emit_run(self) -> None:
        self.emit('run', dataclasses.replace(self.run, offset_ms=self.offset))

    def _emit_cp(self) -> None:
        self.emit('cp', dataclasses.replace(self.cp))

    def _emit_sessions(self) -> None:
        self.emit('sessions', [dataclasses.replace(s, rounds=list(s.rounds)) for s in self.sessions])

    def _chart(self, sid: int, diff: str) -> ChartRef:
        return ChartRef(self.by_id[sid], diff)

    def _busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _later(self, seconds: float, fn: Callable[[], None]) -> None:
        timer = threading.Timer(seconds, fn)
        timer.daemon = True
        timer.start()

    def _round(self, n: int, source: str, at: str, ap: Optional[bool] = True, streak: int = 0,
               cost: int = 0, before: Optional[int] = None, status: str = 'complete', path: str = AP_DIR,
               sid: int = 789, diff: str = 'expert') -> RoundResult:
        chart = self._chart(sid, diff)
        notes = chart.notes or 880
        if ap is True:
            counts = dict(perfect=notes, great=0, good=0, bad=0, miss=0, max_combo=notes)
        elif ap is False:
            counts = dict(perfect=notes - 3, great=2, good=0, bad=0, miss=1, max_combo=512)
        else:
            counts = dict(perfect=0, great=0, good=0, bad=0, miss=0, max_combo=0)
        after = None if before is None or status == 'interrupted' else before - cost
        reconciled = None if not cost else status != 'interrupted'
        return RoundResult(n, at, source, sid, chart.song.title, diff, chart.difficulty.level if chart.difficulty else 0,
                           notes, ap=ap, streak=streak, cost=cost, balance_before=before, balance_after=after,
                           reconciled=reconciled, status=status, screenshot='%s\\round-%03d-result.png' % (path, n),
                           preview=True, **counts)

    def _ap_rounds(self, k: int, route: str, fail_at: Optional[int] = None, start_balance: int = 94862,
                   interrupted_at: Optional[int] = None) -> List[RoundResult]:
        out, bal, streak = [], start_balance, 0
        for i in range(1, k + 1):
            at = _clock('08:12:05', (i - 1) * 206)
            cost = 200 if route == 'challenge' else 0
            if i == interrupted_at:
                r = self._round(i, 'AP 验收', at, None, streak, cost, bal if cost else None, 'interrupted')
                r.note = '已开局并扣点，结算读取中断，未计入连胜'
                out.append(r)
                break
            ap = i != fail_at
            streak = streak + 1 if ap else 0
            r = self._round(i, 'AP 验收', at, ap, streak, cost, bal if cost else None,
                            'complete' if ap else 'failed', AP_DIR if route == 'challenge' else PRACTICE_DIR)
            out.append(r)
            bal -= cost
        return out

    def _history(self) -> List[Session]:
        hist = []
        p = self._ap_rounds(5, 'practice')
        for r in p:
            r.screenshot = r.screenshot.replace(AP_DIR, PRACTICE_DIR)
        hist.append(Session('20261114-070244', '11-14 07:02 · 单人排练 · #789 EXPERT', 'ap', PRACTICE_DIR,
                            Phase.GOAL, '已连续 5 局 AP，达到目标，已自动停止。', p))
        r783 = self._round(1, 'AP 验收', '06:58:40', True, 1, path=r'本地数据\排练验收\预览-20261114-065840', sid=783, diff='special')
        hist.append(Session('20261114-065840', '11-14 06:58 · 单人排练 · #783 SPECIAL', 'ap',
                            r'本地数据\排练验收\预览-20261114-065840', Phase.GOAL, '已连续 1 局 AP，达到目标。', [r783]))
        return hist

    # ================================================================ 生命周期
    def start(self) -> None:
        self.emit('catalog', CatalogInfo(822, 3461, '2026-11-14 06:48'))
        self.emit('settings', dict(self.settings))
        self.emit('templates', list(self.templates))
        self.emit('micro', dataclasses.replace(self.micro, plans=list(self.micro.plans)))
        self.emit('logs', [
            LogEntry('08:10:02', 'info', '就绪。请扫描并连接目标设备。', '启动'),
            LogEntry('08:10:15', 'info', '扫描到 2 台 MuMu 模拟器', '设备'),
            LogEntry('08:10:18', 'ok', '已连接 MuMu 模拟器 12 · 127.0.0.1:16384 · 1280×720', '设备'),
            LogEntry('08:10:19', 'info', '画面经 scrcpy 传输，触控方式 minitouch', '设备'),
            LogEntry('08:10:25', 'ok', '国服游戏已在前台', '设备'),
            LogEntry('08:11:02', 'info', '已选择 #789 WHAT AN EXPLOSION · EXPERT 28（本地 SSMC，880 个判定）', '谱面'),
            LogEntry('08:11:40', 'warn', '曲绘识别置信度 0.71，低于 0.8；已改用文字识别确认曲名', '识曲',
                     '曲绘模板与当前画面的匹配分数 0.71。', '若经常发生，可在「画面与校准」重新录制歌曲识别区。'),
        ])
        self.load_scenario('待机 · 已连接')

    def shutdown(self) -> None:
        self._stop.set()

    def scenarios(self) -> List[str]:
        return list(SCENARIOS)

    # ================================================================ 场景
    def _connected(self) -> DeviceState:
        dev = DeviceInfo('127.0.0.1:16384', 'MuMu 模拟器 12', 'emulator', '1280×720', '已连接')
        other = DeviceInfo('127.0.0.1:16416', 'MuMu 模拟器 12（多开 1）', 'emulator', '1600×900', '可连接')
        return DeviceState('MuMu 模拟器', 'connected', dev, 'cn', 'foreground', 'cn', 'scrcpy',
                           str(self.settings.get('backend', 'minitouch')), time.time() - 1840, '', [dev, other])

    def load_scenario(self, name: str) -> Optional[str]:
        if self._busy():
            self._stop.set()
            self._thread.join(timeout=2)  # type: ignore[union-attr]
        self._stop = threading.Event()
        now = time.time()
        self.device = self._connected()
        self.chart = self._chart(789, 'expert')
        self.run = RunState()
        self.cp = CpLedger(balance_latest=94262, checked_at='08:17:41')
        self.balance = 94262
        self.rounds = []
        self.sessions = self._history()
        resumable: Optional[Session] = None

        def ap_session(phase: Phase, reason: str, rounds: List[RoundResult], route: str = 'challenge') -> Session:
            title = '11-14 08:12 · %s · #789 EXPERT' % ROUTES[route]
            return Session('20261114-081205', title, 'ap', AP_DIR if route == 'challenge' else PRACTICE_DIR,
                           phase, reason, rounds)

        if name == '未连接设备':
            self.device = DeviceState(scanned=[], message='尚未连接设备')
        elif name == 'AP 验收 · 演出中 3/5':
            self.rounds = self._ap_rounds(3, 'challenge')
            self.run = RunState('ap', Phase.PLAYING, ROUTES['challenge'], 'challenge', 4, 0, 3, 5,
                                '第 4 局 · WHAT AN EXPLOSION EXPERT 28', '', now - 640, None, self.offset, 0.46)
            self.cp = CpLedger(94862, 200, 4, 3, 94262, '08:22:15', 4)
            self.sessions.insert(0, ap_session(Phase.PLAYING, '', self.rounds))
        elif name == 'AP 验收 · 需要修复':
            self.rounds = self._ap_rounds(4, 'challenge', fail_at=4)
            reason = '第 4 局非 AP（GREAT 2 · MISS 1），连胜归零，已停止，未开下一局。修正后从第 1 局重新验收。'
            self.run = RunState('ap', Phase.NEEDS_FIX, ROUTES['challenge'], 'challenge', 4, 0, 0, 5,
                                '等待修复', reason, now - 860, now - 20, self.offset, 1.0)
            self.cp = CpLedger(94862, 200, 4, 4, 94062, '08:25:51', None)
            self.balance = 94062
            self.sessions.insert(0, ap_session(Phase.NEEDS_FIX, reason, self.rounds))
        elif name == 'AP 验收 · 达标停止':
            self.rounds = self._ap_rounds(5, 'practice')
            reason = '已连续 5 局 AP，达到本轮目标，已自动停止。'
            self.run = RunState('ap', Phase.GOAL, ROUTES['practice'], 'practice', 5, 0, 5, 5, '已达标', reason,
                                now - 1030, now - 15, self.offset, 1.0)
            self.sessions.insert(0, ap_session(Phase.GOAL, reason, self.rounds, 'practice'))
        elif name == '清 CP · 已开局待核对':
            self.rounds = []
            bal = 94862
            for i in range(1, 4):
                ap = i != 2
                r = self._round(i, '清 CP', _clock('08:30:10', (i - 1) * 191), ap, 0, 200, bal,
                                'complete' if ap else 'failed', CP_DIR)
                self.rounds.append(r)
                bal -= 200
            self.run = RunState('cp', Phase.PLAYING, '连续清 CP', '', 4, 0, 0, 0, '第 4 局 · 已开局，待核对 200 CP',
                                '', now - 600, None, self.offset, 0.32)
            self.cp = CpLedger(94862, 200, 4, 3, 94262, '08:36:33', 4)
            self.sessions.insert(0, Session('20261114-083010', '11-14 08:30 · 连续清 CP · #789 EXPERT', 'cp', CP_DIR,
                                            Phase.PLAYING, '', list(self.rounds)))
        elif name == '清 CP · 余额不足结束':
            self.rounds = []
            bal = 1062
            for i in range(1, 6):
                r = self._round(i, '清 CP', _clock('08:30:10', (i - 1) * 191), True, 0, 200, bal, 'complete', CP_DIR)
                self.rounds.append(r)
                bal -= 200
            reason = '最新核对余额 62 CP，不足 200 CP，已结束。共 5 局，花费 1,000 CP。'
            self.run = RunState('cp', Phase.INSUFFICIENT, '连续清 CP', '', 5, 0, 0, 0, '已结束', reason,
                                now - 980, now - 30, self.offset, 1.0)
            self.cp = CpLedger(1062, 200, 5, 5, 62, '08:43:01', None, '余额不足 200 CP')
            self.balance = 62
            self.sessions.insert(0, Session('20261114-083010', '11-14 08:30 · 连续清 CP · #789 EXPERT', 'cp', CP_DIR,
                                            Phase.INSUFFICIENT, reason, list(self.rounds)))
        elif name == '结算读取中断 · 可继续核对':
            self.rounds = self._ap_rounds(3, 'challenge', interrupted_at=3)
            reason = '结算画面未知或未稳定，未计数并停止。第 3 局已开局并扣 200 CP，可继续核对。'
            self.run = RunState('ap', Phase.ERROR, ROUTES['challenge'], 'challenge', 3, 0, 2, 5, '结算读取中断',
                                reason, now - 700, now - 40, self.offset, 1.0)
            self.cp = CpLedger(94862, 200, 3, 2, 94462, '08:15:31', 3)
            self.balance = 94462
            session = ap_session(Phase.ERROR, reason, self.rounds)
            session.resumable = True
            self.sessions.insert(0, session)
            resumable = session
        elif name == '挖矿 · 运行中':
            self.chart = self._chart(325, 'expert')
            self.run = RunState('perform', Phase.PLAYING, '挖矿', '', 3, 10, 0, 0,
                                '第 3 / 10 首 · 自动识曲 #325 EXIST EXPERT 26', '', now - 410, None, self.offset, 0.63)
        elif name == '用户停止':
            self.run = RunState('perform', Phase.STOPPED, '单人排练', '', 2, 5, 0, 0, '已停止',
                                '你按下了 Esc，已释放全部触点。第 2 / 5 首未完成。', now - 300, now - 12, self.offset)
        elif name == '异常停止':
            reason = 'CP 余额 OCR 不可靠或两次读数不同，未消费。'
            self.run = RunState('cp', Phase.ERROR, '连续清 CP', '', 0, 0, 0, 0, '开局前检查失败', reason,
                                now - 45, now - 5, self.offset)
            self.cp = CpLedger(None, 200, 0, 0, 94262, '08:17:41', None, reason)
            self.log('error', reason, '开局前读取余额',
                     '挑战选曲页右上角的 CP 余额连续两次读数为 94,262 和 94,252，不一致，未点开始。',
                     '确认挑战选曲页未被弹窗遮挡、画面为 1280×720；可在「画面与校准」截图检查余额区域。',
                     r'本地数据\挑战演出\预览-20261114-084455\before-balance.png')
        self._emit_all(resumable)
        if name not in ('待机 · 已连接', '未连接设备'):
            self.log('info', '预览场景：%s' % name, '预览')
        return SCENARIOS.get(name)

    def _emit_all(self, resumable: Optional[Session]) -> None:
        self.emit('device', dataclasses.replace(self.device))
        self.emit('chart', self.chart)
        self._emit_run()
        self._emit_cp()
        self.emit('rounds', list(self.rounds))
        self._emit_sessions()
        self.emit('resumable', resumable)

    # ================================================================ 设备
    def scan(self, source: str) -> None:
        prev = self.device.status
        self.device = dataclasses.replace(self.device, source=source, status='scanning')
        self.emit('device', dataclasses.replace(self.device))

        def done() -> None:
            if source == '安卓手机':
                found = [DeviceInfo('7c3a91e2', 'Xiaomi 13（2211133C）', 'phone', '2400×1080', '可连接'),
                         DeviceInfo('R58N91XYZ', 'Galaxy S21', 'phone', '2400×1080', '未授权')]
            else:
                found = [DeviceInfo('127.0.0.1:16384', 'MuMu 模拟器 12', 'emulator', '1280×720', '可连接'),
                         DeviceInfo('127.0.0.1:16416', 'MuMu 模拟器 12（多开 1）', 'emulator', '1600×900', '可连接')]
            if self.device.device:
                found = [dataclasses.replace(d, state='已连接') if d.serial == self.device.device.serial else d for d in found]
            self.device = dataclasses.replace(self.device, status=prev if prev != 'scanning' else 'disconnected',
                                              scanned=found)
            self.emit('device', dataclasses.replace(self.device))
            self.log('info', '扫描到 %d 台设备（%s）' % (len(found), source), '设备')

        self._later(0.8, done)

    def set_auto_connect_emulator(self, enabled: bool) -> None:
        self.settings['auto_connect_emulator'] = bool(enabled)
        self.emit('settings', dict(self.settings))

    def connect(self, serial: str, source: str, *, remembered=False) -> None:
        found = next((d for d in self.device.scanned if d.serial == serial), None)
        if found is None:
            found = DeviceInfo(serial, '手动地址', 'phone' if source == '安卓手机' else 'emulator', '未知', '可连接')
        if found.state == '未授权':
            self.log('error', '无法连接 %s：设备未授权 USB 调试' % found.name, '设备',
                     'adb 返回 unauthorized。', '在手机上允许本机的 USB 调试后重新扫描。')
            return
        self.device = dataclasses.replace(self.device, status='connecting', source=source)
        self.emit('device', dataclasses.replace(self.device))

        def done() -> None:
            dev = dataclasses.replace(found, state='已连接')
            scanned = [dev if d.serial == serial else dataclasses.replace(d, state='可连接' if d.state == '已连接' else d.state)
                       for d in self.device.scanned]
            self.device = dataclasses.replace(self.device, status='connected', device=dev, scanned=scanned,
                                              connected_at=time.time(), game='foreground', game_region=self.device.region,
                                              touch=str(self.settings.get('backend', 'minitouch')) if source != '安卓手机' else 'adb input')
            self.emit('device', dataclasses.replace(self.device))
            self.log('ok', '已连接 %s · %s · %s' % (dev.name, dev.serial, dev.resolution), '设备')

        self._later(0.7, done)

    def disconnect(self) -> None:
        if self._busy():
            self.stop()
        name = self.device.device.name if self.device.device else ''
        scanned = [dataclasses.replace(d, state='可连接' if d.state == '已连接' else d.state) for d in self.device.scanned]
        self.device = dataclasses.replace(self.device, status='disconnected', device=None, connected_at=None,
                                          game='unknown', game_region=None, scanned=scanned)
        self.emit('device', dataclasses.replace(self.device))
        self.log('info', '已断开 %s' % name if name else '已断开设备', '设备')

    def set_region(self, region: str) -> None:
        self.device = dataclasses.replace(self.device, region=region)
        self.emit('device', dataclasses.replace(self.device))
        self.log('info', '目标区服改为%s' % ('国服' if region == 'cn' else '日服'), '设备')

    def launch_game(self, region: str) -> None:
        if not self.device.connected:
            self.log('warn', '请先连接设备再启动游戏', '设备')
            return
        self.device = dataclasses.replace(self.device, region=region, game='starting')
        self.emit('device', dataclasses.replace(self.device))
        self.log('info', '正在启动%s游戏…' % ('国服' if region == 'cn' else '日服'), '设备')

        def done() -> None:
            self.device = dataclasses.replace(self.device, game='foreground', game_region=region)
            self.emit('device', dataclasses.replace(self.device))
            self.log('ok', '%s游戏已在前台' % ('国服' if region == 'cn' else '日服'), '设备')

        self._later(1.2, done)

    # ================================================================ 曲库
    def search(self, query: str) -> List[Song]:
        q = query.strip().casefold()
        if not q:
            return list(self.songs)
        if q.lstrip('#').isdigit():
            n = q.lstrip('#')
            return [s for s in self.songs if str(s.id).startswith(n)]
        return [s for s in self.songs if q in s.title.casefold() or q in s.band.casefold()]

    def select_chart(self, song_id: int, diff: str) -> None:
        self.chart = self._chart(song_id, diff)
        self.emit('chart', self.chart)
        d = self.chart.difficulty
        self.log('info', '已选择 #%d %s · %s（%s 个判定）' % (song_id, self.chart.song.title, self.chart.diff_label,
                                                       d.notes if d else '?'), '谱面')

    def recognize_song(self) -> None:
        if not self.device.connected:
            self.log('warn', '未连接设备，无法从画面识别歌曲', '识曲')
            return
        self.emit('catalog', CatalogInfo(822, 3461, '2026-11-14 06:48', '正在识别游戏画面…'))

        def done() -> None:
            self.emit('catalog', CatalogInfo(822, 3461, '2026-11-14 06:48'))
            self.select_chart(789, 'expert')
            self.log('ok', '从画面识别到 #789 WHAT AN EXPLOSION · EXPERT（曲名文字 + 难度色）', '识曲')

        self._later(0.9, done)

    def update_catalog(self) -> None:
        self.emit('catalog', CatalogInfo(822, 3461, '2026-11-14 06:48', '正在读取 Bestdori 公开目录…'))
        self.log('info', '开始更新曲库目录', '曲库')

        def done() -> None:
            self.emit('catalog', CatalogInfo(822, 3461, time.strftime('%Y-%m-%d %H:%M')))
            self.log('ok', '曲库目录已更新：822 首，无新增（预览）', '曲库')

        self._later(1.4, done)

    def download_chart(self, song_id: int, diff: str) -> None:
        song = self.by_id.get(song_id)
        if not song:
            return
        self.emit('catalog', CatalogInfo(822, 3461, '2026-11-14 06:48', '正在下载 #%d %s…' % (song_id, diff.upper())))

        def done() -> None:
            for d in song.diffs:
                if d.key == diff:
                    d.local = True
            self.emit('catalog', CatalogInfo(822, 3462, '2026-11-14 06:48'))
            self.log('ok', '已下载 #%d %s · %s 并写入自用版曲库（预览不写文件）' % (song_id, song.title, diff.upper()), '曲库')

        self._later(1.0, done)

    def import_chart(self, path: str) -> None:
        self.log('ok', '已导入本地谱面 %s（预览不写文件）' % path, '曲库')

    # ================================================================ 运行
    def _start_thread(self, target: Callable[..., None], *args: Any) -> None:
        if self._busy():
            self.log('warn', '已有任务在运行，请先停止', '运行')
            return
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._guard, args=(target,) + args, daemon=True)
        self._thread.start()

    def _guard(self, target: Callable[..., None], *args: Any) -> None:
        try:
            target(*args)
        except Exception as exc:  # 模拟里的意外也走「异常停止」
            self.run = dataclasses.replace(self.run, phase=Phase.ERROR, reason=str(exc), ended_at=time.time())
            self._emit_run()
            self.log('error', '模拟流程异常：%s' % exc, '预览')

    def _sleep(self, seconds: float) -> bool:
        return self._stop.wait(seconds)

    def _set(self, **kw: Any) -> None:
        self.run = dataclasses.replace(self.run, **kw)
        self._emit_run()

    def _play(self, label: str, seconds: float = 2.4) -> bool:
        """演出中 → 返回 True 表示被停止。"""
        steps = 16
        for i in range(steps):
            self._set(phase=Phase.PLAYING, detail=label, progress=i / steps)
            if self._sleep(seconds / steps):
                return True
        return False

    def _stopped(self, reason: str = '已按停止，当前触点已释放。') -> None:
        self._set(phase=Phase.STOPPED, reason=reason, ended_at=time.time(), detail='已停止')
        self.log('info', reason, '运行')

    def start_perform(self, mode: str, options: Dict[str, Any]) -> None:
        self._start_thread(self._sim_perform, mode, dict(options))

    def _sim_perform(self, mode: str, options: Dict[str, Any]) -> None:
        mdef = MODE_BY_KEY[mode]
        total = int(options.get('count', 1) or 0) if 'count' in mdef.options else 1
        self.run = RunState('perform', Phase.PREPARING, mdef.label, '', 0, total, 0, 0, '核对游戏前台与区服', '',
                            time.time(), None, self.offset)
        self._emit_run()
        self.log('info', '开始%s（%s）' % (mdef.label, '连续运行' if total == 0 else '%d 首' % total), '演出')
        if self._sleep(0.7):
            return self._stopped()
        n = 0
        title = self.chart.song.title if self.chart else '当前曲目'
        while total == 0 or n < total:
            n += 1
            nav = '等待暂停图标出现' if mode == 'single' else '进入选曲并确认难度'
            self._set(phase=Phase.WAITING, round=n, detail='第 %d 首 · %s' % (n, nav), progress=0.0)
            if self._sleep(0.8):
                return self._stopped()
            if self._play('第 %d%s 首 · %s' % (n, '' if total == 0 else ' / %d' % total, title)):
                return self._stopped('已按停止，当前触点已释放。第 %d 首未完成。' % n)
            if mode == 'single':
                break
            self._set(phase=Phase.READING, detail='第 %d 首结算 · 点击下一步' % n, progress=1.0)
            if self._sleep(0.7):
                return self._stopped()
            self.log('ok', '第 %d 首完成' % n, '演出')
        reason = '单曲演奏完成，结算请在游戏中点击。' if mode == 'single' else '已完成 %d 首。' % n
        self._set(phase=Phase.DONE, reason=reason, ended_at=time.time(), detail='已完成')
        self.log('ok', reason, '演出')

    def start_ap_streak(self, route: str, goal: int, confirmed: bool) -> None:
        self._start_thread(self._sim_ap, route, max(1, int(goal)))

    def _sim_ap(self, route: str, goal: int) -> None:
        chart = self.chart or self._chart(789, 'expert')
        label = '%s %s' % (chart.song.title, chart.diff_label)
        path = AP_DIR if route == 'challenge' else PRACTICE_DIR
        stamp = time.strftime('%m-%d %H:%M')
        session = Session(time.strftime('%Y%m%d-%H%M%S'), '%s · %s · #%d %s' % (stamp, ROUTES[route], chart.song.id, chart.diff.upper()),
                          'ap', path, Phase.PREPARING)
        self.sessions.insert(0, session)
        self.rounds = []
        self.emit('rounds', [])
        self.emit('resumable', None)
        if route == 'challenge':
            self.cp = CpLedger(self.balance, 200, 0, 0, self.balance, self._now())
            self._emit_cp()
        self.run = RunState('ap', Phase.PREPARING, ROUTES[route], route, 0, 0, 0, goal, '核对准备页的曲名与难度', '',
                            time.time(), None, self.offset)
        self._emit_run()
        self.log('info', '开始连续 AP 验收（%s），目标 %d 连 · %s' % (ROUTES[route], goal, label), 'AP 验收')
        if self._sleep(0.8):
            return self._finish_ap(session, Phase.STOPPED, '已按停止，尚未开局。')
        n = streak = 0
        while True:
            n += 1
            before = self.balance
            if route == 'challenge':
                if self.balance < 200:
                    return self._finish_ap(session, Phase.INSUFFICIENT, '最新核对余额 %s CP，不足 200 CP，已停止。' % format(self.balance, ','))
                self.cp = dataclasses.replace(self.cp, started_rounds=self.cp.started_rounds + 1, pending_round=n)
                self._emit_cp()
                self.log('info', '第 %d 局开局前余额 %s CP，已开局，待核对 200 CP' % (n, format(before, ',')), 'AP 验收')
            self._set(phase=Phase.WAITING, round=n, streak=streak, detail='第 %d 局 · 等待暂停图标出现' % n, progress=0.0)
            if self._sleep(0.6) or self._play('第 %d 局 · %s' % (n, label)):
                return self._interrupt(session, n, before, route)
            self._set(phase=Phase.READING, detail='第 %d 局 · 读取结算，等待判定明细稳定' % n, progress=1.0)
            if self._sleep(0.9):
                return self._interrupt(session, n, before, route)
            streak += 1
            cost = 200 if route == 'challenge' else 0
            r = self._round(n, 'AP 验收', self._now(), True, streak, cost, before if cost else None, path=path,
                            sid=chart.song.id, diff=chart.diff)
            if cost:
                self.balance -= 200
                self.cp = dataclasses.replace(self.cp, verified_rounds=self.cp.verified_rounds + 1, pending_round=None,
                                              balance_latest=self.balance, checked_at=self._now())
                self._emit_cp()
                self.log('ok', '余额 %s → %s CP，已核对第 %d 局 200 CP' % (format(before, ','), format(self.balance, ','), n), 'AP 验收')
            self.rounds.append(r)
            session.rounds = list(self.rounds)
            self.emit('round', r)
            self._emit_sessions()
            self.log('ok', '第 %d 局 ALL PERFECT，连续 AP %d / %d' % (n, streak, goal), 'AP 验收')
            self._set(streak=streak)
            if streak >= goal:
                return self._finish_ap(session, Phase.GOAL, '已连续 %d 局 AP，达到本轮目标，已自动停止。' % goal)

    def _interrupt(self, session: Session, n: int, before: int, route: str) -> None:
        if route == 'challenge':
            chart = self.chart or self._chart(789, 'expert')
            r = self._round(n, 'AP 验收', self._now(), None, self.run.streak, 200, before, 'interrupted',
                            sid=chart.song.id, diff=chart.diff)
            r.note = '已开局并扣点，停止时结算未读取'
            self.rounds.append(r)
            session.rounds = list(self.rounds)
            session.resumable = True
            self.emit('round', r)
            self.emit('resumable', dataclasses.replace(session, rounds=list(session.rounds)))
            return self._finish_ap(session, Phase.STOPPED,
                                   '已按停止，触点已释放。第 %d 局已开局（扣 200 CP），结算未核对，可在「每局结果」继续核对。' % n)
        return self._finish_ap(session, Phase.STOPPED, '已按停止，触点已释放。第 %d 局不计入。' % n)

    def _finish_ap(self, session: Session, phase: Phase, reason: str) -> None:
        session.phase, session.reason = phase, reason
        self._emit_sessions()
        self._set(phase=phase, reason=reason, ended_at=time.time(), detail=phase.label)
        self.log('ok' if phase == Phase.GOAL else 'info', reason, 'AP 验收')

    def start_cp_drain(self, confirmed: bool) -> None:
        if not confirmed:
            self.log('warn', '未确认点数消耗，未启动连续清 CP', '清 CP')
            return
        self._start_thread(self._sim_cp)

    def _sim_cp(self) -> None:
        chart = self._chart(789, 'expert')
        session = Session(time.strftime('%Y%m%d-%H%M%S'), '%s · 连续清 CP · #789 EXPERT' % time.strftime('%m-%d %H:%M'),
                          'cp', CP_DIR, Phase.PREPARING)
        self.sessions.insert(0, session)
        self.rounds = []
        self.emit('rounds', [])
        self.cp = CpLedger(self.balance, 200, 0, 0, self.balance, self._now())
        self._emit_cp()
        self.run = RunState('cp', Phase.PREPARING, '连续清 CP', '', 0, 0, 0, 0, '读取挑战选曲页与 CP 余额', '',
                            time.time(), None, self.offset)
        self._emit_run()
        self.log('info', '开始连续清 CP：开局前余额 %s CP，每局 200 CP' % format(self.balance, ','), '清 CP')
        if self._sleep(0.8):
            return self._finish_cp(session, Phase.STOPPED, '已按停止，尚未开局。')
        n = 0
        while True:
            if self.balance < 200:
                return self._finish_cp(session, Phase.INSUFFICIENT,
                                       '最新核对余额 %s CP，不足 200 CP，已结束。共 %d 局，花费 %s CP。'
                                       % (format(self.balance, ','), n, format(n * 200, ',')))
            n += 1
            before = self.balance
            self.cp = dataclasses.replace(self.cp, started_rounds=n, pending_round=n)
            self._emit_cp()
            self.log('info', '第 %d 局已开局，待核对 200 CP' % n, '清 CP')
            if self._play('第 %d 局 · 已开局，待核对 200 CP' % n, 2.0):
                return self._finish_cp(session, Phase.STOPPED,
                                       '已按停止。第 %d 局已开局（扣 200 CP），返回选曲页后未核对。' % n)
            self._set(phase=Phase.READING, round=n, detail='第 %d 局 · 返回选曲页，读取余额' % n, progress=1.0)
            if self._sleep(0.9):
                return self._finish_cp(session, Phase.STOPPED, '已按停止。第 %d 局余额未核对。' % n)
            self.balance -= 200
            r = self._round(n, '清 CP', self._now(), True, 0, 200, before, path=CP_DIR, sid=chart.song.id)
            self.rounds.append(r)
            session.rounds = list(self.rounds)
            self.emit('round', r)
            self._emit_sessions()
            self.cp = dataclasses.replace(self.cp, verified_rounds=n, pending_round=None, balance_latest=self.balance,
                                          checked_at=self._now())
            self._emit_cp()
            self.log('ok', '第 %d 局核对：%s → %s CP' % (n, format(before, ','), format(self.balance, ',')), '清 CP')

    def _finish_cp(self, session: Session, phase: Phase, reason: str) -> None:
        session.phase, session.reason = phase, reason
        self._emit_sessions()
        self.cp = dataclasses.replace(self.cp, end_reason=reason)
        self._emit_cp()
        self._set(phase=phase, reason=reason, ended_at=time.time(), detail=phase.label)
        self.log('ok' if phase == Phase.INSUFFICIENT else 'info', reason, '清 CP')

    def resume_pending(self, path: Optional[str] = None) -> None:
        target = next((s for s in self.sessions if s.resumable and (path is None or s.path == path)), None)
        if target is None:
            self.log('warn', '没有找到已扣点且尚未计入的一局', '继续核对')
            return
        self._start_thread(self._sim_resume, target)

    def _sim_resume(self, session: Session) -> None:
        pending = next((r for r in session.rounds if r.status == 'interrupted'), None)
        if pending is None:
            return
        self.run = RunState('ap', Phase.READING, '继续核对上一局', 'challenge', pending.round, 0, self.run.streak,
                            self.run.goal or 5, '核对第 %d 局：余额差与当前判定明细' % pending.round, '', time.time(),
                            None, self.offset, 1.0)
        self._emit_run()
        self.log('info', '继续核对第 %d 局（%s）' % (pending.round, session.path), '继续核对')
        if self._sleep(1.2):
            return self._stopped('已停止核对，第 %d 局仍待核对。' % pending.round)
        prev_streak = max((r.streak for r in session.rounds if r.status == 'complete'), default=0)
        before = pending.balance_before or self.balance
        done = self._round(pending.round, pending.source, self._now(), True, prev_streak + 1, 200, before,
                           path=session.path, sid=pending.song_id, diff=pending.diff)
        done.note = '继续核对计入：余额差 200 CP，判定明细稳定'
        session.rounds = [done if r.round == pending.round else r for r in session.rounds]
        session.resumable = False
        session.phase, session.reason = Phase.STOPPED, '第 %d 局已补核对并计入原目录；连胜 %d。' % (pending.round, done.streak)
        self.rounds = list(session.rounds)
        self.balance = before - 200
        self.cp = dataclasses.replace(self.cp, verified_rounds=self.cp.verified_rounds + 1, pending_round=None,
                                      balance_latest=self.balance, checked_at=self._now())
        self.emit('rounds', list(self.rounds))
        self._emit_cp()
        self._emit_sessions()
        self.emit('resumable', None)
        self._set(phase=Phase.STOPPED, streak=done.streak, reason=session.reason, ended_at=time.time(), detail='已补核对')
        self.log('ok', '已核对第 %d 局：%s → %s CP，ALL PERFECT，计入原目录' % (
            pending.round, format(before, ','), format(self.balance, ',')), '继续核对')

    def emergency_tap(self) -> None:
        if not self.device.connected:
            self.emit('rescue_error', '请先连接设备')
            return
        self.log('info', '已模拟一次七轨紧急救场点击', '紧急救场')

    def stop(self) -> None:
        if self._busy():
            self._stop.set()
            self._set(phase=Phase.STOPPING, detail='等待当前触点安全释放')
        elif self.run.phase.active:
            self._stopped()
        else:
            self.log('info', '当前没有运行中的任务（Esc）', '运行')

    def adjust_offset(self, delta_ms: int) -> None:
        self.offset += int(delta_ms)
        self._emit_run()
        self.log('info', '实时偏移 %+d ms（正值提前、负值延后）' % self.offset, '偏移')

    def reset_offset(self) -> None:
        self.offset = 0
        self._emit_run()
        self.log('info', '实时偏移已归零', '偏移')

    # ================================================================ 画面与校准
    def snapshot(self) -> None:
        self.emit('frame', None)
        self.log('info', '已截图 1280×720（预览为示意画面）', '画面')

    def set_live(self, on: bool) -> None:
        self.log('info', '实时预览已%s' % ('开启' if on else '关闭'), '画面')

    def tap(self, x: int, y: int) -> None:
        self.log('info', '点按 (%d, %d)' % (x, y), '鼠标控制')

    def drag(self, x1: int, y1: int, x2: int, y2: int, ms: int) -> None:
        self.log('info', '拖动 (%d, %d) → (%d, %d)，%d ms' % (x1, y1, x2, y2, ms), '鼠标控制')

    def record_template(self, kind: str, name: str, rect: Rect, region: str) -> None:
        self.templates = [tp for tp in self.templates if not (tp.name == name and tp.region == region)]
        self.templates.append(Template(name, kind, region, tuple(rect)))
        self.emit('templates', list(self.templates))
        self.log('ok', '已录制%s「%s」（%s）%s' % (kind, name, '国服' if region == 'cn' else '日服', rect), '校准')

    def set_content_region(self, rect: Rect) -> None:
        self.region_rect = tuple(rect)  # type: ignore[assignment]
        self.log('ok', '画面识别区域已设为 %s' % (rect,), '校准')

    def reset_content_region(self) -> None:
        self.region_rect = (0, 0, 1280, 720)
        self.log('info', '画面识别区域已恢复默认（全画面）', '校准')

    def content_region(self) -> Rect:
        return self.region_rect

    # ================================================================ 设置
    def save_settings(self, values: Dict[str, Any]) -> None:
        self.settings.update(values)
        self.emit('settings', dict(self.settings))
        self.log('ok', '设置已保存（预览只保存在内存中）', '设置')

    def defaults(self, kind: str) -> Dict[str, Any]:
        if kind == 'phone':
            return dict(center='.5', gap='.086', touch_y='.821', detect_y='.76', sensitivity='.15', delay_ms='30')
        return dict(center='.5', gap='.1154', touch_y='.821', detect_y='.795', sensitivity='.3', delay_ms='0')

    def apply_touch_backend(self, name: str) -> None:
        self.device = dataclasses.replace(self.device, touch=name)
        self.emit('device', dataclasses.replace(self.device))
        self.log('ok', '模拟器触控方式已切换为 %s' % name, '设置')

    def open_path(self, path: str) -> None:
        self.log('info', '预览不打开文件：%s' % path, '文件')

    # ================================================================ 微操
    def _sample_micro(self) -> MicroState:
        raw = [(3.5, 105), (-1.5, 106), (-3.5, 174), (3.5, 298), (3, 299), (-3.5, 363), (2, 383), (1.5, 384),
               (-3.5, 448), (3, 563), (-3.5, 626), (3.5, 653), (3, 654), (-3.5, 718), (-3.5, 719), (0.5, 751), (-2, 843)]
        plan = MicroPlan('plan-789-ex', 'RAS 活动队 · 示例', 789, 'expert', 880,
                         [NoteOffset(i, v) for v, i in raw], 4825759, 657444, '4>1>5>2>3>3', 0.5,
                         created='2026-11-14 08:40', preview=True)
        return MicroState([plan], None)

    def chart_notes(self, song_id: int, diff: str) -> List[ChartNote]:
        chart = self.by_id.get(song_id)
        d = chart.diff(diff) if chart else None
        if not d or not d.local or not d.notes:
            return []
        plan = {o.index: o.offset_ms for p in self.micro.plans for o in p.offsets if p.song_id == song_id}
        cycle = ('tap', 'tap', 'flick', 'slide_start', 'slide_tick', 'slide_end', 'tap', 'long_start', 'long_end', 'directional')
        out = []
        for i in range(1, d.notes + 1):
            kind = cycle[i % len(cycle)]
            if i in plan:   # 示例：让方案里的 note 都落在允许范围内
                kind = 'tap' if plan[i] < 0 else ('slide_end', 'long_end', 'tap')[i % 3]
            out.append(ChartNote(i, round(1.6 + i * 118.0 / d.notes, 3), kind, 1 + i % 7))
        return out

    def save_micro_plan(self, plan: MicroPlan) -> None:
        self.micro.plans = [p for p in self.micro.plans if p.id != plan.id] + [plan]
        self.emit('micro', dataclasses.replace(self.micro, plans=list(self.micro.plans)))
        self.log('ok', '已保存微操方案「%s」：%d 处偏移（预览只保存在内存中）' % (plan.name, len(plan.offsets)), '微操')

    def delete_micro_plan(self, plan_id: str) -> None:
        self.micro.plans = [p for p in self.micro.plans if p.id != plan_id]
        if self.micro.active == plan_id:
            self.micro.active = None
        self.emit('micro', dataclasses.replace(self.micro, plans=list(self.micro.plans)))
        self.log('info', '已删除微操方案', '微操')

    def set_active_micro(self, plan_id: Optional[str]) -> None:
        self.micro.active = plan_id
        self.emit('micro', dataclasses.replace(self.micro, plans=list(self.micro.plans)))
        plan = self.micro.active_plan()
        self.log('info', '演出时应用微操方案「%s」' % plan.name if plan else '演出时不应用微操方案', '微操')

    def open_url(self, url: str) -> None:
        self.log('info', '预览不打开浏览器：%s' % url, '文件')

    def log_dir(self) -> str:
        from runtime_paths import USER_ROOT
        return str(USER_ROOT / 'logs')

    def asset_dirs(self) -> Dict[str, str]:
        from runtime_paths import RESOURCE_ROOT, USER_ROOT
        return {'game_data': str(RESOURCE_ROOT), 'user': str(USER_ROOT / '素材')}
