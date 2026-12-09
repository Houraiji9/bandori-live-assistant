"""Production micro-plan bridge for the delivered UI; no sample/preview data.

Runs adapter MUST call micro_book_for_run(options) and pass the returned book
into Runner/streak. Merely emitting MicroState does not modify playback.
Official 60 Hz offsets and hit ordering are bound to both source chart hashes.
"""
import copy
import hashlib
import json
import math
import os
from dataclasses import asdict,replace
from pathlib import Path
import tempfile

from songbook import ChartError,DIFFICULTIES,read_chart,_compile_rows,compile_bestdori,bestdori_hit_nodes,retime_gestures
from ui.micro import ChartNote,MicroPlan,MicroState,NoteOffset,SlideHold,check_plan,OFFSET_UNIT,SEMANTICS


def _chart_source(book,song_id,diff):
    if isinstance(song_id,bool) or int(song_id)!=song_id or song_id<=0 or diff not in DIFFICULTIES:
        raise ChartError('无效的曲目或难度')
    getter=getattr(book,'official_chart_path',None)
    official=getter(int(song_id),diff) if getter else getattr(book,'_online_charts',{}).get((int(song_id),diff))
    if official is None:raise ChartError('缺少Bestdori官方谱面；请先在曲库下载该难度，再重新导入微操（不猜测本地编号）')
    official=Path(official);raw=json.loads(official.read_text(encoding='utf-8-sig'))
    hits=bestdori_hit_nodes(raw)
    path=getattr(book,'_charts',{}).get((int(song_id),diff))
    if path is None:
        return official,None,hashlib.sha256(official.read_bytes()).hexdigest()
    path=Path(path);rows=read_chart(path)
    digest=hashlib.sha256(path.read_bytes()+b'\0BESTDORI\0'+official.read_bytes()).hexdigest()
    _mapping(rows,hits)
    return path,rows,digest


def _official(book,song_id,diff):
    getter=getattr(book,'official_chart_path',None)
    path=getter(int(song_id),diff) if getter else getattr(book,'_online_charts',{}).get((int(song_id),diff))
    if path is None:raise ChartError('缺少Bestdori官方谱面；请下载该难度后重新导入微操')
    try:return json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError,ValueError) as exc:raise ChartError('Bestdori官方谱面缓存无法读取：'+str(exc)) from exc


def _mapping(rows,hits):
    """Match official identities without renumbering any local chain indexes."""
    used=set();order=[]
    for hit in hits:
        kind=hit['kind']
        allowed=(1,7) if kind=='tap' else (13,) if kind in ('flick','directional') else (3,7) if kind.endswith('start') else (0,) if kind=='slide_tick' else (12,) if kind.endswith('flick') else (4,)
        matches=[i for i,r in enumerate(rows) if i not in used and r[4] in allowed and abs(r[0]-hit['time'])<2e-5 and abs(r[1]*6+1-hit['lane'])<1e-5]
        if len(matches)!=1:raise ChartError('Bestdori #%d无法唯一映射到本地谱面；拒绝猜测同拍/链节点'%hit['index'])
        used.add(matches[0]);order.append(matches[0])
    if any(i not in used and r[4]!=0 for i,r in enumerate(rows)):
        raise ChartError('本地存在官方未对应的判定节点')
    return order


def _official_notes(book,song_id,diff):
    return [ChartNote(h['index'],h['time'],h['kind'],h['lane']) for h in bestdori_hit_nodes(_official(book,song_id,diff))]


def _plan_from_dict(raw):
    if not isinstance(raw,dict):raise ValueError('方案数据必须是对象')
    offsets=raw.get('offsets',[])
    if not isinstance(offsets,list):raise ValueError('偏移列表格式错误')
    holds=raw.get('slide_holds',[])
    if not isinstance(holds,list):raise ValueError('滑条轨迹列表格式错误')
    plan=MicroPlan(id=raw['id'],name=raw['name'],song_id=raw['song_id'],diff=raw['diff'],
                   notes_total=raw['notes_total'],offsets=[NoteOffset(**v) for v in offsets],
                   score=raw.get('score'),power=raw.get('power'),skill_order=str(raw.get('skill_order','')),
                   step=raw.get('step',.5),source=str(raw.get('source','')),created=str(raw.get('created','')),
                   preview=bool(raw.get('preview',False)),unit=raw.get('unit','legacy_unknown'),semantics=raw.get('semantics','legacy_unknown'),
                   slide_holds=[SlideHold(**item) for item in holds])
    return plan


def _validate(plan,book,song_id=None,diff=None,jitter=0,execution=False,expected_hash=None):
    if not isinstance(plan,MicroPlan) or plan.preview:raise ChartError('示例/预览方案不能进入正式微操')
    if not isinstance(plan.id,str) or not plan.id or len(plan.id)>120:raise ChartError('方案ID格式错误')
    if not isinstance(plan.name,str) or not plan.name.strip() or len(plan.name)>300:raise ChartError('方案名称格式错误')
    if plan.unit!=OFFSET_UNIT or plan.semantics!=SEMANTICS:raise ChartError('旧方案单位/编号语义不可信，请从Bestdori原结果重新导入')
    path,rows,digest=_chart_source(book,plan.song_id,plan.diff)
    if expected_hash is not None and expected_hash!=digest:raise ChartError('本地或Bestdori编号谱面已改变，旧方案序号绑定失效，请重新导入')
    if isinstance(plan.notes_total,bool) or not isinstance(plan.notes_total,int) or plan.notes_total!=len(bestdori_hit_nodes(_official(book,plan.song_id,plan.diff))):
        raise ChartError('方案判定数与真实本地SSMC不一致')
    seen=set()
    for offset in plan.offsets:
        if isinstance(offset.index,bool) or not isinstance(offset.index,int) or offset.index in seen:
            raise ChartError('偏移序号必须是唯一整数')
        if isinstance(offset.offset_ms,bool) or not isinstance(offset.offset_ms,(float,int)) or not math.isfinite(offset.offset_ms):
            raise ChartError('偏移必须是有限BD帧值')
        seen.add(offset.index)
    notes=_official_notes(book,plan.song_id,plan.diff)
    if plan.slide_holds:
        offsets_by_index=plan.offset_map()
        indices=set()
        for hold in plan.slide_holds:
            if (type(hold.index) is not int or hold.index in indices
                    or not 1<=hold.index<=len(notes) or notes[hold.index-1].kind!='slide_tick'
                    or offsets_by_index.get(hold.index,0)<=0):
                raise ChartError('滑条轨迹必须绑定一个延后的滑条中键，且不能重复')
            if type(hold.hold_lane) not in (int,float) or not 0<=hold.hold_lane<=6:
                raise ChartError('滑条轨迹的停留位置超出轨道')
            indices.add(hold.index)
    messages=check_plan(plan,plan.song_id if song_id is None else song_id,plan.diff if diff is None else diff,notes,jitter)
    problems=[message for tone,message in messages if tone=='danger']
    if problems:raise ChartError('；'.join(problems))
    if execution:
        if (song_id is not None and int(song_id)!=plan.song_id) or (diff is not None and diff!=plan.diff):raise ChartError('仅当前匹配谱面可以启用此方案')
        if float(jitter)!=0:raise ChartError('逐键微操要求随机抖动为0，避免掩盖指定偏移')
        compile_bestdori(_official(book,plan.song_id,plan.diff),note_time_overrides={o.index:notes[o.index-1].time_s+o.seconds for o in plan.offsets if o.offset_ms})
    return path,rows,digest,notes,messages


def _events_sha256(events):
    values=[(e.t,e.finger,e.action,e.lane,e.dy) for e in events]
    return hashlib.sha256(json.dumps(values,separators=(',',':'),allow_nan=False).encode('utf8')).hexdigest()


def _apply_slide_holds(events, holds, hits, times):
    # Shape only the interval leading into the requested checkpoint. All
    # touch times, finger identities and the rest of the slide stay intact.
    by_source={hit['source']: hit for hit in hits}
    result=list(events)
    for hold in holds:
        tick=hits[hold.index-1]
        chain,part=tick['source']
        head=by_source[(chain,0)]
        previous=by_source.get((chain,part-1))
        if previous is None:
            raise ChartError('滑条停留区间包含不可见节点')
        head_time=times.get(head['index'],head['time'])
        start=times.get(previous['index'],previous['time'])
        head_lane=head['lane']-1
        source=previous['lane']-1
        destination=tick['lane']-1
        heads=[e for e in result if e.action=='down' and abs(e.t-head_time)<.002 and abs(e.lane-head_lane)<.01]
        if len(heads)!=1:
            raise ChartError('无法唯一定位停留轨迹的滑条头')
        finger=heads[0].finger
        arrivals=[e.t for e in result if e.finger==finger and e.action=='move'
                  and abs(e.t-times[hold.index])<.002 and abs(e.lane-destination)<.01]
        if not arrivals or arrivals[0]-start<=.053:
            raise ChartError('滑条目标点缺失或停留区间过短')
        end=arrivals[0]
        for i,event in enumerate(result):
            if event.finger!=finger or event.action!='move' or not start<event.t<end:
                continue
            if event.t<start+.035:
                lane=source+(hold.hold_lane-source)*((event.t-start)/.035)
            elif event.t<end-.018:
                lane=hold.hold_lane
            else:
                lane=hold.hold_lane+(destination-hold.hold_lane)*(1-(end-event.t)/.018)
            result[i]=replace(event,lane=lane)
    return result


class MicroSongBook:
    """Run-local immutable plan overlay. Delegates everything except events()."""
    def __init__(self,book,plan,digest,jitter=0,log=None,enabled=None,region='cn'):
        self._base=book;self._plan=copy.deepcopy(plan);self._digest=digest;self._jitter=jitter;self._log=log;self._enabled=enabled
        self._region=region;self._frozen_chart=None;self._verified_execution=None
        self.micro_execution={'plan_id':plan.id,'applied':False,'offset_count':0,'song_id':plan.song_id,'diff':plan.diff}
    def __getattr__(self,key):return getattr(self._base,key)
    def chart_delay_ms(self,song_id,difficulty,region):
        getter=getattr(type(self._base),'chart_delay_ms',None)
        return getter(self._base,song_id,difficulty,region) if callable(getter) else 0.

    def playback_snapshot(self, song_id, difficulty):
        """Keep the same plan, timing anchors and gesture source for this entire song."""
        if self._frozen_chart is not None:
            return self
        if (song_id, difficulty) != (self._plan.song_id, self._plan.diff):
            self._original_song(song_id, difficulty)
            return self._base
        if self._is_disabled():
            return self._base
        snapshot=MicroSongBook(self._base,self._plan,self._digest,self._jitter,self._log,region=self._region)
        _,rows,digest,notes,_=_validate(self._plan,self._base,song_id,difficulty,self._jitter,True,self._digest)
        snapshot._frozen_chart=(copy.deepcopy(rows),copy.deepcopy(_official(self._base,song_id,difficulty)),copy.deepcopy(notes),digest)
        return snapshot

    def validated_micro_execution(self,song_id,difficulty,region,events):
        """Only return evidence produced by this wrapper for these exact events."""
        proof=self._verified_execution
        if not proof or (int(song_id),difficulty,region)!=(self._plan.song_id,self._plan.diff,self._region):return None
        if _events_sha256(events)!=proof['events_sha256']:raise ChartError('微操执行事件与已编译谱面摘要不一致')
        if proof['chart_sha256']!=self._digest:raise ChartError('微操谱面摘要不一致')
        return copy.deepcopy(proof)

    def micro_execution_for_schedule(self,song_id,difficulty,region,events,schedule):
        proof=self.validated_micro_execution(song_id,difficulty,region,events)
        if proof is None:return None
        proof.update(schedule_sha256=_events_sha256(schedule),scheduled_event_count=len(schedule))
        return proof

    def validate_playback_options(self,options):
        """Check the target region before using this chart snapshot."""
        if (int(options.song),options.diff)!=(self._plan.song_id,self._plan.diff):return
        if getattr(options,'region','cn')!=self._region:raise ChartError('微操快照区服与演出区服不一致')

    def opening_arrows(self,song_id,difficulty):
        reader=getattr(type(self._base), "opening_arrows", None)
        return reader(self._base,song_id,difficulty) if reader else ()

    def upstream_chart_path(self,song_id,difficulty):
        if (int(song_id),difficulty)==(self._plan.song_id,self._plan.diff) and not self._is_disabled():
            return None
        return self._base.upstream_chart_path(song_id,difficulty)

    def _original_song(self,song_id,difficulty):
        self._verified_execution=None
        self.micro_execution.update(applied=False,offset_count=0,reason='different_song_or_difficulty',
                                    requested_song=int(song_id),requested_difficulty=difficulty)
        if self._log:self._log('当前 #%d %s 与微操方案 #%d %s 不同，使用当前歌曲原谱，微操未应用。'%(song_id,difficulty.upper(),self._plan.song_id,self._plan.diff.upper()))

    def _is_disabled(self):
        if self._enabled is not None and not self._enabled():
            self._verified_execution=None
            self.micro_execution.update(applied=False,offset_count=0,reason='disabled')
            if self._log:self._log('微操已停用，本次使用当前歌曲原谱。')
            return True
        return False

    def visual_timing_nodes(self,song_id,difficulty):
        if self._frozen_chart is not None and (song_id,difficulty)==(self._plan.song_id,self._plan.diff) and not self._is_disabled():
            from songbook import visual_timing_nodes
            rows,raw,_,_=self._frozen_chart
            return visual_timing_nodes(rows,raw)
        return self._base.visual_timing_nodes(song_id,difficulty)

    def timing_reference_events(self,song_id,difficulty,**compiler_options):
        """Unmodified timing anchors from exactly the source used by events()."""
        if self._is_disabled():return self._base.events(song_id,difficulty,**compiler_options)
        if int(song_id)!=self._plan.song_id or difficulty!=self._plan.diff:
            self._original_song(song_id,difficulty)
            return self._base.events(song_id,difficulty,**compiler_options)
        if self._frozen_chart is not None:rows,raw,_,_=self._frozen_chart
        else:
            _,rows,_,_,_=_validate(self._plan,self._base,song_id,difficulty,self._jitter,True,self._digest)
            raw=_official(self._base,song_id,difficulty)
        if rows is None:return compile_bestdori(raw,**compiler_options)
        return _compile_rows(rows,**compiler_options)

    def events(self,song_id,difficulty,**compiler_options):
        if self._is_disabled():return self._base.events(song_id,difficulty,**compiler_options)
        if int(song_id)!=self._plan.song_id or difficulty!=self._plan.diff:
            self._original_song(song_id,difficulty)
            return self._base.events(song_id,difficulty,**compiler_options)
        if self._frozen_chart is not None:rows,raw,notes,digest=self._frozen_chart
        else:
            path,rows,digest,notes,messages=_validate(self._plan,self._base,song_id,difficulty,self._jitter,True,self._digest)
            raw=_official(self._base,song_id,difficulty)
        hits=bestdori_hit_nodes(raw)
        times={o.index:notes[o.index-1].time_s+o.seconds for o in self._plan.offsets if o.offset_ms}
        # Validate full adjusted ordering, including untouched and hidden chain nodes.
        changed=len(times)
        if rows is None:
            result=compile_bestdori(raw,note_time_overrides=times)
        else:
            order=_mapping(rows,hits);adjusted=list(rows)
            for index,new_time in times.items():
                if new_time<0:raise ChartError('偏移后时间不能早于谱面起点')
                original=order[index-1];adjusted[original]=(new_time,)+tuple(rows[original][1:])
            for i,row in enumerate(adjusted):
                following=row[6]
                if following>=0 and row[0]>=adjusted[following][0]-1e-7:
                    raise ChartError('偏移将倒置滑条链/跨越显隐节点，拒绝应用')
            # Same-lane independent onsets must retain source order after all offsets.
            for i,row in enumerate(rows):
                if row[4] not in (1,7,3,13):continue
                for j,other in enumerate(rows):
                    if other[4] not in (1,7,3,13) or row[0]>=other[0] or abs(row[1]-other[1])>1e-7:continue
                    if adjusted[i][0]>=adjusted[j][0]-1e-7:raise ChartError('偏移跨越同轨相邻下压')
            result=_compile_rows(adjusted)
        if self._plan.slide_holds:
            result=_apply_slide_holds(result,self._plan.slide_holds,hits,times)
        # Only chains containing shifted judgments are protected from optional
        # trajectory rewrites. Other chains and independent taps keep all user
        # hold/settle/release settings during the later Runner retime pass.
        protected_sources={hit['source'][0] for hit in hits if hit['index'] in times and hit['source'][1]>=0}
        starts={(round(times.get(hit['index'],hit['time']),9),round(hit['lane']-1,8))
                for hit in hits if hit['source'][0] in protected_sources and hit['source'][1]==0}
        protected=set();guarded=[]
        for event in result:
            if event.action=='down' and (round(event.t,9),round(event.lane,8)) in starts:protected.add(event.finger)
            guarded.append(replace(event,slide_tail=None,slide_head=None) if event.finger in protected else event)
            if event.action=='up':protected.discard(event.finger)
        result=retime_gestures(guarded,**compiler_options) if compiler_options else guarded
        if protected_sources and self._log:self._log('微操固定 %d 条含偏移判定的滑条链；其它按键与未偏移滑条仍使用所选触摸参数。'%len(protected_sources))
        self.micro_execution.update(applied=True, offset_count=changed, chart_sha256=digest,region=self._region,events_sha256=_events_sha256(result),
                                    protected_chain_sources=sorted(protected_sources),
                                    offsets=[{'index':o.index, 'frames':o.offset_frames,
                                              'original_s':notes[o.index-1].time_s, 'adjusted_s':times[o.index]}
                                             for o in self._plan.offsets if o.index in times])
        self._verified_execution=copy.deepcopy(self.micro_execution)
        return result


class MicroMixin:
    def init_micro(self):
        self.micro_store_path=Path(getattr(self,'micro_store_path',Path(self.output_root)/'微操方案.json'))
        self.micro=MicroState();self._micro_hashes={};self._micro_load_error=False
        self._micro_entries=[];self._micro_quarantined_ids=set();self._micro_template={}
        self.micro_error=''
        if self.micro_store_path.exists():
            try:
                def reject_constant(value):raise ValueError('非法JSON数值：'+value)
                data=json.loads(self.micro_store_path.read_text(encoding='utf-8-sig'),parse_constant=reject_constant)
                if not isinstance(data,dict) or data.get('schema')!=2:raise ValueError('未知微操存储版本')
                if not isinstance(data.get('plans'),list):raise ValueError('微操方案列表结构无效')
                active=data.get('active')
                if active is not None and not isinstance(active,str):raise ValueError('启用方案ID结构无效')
                self._micro_template=copy.deepcopy(data);self._micro_entries=copy.deepcopy(data['plans'])
                def entry_id(entry):
                    value=entry.get('plan',{}).get('id') if isinstance(entry,dict) and isinstance(entry.get('plan'),dict) else None
                    return value if isinstance(value,str) and value else None
                ids=[entry_id(entry) for entry in self._micro_entries]
                duplicates={value for value in ids if value and ids.count(value)>1}
                for entry,value in zip(self._micro_entries,ids):
                    try:
                        if not value:raise ValueError('方案ID无效')
                        if value in duplicates:raise ValueError('重复方案ID：'+value)
                        plan=_plan_from_dict(entry['plan']);digest=entry['chart_sha256']
                        if not isinstance(digest,str) or len(digest)!=64 or any(c not in '0123456789abcdef' for c in digest):
                            raise ValueError('谱面SHA256必须是64位小写十六进制字符串')
                        _validate(plan,self.book,expected_hash=digest)
                        self.micro.plans.append(plan);self._micro_hashes[plan.id]=digest
                    except Exception as exc:
                        if value:self._micro_quarantined_ids.add(value)
                        self.log('微操历史条目不可用，已隔离并保留原始内容%s：%s' % (' '+value if value else '',exc),'error')
                if active:
                    plan=next((p for p in self.micro.plans if p.id==active),None)
                    try:
                        if plan is None:raise ValueError('启用方案不存在或已隔离')
                        _validate(plan,self.book,jitter=0,execution=True,expected_hash=self._micro_hashes[plan.id])
                        self.micro.active=active
                    except Exception as exc:
                        self.log('历史启用方案已停用，保留历史记录：'+str(exc),'error')
                        # Persist the revocation before an unavailable source can
                        # return and accidentally reactivate this history on restart.
                        cleared={**copy.deepcopy(data),'active':None}
                        try:
                            self._write_micro_payload(cleared)
                            self._micro_template=copy.deepcopy(cleared)
                        except Exception as write_exc:
                            self.micro_error='历史启用方案本次已停用，但停用状态写盘失败；重启前请修复存储，否则旧启用状态可能恢复：'+str(write_exc)
                            self.log(self.micro_error,'error')
            except Exception as exc:
                self.micro=MicroState();self._micro_hashes={};self._micro_load_error=True
                self.log('微操方案读取失败，已停用且保留原文件：'+str(exc),'error')
        self._emit_micro()

    def _emit_micro(self):self.emit('micro',copy.deepcopy(self.micro))

    def _micro_idle(self):
        if self.active:raise RuntimeError('运行中不能修改或启用微操方案')
        if self._micro_load_error:raise RuntimeError('微操文件读取失败；为保护原方案，已拒绝覆盖保存')

    def _save_micro_state(self):
        if self._micro_load_error:raise RuntimeError('微操文件结构无法读取，拒绝覆盖原文件')
        plans={p.id:p for p in self.micro.plans};entries=[];written=set()
        for entry in self._micro_entries:
            value=entry.get('plan',{}).get('id') if isinstance(entry,dict) and isinstance(entry.get('plan'),dict) else None
            if not isinstance(value,str) or not value or value in self._micro_quarantined_ids:
                entries.append(copy.deepcopy(entry));continue
            if value not in plans:continue
            item=copy.deepcopy(entry);updated=asdict(plans[value])
            # Unknown fields remain intact across enable/disable and healthy edits.
            old_offsets={o.get('index'):o for o in item['plan'].get('offsets',[]) if isinstance(o,dict)}
            updated['offsets']=[{**old_offsets.get(o['index'],{}),**o} for o in updated['offsets']]
            item['plan'].update(updated);item['chart_sha256']=self._micro_hashes[value]
            entries.append(item);written.add(value)
        entries.extend({'plan':asdict(p),'chart_sha256':self._micro_hashes[p.id]} for p in self.micro.plans if p.id not in written)
        payload={**self._micro_template,'schema':2,'active':self.micro.active,'plans':entries}
        self._write_micro_payload(payload)
        self._micro_entries=copy.deepcopy(entries);self._micro_template=copy.deepcopy(payload);self._emit_micro()

    def _write_micro_payload(self,payload):
        path=self.micro_store_path;path.parent.mkdir(parents=True,exist_ok=True)
        temporary=None
        try:
            with tempfile.NamedTemporaryFile('w',encoding='utf-8',dir=str(path.parent),prefix=path.name+'.',suffix='.tmp',delete=False) as stream:
                temporary=Path(stream.name);json.dump(payload,stream,ensure_ascii=False,indent=2,allow_nan=False)
            os.replace(str(temporary),str(path));temporary=None
        finally:
            if temporary is not None:temporary.unlink(missing_ok=True)

    def optimizer_context(self,song_id,diff):
        self._micro_idle()
        _,_,digest=_chart_source(self.book,song_id,diff)
        raw=_official(self.book,song_id,diff)
        return {'chart':copy.deepcopy(raw),'chart_sha256':digest,'notes_total':len(bestdori_hit_nodes(raw))}

    def save_optimizer_result(self,result,song_id,diff,expected_hash):
        """Accept only explicit completed calculation for the exact supplied source."""
        if result.get('unit')!=OFFSET_UNIT or result.get('semantics')!=SEMANTICS:
            raise ChartError('计算结果单位或语义不匹配')
        _,_,digest=_chart_source(self.book,song_id,diff)
        if digest!=expected_hash:raise ChartError('计算期间谱面已改变，请重新计算')
        import uuid
        plan=MicroPlan('calc-'+uuid.uuid4().hex,'Bestdori计算 #%d %s'%(song_id,diff.upper()),
                       song_id,diff,len(bestdori_hit_nodes(_official(self.book,song_id,diff))),
                       [NoteOffset(v['index'],v['offset_frames']) for v in result['offsets']],
                       score=result.get('score'),power=result.get('power'),
                       skill_order='>'.join(str(v) for v in result.get('skill_order_slots',[])),
                       source='Bestdori公开算法计算（队伍条件由用户填写）')
        if not self.save_micro_plan(plan):return None
        return plan.id

    def chart_notes(self,song_id,diff):
        try:
            _chart_source(self.book,song_id,diff)
            return _official_notes(self.book,song_id,diff)
        except (OSError,ValueError,TypeError):return []

    def _rollback_micro(self,previous):
        self.micro,self._micro_hashes=previous
        self._emit_micro()

    def save_micro_plan(self,plan):
        self.micro_error=''
        previous=(copy.deepcopy(self.micro),dict(self._micro_hashes))
        try:
            self._micro_idle()
            plan=copy.deepcopy(plan)
            if not isinstance(plan.id,str) or not plan.id:raise ValueError('方案ID无效')
            if plan.id in self._micro_quarantined_ids:raise ValueError('方案ID与已隔离历史冲突，请用新的方案ID保存')
            path,rows,digest,notes,messages=_validate(plan,self.book)
            self.micro.plans=[p for p in self.micro.plans if p.id!=plan.id]+[plan]
            self._micro_hashes[plan.id]=digest
            if self.micro.active==plan.id:self.micro.active=None
            self._save_micro_state();self.log('微操方案已保存，保存操作不等于已应用演出。')
            return True
        except Exception as exc:
            self.micro_error=str(exc)
            self._rollback_micro(previous);self.log('保存微操方案失败：'+self.micro_error,'error');return False

    def delete_micro_plan(self,plan_id):
        self.micro_error=''
        previous=(copy.deepcopy(self.micro),dict(self._micro_hashes))
        try:
            self._micro_idle()
            if plan_id in self._micro_quarantined_ids:raise ValueError('该ID属于隔离历史，拒绝按ID删除以保护原条目')
            if not any(p.id==plan_id for p in self.micro.plans):raise ValueError('方案不存在')
            self.micro.plans=[p for p in self.micro.plans if p.id!=plan_id]
            self._micro_hashes.pop(plan_id,None)
            if self.micro.active==plan_id:self.micro.active=None
            self._save_micro_state();return True
        except Exception as exc:
            self.micro_error=str(exc);self._rollback_micro(previous);self.log('删除微操方案失败：'+str(exc),'error');return False

    def _micro_selected(self):
        chart=self.selected_chart
        if chart is None:raise ChartError('请先选择当前真实谱面')
        return int(chart.song.id),chart.diff

    def set_active_micro(self,plan_id):
        self.micro_error=''
        if plan_id is None:
            self.micro.active=None
            try:
                if self._micro_load_error:self._emit_micro()
                else:self._save_micro_state()
            except Exception as exc:
                self._emit_micro();self.log('本次已停用微操，但停用状态未保存到磁盘，重启后请核对：'+str(exc),'error')
            self.log('微操已停用；正在发送的本局使用开局时的不可变谱面，后续演出使用原谱。' if self.active else '微操已停用。')
            return True
        previous=(copy.deepcopy(self.micro),dict(self._micro_hashes))
        try:
            self._micro_idle()
            if plan_id is not None:
                plan=next((p for p in self.micro.plans if p.id==plan_id),None)
                if plan is None:raise ChartError('方案不存在')
                song_id,diff=self._micro_selected()
                _validate(plan,self.book,song_id,diff,float(self.settings.get('jitter',0) or 0),True,self._micro_hashes[plan.id])
            self.micro.active=plan_id;self._save_micro_state()
            if plan_id:self.log('已启用微操「%s」· %d 处偏移' % (plan.name,len(plan.offsets)))
            return True
        except Exception as exc:
            self.micro_error=str(exc)
            self._rollback_micro(previous);self.log('启用微操方案失败：'+self.micro_error,'error');return False

    def micro_book_for_run(self,options):
        plan=self.micro.active_plan()
        if plan is None:return self.book
        if int(options.song)!=plan.song_id or options.diff!=plan.diff:
            self.log('当前 #%d %s 与微操方案 #%d %s 不同，使用当前歌曲原谱，微操未应用。'%(options.song,options.diff.upper(),plan.song_id,plan.diff.upper()))
            return self.book
        _validate(plan,self.book,options.song,options.diff,float(options.jitter),True,self._micro_hashes[plan.id])
        wrapper=MicroSongBook(self.book,plan,self._micro_hashes[plan.id],float(options.jitter),self.log,
            lambda plan_id=plan.id:self.micro.active==plan_id,region=getattr(options,'region','cn'))
        wrapper.validate_playback_options(options)
        return wrapper
