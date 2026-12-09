"""Connect the design's event model to local devices, charts, and production runs."""
import json
import copy
import os
import queue
import threading
import time
import webbrowser
from dataclasses import fields
from pathlib import Path

from app import DATA, LOCAL, OVERLAY, SETTINGS, TRANSPORT
from engine import Options
from songbook import DIFFICULTIES, SongBook
from updates import download_chart as fetch_chart, import_chart as read_external, update_catalog as fetch_catalog
from ui.backend import Backend
from ui.model import CatalogInfo, ChartRef, Difficulty, LogEntry, Song
from ui_device import DeviceMixin
from ui_micro import MicroMixin
from ui_runs import RunsMixin


class DesktopBackend(DeviceMixin, RunsMixin, MicroMixin, Backend):
    def __init__(self, root):
        super().__init__()
        self.root=root
        self.output_root,self.transport_root,self.data_root=LOCAL,TRANSPORT,DATA
        self.output_root.mkdir(exist_ok=True)
        try:
            self.settings=json.loads(SETTINGS.read_text(encoding='utf-8-sig'))
        except FileNotFoundError:
            self.settings={}
        except (OSError,ValueError) as exc:
            raise ValueError(f'无法读取 settings.json，请检查文件后重试。{exc}') from exc
        if not isinstance(self.settings,dict):
            raise ValueError('settings.json 须为包含设置字段的对象')
        for field in fields(Options):
            self.settings.setdefault(field.name,field.default)
        self.settings.setdefault('theme','浅色')
        self.settings.setdefault('backend','scrcpy')
        self.region=self.settings.get('region','cn')
        self.source=self.settings.get('source','MuMu 模拟器')
        from runtime_paths import PUBLIC_LIBRARY, BUNDLED_RESOURCES
        if PUBLIC_LIBRARY:
            from public_library import install_seed
            install_seed(BUNDLED_RESOURCES, DATA)
        self.book=self._open_song_book()
        self.device=self.vision=self.game=self.selected_chart=None
        self.cancel_event=threading.Event()
        self._worker_busy=False
        self._worker_thread=None
        self._closing=False
        self._completions=queue.Queue()
        self._songs={}
        self._notes={}
        self._log_path=None
        self.init_runs()
        self.init_devices()
        self.init_micro()
        self._index_catalog()

    @property
    def active(self):
        return self._worker_busy or self.run_active

    def worker(self,name,fn,on_done=None,needs_device=False):
        if self._closing or self.active:
            self.log('请等当前操作结束后再'+name,'warn')
            return False
        if needs_device and not self.device:
            self.log('请先连接设备。','warn')
            return False
        self._worker_busy=True
        self.cancel_event.clear()
        def work():
            try:self._completions.put((name,on_done,fn(),None))
            except Exception as exc:self._completions.put((name,None,None,str(exc)))
        self._worker_thread = threading.Thread(target=work, name='desktop-'+name, daemon=False)
        self._worker_thread.start()
        return True

    def _poll_completions(self):
        while True:
            try:name,callback,value,error=self._completions.get_nowait()
            except queue.Empty:break
            self._worker_busy=False
            try:
                if error:self.log(name+'失败 · '+error,'error')
                elif callback:callback(value)
            except Exception as exc:self.log(name+'失败 · '+str(exc),'error')
        if not self._closing:self.root.after(40,self._poll_completions)

    def start(self):
        self._poll_completions()
        self.emit('settings',dict(self.settings))
        self._catalog_event()
        saved_song=self.settings.get('song',1)
        try:
            song_id=int(saved_song) if type(saved_song) in (str,int) else 0
        except ValueError:
            song_id=0
        if song_id > 0:
            self.select_chart(song_id,self.settings.get('diff','expert'),persist=False)
        else:
            self.log('已保存的曲目编号无效，请重新选择谱面。','warn')
        self.refresh_sessions()
        self.log('控制窗口已就绪')
        self.reconnect_saved_emulator()

    def log(self,text,level='info'):
        now=time.strftime('%H:%M:%S')
        self.emit('log',LogEntry(now,level,str(text)))
        if self._log_path is None:
            folder=LOCAL/'运行日志'
            folder.mkdir(exist_ok=True)
            self._log_path=folder/(time.strftime('%Y%m%d-%H%M%S')+'.log')
        with self._log_path.open('a',encoding='utf-8') as stream:stream.write(now+' '+str(text)+'\n')

    def runs_log(self,message):self.log(message)
    def log_dir(self):return str(LOCAL/'运行日志')

    def _index_catalog(self):
        from judgment_count import judgment_count
        self._songs={}
        for sid,meta in self.book._metadata.items():
            if not str(sid).isdigit():continue
            number=int(sid)
            titles=meta.get('musicTitle',[])
            title=next(iter([t for t in titles[3:4] if t] or [t for t in titles if t]),str(sid))
            names=self.book._bands.get(str(meta.get('bandId')),{}).get('bandName',[])
            band=next(iter([v for v in names[3:4] if v] or [v for v in names if v]),'')
            diffs=[]
            local=set(self.book.difficulties(number))
            for i,key in enumerate(DIFFICULTIES):
                level=meta.get('difficulty',{}).get(str(i),{}).get('playLevel')
                if level is not None or key in local:
                    diffs.append(Difficulty(key,int(level) if level is not None and int(level)>0 else None,judgment_count(self.book,number,key),key in local))
            self._songs[number]=Song(number,title,band,diffs)

    def search(self,query):
        return [self._songs[s.id] for s in self.book.search(query,include_unavailable=True) if s.id in self._songs]

    def _chart_notes(self,sid,diff):
        key=(sid,diff)
        if key not in self._notes:
            from judgment_count import judgment_count
            self._notes[key]=judgment_count(self.book,sid,diff)
        return self._notes.get(key)

    def runs_chart_info(self, song_id, diff):
        song = self._songs.get(int(song_id))
        chart = song.diff(diff) if song else None
        if chart is None:
            return None
        chart.notes = self._chart_notes(song.id, diff)
        origin = '本地 SSMC' if (song.id, diff) in self.book._charts else '本地 JSON' if chart.local else '待下载'
        return ChartRef(song, diff, origin)

    def select_chart(self,song_id,diff,persist=True):
        if self.active:
            self.log('演出或设备操作结束后可以换曲。','warn')
            return False
        chart = self.runs_chart_info(song_id, diff)
        if chart is None:
            self.log('曲库中没有这首歌的所选难度。','warn')
            return False
        self.selected_chart = chart
        self.emit('chart',self.selected_chart)
        if persist:
            self.settings.update(song=str(chart.song.id),diff=diff)
            self._save()
        return True

    def _catalog_event(self):
        current=max((p.stat().st_mtime for p in (DATA/'all.5.json',OVERLAY/'all.5.json') if p.is_file()),default=0)
        self.emit('catalog',CatalogInfo(len(self._songs),len(set(self.book._charts)|set(self.book._online_charts)),time.strftime('%Y-%m-%d %H:%M',time.localtime(current))))

    @staticmethod
    def _open_song_book():
        from runtime_paths import PUBLIC_LIBRARY
        return SongBook(DATA, OVERLAY, public_downloads=True) if PUBLIC_LIBRARY else SongBook(DATA, OVERLAY)

    def _reload_catalog(self,unused):
        self.book=self._open_song_book()
        self._notes.clear()
        self._index_catalog()
        self._catalog_event()
        if self.selected_chart:self.select_chart(self.selected_chart.song.id,self.selected_chart.diff,persist=False)
        self.log('曲库已更新')

    def update_catalog(self):
        self.worker('更新目录',lambda:fetch_catalog(OVERLAY,self.cancel_event),self._reload_catalog)

    def prepare_micro_chart(self, song_id, diff, ready, failed):
        """Resolve the exact Bestdori numbering source for a pending paste."""
        from ui_micro import _chart_source, _official_notes
        if self.active or self._closing:
            failed('请等当前操作结束后再保存。')
            return False
        key = (song_id, diff)
        source_book = self.book

        def prepare():
            try:
                book = source_book
                if key not in book._online_charts:
                    path = fetch_chart(OVERLAY, song_id, diff, self.cancel_event)
                    book = copy.copy(source_book)
                    book._online_charts = {**source_book._online_charts, key: path}
                _chart_source(book, song_id, diff)
                return book, _official_notes(book, song_id, diff), None
            except Exception as exc:
                return None, None, str(exc)

        def prepared(result):
            book, notes, error = result
            if self._closing:
                return
            if error or self.book is not source_book:
                message = error or '曲库已改变，请重新保存。'
                self.log('读取微操编号谱面失败：'+message, 'error')
                failed(message)
                return
            if book is not source_book:
                self.book = book
                self._notes[key] = len(notes)
                song = self._songs.get(song_id)
                difficulty = song.diff(diff) if song else None
                if difficulty:
                    difficulty.notes = len(notes)
                    difficulty.local = True
                self._catalog_event()
                if self.selected_chart and (self.selected_chart.song.id, self.selected_chart.diff)==key:
                    self.select_chart(song_id, diff, persist=False)
            ready(notes)

        return self.worker('准备微操编号谱面', prepare, prepared)

    def download_chart(self,song_id,diff):
        self.worker('下载谱面',lambda:fetch_chart(OVERLAY,song_id,diff,self.cancel_event),self._reload_catalog)

    def import_chart(self,path,song_id=None,diff=None):
        # Explicit list target is captured before opening the file dialog. The
        # legacy one-argument API retains its current-performance target.
        if song_id is None and diff is None:
            c=self.selected_chart
            if not c:return self.log('请先选择目标歌曲和难度。','warn')
            song_id,diff=c.song.id,c.diff
        try:
            if isinstance(song_id,bool) or int(song_id)!=song_id or diff not in DIFFICULTIES:raise ValueError('目标歌曲或难度无效')
            song=self._songs.get(int(song_id))
            if song is None or song.diff(diff) is None:raise ValueError('曲库中没有目标歌曲的该难度')
        except (ValueError,TypeError) as exc:return self.log('未导入 · '+str(exc),'error')
        song_id=int(song_id)
        return self.worker('导入谱面',lambda:read_external(OVERLAY,song_id,diff,Path(path)),self._reload_catalog)

    def recognize_song(self):
        return self.recognize_current_chart()

    def chart_delay_ms(self,song_id,difficulty):
        return self.book.chart_delay_ms(int(song_id),str(difficulty),self.region)

    def set_chart_delay_ms(self,song_id,difficulty,delay_ms):
        """Persist this exact target now; a running session keeps its old book."""
        if self.active:
            self.log('请在演出或设备操作结束后修改单曲偏移。','warn');return False
        from chart_delays import key,value,save_one
        try:
            key(song_id,difficulty,self.region);value(delay_ms)
            metadata=self.book._metadata.get(str(song_id),{})
            code=str(DIFFICULTIES.index(difficulty))
            if code not in metadata.get('difficulty',{}):raise ValueError('该曲没有所选难度')
        except (ValueError,TypeError) as exc:
            self.log('单曲偏移未保存 · '+str(exc),'error');return False
        region=self.region;book=self.book;path=Path(self.output_root)/'单曲偏移.json'
        def save():
            save_one(path,song_id,difficulty,region,delay_ms)
            updated=book.with_chart_delay_file(path)
            updated.chart_delay_ms(song_id,difficulty,region)
            return updated
        def saved(updated):
            self.book=updated
            self.emit('settings',dict(self.settings))
            self.log('已保存%s #%s / %s 单曲偏移 %+.3f ms（正值延后、负值提前，下次演出使用）'%(
                '国服' if region=='cn' else '日服',song_id,difficulty.upper(),float(delay_ms)),'ok')
        return self.worker('保存单曲偏移',save,saved)

    def runs_options(self,overrides=None):
        merged=dict(self.settings)
        if self.selected_chart:
            merged.update(song=self.selected_chart.song.id,diff=self.selected_chart.diff)
        merged.update(overrides or {})
        merged['region']=self.region
        values={}
        for f in fields(Options):
            raw=merged.get(f.name,f.default)
            if f.type is bool:
                if type(raw) is not bool and str(raw).lower() not in ('true', 'false', '1', '0'):
                    raise ValueError('无效的开关值 · ' + f.name)
                values[f.name] = raw if type(raw) is bool else str(raw).lower() in ('true', '1')
            else:
                values[f.name] = f.type(raw)
        if values['mode']=='旧版通用清 CP':values['mode']='清 CP'
        opt=Options(**values)
        opt.validate()
        return opt

    def defaults(self,kind):
        base=dict(center='.5',gap='.1154',touch_y='.821',detect_y='.795',sensitivity='.3',delay_ms='0')
        if kind=='phone':base.update(gap='.086',detect_y='.76',sensitivity='.15',delay_ms='30')
        return base

    def _save(self,values=None):
        temporary=SETTINGS.with_suffix('.desktop.tmp')
        temporary.write_text(json.dumps(self.settings if values is None else values,ensure_ascii=False,indent=2),encoding='utf-8')
        os.replace(temporary,SETTINGS)

    def save_perform_options(self,values):
        """Persist the UI draft without changing engine settings or micro activation."""
        from ui.model import DEFAULT_OPTIONS
        allowed=set(DEFAULT_OPTIONS)|{'coop_diff','coop_pick','activity_drain'}
        draft={key:value for key,value in values.items() if key in allowed}
        candidate=copy.deepcopy(self.settings);candidate['perform_options']=draft
        try:
            self._save(candidate)
        except (OSError,TypeError,ValueError) as exc:
            self.log('无法记住演出选择 · '+str(exc),'error');return False
        self.settings=candidate
        return True

    def save_settings(self,values,*,sdk_binding=None):
        if self.active:
            self.log('请在停止后保存设置。','warn');return False
        try:
            self.runs_options(values)
            candidate=copy.deepcopy(self.settings);candidate.update(values)
            name=values.get('backend',self.settings.get('backend','scrcpy'))
            if name not in ('scrcpy','minitouch','mumu_sdk'):raise ValueError('未知触控后端')
            if name=='mumu_sdk':
                if sdk_binding is not None:candidate['mumu_sdk']=self.prepare_mumu_sdk_binding(**sdk_binding)
                cfg=candidate.get('mumu_sdk') or {}
                if (self.device is None or self.device.phone or cfg.get('confirmed') is not True or
                    cfg.get('serial')!=self.device.serial or cfg.get('package')!=self.game.package):
                    raise ValueError('请先绑定当前MuMu实例和区服后保存SDK设置')
            self._save(candidate)
            self.settings=candidate
            self.emit('settings',dict(self.settings))
            self.log('设置已保存','ok')
            return True
        except (ValueError,OSError,TypeError,RuntimeError) as exc:
            self.log('无法保存设置 · '+str(exc),'error');return False

    def open_path(self,path):
        p=Path(path).resolve()
        if not p.exists() or not p.is_relative_to(self.output_root.resolve()) or (p.is_file() and p.suffix.lower() not in ('.png','.jpg','.json','.log','.txt')):
            return self.log('记录路径不可用。','warn')
        os.startfile(str(p))

    def open_url(self,url):
        if url=='https://bestdori.com/tool/songoptimizer':webbrowser.open(url)

    def stop(self):
        self.cancel_rescue()
        super().stop()

    def shutdown(self):
        self._closing=True
        self.cancel_event.set()
        self.stop()
        run_thread = self._run_thread
        if run_thread and run_thread.is_alive():
            run_thread.join(timeout=2)
        self.shutdown_devices()
        if self._worker_thread and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=1)
        from adb_lifecycle import private
        private.close()
