import sys,struct,tempfile,unittest,json,math
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
from ui.micro import MicroPlan,NoteOffset,check_plan,micro_toggle_enabled
from ui_micro import MicroMixin,MicroSongBook
from songbook import ROW,ChartError,compile_chart

class Book:
    def __init__(self,path):
        self._charts={(789,'expert'):path};self._online_charts={(789,'expert'):path.with_suffix('.json')}
    def events(self,song,diff,**kw):return compile_chart(self._charts[(song,diff)],**kw)

class Backend(MicroMixin):
    active=False
    def __init__(self,folder,book):
        self.output_root=Path(folder);self.book=book;self.settings={'jitter':0}
        self.selected_chart=SimpleNamespace(song=SimpleNamespace(id=789),diff='expert')
        self.events=[];self.logs=[];self.init_micro()
    def emit(self,topic,value):self.events.append((topic,value))
    def log(self,text,level='info'):self.logs.append((level,text))

class MicroBridgeTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.path=self.root/'chart.ssmc'
        n=float('nan');w=1/6
        self.rows=[(2.,.5,w,n,1,-1,-1,-1),(1.,0.,w,n,1,-1,-1,-1),
                   (2.,1.,w,n,1,-1,-1,-1),(3.,1/6,w,n,3,-1,4,-1),
                   (3.1,2/6,w,n,0,3,5,3),(3.2,.5,w,n,4,4,-1,3),(4.,0.,w,n,1,-1,-1,-1)]
        self.path.write_bytes(b'SSMC'+struct.pack('<HI',1,len(self.rows))+b'\0'*6+b''.join(ROW.pack(*r) for r in self.rows))
        raw=[{'type':'BPM','beat':0,'bpm':60},
             {'type':'Single','beat':2,'lane':3},{'type':'Single','beat':1,'lane':0},
             {'type':'Single','beat':2,'lane':6},
             {'type':'Slide','connections':[{'beat':3,'lane':1},{'beat':3.1,'lane':2},{'beat':3.2,'lane':3}]},
             {'type':'Single','beat':4,'lane':0}]
        self.path.with_suffix('.json').write_text(json.dumps(raw))
        self.book=Book(self.path);self.backend=Backend(self.root/'user',self.book)
    def tearDown(self):self.temp.cleanup()
    def plan(self,index=2,offset=3.5):return MicroPlan('p','real plan',789,'expert',7,[NoteOffset(index,offset)])
    def test_real_time_original_tie_order_and_kinds(self):
        notes=self.backend.chart_notes(789,'expert')
        self.assertEqual([(n.index,n.time_s,n.lane) for n in notes[:3]],[(1,1.,1),(2,2.,4),(3,2.,7)])
        self.assertEqual([n.kind for n in notes[3:6]],['slide_start','slide_tick','slide_end'])
    def test_persist_activate_run_local_compile_and_delete(self):
        original=self.path.read_bytes();plan=self.plan()
        self.assertTrue(self.backend.save_micro_plan(plan));self.assertTrue(self.backend.set_active_micro('p'))
        loaded=Backend(self.root/'user',self.book);self.assertEqual(loaded.micro.active,'p')
        options=SimpleNamespace(song=789,diff='expert',jitter=0)
        wrapped=loaded.micro_book_for_run(options)
        self.assertFalse(wrapped.micro_execution['applied'])
        events=wrapped.events(789,'expert',tap_hold_ms=45,slide_settle_ms=16,slide_head_hold_ms=12,slide_release_ms=22)
        down=next(e for e in events if e.action=='down' and abs(e.lane-3)<1e-8 and e.t<2.1)
        self.assertAlmostEqual(down.t,2+3.5/60)
        self.assertTrue(wrapped.micro_execution['applied']);self.assertEqual(wrapped.micro_execution['offset_count'],1)
        self.assertEqual(self.path.read_bytes(),original)
        self.assertTrue(loaded.delete_micro_plan('p'));self.assertIsNone(loaded.micro.active)
    def test_range_preview_duplicate_and_wrong_chart_rejected(self):
        self.assertFalse(self.backend.save_micro_plan(self.plan(offset=100)))
        preview=self.plan();preview.preview=True;self.assertFalse(self.backend.save_micro_plan(preview))
        duplicate=self.plan();duplicate.offsets.append(NoteOffset(2,1));self.assertFalse(self.backend.save_micro_plan(duplicate))
        self.assertTrue(self.backend.save_micro_plan(self.plan()))
        self.backend.selected_chart=SimpleNamespace(song=SimpleNamespace(id=1),diff='expert')
        self.assertFalse(self.backend.set_active_micro('p'))
    def test_linked_nonzero_plan_preserves_chain_pointer(self):
        self.assertTrue(self.backend.save_micro_plan(self.plan(index=5,offset=1)))
        self.assertTrue(self.backend.set_active_micro('p'))
        wrapped=self.backend.micro_book_for_run(SimpleNamespace(song=789,diff='expert',jitter=0))
        events=wrapped.events(789,'expert')
        self.assertEqual(sum(e.action=='down' for e in events),5)
    def test_hash_change_and_run_wrong_target_blocked(self):
        self.backend.save_micro_plan(self.plan());self.backend.set_active_micro('p')
        self.assertIs(self.backend.micro_book_for_run(SimpleNamespace(song=1,diff='expert',jitter=0)),self.book)
        self.assertIs(self.backend.micro_book_for_run(SimpleNamespace(song=789,diff='hard',jitter=0)),self.book)
        self.assertTrue(any('使用当前歌曲原谱' in text for _,text in self.backend.logs))
        wrapped=self.backend.micro_book_for_run(SimpleNamespace(song=789,diff='expert',jitter=0))
        self.path.write_bytes(self.path.read_bytes()+b'x')
        with self.assertRaises(ChartError):wrapped.events(789,'expert')
    def test_no_plan_and_no_local_chart_no_preview_fallback(self):
        self.assertIs(self.backend.micro_book_for_run(SimpleNamespace(song=789,diff='expert',jitter=0)),self.book)
        self.assertEqual(self.backend.chart_notes(1,'expert'),[])
    def test_persistence_failure_rolls_back_memory(self):
        with patch('ui_micro.os.replace',side_effect=OSError('disk unavailable')):
            self.assertFalse(self.backend.save_micro_plan(self.plan()))
        self.assertEqual(self.backend.micro.plans,[])
        self.assertEqual(self.backend._micro_hashes,{})
    def test_unknown_legacy_units_and_official_hash_mutation_rejected(self):
        plan=self.plan();plan.unit='legacy_unknown'
        self.assertFalse(self.backend.save_micro_plan(plan))
        self.assertTrue(self.backend.save_micro_plan(self.plan()))
        self.assertTrue(self.backend.set_active_micro('p'))
        wrapped=self.backend.micro_book_for_run(SimpleNamespace(song=789,diff='expert',jitter=0))
        self.path.with_suffix('.json').write_text(self.path.with_suffix('.json').read_text()+' ')
        with self.assertRaises(ChartError):wrapped.events(789,'expert')

    def test_calculator_result_explicit_save_and_hash_gate(self):
        context=self.backend.optimizer_context(789,'expert')
        result={'unit':'bestdori_frame_60','semantics':'bestdori-83867b14-v1',
                'offsets':[{'index':2,'offset_frames':.5}],'score':123,'skill_order_slots':[4,1,5,2,3,3]}
        plan_id=self.backend.save_optimizer_result(result,789,'expert',context['chart_sha256'])
        self.assertIsNotNone(plan_id);self.assertIsNone(self.backend.micro.active)
        self.assertEqual(self.backend.micro.plans[0].offsets[0].offset_frames,.5)
        with self.assertRaises(ChartError):self.backend.save_optimizer_result(result,789,'expert','wrong')
        result['unit']='ms'
        with self.assertRaises(ChartError):self.backend.save_optimizer_result(result,789,'expert',context['chart_sha256'])

    def test_timing_reference_first_note_never_contains_micro_offset(self):
        self.backend.save_micro_plan(self.plan(index=1,offset=-2))
        self.backend.set_active_micro('p')
        wrapped=self.backend.micro_book_for_run(SimpleNamespace(song=789,diff='expert',jitter=0))
        original=wrapped.timing_reference_events(789,'expert')
        adjusted=wrapped.events(789,'expert')
        self.assertAlmostEqual(next(e.t for e in original if e.action=='down'),1)
        self.assertAlmostEqual(next(e.t for e in adjusted if e.action=='down'),1-2/60)
        self.assertEqual(original,self.book.events(789,'expert'))

    def test_danger_jitter_blocks_enabling_but_never_blocks_off(self):
        plan=self.plan();self.backend.save_micro_plan(plan)
        notes=self.backend.chart_notes(789,'expert')
        self.assertFalse(micro_toggle_enabled(plan,None,789,'expert',notes,1))
        self.assertTrue(any(tone=='danger' for tone,_ in check_plan(plan,789,'expert',notes,1)))
        self.assertFalse(micro_toggle_enabled(plan,None,1,'expert',notes,0))
        self.assertTrue(micro_toggle_enabled(plan,'p',1,'hard',notes,1))
        self.backend.settings['jitter']=1
        self.assertFalse(self.backend.set_active_micro('p'))
        self.backend.settings['jitter']=0;self.assertTrue(self.backend.set_active_micro('p'))
        self.backend.active=True;self.backend.settings['jitter']=1
        self.assertTrue(self.backend.set_active_micro(None));self.assertIsNone(self.backend.micro.active)
        self.assertIsNone(Backend(self.root/'user',self.book).micro.active)

    def test_running_snapshot_other_song_and_difficulty_fall_back_explicitly(self):
        self.backend.save_micro_plan(self.plan());self.backend.set_active_micro('p')
        wrapped=self.backend.micro_book_for_run(SimpleNamespace(song=789,diff='expert',jitter=0))
        with patch.object(self.book,'events',return_value=['original']) as original:
            self.assertEqual(wrapped.events(1,'expert'),['original'])
            self.assertEqual(wrapped.timing_reference_events(789,'hard'),['original'])
            self.assertEqual(original.call_count,2)
        self.assertFalse(wrapped.micro_execution['applied'])
        self.assertEqual(wrapped.micro_execution['reason'],'different_song_or_difficulty')

    def test_snapshot_freezes_source_and_private_event_evidence_with_region(self):
        self.backend.save_micro_plan(self.plan());self.backend.set_active_micro('p')
        wrapper=self.backend.micro_book_for_run(SimpleNamespace(song=789,diff='expert',jitter=0,region='cn'))
        snapshot=wrapper.playback_snapshot(789,'expert');events=snapshot.events(789,'expert')
        proof=snapshot.validated_micro_execution(789,'expert','cn',events)
        self.assertEqual(proof['chart_sha256'],self.backend._micro_hashes['p'])
        self.assertEqual(proof['region'],'cn');self.assertEqual(len(proof['events_sha256']),64)
        snapshot.micro_execution['chart_sha256']='forged'
        self.assertEqual(snapshot.validated_micro_execution(789,'expert','cn',events),proof)
        self.assertIsNone(snapshot.validated_micro_execution(789,'expert','jp',events))
        from dataclasses import replace
        altered=list(events);altered[0]=replace(altered[0],t=altered[0].t+.001)
        with self.assertRaises(ChartError):snapshot.validated_micro_execution(789,'expert','cn',altered)
        self.path.write_bytes(self.path.read_bytes()+b'x')
        self.path.with_suffix('.json').write_text('[]')
        self.assertEqual(snapshot.events(789,'expert'),events)
        with self.assertRaises(ChartError):wrapper.events(789,'expert')

    def test_shifted_slide_chain_is_fixed_while_other_taps_keep_user_parameters(self):
        from songbook import retime_gestures
        self.backend.save_micro_plan(self.plan(index=5,offset=.5));self.backend.set_active_micro('p')
        options=SimpleNamespace(song=789,diff='expert',jitter=0,region='cn',slide_settle_ms=16,slide_head_hold_ms=12)
        wrapper=self.backend.micro_book_for_run(options);raw=wrapper.events(789,'expert')
        tuned=retime_gestures(raw,45,slide_settle_ms=16,slide_head_hold_ms=12,slide_release_ms=22)
        def chain(events):
            start=next(e for e in events if e.action=='down' and abs(e.t-3)<1e-8)
            return [(e.t,e.action,e.lane,e.dy) for e in events if e.finger==start.finger and e.t>=start.t and e.t<3.3]
        self.assertEqual(chain(raw),chain(tuned))
        self.assertTrue(any(abs(e.t-(3.1+.5/60))<1e-8 and abs(e.lane-2)<1e-8 for e in tuned))
        first=next(e for e in tuned if e.action=='down');release=next(e for e in tuned if e.finger==first.finger and e.action=='up')
        self.assertAlmostEqual(release.t-first.t,.045)
        proof=wrapper.micro_execution_for_schedule(789,'expert','cn',raw,tuned)
        self.assertEqual(proof['protected_chain_sources'],[4]);self.assertEqual(len(proof['schedule_sha256']),64)
        self.assertEqual(options.slide_settle_ms,16)
        self.assertEqual(self.backend.micro.active,'p')

    def test_tap_micro_keeps_unmodified_tap_hold_and_all_offsets_after_retime(self):
        from songbook import retime_gestures
        self.backend.save_micro_plan(self.plan());self.backend.set_active_micro('p')
        options=SimpleNamespace(song=789,diff='expert',jitter=0,region='cn',tap_hold_ms=45,
                                slide_settle_ms=16,slide_head_hold_ms=12,slide_release_ms=22)
        wrapper=self.backend.micro_book_for_run(options);raw=wrapper.events(789,'expert')
        tuned=retime_gestures(raw,45,slide_settle_ms=16,slide_head_hold_ms=12,slide_release_ms=22)
        first=next(e for e in tuned if e.action=='down')
        first_up=next(e for e in tuned if e.finger==first.finger and e.action=='up')
        self.assertAlmostEqual(first_up.t-first.t,.045)
        shifted=next(e for e in tuned if e.action=='down' and abs(e.lane-3)<1e-8 and e.t<2.1)
        self.assertAlmostEqual(shifted.t,2+3.5/60)

    def test_stop_disables_later_round_of_existing_wrapper(self):
        self.backend.save_micro_plan(self.plan());self.backend.set_active_micro('p')
        wrapper=self.backend.micro_book_for_run(SimpleNamespace(song=789,diff='expert',jitter=0))
        already_compiled=wrapper.events(789,'expert')
        self.assertNotEqual(already_compiled,self.book.events(789,'expert'))
        self.backend.active=True;self.assertTrue(self.backend.set_active_micro(None))
        self.assertEqual(wrapper.events(789,'expert'),self.book.events(789,'expert'))
        self.assertEqual(wrapper.timing_reference_events(789,'expert'),self.book.events(789,'expert'))
        self.assertEqual(wrapper.micro_execution['reason'],'disabled')
        self.assertNotEqual(already_compiled,self.book.events(789,'expert'))

    def test_disable_survives_failed_disk_write_in_memory(self):
        self.backend.save_micro_plan(self.plan());self.backend.set_active_micro('p')
        with patch('ui_micro.os.replace',side_effect=OSError('disk offline')):
            self.assertTrue(self.backend.set_active_micro(None))
        self.assertIsNone(self.backend.micro.active)
        self.assertTrue(any('重启后请核对' in text for _,text in self.backend.logs))

    def test_page_calculator_callback_only_saves_exact_context(self):
        import types
        from ui.pages.micro import MicroPage
        module=types.ModuleType('optimizer_dialog')
        result={'unit':'bestdori_frame_60','semantics':'bestdori-83867b14-v1',
                'offsets':[{'index':2,'offset_frames':.5}],'score':123,'skill_order_slots':[4,1,5,2,3,3]}
        seen={}
        def dialog(parent,on_complete,**kwargs):seen.update(kwargs);seen['saved']=on_complete(result)
        module.open_optimizer_dialog=dialog
        chart=SimpleNamespace(song=SimpleNamespace(id=789),diff='expert',difficulty=SimpleNamespace(level=28))
        page=SimpleNamespace(s=SimpleNamespace(chart=chart),b=self.backend,winfo_toplevel=lambda:None,
                             refresh=lambda:None,sel_plan=None)
        with patch.dict(sys.modules,{'optimizer_dialog':module}),patch('ui.pages.micro.alive',return_value=True):
            MicroPage._calculate(page)
        self.assertIs(seen['saved'],True)
        self.assertEqual(seen['song_level'],28);self.assertEqual(seen['difficulty'],'expert')
        self.assertTrue(seen['chart']);self.assertEqual(len(self.backend.micro.plans),1)
        self.assertEqual(page.sel_plan,self.backend.micro.plans[0].id)
        self.assertIsNone(self.backend.micro.active)

    def test_dialog_save_acknowledgement_false_or_exception(self):
        from optimizer_dialog import completion_status
        value={'baseline_score':100,'score':101,'offsets':[]}
        for returned in (False,None,'plan-id'):
            saved,text=completion_status(lambda _:returned,value)
            self.assertFalse(saved);self.assertIn('未保存、未启用',text);self.assertNotIn('官网模型预测',text)
        saved,text=completion_status(lambda _:True,value)
        self.assertTrue(saved);self.assertIn('已保存',text)
        with self.assertRaises(RuntimeError):completion_status(lambda _:(_ for _ in ()).throw(RuntimeError('changed')),value)

    def test_page_callback_reports_changed_source_and_failed_save(self):
        import types
        from ui.pages.micro import MicroPage
        module=types.ModuleType('optimizer_dialog');acks=[]
        result={'unit':'bestdori_frame_60','semantics':'bestdori-83867b14-v1','offsets':[]}
        chart=SimpleNamespace(song=SimpleNamespace(id=789),diff='expert',difficulty=SimpleNamespace(level=28))
        page=SimpleNamespace(s=SimpleNamespace(chart=chart),b=self.backend,winfo_toplevel=lambda:None,refresh=lambda:None,sel_plan=None)
        def changed(parent,on_complete,**kwargs):
            self.path.with_suffix('.json').write_text(self.path.with_suffix('.json').read_text()+' ')
            acks.append(on_complete(result))
        module.open_optimizer_dialog=changed
        with patch.dict(sys.modules,{'optimizer_dialog':module}),patch('ui.pages.micro.alive',return_value=True):MicroPage._calculate(page)
        self.assertEqual(acks,[False]);self.assertEqual(self.backend.micro.plans,[]);self.assertIsNone(self.backend.micro.active)
        module.open_optimizer_dialog=lambda parent,on_complete,**kw:acks.append(on_complete(result))
        with patch.dict(sys.modules,{'optimizer_dialog':module}),patch('ui.pages.micro.alive',return_value=True),patch('ui_micro.os.replace',side_effect=OSError('disk failed')):MicroPage._calculate(page)
        self.assertEqual(acks,[False,False]);self.assertEqual(self.backend.micro.plans,[])

    def test_running_mutation_and_corrupt_storage_refused(self):
        self.backend.active=True;self.assertFalse(self.backend.save_micro_plan(self.plan()))
        self.backend.active=False;self.backend.micro_store_path.parent.mkdir(parents=True,exist_ok=True)
        self.backend.micro_store_path.write_text('broken',encoding='utf-8')
        loaded=Backend(self.root/'user',self.book)
        self.assertFalse(loaded.save_micro_plan(self.plan()));self.assertEqual(loaded.micro_store_path.read_text(),'broken')

    def mixed_store(self,bad_entries,active='bad'):
        self.assertTrue(self.backend.save_micro_plan(self.plan()))
        path=self.backend.micro_store_path;data=json.loads(path.read_text(encoding='utf-8'))
        data['extension']={'keep':['历史',1,True]};data['plans'][0]['entry_extension']={'untouched':'yes'}
        data['plans'][0]['plan']['future_plan_field']={'v':1}
        data['plans'].extend(bad_entries);data['active']=active
        path.write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8')
        return path,data,Backend(self.root/'user',self.book)

    def test_bad_item_isolated_healthy_load_enable_save_keep_raw_history(self):
        bad={'plan':{'id':'bad','unknown':{'arbitrary':['x',1,None]},'offsets':'broken'},'chart_sha256':'old','future':42}
        path,data,loaded=self.mixed_store([bad])
        self.assertEqual([p.id for p in loaded.micro.plans],['p']);self.assertIsNone(loaded.micro.active)
        self.assertFalse(loaded._micro_load_error);self.assertTrue(loaded.set_active_micro('p'))
        new=self.plan();new.id='new';self.assertTrue(loaded.save_micro_plan(new))
        output=json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(output['plans'][1],bad);self.assertEqual(output['extension'],data['extension'])
        self.assertEqual(output['plans'][0]['entry_extension'],{'untouched':'yes'})
        self.assertEqual(output['plans'][0]['plan']['future_plan_field'],{'v':1})
        self.assertTrue(any('隔离' in text for _,text in loaded.logs));self.assertTrue(any('已停用' in text for _,text in loaded.logs))

    def test_stale_hash_item_does_not_block_healthy_plan(self):
        self.backend.save_micro_plan(self.plan());raw=json.loads(self.backend.micro_store_path.read_text(encoding='utf-8'))['plans'][0]
        raw['plan']['id']='stale';raw['chart_sha256']='outdated-hash';raw['unknown']='preserve'
        path,data,loaded=self.mixed_store([raw],active='stale')
        self.assertTrue(loaded.set_active_micro('p'));self.assertFalse(loaded.set_active_micro('stale'))
        self.assertTrue(loaded.set_active_micro(None));self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['plans'][1],raw)

    def test_duplicate_id_quarantines_all_conflicts_and_protects_edit_delete(self):
        self.backend.save_micro_plan(self.plan())
        first=json.loads(self.backend.micro_store_path.read_text(encoding='utf-8'))['plans'][0]
        first['plan']['id']='conflict';first['plan']['name']='first';first['future']=1
        second=json.loads(json.dumps(first));second['plan']['name']='second';second['future']=2
        path,data,loaded=self.mixed_store([first,second],active='conflict')
        original=path.read_bytes();replacement=self.plan();replacement.id='conflict'
        self.assertFalse(loaded.save_micro_plan(replacement));self.assertFalse(loaded.delete_micro_plan('conflict'))
        self.assertFalse(loaded.set_active_micro('conflict'));self.assertEqual(path.read_bytes(),original)
        self.assertTrue(loaded.delete_micro_plan('p'))
        output=json.loads(path.read_text(encoding='utf-8'));self.assertEqual(output['plans'],[first,second]);self.assertIsNone(output['active'])

    def test_unidentifiable_entries_survive_healthy_edit_and_disable(self):
        raw=[None,17,{'plan':{'id':'','unknown':'keep'}},['unexpected','entry']]
        path,data,loaded=self.mixed_store(raw,active='p')
        edited=loaded.micro.plans[0];edited.name='edited';self.assertTrue(loaded.save_micro_plan(edited))
        self.assertTrue(loaded.set_active_micro(None))
        output=json.loads(path.read_text(encoding='utf-8'));self.assertEqual(output['plans'][1:],raw)
        self.assertEqual(output['plans'][0]['plan']['name'],'edited')

    def test_unparseable_top_level_never_overwritten_even_on_disable(self):
        path=self.backend.micro_store_path;path.parent.mkdir(parents=True,exist_ok=True)
        for content in ('{broken','[]','{"schema":2,"plans":{}}','{"schema":2,"plans":[],"active":42}'):
            path.write_text(content,encoding='utf-8');loaded=Backend(self.root/'user',self.book)
            self.assertFalse(loaded.save_micro_plan(self.plan()));self.assertFalse(loaded.delete_micro_plan('p'))
            self.assertTrue(loaded.set_active_micro(None));self.assertEqual(path.read_text(encoding='utf-8'),content)

    def test_stale_active_revoked_on_disk_does_not_revive_when_chart_restored(self):
        self.assertTrue(self.backend.save_micro_plan(self.plan()));self.assertTrue(self.backend.set_active_micro('p'))
        path=self.backend.micro_store_path;before=json.loads(path.read_text(encoding='utf-8'))
        official=self.path.with_suffix('.json');original=official.read_bytes();official.unlink()
        loaded=Backend(self.root/'user',self.book);self.assertIsNone(loaded.micro.active)
        after=json.loads(path.read_text(encoding='utf-8'));self.assertIsNone(after['active'])
        self.assertEqual(after['plans'],before['plans'])
        official.write_bytes(original);restarted=Backend(self.root/'user',self.book)
        self.assertEqual([p.id for p in restarted.micro.plans],['p']);self.assertIsNone(restarted.micro.active)

    def test_stale_active_revocation_write_failure_keeps_original_and_reports(self):
        self.backend.save_micro_plan(self.plan());self.backend.set_active_micro('p')
        path=self.backend.micro_store_path;before=path.read_bytes();self.path.with_suffix('.json').unlink()
        with patch('ui_micro.os.replace',side_effect=OSError('read only disk')):
            loaded=Backend(self.root/'user',self.book)
        self.assertIsNone(loaded.micro.active);self.assertEqual(path.read_bytes(),before)
        self.assertIn('写盘失败',loaded.micro_error);self.assertTrue(any('旧启用状态可能恢复' in text for _,text in loaded.logs))

    def test_null_or_malformed_digest_cannot_skip_hash_check(self):
        self.backend.save_micro_plan(self.plan());path=self.backend.micro_store_path
        original=json.loads(path.read_text(encoding='utf-8'))
        for digest in (None,'','xyz',123,'a'*63,'g'*64):
            data=json.loads(json.dumps(original));data['plans'][0]['chart_sha256']=digest;data['active']='p'
            path.write_text(json.dumps(data),encoding='utf-8');loaded=Backend(self.root/'user',self.book)
            self.assertEqual(loaded.micro.plans,[]);self.assertIsNone(loaded.micro.active)
            after=json.loads(path.read_text(encoding='utf-8'));self.assertEqual(after['plans'],data['plans']);self.assertIsNone(after['active'])

    def test_healthy_active_store_not_rewritten_during_load(self):
        self.backend.save_micro_plan(self.plan());self.backend.set_active_micro('p')
        before=self.backend.micro_store_path.read_bytes()
        with patch('ui_micro.os.replace',side_effect=AssertionError('healthy startup must not write')):
            loaded=Backend(self.root/'user',self.book)
        self.assertEqual(loaded.micro.active,'p');self.assertFalse(loaded._micro_load_error)
        self.assertEqual(self.backend.micro_store_path.read_bytes(),before)

if __name__=='__main__':unittest.main()
