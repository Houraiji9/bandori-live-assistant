"""Production run bridge. Host calls init_runs() after Backend.__init__().

Host supplies emit, device/book/vision/game, selected_chart, settings,
output_root, region, source. Optional runs_options(overrides) may replace the
default Options builder. All device work is confined to one worker. Stop only
signals that worker; run_active stays true until its finally releases contacts.
"""
import copy
from dataclasses import fields, replace
import json
import queue
import re
from pathlib import Path
import threading
import time

from ui.model import (RunState, RoundResult, Session, CpLedger, LogEntry, Song, ChartRef,
                      Phase, MODE_BY_KEY, MATCH_MODES, REFILL_MODES, TEMP_DIFF_CHOICES, phase_from_status)
from engine import Options, Runner, Cancelled
from practice_streak import run_streak, PracticeReader
from challenge_streak import run_challenge, inspect_resume, latest_paid_session


class RunsMixin:
    def init_runs(self):
        self.run_active=False
        self._runs_lock=threading.RLock()
        self._run_stop=threading.Event()
        self._run_thread=None
        self._run_state=RunState()
        self._run_offset=0
        self._run_temp_ap=False
        self._run_temp_ap_locked=False
        self._run_temp_ap_active=False
        self._run_temp_diff=''
        self._run_temp_diff_locked=False
        self._run_temp_diff_active=''
        self._run_manual_bailout=threading.Event()
        self._manual_pick_lock=threading.Lock()
        self._manual_pick=None
        self._run_directory=None
        self._run_chart=None
        self._history_generation=0
        self._run_log_queue=queue.Queue()
        def write_logs():
            while True:
                directory,line=self._run_log_queue.get()
                try:
                    directory.mkdir(parents=True,exist_ok=True)
                    with (directory/'run.log').open('a',encoding='utf-8') as stream:stream.write(line+'\n')
                except OSError as exc:self._publish('log',LogEntry(time.strftime('%H:%M:%S'),'warn','演出日志未能落盘',detail=str(exc),file=str(directory/'run.log')))
                finally:self._run_log_queue.task_done()
        threading.Thread(target=write_logs,name='ui-run-log-writer',daemon=True).start()

    @property
    def run_chart(self):
        return copy.deepcopy(self._run_chart)

    def _publish(self,topic,value):
        self.emit(topic,copy.deepcopy(value))

    def _room_status(self, status, detail, sid, difficulty):
        phases = {'waiting': Phase.WAITING, 'recognizing': Phase.PREPARING,
                  'recognized': Phase.WAITING, 'playing': Phase.PLAYING, 'reading': Phase.READING}
        with self._runs_lock:
            state = self._run_state
            if not self.run_active or self._run_stop.is_set() or state.mode not in ('coop', 'convoy'):
                return
            chart = state.live_chart
            if sid is None:
                if status in ('waiting', 'recognizing'):
                    chart = None
            elif chart is None or (chart.song.id, chart.diff) != (sid, difficulty):
                # The in-memory catalog is already indexed. Playback never waits on disk or artwork.
                song = getattr(self, '_songs', {}).get(sid)
                chart = ChartRef(song or Song(sid, '曲名未知', '', []), difficulty, '房间识别')
            pending_bailout = state.manual_bailout_pending
            dropped_bailout_reason = None
            if status in ('waiting', 'recognizing', 'reading'):
                if self._run_manual_bailout.is_set() or pending_bailout:
                    dropped_bailout_reason = (
                        '本曲已进入结算，刚才的主动跳车未执行' if status == 'reading'
                        else '已离开当前演奏，刚才的主动跳车未执行'
                    )
                self._run_manual_bailout.clear()
                pending_bailout = False
            self._run_state = replace(state, phase=phases[status], detail=detail, live_detail=detail,
                                      live_status=status, live_chart=chart, manual_bailout_pending=pending_bailout)
            self._publish('run', self._run_state)
        if dropped_bailout_reason:
            self._run_log(dropped_bailout_reason)

    def _refill_changed(self, data):
        if not isinstance(data, dict):
            return
        snapshot = {
            'boost': int(data.get('boost', 0)),
            'small_cans': int(data.get('small_cans', 0)),
            'large_cans': int(data.get('large_cans', 0)),
            'stars': int(data.get('stars', 0)),
            'pending': copy.deepcopy(data.get('pending')),
            'transactions': copy.deepcopy(list(data.get('transactions') or [])),
        }
        with self._runs_lock:
            if not self.run_active:
                return
            self._run_state = replace(self._run_state, refill=snapshot)
            self._publish('run', self._run_state)

    def _run_log(self,message,level='info'):
        self._publish('log',LogEntry(time.strftime('%H:%M:%S'),level,str(message)))
        if self.run_active and self._run_directory:
            self._run_log_queue.put((self._run_directory,time.strftime('%H:%M:%S')+' ['+level+'] '+str(message)))
        phase=None
        if str(message).startswith('正在演奏'):phase=Phase.PLAYING
        elif str(message).startswith(('等待首音符','等待单人','等待用连续')):phase=Phase.WAITING
        elif str(message).startswith(('已发完整','读取结算')):phase=Phase.READING
        elif str(message).startswith('活动返回 ·'):phase=Phase.WAITING
        elif str(message).startswith('活动准备 ·'):phase=Phase.PREPARING
        if phase is not None and self._run_state.mode not in ('coop', 'convoy'):
            with self._runs_lock:
                if self.run_active and not self._run_stop.is_set():
                    self._run_state=replace(self._run_state,phase=phase,detail=str(message))
                    self._publish('run',self._run_state)
        completed=re.search(r'已完成\s*(\d+)\s*(?:首|轮)',str(message))
        if completed and self.run_active and self._run_state.kind=='perform':
            with self._runs_lock:
                self._run_state=replace(self._run_state,round=int(completed[1]))
                self._publish('run',self._run_state)

    def runs_options(self,overrides=None):
        values={}
        source=copy.deepcopy(self.settings)
        source.update(overrides or {})
        for item in fields(Options):
            if item.name not in source:continue
            value=source[item.name]
            if item.type in (bool,'bool'):
                if isinstance(value,str):
                    if value.lower() not in ('true','false','1','0'):raise ValueError('无效布尔设置：'+item.name)
                    value=value.lower() in ('true','1')
                else:value=bool(value)
            elif item.type in (int,'int'):value=int(value)
            elif item.type in (float,'float'):value=float(value)
            values[item.name]=value
        option=Options(**values);option.validate()
        return option

    def _ready(self,chart,paid=False,activity=False):
        if self.device is None or self.game is None or self.vision is None:
            raise ValueError('请先连接设备')
        region=getattr(self,'region','cn')
        if getattr(self.game,'region',region)!=region:raise ValueError('目标区服与连接区服不一致，请先明确切换')
        if paid or chart is not None:
            if chart is None:raise ValueError('请先选定曲目和难度')
            if chart.diff not in self.book.difficulties(chart.song.id):raise ValueError('所选本地谱面不可用')
        if paid:
            if region not in (('cn','jp') if activity else ('cn',)) or self.device.phone or getattr(self,'source','MuMu 模拟器')!='MuMu 模拟器':
                raise ValueError('CP活动支持国服/日服 MuMu；旧版挑战恢复仅支持国服。歌曲、难度和消耗会再次核对')

    def _error(self,exc):
        self._run_log(str(exc),'error')
        if not self.run_active:self._publish('run',RunState(phase=Phase.ERROR,reason=str(exc)))

    def _launch(self,kind,mode,route,goal,overrides,call,resume=None,activity_cost=None):
        with self._runs_lock:
            if self.run_active or getattr(self,'active',False):
                self._run_log('已有设备操作或演出正在运行，请先停止或等待','warn');return
            try:
                chart=copy.deepcopy(self.selected_chart)
                if ((mode == 'coop' and overrides.get('pick') in ('不指定歌曲', '随机选曲'))
                        or (mode == 'convoy' and overrides.get('auto_song') is True)):
                    chart = None
                if mode in ('convoy','medley') and 'song' in overrides and overrides.get('diff') == 'expert':
                    chart = self.runs_chart_info(overrides['song'], 'expert')
                    if chart is None:
                        raise ValueError('曲库中缺少本次固定曲目的 EXPERT 谱面')
                definition=MODE_BY_KEY.get(mode)
                if chart is None and (kind!='perform' or (definition and definition.needs_chart)):
                    raise ValueError('请先选定本次曲目和难度')
                self._ready(chart,paid=route in ('challenge','activity'),activity=route=='activity')
                options=self.runs_options({**overrides,'region':getattr(self,'region','cn'),
                    **({'song':chart.song.id,'diff':overrides.get('diff', chart.diff)} if chart else {})})
                options.validate()
                if mode in ('coop','convoy') and options.diff != overrides.get('diff'):
                    raise ValueError(definition.label+'难度与本次选择不一致，请重新选择难度')
                if self.device.phone and mode!='single':raise ValueError('手机仅支持单曲入口')
                if (route=='practice' or mode=='practice') and (options.region!='cn' or self.device.phone or getattr(self,'source','MuMu 模拟器')!='MuMu 模拟器'):
                    raise ValueError('自动免费排练仅适配国服 MuMu')
            except (ValueError,TypeError) as exc:self._error(exc);return
            self.run_active=True
            self._history_generation+=1
            self._run_stop=threading.Event()
            stop=self._run_stop
            self._run_chart=chart
            folder='活动演出' if kind=='activity' else '连续清CP' if kind=='cp' else '挑战演出' if route=='challenge' else '连续全P排练' if kind=='ap' else '演出记录'
            directory=Path(resume['path']) if resume else Path(self.output_root)/folder/(time.strftime('%Y%m%d-%H%M%S')+'-'+str(time.time_ns()))
            self._run_directory=directory
            self._completed_performance_rounds=0
            temp_ap = self._run_temp_ap if mode in MATCH_MODES else False
            temp_diff = self._run_temp_diff if mode in MATCH_MODES else ''
            if mode not in MATCH_MODES:
                self._run_temp_ap = False
                self._run_temp_diff = ''
            self._run_temp_ap_locked = False
            self._run_temp_ap_active = False
            self._run_temp_diff_locked = False
            self._run_temp_diff_active = ''
            self._run_manual_bailout.clear()
            initial_refill = (dict(boost=0, small_cans=0, large_cans=0, stars=0, pending=None, transactions=[])
                              if kind == 'perform' and options.auto_refill else None)
            self._run_state=RunState(kind=kind,phase=Phase.PREPARING,mode=mode,route=route,
                total=options.count,goal=goal,offset_ms=self._run_offset,started_at=time.time(),
                detail=('继续核对原记录；' if resume else '')+('已锁定 #%s %s' % (chart.song.id,chart.diff.upper()) if chart else '实际歌曲由正式匹配流程确认'),
                temp_ap=temp_ap,temp_ap_locked=False,temp_diff=temp_diff,temp_diff_locked=False,
                refill=initial_refill,manual_bailout_pending=False)
            if mode in ('coop', 'convoy'):
                detail = '正在观察房间，等待本局抽选'
                self._run_state = replace(self._run_state, live_status='waiting', live_detail=detail, detail=detail)
            self._publish('rounds',[])
            self._publish('cp',CpLedger(cost=activity_cost if route=='activity' else 200 if route=='challenge' else 0))
            self._publish('run',self._run_state)
            device,book,vision,game=self.device,self.book,self.vision,self.game

            def write_performance_summary(data):
                from product_updates import _atomic_json
                record=self._read_json(directory/'补火记录.json')
                if record:
                    data['refill']={key:record[key] for key in ('boost','small_cans','large_cans','stars','pending') if key in record}
                    data['refill']['transactions']=list(record.get('transactions') or [])
                elif options.auto_refill and not (directory/'补火记录.json').exists():
                    data['refill']=dict(boost=0, small_cans=0, large_cans=0, stars=0, pending=None, transactions=[])
                data['completed_rounds'] = data['rounds']
                _atomic_json(directory/'summary.json',data)

            def worker():
                final=None
                try:
                    directory.mkdir(parents=True,exist_ok=True)
                    meta=self._metadata(chart,route,kind,goal)
                    if route=='activity':meta.update(cost=activity_cost,activity='cp_challenge')
                    meta.update(serial=getattr(device,'serial',None),region=options.region,mode=mode,
                        options={item.name:getattr(options,item.name) for item in fields(Options)})
                    if not resume:(directory/'ui-session.json').write_text(json.dumps(meta,ensure_ascii=False),encoding='utf-8')
                    if resume:self._publish_history(directory,meta,resume)
                    no_micro_mode = mode in ('coop', 'v5') or (mode == 'convoy' and overrides.get('auto_song', True) is True)
                    effective_book=(self.micro_book_for_run(options)
                                    if not no_micro_mode and callable(getattr(self,'micro_book_for_run',None))
                                    else book)
                    if callable(getattr(game,'set_auto_restart',None)):
                        game.set_auto_restart(bool(options.auto_restart or (options.mode=='协力' and options.coop_bailout)))
                    summary=call(device,effective_book,vision,game,options,stop,directory,goal)
                    if not isinstance(summary,dict):raise ValueError('正式执行器没有返回可靠汇总')
                    if kind=='perform':write_performance_summary(summary)
                    self._publish_history(directory,meta,summary)
                    phase=self._history_phase(meta,summary)
                    with self._runs_lock:
                        final=replace(self._run_state,phase=phase,round=int(summary.get('rounds',self._run_state.round)),
                            streak=int(summary.get('streak',self._run_state.streak)),reason=str(summary.get('reason') or summary.get('error') or ''),ended_at=time.time())
                except Exception as exc:
                    reason = str(exc).strip() or ('演出已停止' if isinstance(exc, Cancelled) else type(exc).__name__)
                    summary=self._read_json(directory/'summary.json')
                    if not summary and kind=='perform':
                        summary={'status':'cancelled' if isinstance(exc,Cancelled) else 'error','rounds':self._completed_performance_rounds,'reason':reason}
                        try:write_performance_summary(summary)
                        except OSError:pass
                    if summary:self._publish_history(directory,self._metadata(chart,route,kind,goal),summary)
                    with self._runs_lock:
                        final=replace(self._run_state,phase=Phase.STOPPED if isinstance(exc,Cancelled) else Phase.ERROR,round=(summary or {}).get("rounds",self._run_state.round),reason=reason,ended_at=time.time())
                        if mode in ('coop', 'convoy') and final.phase == Phase.ERROR:
                            final=replace(final,live_status='failed',live_detail=reason)
                    self._run_log(reason,'warn' if isinstance(exc,Cancelled) else 'error')
                finally:
                    try:device.release()
                    except Exception as exc:
                        final=replace(final or self._run_state,phase=Phase.ERROR,reason='触点释放失败：'+str(exc),ended_at=time.time())
                    with self._runs_lock:
                        self.run_active=False
                        self._run_temp_ap=False
                        self._run_temp_ap_locked=False
                        self._run_temp_ap_active=False
                        self._run_temp_diff=''
                        self._run_temp_diff_locked=False
                        self._run_temp_diff_active=''
                        self._run_manual_bailout.clear()
                        self._run_state=replace(final or replace(self._run_state,phase=Phase.ERROR,reason='执行未完成',ended_at=time.time()),temp_ap=False,temp_ap_locked=False,temp_diff='',temp_diff_locked=False,manual_bailout_pending=False)
                        self._publish('run',self._run_state)
                    self._cancel_manual_song_pick(None, '演出任务已结束')
                    self.refresh_sessions()
            self._run_thread=threading.Thread(target=worker,name='ui-production-run',daemon=True)
            self._run_thread.start()

    def start_perform(self,mode,options):
        definition=MODE_BY_KEY.get(mode)
        if definition is None:self._error(ValueError('未知演出模式'));return
        chart=self.selected_chart
        if mode=='challenge':
            self._error(ValueError('请在「演出控制」选择「挑战演出」及本次 CP 档位'));return
        values=dict(options)
        from ui.model import FIXED_CHARTS, MODE_PRESETS
        fixed = None
        if mode in MODE_PRESETS:
            preset = values.get(mode+'_preset', MODE_PRESETS[mode][0])
            if preset not in MODE_PRESETS[mode]:
                self._error(ValueError('未知的固定曲目'));return
            fixed = FIXED_CHARTS.get(preset)
            if mode == 'medley' or fixed:
                if not fixed and not chart:
                    self._error(ValueError('请先选择组曲曲目'));return
                values.update(song=fixed or chart.song.id, diff='expert')
                if mode == 'convoy':
                    values.update(auto_song=False, convoy_diff='EXPERT', pick='直接点确定')
        if mode=='coop':
            difficulty=str(values.get('coop_diff','')).lower()
            if difficulty not in ('easy','normal','hard','expert'):
                self._error(ValueError('请在协力选项中明确选择 EASY、NORMAL、HARD 或 EXPERT 难度'));return
            values['diff']=difficulty
            vote=values.get('coop_pick','不指定歌曲')
            if vote not in ('不指定歌曲','随机选曲','当前谱面','直接点确定','直接确认','直接确认（当前选曲）'):
                self._error(ValueError('请选择本次协力投票方式'));return
            if vote=='当前谱面' and chart is None:
                self._error(ValueError('请先选择要投票的歌曲谱面'));return
            from public_vote_page import vote_engine_pick
            values['pick']=vote_engine_pick(vote)
        if mode=='convoy':
            choice=values.get('convoy_diff','沿用当前谱面')
            difficulty=chart.diff if choice=='沿用当前谱面' and chart else str(choice).lower()
            if difficulty not in ('easy','normal','hard','expert'):
                self._error(ValueError('请选择本次车队难度'));return
            if not values.get('auto_song',True) and chart is None and not fixed:
                self._error(ValueError('关闭自动识曲时须先选择固定曲目'));return
            values['diff']=difficulty
        if mode in ('versus','v5','mining'):
            choice=str(values.get(mode+'_diff','沿用当前谱面'))
            difficulty=chart.diff if choice=='沿用当前谱面' and chart else choice.lower()
            if difficulty not in ('easy','normal','hard','expert','special'):
                self._error(ValueError('请选择本次模式的难度'));return
            values['diff']=difficulty
        overrides={key:value for key,value in values.items() if key in {f.name for f in fields(Options)}}
        if mode not in REFILL_MODES:
            overrides['auto_refill']=False
        overrides.update(mode=definition.engine_mode,profile=values.get('judgment','AP'),
            settle=.95 if values.get('speed')=='摸鱼' else .48,
            third_miss='MISS' in values.get('third_key',''),
            pick=values.get('match','单人匹配') if mode=='v5' else values.get('pick','不指定歌曲'))
        if mode=='versus':
            overrides['pick']=values.get('versus_pick','不指定歌曲')
            overrides['versus_room']=values.get('versus_room','自由选曲')
            if overrides['pick'] not in ('不指定歌曲','直接点确定') or overrides['versus_room'] not in ('活动歌曲','自由选曲'):
                self._error(ValueError('请选择对邦房型与选歌方式'));return
        if mode=='single':overrides['count']=1
        def call(device,book,vision,game,option,stop,directory,goal):
            if mode=='practice':return self._practice_count(device,book,vision,game,option,stop,directory)
            runner=Runner(device,book,vision,game,option,stop,self._run_log,lambda:self._run_offset)
            if mode in MATCH_MODES:
                runner.consume_temp_ap = self._consume_temp_ap
                runner.release_temp_ap = self._release_temp_ap
                runner.peek_temp_diff = self._peek_temp_diff
                runner.lock_temp_diff = self._lock_temp_diff
                runner.release_temp_diff = self._release_temp_diff
            if mode=='single':
                from challenge_activity import resume_manual_cp_if_visible
                if resume_manual_cp_if_visible(runner,self.output_root):
                    return {'status':'done','rounds':runner.done}
            runner.refill_state_root = Path(self.output_root)
            runner.run_directory = directory
            runner.on_refill_change = self._refill_changed
            if mode == 'coop':
                def _on_coop_pick_change(new_label):
                    try:
                        with self._runs_lock:
                            draft = dict(self.settings.get('perform_options') or {})
                            if draft.get('coop_pick') == new_label:
                                return
                            draft['coop_pick'] = new_label
                        save = getattr(self, 'save_perform_options', None)
                        if callable(save):
                            if save(draft) is False:
                                self._run_log('无法持久保存协力投票自动切换结果，请结束后手动核对', 'warn')
                                return
                        else:
                            with self._runs_lock:
                                self.settings = copy.deepcopy(self.settings)
                                self.settings['perform_options'] = draft
                        self._publish('settings', dict(self.settings))
                    except Exception as exc:
                        self._run_log('自动切换协力投票为直接确认失败 · ' + str(exc), 'warn')
                runner.on_coop_pick_change = _on_coop_pick_change
            if mode == 'coop' and option.region == 'cn':
                runner.consume_manual_bailout = self._consume_manual_bailout
                runner.request_manual_song_pick = self._request_manual_song_pick
                runner.poll_manual_song_pick = self._poll_manual_song_pick
                runner.cancel_manual_song_pick = self._cancel_manual_song_pick
            if mode in ('coop', 'convoy'):
                runner.on_live_status = self._room_status
                configure_templates = getattr(vision, 'enable_coop_title_cache', None)
                if callable(configure_templates):
                    configure_templates(Path(self.output_root)/'缓存'/'协力曲名'/option.region)
            recorder=None
            if mode in ('coop','convoy') and option.region=='cn':
                from coop_records import CoopRecords
                def metadata(sid,diff):
                    chart=self.runs_chart_info(sid,diff)
                    return self._metadata(chart,'perform','perform',0) if chart else dict(song=sid,title='#%s'%sid,difficulty=diff)
                recorder=CoopRecords(directory,vision,metadata,lambda data:self._on_round(directory,data),self._run_log)
                runner.result_recorder=recorder
            try:runner.run()
            finally:
                if type(runner.done) is int:
                    self._completed_performance_rounds=runner.done
                if recorder is not None:recorder.close()
            return {'status':'done','rounds':self._completed_performance_rounds}
        self._launch('perform',mode,'perform',0,overrides,call)

    def _streak(self,route,goal,confirmed,drain=False,resume=None):
        if route not in ('practice','challenge') or type(goal) is not int or goal<1:
            self._error(ValueError('路线或连胜目标无效'));return
        if drain and confirmed is not True:self._error(ValueError('连续清 CP 只能由本次明确手动确认启动'));return
        if route=='challenge':
            self._error(ValueError('请在「演出控制」选择「挑战演出」并开始'));return
        def call(device,book,vision,game,option,stop,directory,target):
            option.streak_confirmed=confirmed is True
            return run_streak(device,book,vision,game,option,stop,self._run_log,lambda:self._run_offset,
                              target,directory,lambda data:self._on_round(directory,dict(data)))
        self._launch('ap','AP练习',route,goal,
            dict(mode='单曲 / 排练',count=0,profile='AP',jitter=0,auto_restart=False,third_miss=False),call)

    def start_ap_streak(self,route,goal,confirmed):
        self._streak(route,goal,confirmed)

    def start_activity(self,activity,cost,count,confirmed=True,drain=False,pending_ack=None,auto_restart=False):
        if activity!='cp_challenge':self._error(ValueError('该活动请在演出控制选择对应模式，未进入CP流程'));return
        if confirmed is not True:self._error(ValueError('请本次明确确认所选CP消耗'));return
        if type(cost) is not int or not 0<cost<=1000000:self._error(ValueError('请明确填写当前游戏可见CP档位'));return
        if type(count) is not int or count<0 or (count==0 and drain is not True):self._error(ValueError('首数必须明确；持续运行需要单独选择'));return
        from challenge_activity import run_cp_activity
        def call(device,book,vision,game,option,stop,directory,goal):
            return run_cp_activity(device,book,vision,game,option,stop,self._run_log,lambda:self._run_offset,
                                   count,cost,directory,lambda data:self._on_round(directory,data),drain=drain is True)
        self._launch('activity','挑战演出','activity',0,dict(mode='单曲 / 排练',count=count,auto_restart=auto_restart is True,third_miss=False),call,activity_cost=cost)

    def _practice_count(self,device,book,vision,game,options,stop,directory):
        """Ordinary free practice count; a non-AP is recorded, not a goal failure."""
        import numpy as np
        from PIL import Image
        reader=PracticeReader(vision)
        summary={'status':'running','rounds':0,'streak':0,'goal':0,'results':[]}
        def wait(seconds=0):
            if stop.wait(seconds):raise Cancelled()
        def frame():
            wait()
            if game.current_foreground()!=game.package:raise RuntimeError('游戏失去前台，普通排练已停止')
            return device.frame()
        def click(hit):
            if not hit:raise RuntimeError('排练按钮未经验证')
            fresh=frame()
            verified=reader.hit(fresh,hit[0])
            if not verified or not reader.same_target(fresh,hit[0]!='start'):raise RuntimeError('点击前排练页面或目标改变')
            if hit[0]=='again' and reader.result(fresh) is None:raise RuntimeError('重试前免费结算证明失效')
            device.tap(verified[1],verified[2]);wait(max(.15,options.settle))
        def prepared():
            end=time.monotonic()+30
            while time.monotonic()<end:
                current=frame()
                if reader.prepared_target(current,book,options):return current
                wait(.2)
            raise RuntimeError('未确认同曲同难度的免费排练准备页')
        try:
            current=prepared();reader.bind_target(current)
            while options.count==0 or summary['rounds']<options.count:
                if not reader.same_target(current):raise RuntimeError('排练曲目或难度改变')
                click(reader.hit(current,'start'))
                Runner(device,book,vision,game,replace(options,mode='单曲 / 排练',count=1,auto_restart=False),stop,self._run_log,lambda:self._run_offset).run()
                end=time.monotonic()+60;last=None;panel=None;stable_since=None;hits=0;overview_clicked=False
                proof=None
                while time.monotonic()<end:
                    current=frame();observed=reader.result(current)
                    if observed is not None:
                        if not reader.same_target(current,True):raise RuntimeError('结果不是本次免费排练曲目')
                        new_panel=reader.stable_panel(current)
                        same=panel is not None and float(np.abs(new_panel.astype('float32')-panel.astype('float32')).mean())<1.2
                        if same and observed==last:hits+=1
                        else:hits=1;stable_since=time.monotonic()
                        last=observed;panel=new_panel
                        if hits>=3 and time.monotonic()-stable_since>=.75:proof=observed;break
                    else:
                        hits=0;last=panel=stable_since=None
                        hit=reader.hit(current,'next')
                        if hit and not overview_clicked and reader.same_target(current,True):click(hit);overview_clicked=True
                    wait(.25)
                if proof is None:raise RuntimeError('普通排练结果未知，未编造判定或继续下一首')
                number=summary['rounds']+1
                path=directory/('round_%04d_%d.png'%(number,time.time_ns()))
                Image.fromarray(np.asarray(current)).save(path)
                data={**proof,'round':number,'streak':0,'goal':0,'path':str(path.resolve()),'status':'result','cost':0}
                path.with_suffix('.json').write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8')
                summary['rounds']=number;summary['results'].append(data)
                (directory/'summary.json').write_text(json.dumps(summary,ensure_ascii=False),encoding='utf-8')
                self._on_round(directory,data)
                self._run_log('普通免费排练已完成 %d 首；本轮%s，不使用AP连胜停止条件' % (number,'全P' if proof.get('ap') is True else '非全P'))
                if options.count and number>=options.count:break
                click(reader.hit(current,'again'));current=prepared()
            summary['status']='done'
            return summary
        except Cancelled:
            summary['status']='cancelled';raise
        except Exception as exc:
            summary['status']='error';summary['reason']=str(exc);raise
        finally:
            (directory/'summary.json').write_text(json.dumps(summary,ensure_ascii=False),encoding='utf-8')

    def start_cp_drain(self,confirmed):
        self._streak('challenge',5,confirmed,drain=True)

    def resume_pending(self,path=None):
        if self.run_active or getattr(self,'active',False):self._run_log('已有任务，未启动恢复','warn');return
        try:
            self._ready(self.selected_chart,paid=True)
            latest=self._latest_paid_session()
            if latest:
                if path is not None and Path(path).resolve()!=latest.resolve():
                    raise ValueError('当前显示记录不是最新可信已扣点场次，未自动换到其他目录')
                record=inspect_resume(latest)
                if record and not record.get('drain'):
                    self._streak('challenge',record['goal'],False,resume=record);return
            raise ValueError('没有可信的本机未结算挑战轮次，未启动恢复')
        except (ValueError,OSError) as exc:self._error(exc)

    def stop(self):
        cancel=getattr(self,'cancel_event',None)
        if cancel is not None:cancel.set()
        lock=getattr(self,'_runs_lock',None)
        if lock is None:return
        with lock:
            if self.run_active:
                self._run_stop.set()
                self._run_state=replace(self._run_state,phase=Phase.STOPPING,detail='正在停止；等待正式执行器释放触点')
                self._publish('run',self._run_state)
        self._cancel_manual_song_pick(None, '已手动停止演出')

    def adjust_offset(self,delta_ms):
        if type(delta_ms) is not int:self._error(ValueError('偏移必须为整数毫秒'));return
        with self._runs_lock:
            self._run_offset=max(-500,min(500,self._run_offset+delta_ms))
            self._run_state=replace(self._run_state,offset_ms=self._run_offset)
            self._publish('run',self._run_state)

    def reset_offset(self):
        with self._runs_lock:self._run_offset=0;self._run_state=replace(self._run_state,offset_ms=0);self._publish('run',self._run_state)

    def set_temp_ap(self, enabled):
        want = bool(enabled)
        with self._runs_lock:
            if self.run_active and (self._run_temp_ap_locked or self._run_state.phase in (Phase.PLAYING, Phase.STOPPING)):
                self._run_log('本曲谱面已锁定，等待结算或下局赛前可再切换临时 AP', 'warn')
                self._publish('run', self._run_state)
                return False
            self._run_temp_ap = want
            self._run_state = replace(self._run_state, temp_ap=want)
            self._publish('run', self._run_state)
        self._run_log('已预约下一首匹配演出临时 AP（仅本局生效，结束后自动恢复）' if want else '已取消本局临时 AP')
        return True

    def _consume_temp_ap(self):
        with self._runs_lock:
            applied = bool(self._run_temp_ap)
            self._run_temp_ap = False
            self._run_temp_ap_locked = True
            self._run_temp_ap_active = applied
            # Keep temp_ap=applied while locked so the switch visibly shows
            # ON (disabled) throughout pre-roll and playback when AP is active.
            self._run_state = replace(self._run_state, temp_ap=applied, temp_ap_locked=True)
            self._publish('run', self._run_state)
            return applied

    def _release_temp_ap(self, completed=True):
        with self._runs_lock:
            was_applied = bool(self._run_temp_ap_active)
            self._run_temp_ap = False
            self._run_temp_ap_locked = False
            self._run_temp_ap_active = False
            self._run_state = replace(self._run_state, temp_ap=False, temp_ap_locked=False)
            self._publish('run', self._run_state)
        if was_applied and not completed:
            self._run_log('本局未完成或已跳车作废，临时 AP 已复位（下局赛前可按需重新开启）')

    def set_temp_diff(self, diff):
        want = str(diff or '').strip().lower()
        if want == 'default':
            want = ''
        if want and want not in TEMP_DIFF_CHOICES:
            return False
        with self._runs_lock:
            if self.run_active and (self._run_temp_diff_locked or self._run_state.phase in (Phase.PLAYING, Phase.STOPPING)):
                self._run_log('本局难度已锁定（已点准备或演出中），下局选歌时可再切换临时难度', 'warn')
                self._publish('run', self._run_state)
                return False
            self._run_temp_diff = want
            self._run_state = replace(self._run_state, temp_diff=want)
            self._publish('run', self._run_state)
        self._run_log(
            ('已预约本局临时难度 · %s（仅本局生效，结束后自动恢复默认难度）' % want.upper())
            if want else '已取消本局临时难度，恢复默认难度'
        )
        return True

    def _peek_temp_diff(self):
        with self._runs_lock:
            return self._run_temp_diff_active if self._run_temp_diff_locked else self._run_temp_diff

    def _lock_temp_diff(self, applied_diff=''):
        applied = str(applied_diff or '').strip().lower()
        if applied not in TEMP_DIFF_CHOICES:
            applied = ''
        dropped_late = ''
        with self._runs_lock:
            if not applied and self._run_temp_diff:
                dropped_late = self._run_temp_diff
            self._run_temp_diff = ''
            self._run_temp_diff_locked = True
            self._run_temp_diff_active = applied
            self._run_state = replace(self._run_state, temp_diff=applied, temp_diff_locked=True)
            self._publish('run', self._run_state)
        if dropped_late:
            self._run_log('本局已确认准备，临近点选的临时难度（%s）未生效，下局选歌时可重新切换' % dropped_late.upper(), 'warn')
        return applied

    def _release_temp_diff(self, completed=True, reason=''):
        with self._runs_lock:
            was_applied = self._run_temp_diff_active
            self._run_temp_diff = ''
            self._run_temp_diff_locked = False
            self._run_temp_diff_active = ''
            self._run_state = replace(self._run_state, temp_diff='', temp_diff_locked=False)
            self._publish('run', self._run_state)
        if reason == 'no_special':
            return
        if was_applied and completed:
            self._run_log('本局临时难度（%s）已完成，自动恢复为默认难度' % was_applied.upper())
        elif was_applied and not completed:
            self._run_log('本局未完成或已退房，临时难度（%s）已恢复为默认难度' % was_applied.upper())

    def trigger_manual_bailout(self):
        with self._runs_lock:
            state = self._run_state
            if not self.run_active or self._run_stop.is_set():
                self._run_log('当前没有运行中的协力任务，无法主动跳车', 'warn')
                return False
            if state.mode not in ('coop', '协力') or getattr(self, 'region', 'cn') != 'cn':
                self._run_log('主动跳车仅支持国服协力模式', 'warn')
                return False
            if state.live_status not in ('recognized', 'playing') and state.phase != Phase.PLAYING:
                self._run_log('当前尚未进入演出，请在开局后再点击主动跳车', 'warn')
                return False
            if self._run_manual_bailout.is_set():
                return True
            self._run_manual_bailout.set()
            detail = '已收到主动跳车指令，正在立即中断并保体力退房…'
            self._run_state = replace(state, manual_bailout_pending=True, detail=detail, live_detail=detail)
            self._publish('run', self._run_state)
        self._run_log('已触发手动主动跳车 · 立即中断当前演出并保体力回大厅')
        return True

    def _consume_manual_bailout(self):
        if not self._run_manual_bailout.is_set():
            return False
        with self._runs_lock:
            if not self._run_manual_bailout.is_set():
                return False
            self._run_manual_bailout.clear()
            self._run_state = replace(self._run_state, manual_bailout_pending=False)
            self._publish('run', self._run_state)
            return True

    def _request_manual_song_pick(self, frame, diff, timeout=15.0):
        vision = getattr(self, 'vision', None)
        builder = getattr(vision, 'public_draw_manual_candidates', None)
        if not callable(builder):
            return None
        info = builder(frame, book=getattr(self, 'book', None), difficulty=diff)
        if not isinstance(info, dict):
            return None
        token = 'pick-%d' % time.time_ns()
        timeout_sec = max(1.0, float(timeout))
        deadline_mono = time.monotonic() + timeout_sec
        with self._manual_pick_lock:
            self._manual_pick = {'token': token, 'decision': None, 'deadline': deadline_mono}
        payload = {
            'action': 'open',
            'token': token,
            'crop_png': info['crop_png'],
            'ocr_texts': list(info.get('ocr_texts') or []),
            'difficulty': str(info.get('difficulty') or diff or ''),
            'level': info.get('level'),
            'stage': str(info.get('stage') or ''),
            'candidates': list(info.get('candidates') or []),
            'timeout_sec': timeout_sec,
            'deadline_mono': deadline_mono,
        }
        self.emit('manual_song_pick', payload)
        return token

    def _poll_manual_song_pick(self, token):
        if not token:
            return None
        with self._manual_pick_lock:
            current = self._manual_pick
            if current is None or current.get('token') != token:
                return None
            return current.get('decision')

    def _cancel_manual_song_pick(self, token=None, reason=''):
        lock = getattr(self, '_manual_pick_lock', None)
        if lock is None:
            return
        closed_token = None
        with lock:
            current = getattr(self, '_manual_pick', None)
            if current is None:
                return
            if token is not None and current.get('token') != token:
                return
            closed_token = current.get('token')
            self._manual_pick = None
        if closed_token:
            self.emit('manual_song_pick', {'action': 'close', 'token': closed_token, 'reason': str(reason or '')})

    def submit_manual_song_pick(self, token, song_id):
        if not token:
            return False
        try:
            sid = int(song_id)
        except (TypeError, ValueError):
            return False
        if sid <= 0:
            return False
        with self._manual_pick_lock:
            current = self._manual_pick
            if current is None or current.get('token') != token or current.get('decision') is not None:
                return False
            current['decision'] = ('pick', sid)
        return True

    def abort_manual_song_pick(self, token):
        if not token:
            return False
        with self._manual_pick_lock:
            current = self._manual_pick
            if current is None or current.get('token') != token or current.get('decision') is not None:
                return False
            current['decision'] = ('restart', None)
        return True

    @staticmethod
    def _read_json(path):
        try:
            data=json.loads(Path(path).read_text(encoding='utf-8-sig'))
            return data if isinstance(data,dict) else {}
        except (OSError,ValueError,TypeError):return {}

    @staticmethod
    def _metadata(chart,route,kind,goal):
        diff=chart.difficulty if chart else None
        return dict(song=chart.song.id if chart else None,title=chart.song.title if chart else '未指定曲目',
            difficulty=chart.diff if chart else '',level=diff.level if diff else None,notes=diff.notes if diff else None,route=route,kind=kind,goal=goal)

    def _round(self,data,meta,directory):
        meta={**meta,**{key:data[key] for key in ('song','title','difficulty','level','notes') if key in data}}
        counts={str(k).lower():v for k,v in (data.get('counts') or {}).items()}
        values=[counts.get(key) for key in ('perfect','great','good','bad','miss')]
        proved_total=sum(values) if all(type(v) is int and v>=0 for v in values) and sum(values)>0 else None
        failed=data.get('failure')=='life_depleted' or data.get('status')=='round_failed'
        screenshot=str(data.get('path') or '')
        recorded_time=data.get('time','—')
        if type(data.get('created_at')) in (int,float):recorded_time=time.strftime('%H:%M:%S',time.localtime(data['created_at']))
        try:
            image=Path(screenshot).resolve();image.relative_to(Path(directory).resolve())
            if image.suffix.lower()!='.png':screenshot=''
            elif image.is_file() and recorded_time=='—':recorded_time=time.strftime('%H:%M:%S',time.localtime(image.stat().st_mtime))
            elif not image.is_file():screenshot=''
        except (ValueError,OSError):screenshot=''
        return RoundResult(round=int(data['round']),time=recorded_time,source='活动演出' if meta.get('kind')=='activity' else '清 CP' if meta.get('kind')=='cp' else '演出' if meta.get('kind')=='perform' else 'AP 验收',
            song_id=meta.get('song'),title=meta.get('title','未知曲目'),diff=meta.get('difficulty',''),level=meta.get('level'),notes=proved_total if proved_total is not None else data.get('notes',meta.get('notes')),
            **{key:counts.get(key) for key in ('perfect','great','good','bad','miss')},max_combo=data.get('max_combo',data.get('MAX_COMBO')),
            ap=False if failed else data.get('ap'),streak=0 if failed else int(data.get('streak',0)),cost=int(data.get('cost',200 if meta.get('route')=='challenge' else 0)),
            balance_before=data.get('balance_before'),balance_after=data.get('balance_after'),reconciled=data.get('balance_reconciled'),
            skill_record=data.get('skill_record') if isinstance(data.get('skill_record'),dict) else None,
            status='failed' if failed else 'counts_read' if data.get('ap') is None and ((type(data.get('notes')) is int and data['notes']>0) or (data.get('result_verified') is False and bool(counts))) else 'complete',note='生命耗尽；判定数未取得' if failed else data.get('note',''),screenshot=screenshot)

    def _ledger(self,summary,records,meta):
        paid=meta.get('route') in ('challenge','activity')
        cost=summary.get('cost',meta.get('cost',200 if meta.get('route')=='challenge' else 0))
        if paid and (type(cost) is not int or cost<=0):raise ValueError('活动消耗档位缺失，未假定200')
        if summary.get('accounting')=='not_requested':
            submitted=summary.get('submitted_starts',0)
            return CpLedger(cost=cost,started_rounds=submitted,verified_rounds=0,
                balance_start=None,balance_latest=None,pending_round=None,
                end_reason=str(summary.get('reason','')),spent_uncertain=True)
        spent=summary.get('spent',0 if not paid else None)
        if type(spent) is not int or spent<0 or (paid and spent%cost):raise ValueError('支出记录缺失或无效，未将未知金额填零')
        started=spent//cost if paid else 0
        checked=[r for r in records if r.reconciled is True and type(r.balance_before) is int and type(r.balance_after) is int and r.balance_before-r.balance_after==cost and r.cost==cost]
        balance=summary.get('balance_observed',summary.get('balance'))
        return CpLedger(cost=cost if paid else 0,started_rounds=started,verified_rounds=len(checked),
            balance_start=records[0].balance_before if records else balance if started<=1 else None,balance_latest=None if summary.get('start_uncertain') else balance,
            pending_round=started+1 if summary.get('start_uncertain') else started if paid and started>len(checked) else None,end_reason=str(summary.get('reason','')),spent_uncertain=summary.get('start_uncertain') is True)

    def _on_round(self,directory,data):
        meta=self._metadata(self._run_chart,self._run_state.route,self._run_state.kind,self._run_state.goal)
        record=self._round(data,meta,directory)
        self._publish('round',record)
        with self._runs_lock:
            self._run_state=replace(self._run_state,round=record.round,streak=record.streak,phase=Phase.READING)
            self._publish('run',self._run_state)
        summary=self._read_json(Path(directory)/'summary.json')
        if summary:self._publish_history(directory,meta,summary)

    def _records(self,directory,meta,summary):
        paths=sorted(set(Path(directory).glob('round-*-result.json'))|set(Path(directory).glob('round_*.json')))
        data=[]
        for path in paths:
            item=self._read_json(path)
            if path.with_suffix('.png').is_file():item={**item,'path':str(path.with_suffix('.png').resolve())}
            data.append(item)
        if not data:data=summary.get('results',[])
        if not data:
            from coop_records import legacy_rounds
            data=legacy_rounds(directory,meta)
            for item in data:
                if item.get('song') is not None:
                    try:
                        chart=self.runs_chart_info(item['song'],item['difficulty'])
                        if chart:item.update(self._metadata(chart,meta.get('route','perform'),meta.get('kind','perform'),0))
                    except (AttributeError,KeyError,ValueError):pass
        unique={item['round']:self._round(item,meta,directory) for item in data if isinstance(item,dict) and type(item.get('round')) is int}
        return [unique[key] for key in sorted(unique)]

    def screenshot_cleanup_preview(self,session=None,days=0):
        from screenshot_cleanup import preview
        if self.run_active:raise ValueError('请等待当前演出停止后再清理截图')
        return preview(self.output_root,session,days)

    def screenshot_cleanup_apply(self,plan):
        from screenshot_cleanup import clean
        with self._runs_lock:
            if self.run_active:raise ValueError('当前正在演出，未删除截图')
            result=clean(self.output_root,plan)
        self.refresh_sessions()
        return result

    def history_cleanup_preview(self,session=None,days=0,keep_recent=0):
        from screenshot_cleanup import preview_records
        if self.run_active:raise ValueError('请等待当前演出停止后再清理历史记录')
        return preview_records(self.output_root,session,days,keep_recent)

    def history_cleanup_apply(self,plan):
        from screenshot_cleanup import clean_records
        with self._runs_lock:
            if self.run_active:raise ValueError('当前正在演出，未删除历史记录')
            result=clean_records(self.output_root,plan)
            if result.get('deleted_sessions'):
                self._publish('rounds',[])
        self.refresh_sessions()
        return result

    def _publish_history(self,directory,meta,summary,generation=None):
        records=self._records(directory,meta,summary)
        ledger=None
        if meta.get('route') in ('practice','challenge','activity'):
            try:ledger=self._ledger(summary,records,meta)
            except ValueError as exc:self._run_log(str(exc),'warn')
        with self._runs_lock:
            if generation is not None and (generation!=self._history_generation or self.run_active or getattr(self,'active',False)):return False
            self._publish('rounds',records)
            if ledger is not None:self._publish('cp',ledger)
        return True

    def _history_meta(self,directory,summary):
        meta=self._read_json(Path(directory)/'ui-session.json') or dict(song=summary.get('song'),difficulty=summary.get('difficulty',''),route='activity' if summary.get('activity')=='cp_challenge' else 'challenge' if summary.get('cost')==200 else 'practice',kind='activity' if summary.get('activity')=='cp_challenge' else 'cp' if summary.get('drain') else 'ap',cost=summary.get('cost'))
        sid,diff=meta.get('song'),meta.get('difficulty')
        if sid is not None and diff:
            hook=getattr(self,'runs_chart_info',None)
            chart=hook(int(sid),diff) if callable(hook) else None
            if chart:
                info=self._metadata(chart,meta['route'],meta.get('kind','ap'),summary.get('goal',0))
                for key in ('title','level','notes'):
                    if meta.get(key) in (None,''):meta[key]=info[key]
            elif not meta.get('title'):
                songs=[song for song in self.book.search(str(sid),include_unavailable=True) if song.id==int(sid)]
                if len(songs)==1:meta['title']=songs[0].title
        meta.setdefault('title','历史曲目（名称未保存）')
        if meta.get('notes') is None:
            candidates=list(summary.get('results') or [])
            candidates.extend(self._read_json(path) for path in Path(directory).glob('round-*-result.json'))
            for item in candidates:
                counts={str(k).lower():v for k,v in (item.get('counts') or {}).items()}
                values=[counts.get(k) for k in ('perfect','great','good','bad','miss')]
                if all(type(value) is int and value>=0 for value in values) and sum(values)>0:meta['notes']=sum(values);break
        return meta

    @staticmethod
    def _history_phase(meta,summary):
        if summary.get('accounting')=='not_requested' and summary.get('status')=='selected_tier_unavailable':return Phase.STOPPED
        if meta.get('kind')=='perform':
            return {'done':Phase.DONE,'cancelled':Phase.STOPPED}.get(summary.get('status'),Phase.ERROR)
        if meta.get('route')=='challenge' and summary.get('status')=='reconciled':return Phase.DONE
        return phase_from_status(meta['route'],summary.get('status','error'))

    def _performance_history_summary(self, directory, summary, meta):
        rounds = summary.get('rounds')
        if ('completed_rounds' not in summary and meta.get('mode') in ('coop','convoy')
                and summary.get('status') in ('error','cancelled') and type(rounds) is int and rounds > 0):
            record = self._read_json(directory / ('round-%04d-result.json' % rounds))
            if (record and record.get('round') == rounds and record.get('status') == 'awaiting_result'
                    and record.get('result_verified') is False and not record.get('settled')
                    and not (directory / ('round-%04d-result.json' % (rounds + 1))).exists()):
                return {**summary, 'rounds': rounds - 1}
        return summary

    def load_run_history(self,path):
        with self._runs_lock:
            if self.run_active or getattr(self,'active',False):self._run_log('运行中不能用历史覆盖当前结果','warn');return
            self._history_generation+=1;generation=self._history_generation
        def load():
            try:
                directory=Path(path).resolve();directory.relative_to(Path(self.output_root).resolve())
                summary=self._read_json(directory/'summary.json')
                if not summary:raise ValueError('汇总记录不可用')
                meta=self._history_meta(directory,summary)
                summary=self._performance_history_summary(directory,summary,meta)
                if not self._publish_history(directory,meta,summary,generation):return
                phase=self._history_phase(meta,summary)
                with self._runs_lock:
                    if generation!=self._history_generation or self.run_active or getattr(self,'active',False):return
                    hist_refill=summary.get('refill') if isinstance(summary.get('refill'),dict) else None
                    if hist_refill and 'transactions' not in hist_refill:
                        disk_refill=self._read_json(directory/'补火记录.json')
                        if isinstance(disk_refill,dict) and isinstance(disk_refill.get('transactions'),list):
                            hist_refill={**hist_refill,'transactions':disk_refill['transactions']}
                    self._run_state=RunState(kind=meta.get('kind','ap'),phase=phase,route=meta.get('route',''),round=int(summary.get('rounds',0)),streak=int(summary.get('streak',0)),goal=int(summary.get('goal',0)),reason=str(summary.get('reason') or summary.get('error') or ''),detail='查看历史记录；未启动游戏操作',temp_ap=self._run_temp_ap,temp_diff=self._run_temp_diff,refill=hist_refill)
                    self._publish('run',self._run_state)
            except (ValueError,OSError) as exc:self._run_log(str(exc),'error')
        threading.Thread(target=load,name='ui-history-read',daemon=True).start()

    def refresh_sessions(self):
        generation=self._history_generation
        def read():
            sessions=[]
            for path in sorted(Path(self.output_root).glob('*/*/summary.json'),key=lambda p:p.stat().st_mtime_ns,reverse=True):
                summary=self._read_json(path)
                if not summary:continue
                meta=self._history_meta(path.parent,summary)
                summary=self._performance_history_summary(path.parent,summary,meta)
                phase=self._history_phase(meta,summary)
                stamp=re.match(r'^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})',path.parent.name)
                prefix=('%s-%s %s:%s · '%stamp.groups()[1:]) if stamp else ''
                base_title=('%s · %s 局'%({'coop':'协力','convoy':'车队'}[meta['mode']],summary.get('rounds',0))) if meta.get('mode') in ('coop','convoy') else meta.get('title','历史曲目')
                title=prefix+base_title
                refill=summary.get('refill') or {}
                if isinstance(refill,dict) and type(refill.get('boost')) is int:
                    title+=f' · 补 {refill["boost"]} 火'
                    if refill.get('pending'):title+='（另有一笔待核对）'
                    if 'transactions' not in refill:
                        disk_refill=self._read_json(path.parent/'补火记录.json')
                        if isinstance(disk_refill,dict) and isinstance(disk_refill.get('transactions'),list):
                            refill={**refill,'transactions':disk_refill['transactions']}
                else:
                    refill=None
                session=Session(path.parent.name,title,meta.get('kind','ap'),str(path.parent.resolve()),phase,
                    str(summary.get('reason') or summary.get('error') or ''),self._records(path.parent,meta,summary),False,refill=refill)
                sessions.append(session)
            with self._runs_lock:
                if generation!=self._history_generation:return
                self._publish('sessions',sessions);self._publish('resumable',None)
        threading.Thread(target=read,name='ui-session-index',daemon=True).start()

    def _latest_paid_session(self):
        return latest_paid_session(self.output_root,serial=getattr(self.device,'serial',None))
