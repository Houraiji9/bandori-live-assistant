"""Private process for original navigation and settlement. Device I/O belongs to the host."""
import ctypes
import json
import logging
import os
from pathlib import Path
import sys
import threading
import time

ROOT = Path(__file__).resolve().parent
LIB = ROOT / 'lib'
ctypes.windll.kernel32.SetDllDirectoryW(None)
sys.path.insert(0, str(LIB))
sys._MEIPASS = str(LIB)
DLLS = [os.add_dll_directory(str(d)) for d in
        (LIB, LIB/'cv2', LIB/'numpy.libs', LIB/'PySide6', LIB/'shiboken6', LIB/'maa/bin') if d.is_dir()]
wire = sys.stdout.buffer
sys.stdout = sys.stderr
import numpy as np
from app.core import region
from app.widgets import nav_worker as nav
from app.widgets.auto_play_panel import AutoPlayPanel as Original

lock = threading.RLock()


def send(message):
    wire.write(json.dumps(message, ensure_ascii=True).encode('ascii') + b'\n')
    wire.flush()


def ask(op, **values):
    with lock:
        send(dict(op=op, **values))
        line = sys.stdin.buffer.readline()
        if not line:
            raise EOFError('Client closed')
        return json.loads(line)


class Device:
    is_connected = True
    connected_device = None
    _SETTLE_POPUP_POINTS = ((682, 420), (664, 520))
    _SETTLE_POPUP_TPLS = ('奖励确定.png', '关闭.png', 'ok.png')
    _SETTLE_NEXT_TPLS = ('下一步.png', '下一步2.png')

    def __init__(self):
        self._last_img = None
        self._last_img_at = 0.0
        self._fast_settle_mode = None
        self._fast_settle_at = 0.0
        self._fast_settle_busy = False

    def screencap(self):
        with lock:
            send({'op': 'frame'})
            data = sys.stdin.buffer.read(1280*720*3)
            if len(data) != 1280*720*3:
                raise EOFError('Game frame stream closed')
            img = np.frombuffer(data, np.uint8).reshape((720, 1280, 3))
            self._last_img = img
            self._last_img_at = time.monotonic()
            targets = getattr(self, 'return_targets', ())
            if targets:
                hit = nav._match_any(img, targets, .7)
                name = hit[0] if hit else None
                if name and name == getattr(self, 'return_candidate', None):
                    # A second destination frame also terminates the native tap thread.
                    ask('done')
                self.return_candidate = name
            return img

    def _interleave_fast_settlement(self):
        """When the native popup tap loop fires, also tap lit Next/popup buttons."""
        now = time.monotonic()
        if self._fast_settle_busy or now - self._fast_settle_at < .09:
            return
        self._fast_settle_busy = True
        try:
            self._fast_settle_at = now
            img = self._last_img
            if img is None or now - self._last_img_at > .10:
                img = self.screencap()
            if getattr(self, 'return_candidate', None):
                return
            terminal = getattr(self, 'terminal', None)
            if terminal and nav._match_one(img, terminal, .7):
                ask('terminal_choice')
                return
            popup = nav._match_any(img, self._SETTLE_POPUP_TPLS, .75)
            if popup:
                x, y = int(popup[1][0]), int(popup[1][1])
                if terminal:
                    left, top, width, height = nav._roi_for(terminal)
                    if left <= x < left + width and top <= y < top + height:
                        ask('terminal_choice')
                        return
                ask('tap', x=x, y=y)
                return
            nxt = nav._match_any(img, self._SETTLE_NEXT_TPLS, .72)
            if nxt:
                x, y = int(nxt[1][0]), int(nxt[1][1])
                if terminal:
                    left, top, width, height = nav._roi_for(terminal)
                    if left <= x < left + width and top <= y < top + height:
                        ask('terminal_choice')
                        return
                ask('tap', x=x, y=y)
        finally:
            self._fast_settle_busy = False

    def click(self, x, y):
        if getattr(self, 'return_candidate', None):
            self.screencap()
            if self.return_candidate:
                return False
        terminal = getattr(self, 'terminal', None)
        if terminal:
            left, top, width, height = nav._roi_for(terminal)
            if left <= x < left+width and top <= y < top+height:
                if nav._match_one(self.screencap(), terminal, .7):
                    ask('terminal_choice')
                    return False
        sent = ask('tap', x=int(x), y=int(y))
        if sent and self._fast_settle_mode and (int(x), int(y)) in self._SETTLE_POPUP_POINTS:
            self._interleave_fast_settlement()
        return sent


class Navigation(nav.NavWorker):
    def _prepare_game(self):
        return ask('foreground')

    def _smart_restart_game(self):
        return ask('recover', reason='原版导航请求恢复游戏')

    def _restart_emulator(self):
        return self._smart_restart_game()

    def _restart_emulator_limited(self):
        return self._smart_restart_game()

    def _do_ocr(self, img):
        self.sid = ask('identify')
        if self.sid:
            self.on_song_matched()
        else:
            self._ocr_retries += 1

    def local_play(self):
        if not self.sid:
            ask('fault', message='开始演出前未识别谱面')
            return
        result = ask('play', song=int(self.sid), slot=1)
        if result == 'done':
            self.on_play_done()
        return result

    def note_ready(self):
        self.ready_to_play = True

    def _monitor_playback(self):
        # The original emits detect_ready after finding Pause, then clears its
        # completion event on entering the monitor. Play at this boundary so
        # the synchronous client acknowledgement cannot be cleared by that race.
        if not self.ready_to_play:
            raise RuntimeError('挖矿未检测到开始演出的暂停按钮')
        self.ready_to_play = False
        if self.local_play() == 'done':
            return 'play_done'
        return super()._monitor_playback()

    def settle_at_selection(self):
        if not super()._run_settlement():
            return False
        until=time.monotonic()+15
        while time.monotonic()<until:
            if nav._match_one(self._dm.screencap(), self._lobby_tpl, .7):
                return True
            time.sleep(.15)
        raise RuntimeError('未确认回到本区服选曲页')

    def _run_settlement(self):
        complete = self.settle_at_selection()
        if complete and getattr(self, 'mining_auto', False):
            ask('settled', units=1)
        return complete

    def _adb_screencap(self):
        return self._dm.screencap()

    def _check_game_alive(self):
        # The parent owns the connected device and verifies its foreground package.
        return ask('foreground')


class Status:
    def setText(self, message):
        ask('status', text=str(message))

    def setStyleSheet(self, value):
        pass


class MedleyLoss(Exception):
    pass


class Panel:
    """Bind the original mode methods to local device, playback and display ports."""
    def __init__(self, config):
        self.config = config
        self._dm, self._tw = Device(), None
        which = config['mode']
        self._medley_running = which == 'medley'
        self._f5_running = which in ('f5_solo','f5_team')
        self._f5_team = which == 'f5_team'
        self._db_running = which == 'versus'
        self._coop_diff = config.get('diff','expert')
        self._coop_confirm_mode = config.get('vote','random')
        self._db_mode = config.get('room','free')
        self._round_count = 0
        self._db_mode_done = self._db_diff_checked = self._f5_diff_checked = False
        self._coop_play_count = self._medley_round_count = 0
        self._coop_play_limit = self._medley_round_limit = config.get('limit',1)
        self._medley_start_song = 1
        self._medley_need_shake = self._medley_flow_started = True
        self._medley_taps_stop = self._medley_taps_thread = None
        self._medley_settle_saw_lobby = False
        self._vision_running = self._playing = False
        self._cur_song = config.get('song') if self._medley_running else None
        self._coop_done_evt = threading.Event()
        self._f5_done_evt = threading.Event()
        self._medley_done_evt = threading.Event()
        self._lbl_status = self._btn_medley = Status()
        self._ui_signal = self
        self.slot = 1
        self.engine = Navigation(self._dm, self._coop_diff, play_limit=self.config.get('limit',1),
            cp_mode=which=='cp', medley_mode=self._medley_running,
            db_mode=self._db_running, f5_mode=self._f5_running)
        self._medley_nav_worker = self.engine
        self.engine.medley_start_index.connect(self._on_medley_start_index)
        self.engine.status.connect(self._lbl_status.setText)
        self.engine._note_progress()

    def __getattr__(self, name):
        # Only explicitly requested members declared by the original panel,
        # without creating a Qt window or starting the original application.
        try:
            member = vars(Original)[name]
        except KeyError:
            raise AttributeError(name) from None
        return member.__get__(self,type(self)) if hasattr(member,'__get__') else member

    def navigate(self):
        self.engine._note_progress()
        initial = self.engine._detect_initial_state()
        return bool(initial and self.engine._run_navigation(initial))

    def _medley_reacquire(self):
        return self.navigate()

    def _db_navigate(self):
        return self.navigate()

    def _f5_navigate(self):
        return self.navigate()

    def _medley_emergency(self, reason, *args, **kwargs):
        ask('recover', reason=reason)
        self.engine._network_died = False
        return self.navigate()

    def _medley_reload_chart(self, tag=''):
        self._cur_song = self.config['song']

    def _third_miss_enabled(self):
        return self.config.get('third_miss', False)

    def _medley_clear_third_miss(self, reload=True):
        self.third_override = False

    def _medley_apply_third_miss(self):
        self.third_override = True

    def _update_nav_enabled(self): pass
    def _update_coop_enabled(self): pass
    def _update_team_enabled(self): pass

    def _stop_db(self): self._db_running = False
    def _stop_5v5(self): self._f5_running = False

    def _coop_ensure_difficulty(self, diff=None, checked_attr='_coop_diff_checked'):
        if not Original._coop_ensure_difficulty(self, diff, checked_attr):
            ask('fault', message='准备页未确认所选难度')
            return False
        return True

    def _coop_recognize_song(self):
        self._cur_song = ask('identify')
        return bool(self._cur_song)

    def _medley_detect_pause_and_play(self, start_name):
        self.slot = self._MEDLEY_START.index(start_name) + 1
        try:
            return Original._medley_detect_pause_and_play(self,start_name)
        except MedleyLoss:
            return 'hp_exit'

    def emit(self, action, payload):
        events = {'medley_start':self._medley_done_evt, 'coop_start':self._coop_done_evt,
                  'f5_start':self._f5_done_evt}
        if action not in events:
            raise RuntimeError('Unexpected original playback request: '+str(action))
        report = dict(song=int(self._cur_song), slot=self.slot)
        if action == 'medley_start':
            import base64
            import cv2
            template = nav._load_template('生命值用尽.png')
            if template is not None:
                report['hp'] = dict(roi=self._MEDLEY_HP_DEAD_ROI[region.get_region()],
                                    png=base64.b64encode(cv2.imencode('.png',template)[1]).decode('ascii'))
        result = ask('play', **report)
        if action == 'medley_start' and self._medley_hp_dead(self._dm.screencap()):
            raise MedleyLoss()
        if result == 'interrupted':
            ask('fault', message='演奏已中断，画面未确认组曲生命耗尽')
            return
        events[action].set()

    def _db_select_mode(self):
        if region.get_region() != 'cn':
            return Original._db_select_mode(self)
        # CN uses a carousel. Confirm its centre card after tapping a side card.
        name = self.config['room']
        limit = time.monotonic()+8
        while time.monotonic() < limit:
            screen = self._dm.screencap()
            if not nav.db_in_mode_select(screen):
                return False
            if room_card(screen,name,True):
                return True
            side = room_card(screen,name,False)
            if side:
                self._dm.click(*side[:2])
            time.sleep(.25)
        return False

    def _db_wait_back_home(self, timeout=90):
        if not Original._db_wait_back_home(self,timeout):
            ask('fault', message='对邦未确认返回房型选择页')
            return False
        ask('settled', units=1)
        return True

    def _f5_watch_after_settle(self, timeout=90):
        ok = Original._f5_watch_after_settle(self,timeout)
        screen = self._dm.screencap()
        dest = nav.f5_in_room(screen) if self._f5_team else nav._match_one(screen,'团队演出首页.png',.7)
        if not ok or not dest:
            ask('fault', message='5v5未确认返回本次匹配方式的目标页')
            return False
        ask('settled', units=1)
        return True

    def _medley_settle_mid(self, next_name):
        return Original._medley_settle_mid(self,next_name)

    @property
    def _medley_round_count(self):
        return self._round_count

    @_medley_round_count.setter
    def _medley_round_count(self, value):
        if value > self._round_count:
            # Original accepts a disappearing Again control. Require the actual
            # suite landing screen before adding a round to the client's tally.
            until = time.monotonic()+20
            while time.monotonic()<until:
                a=self._dm.screencap()
                if nav._match_any(a,['自由组曲.png','组曲随机选取.png','开始第一首.png'],.7):
                    ask('settled', units=1)
                    break
                time.sleep(.15)
            else:
                ask('fault', message='组曲结算未确认返回组曲页')
                return
        self._round_count = value


def room_card(screen, name, center):
    import cv2
    filename = name+('-center' if center else '-side')+'.png'
    if filename not in cards:
        data=np.frombuffer((ROOT/'cn-versus'/filename).read_bytes(),np.uint8)
        cards[filename]=cv2.imdecode(data,cv2.IMREAD_COLOR)
    roi=(450,135,380,270) if center else (110,180,1050,240)
    return nav.match_template(screen,cards[filename],.90,roi)


cards = {}


def localize_cn_versus():
    import cv2
    original = nav._match_one
    title = cv2.imdecode(np.frombuffer((ROOT/'cn-versus/title.png').read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    def match(img, name, threshold=.7):
        if name == nav.DB_ENTRY_TPL:
            return nav.match_template(img, nav._load_template(name), .88, (650, 165, 545, 395))
        if name in (nav.DB_ROOM_TPL, nav.DB_OK_TPL):
            if not nav.match_template(img, title, .9, (103, 12, 173, 40)):
                return None
        return original(img, name, threshold)
    nav._match_one = match


def install_fast_settlement():
    """Interleave lit Next/popup taps during original multiplayer settlement loops."""
    if getattr(nav.run_settlement, '_fast_settle_wrapped', False):
        return
    orig_public = nav.run_settlement
    orig_team = nav.run_settlement_team

    def wrap(func, kind):
        def wrapped(dm, *args, **kwargs):
            prev = getattr(dm, '_fast_settle_mode', None)
            if hasattr(dm, '_fast_settle_mode'):
                dm._fast_settle_mode = kind
            try:
                return func(dm, *args, **kwargs)
            finally:
                if hasattr(dm, '_fast_settle_mode'):
                    dm._fast_settle_mode = prev
        wrapped._fast_settle_wrapped = True
        return wrapped

    nav.run_settlement = wrap(orig_public, 'public')
    nav.run_settlement_team = wrap(orig_team, 'team')


def main():
    config=json.loads(sys.stdin.buffer.readline())
    # The official setter persists the user's choice in the original installation.
    # This worker belongs to one run and keeps that same setting process-local.
    region._current = config['region']
    install_fast_settlement()
    mode=config['mode']
    if mode=='versus' and config['region']=='cn':
        localize_cn_versus()
    # Original loops log unexpected exceptions and retry. Surface these to the host.
    class FailRun(logging.Handler):
        def emit(self, record):
            if record.exc_info:
                ask('fault', message=record.getMessage()+' · '+str(record.exc_info[1]))
    logging.getLogger().addHandler(FailRun())
    panel=Panel(config)
    if mode in ('mining','jp_public','jp_team'):
        deadline = time.monotonic() + 90
        stable = 0
        while time.monotonic() < deadline:
            img = panel._dm.screencap()
            paused = nav._match_any(img, ['暂停按钮.png','协力暂停.png'], .7)
            marker = nav._match_any(img, ['下一步.png','下一步2.png','再次演出.png','是.png'], .7)
            stable = stable + 1 if marker and not paused else 0
            if stable >= 2:
                break
            time.sleep(.12)
        else:
            raise RuntimeError('谱面已结束，等待本区服结算画面超时')
    if mode in ('cp','mining'):
        if not panel.engine._run_settlement():
            raise RuntimeError('原版未完成选曲返回')
    elif mode in ('jp_public','jp_team'):
        team = mode == 'jp_team'
        targets = ['不指定歌曲.png','协力准备完毕.png']
        if not team:
            targets += list(Original._COOP_ROOM_BUTTONS) + ['协力演出.png']
        panel._dm.return_targets = targets
        if config.get('finishing'):
            panel._dm.terminal = '是.png' if team else '再次演出.png'
        func = nav.run_settlement_team if team else nav.run_settlement
        if not func(panel._dm, None, lambda:False):
            raise RuntimeError('日服协力或车队结算未确认完成')
        until = time.monotonic()+45
        while time.monotonic()<until:
            if nav._match_any(panel._dm.screencap(), targets, .7):
                break
            time.sleep(.15)
        else:
            raise RuntimeError('日服结算后未确认回到房间、投票或准备页')
    elif mode=='mining_auto':
        engine=panel.engine
        engine.sid=None
        engine.mining_auto=True
        engine.ready_to_play=False
        engine.detect_ready.connect(engine.note_ready)
        engine.start_playback.connect(engine.local_play)
        reasons=[]
        engine.finished.connect(reasons.append)
        engine.run()
        if 'done_all' in reasons:
            send({'op':'done','reason':'done_all'})
            return
        if reasons != ['limit_reached']:
            raise RuntimeError('原版挖矿结束 · '+str(reasons))
    elif mode=='medley':
        if not panel.navigate(): raise RuntimeError('原版组曲导航未到位')
        panel._medley_loop_inner()
    elif mode=='versus':
        panel._db_loop_inner()
    elif mode=='f5_solo':
        panel._f5_solo_loop_inner()
    elif mode=='f5_team':
        panel._f5_team_loop_inner()
    else:
        raise ValueError('Unknown activity mode')
    if mode not in ('cp','mining','mining_auto','jp_public','jp_team'):
        count=panel._medley_round_count if mode=='medley' else panel._coop_play_count
        if not config['limit'] or count != config['limit']:
            raise RuntimeError('原版循环提前结束，未达到本次上限')
    send({'op':'done'})


if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        send({'op':'error','message': type(exc).__name__+' '+str(exc)})
        raise

