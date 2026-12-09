"""Device-facing mixin for the real UI Backend contract.

Host supplies worker/emit/log, cancel_event, settings/region, device/game/vision,
book and data_root/transport_root/output_root. Rect is pixel (x,y,width,height).
No Tk calls. Live preview only copies the existing stream and pauses while busy.
"""
from collections import deque
from dataclasses import replace
from pathlib import Path
import json
import math
import threading
import time
import copy

from device import Device, local_emulator_serial, saved_emulator_serial, resolve_mumu_target, stable_mumu_endpoint, emulator_installation_id
from game_control import GameControl,PACKAGES
from vision import Vision
from engine import Cancelled, Options


class DeviceMixin:
    def init_devices(self):
        from ui.model import DeviceState
        self._ui_device_lock=threading.RLock()
        self._ui_image=None
        self._ui_image_generation=None
        self._ui_image_device=None
        self._ui_generation=0
        self._rescue_queue=deque()
        self._rescue_thread=None
        self._rescue_cancel=threading.Event()
        self._ui_live_stop=threading.Event()
        self._ui_live_thread=None
        self._ui_live=False
        self._ui_device_closing=False
        self._ui_device_state=DeviceState(source=self.settings.get('source','MuMu 模拟器'),
            region=self.region,touch=self.settings.get('backend','scrcpy'))
        self.emit('device',replace(self._ui_device_state))
        self.emit('templates',self._device_templates())

    def _device_work(self,name,fn,on_done=None,needs_device=False):
        if self._ui_device_closing:return
        if self.active:
            self.log('请先结束当前操作或演出。',level='warn')
            return
        if needs_device and self.device is None:
            self.log('请先连接设备。',level='warn')
            return
        return self.worker(name,fn,on_done=on_done,needs_device=needs_device)

    def _device_cancelled(self):
        if self.cancel_event.is_set() or self._ui_device_closing:raise Cancelled()

    def cancel_rescue(self):
        with self._ui_device_lock:
            self._rescue_cancel.set()
            self._rescue_queue.clear()
            self._rescue_cancel=threading.Event()

    def emergency_tap(self):
        # A deliberate button press targets the attached screen, even without a
        # recognized chart. Read only the geometry; song/mode selection is irrelevant.
        try:
            options = Options(**{k: float(self.settings.get(k, getattr(Options, k)))
                                 for k in ('center', 'gap', 'touch_y')})
            options.validate()
        except (ValueError, TypeError, OverflowError) as exc:
            self.emit('rescue_error', '七轨校准不可用 · ' + str(exc))
            return
        with self._ui_device_lock:
            if self._ui_device_closing:
                return
            if self.device is None:
                self.emit('rescue_error', '请先连接设备')
                return
            self._rescue_queue.append((self.device, self._ui_generation, self._rescue_cancel,
                                       options.lanes(), options.touch_y))
            if self._rescue_thread is None:
                self._rescue_thread = threading.Thread(target=self._send_rescue_taps,
                                                       name='ui-manual-lanes', daemon=True)
                self._rescue_thread.start()

    def _send_rescue_taps(self):
        while True:
            with self._ui_device_lock:
                if not self._rescue_queue:
                    self._rescue_thread = None
                    return
                device, generation, cancel, lanes, y = self._rescue_queue.popleft()

            def cancelled():
                return (cancel.is_set() or self._ui_device_closing or device is not self.device
                        or generation != self._ui_generation)

            try:
                device.tap_lanes(lanes, y, hold_seconds=Options.tap_hold_ms / 1000,
                                 cancelled=cancelled)
            except Exception as exc:
                with self._ui_device_lock:
                    if not cancelled():
                        self.cancel_rescue()
                        self.emit('rescue_error', str(exc))

    def shutdown_devices(self):
        """Backend.shutdown delegates here; late connection workers self-close."""
        self.cancel_event.set()
        self.set_live(False)
        with self._ui_device_lock:
            self.cancel_rescue()
            self._ui_device_closing=True
            old=self.device;self.device=self.game=self.vision=None
            self._ui_generation+=1;self._ui_image=None
            self._ui_image_generation=self._ui_image_device=None
        if old is not None:old.close()

    @staticmethod
    def _device_source(source):
        if source not in ('MuMu 模拟器','安卓手机'):raise ValueError('未知设备来源')
        return source=='安卓手机'

    def _device_emit(self,**updates):
        # Emit a distinct nested list/DeviceInfo so queued values remain immutable.
        self._ui_device_state=replace(self._ui_device_state,**updates)
        state=replace(self._ui_device_state,
            device=replace(self._ui_device_state.device) if self._ui_device_state.device else None,
            scanned=[replace(item) for item in self._ui_device_state.scanned])
        self.emit('device',state)

    def _device_frame(self,image,*,device=None,generation=None):
        if image is None:return
        with self._ui_device_lock:
            owner=self.device if device is None else device
            token=self._ui_generation if generation is None else generation
            if (self._ui_device_closing or owner is None or owner is not self.device
                    or token!=self._ui_generation):return
            self._ui_image=image.copy()
            self._ui_image_generation=token
            self._ui_image_device=owner
            self.emit('frame',image.copy())

    def _device_persist(self):
        save=getattr(self,'_save',None)
        if callable(save):save()
        else:
            # Standalone mixin hosts can use the same local settings convention.
            path=Path(self.output_root)/'settings.json';path.parent.mkdir(parents=True,exist_ok=True)
            temporary=path.with_suffix('.json.tmp')
            temporary.write_text(json.dumps(self.settings,ensure_ascii=False,indent=2),encoding='utf-8')
            temporary.replace(path)
        self.emit('settings',copy.deepcopy(self.settings))

    def _device_picture(self):
        with self._ui_device_lock:
            if (self.device is None or self._ui_image is None or
                    self._ui_image_generation!=self._ui_generation or
                    self._ui_image_device is not self.device):
                raise ValueError('请先取得当前设备的真实画面')
            return self._ui_image.copy()

    def _device_image_ticket(self):
        with self._ui_device_lock:
            image=self._device_picture()
            return image,self.device,self._ui_generation

    def _device_check_ticket(self,device,generation):
        with self._ui_device_lock:
            if device is not self.device or generation!=self._ui_generation:
                raise ValueError('设备已经改变，请重新取得真实画面')
            self._device_picture()

    def _device_vision(self,region):
        vision=Vision(self.data_root,region,Path(self.output_root)/'模板'/region)
        box=self.settings.get('content_regions',{}).get(region)
        if box is not None:vision.calibrate_content(box)
        return vision

    def recognize_current_chart(self):
        """Read one current foreground selection; never infer saved difficulty."""
        if self.device is None:return self.log('请先连接设备并打开游戏选曲页。',level='warn')
        with self._ui_device_lock:
            owner=self.device;generation=self._ui_generation;region=self.region
            recognizer=self.vision;game=self.game
        def read():
            self._device_cancelled()
            self._device_emit(message='正在识别当前选曲与难度…')
            if game is None or game.current_foreground()!=game.package:
                raise ValueError('游戏未在前台，请返回选曲页后重试。')
            image=owner.frame()
            self._device_cancelled()
            diagnostics={}
            result=recognizer.recognize_selected_chart(image,self.book,region=region,diagnostics=diagnostics) if recognizer else None
            if result is None:
                if diagnostics.get('code')=='selected_title_jacket_conflict':
                    screen='、'.join('「'+str(title)+'」' for title in diagnostics.get('screen_titles',[])) or '、'.join('#'+str(sid) for sid in diagnostics.get('screen_song_ids',[]))
                    jacket='、'.join(('「'+song['title']+'」' if song.get('title') else '')+'(#'+str(song['song_id'])+')' for song in diagnostics.get('jacket_songs',[]))
                    message='识别证据冲突：画面高亮曲名为%s，本地曲绘匹配%s。已拒绝自动切曲；请核对选曲画面，或在曲库手动选择歌曲和难度。'%(screen,jacket)
                    def compact(text):return text if len(text)<=14 else text[:13]+'…'
                    header='识曲冲突：画面%s / 曲绘%s；已拒绝自动切曲，请核对或手动选择。'%(compact(screen),compact(jacket))
                else:
                    message='未能同时确认当前选中歌曲、难度及等级。请停在完整选曲页，或手动选择谱面。'
                    header=message
                self._device_emit(message=header)
                raise ValueError(message)
            return image,result
        def selected(value):
            image,result=value
            with self._ui_device_lock:
                if owner is not self.device or generation!=self._ui_generation or region!=self.region:
                    return self.log('设备或区服已改变，请重新识别。',level='warn')
            self._device_frame(image,device=owner,generation=generation)
            accepted=self.select_chart(result['song_id'],result['difficulty'])
            if accepted is False:return
            self._device_emit(message='已识别 #%s / %s Lv%s'%(result['song_id'],result['difficulty'].upper(),result['level']))
            # Explicit one-shot intent, separate from ordinary chart/status
            # updates. A repeated recognition of the same target still focuses
            # the library, while subsequent status messages never do so.
            import uuid
            self.emit('chart_recognized',dict(revision=uuid.uuid4().hex,
                song_id=result['song_id'],difficulty=result['difficulty']))
            mode={'challenge':'挑战演出','free':'自由演出','multi':'协力演出','practice':'排练'}.get(result['mode'],'未知模式')
            self.log('已识别 #%s / %s Lv%s；游戏画面为%s。请核对演出设置后开始。'%(
                result['song_id'],result['difficulty'].upper(),result['level'],mode))
        return self._device_work('识别当前选曲与难度',read,selected,needs_device=True)

    def _device_foreground(self,game):
        package=game.current_foreground()
        region=next((key for key,value in PACKAGES.items() if value==package),None)
        return ('foreground' if package==game.package else 'background' if region else 'not_running',region)

    def scan(self,source):
        from ui.model import DeviceInfo
        phone=self._device_source(source)
        if self.active:return self._device_work('扫描设备',lambda:None)
        old=self._ui_device_state.status
        self._device_emit(source=self._ui_device_state.source if self.device is not None else source,status='scanning')
        def scan():
            try:
                self._device_cancelled()
                items=Device.scan(self.transport_root,source='phone' if phone else 'mumu')
                self._device_cancelled()
            except BaseException:
                self._device_emit(status=old if self.device is not None else 'error',message='扫描未完成')
                raise
            def emulator(serial):return serial.startswith(('emulator-','127.0.0.1:','localhost:'))
            return [DeviceInfo(serial,'安卓设备' if phone else '本机模拟器',
                'phone' if phone else 'emulator','未知',
                '已连接' if self.device and self.device.serial==serial else '可连接')
                for serial in items if emulator(serial)!=phone]
        def found(items):
            self._device_emit(status=old if old!='scanning' else 'disconnected',scanned=items)
            self.log('扫描到 %d 台可用设备'%len(items))
        return self._device_work('扫描设备',scan,found)

    def reconnect_saved_emulator(self):
        if self._ui_device_closing or self.active or self.device is not None:
            return False
        if self.settings.get('source', 'MuMu 模拟器') != 'MuMu 模拟器':
            return False
        serial = saved_emulator_serial(self.settings)
        if self.settings.get('auto_connect_emulator', True) is not True or not serial:
            return False
        return self.connect(serial, 'MuMu 模拟器', automatic=True)

    def set_auto_connect_emulator(self, enabled):
        if type(enabled) is not bool:
            raise ValueError('自动连接设置需要布尔值')
        previous = self.settings.get('auto_connect_emulator')
        self.settings['auto_connect_emulator'] = enabled
        try:
            self._device_persist()
        except OSError:
            if previous is None:
                self.settings.pop('auto_connect_emulator', None)
            else:
                self.settings['auto_connect_emulator'] = previous
            raise

    def connect(self,serial,source,*,automatic=False,remembered=False):
        from ui.model import DeviceInfo
        phone=self._device_source(source)
        serial=str(serial).strip()
        if not serial:raise ValueError('请先扫描或填写设备序列号')
        if self.active:return self._device_work('连接设备',lambda:None)
        previous_state=self._ui_device_state
        self._device_emit(status='connecting',source=source,message=('正在自动连接 ' if automatic else '正在连接 ')+serial)
        region=self.region
        selected=str(self.settings.get('backend','scrcpy'))
        def connect():
            nonlocal serial
            identity=None
            try:
                self._device_cancelled()
                if phone and local_emulator_serial(serial):
                    raise ValueError('这个地址属于本机模拟器，请选择「MuMu 模拟器」。')
                if not phone:
                    if (automatic or remembered) and (not stable_mumu_endpoint(serial) or serial!=saved_emulator_serial(self.settings)):
                        raise ValueError('保存的 MuMu 端口无效，请重新选择实例。')
                    serial=resolve_mumu_target(self.transport_root,serial)
                    if stable_mumu_endpoint(serial):
                        identity=emulator_installation_id(self.transport_root,serial)
                        expected=self.settings.get('last_emulator_identity')
                        if (automatic or remembered) and expected is not None and identity!=expected:
                            raise ValueError('这个端口上的 MuMu 实例已更换，请核对后手动连接。')
                self._device_cancelled()
            except Exception as exc:
                action='自动连接' if automatic else '连接'
                self._device_emit(status=previous_state.status,source=previous_state.source,
                                  message=f'{action} {serial} 失败 · {exc}')
                raise
            with self._ui_device_lock:
                old=self.device;self.device=self.game=self.vision=None
                self._ui_generation+=1;self._ui_image=None
                self._ui_image_generation=self._ui_image_device=None
                generation=self._ui_generation
            self.emit('frame',None)
            if old is not None:old.close()
            candidate=None
            try:
                vision=self._device_vision(region)
                game=GameControl(self.transport_root,serial,region,mumu=not phone)
                candidate=Device(self.transport_root,serial,phone)
                candidate.open()
                self._device_cancelled()
                if not phone and selected=='minitouch':candidate.auto_minitouch()
                image=candidate.frame()
                foreground,game_region=self._device_foreground(game)
                if selected=='mumu_sdk':
                    try:self._apply_mumu_sdk(candidate,game)
                    except (ValueError,RuntimeError) as exc:
                        self.log('SDK未启用，保留scrcpy：'+str(exc),level='warn')
                self._device_cancelled()
                with self._ui_device_lock:
                    self._device_cancelled()
                    self.device,self.game,self.vision=candidate,game,vision
                return image,foreground,game_region,candidate,generation,identity
            except BaseException as exc:
                if candidate is not None:candidate.close()
                action = '自动连接' if automatic else '连接'
                self._device_emit(status='disconnected',device=None,connected_at=None,
                    game='unknown',game_region=None,message=f'{action} {serial} 失败 · {exc}')
                raise
        def connected(result):
            if self._ui_device_closing or self.device is None:return
            image,foreground,game_region,candidate,generation,identity=result
            if candidate is not self.device or generation!=self._ui_generation:return
            self.source=source
            previous_emulator = saved_emulator_serial(self.settings)
            if not phone:
                previous_emulator = serial if identity else ''
                if identity:
                    self.settings['last_emulator_identity'] = identity
                else:
                    self.settings.pop('last_emulator_identity', None)
                    self.settings.pop('last_emulator_serial', None)
            if previous_emulator:
                self.settings['last_emulator_serial'] = previous_emulator
            self.settings.update(serial=serial,source=source,backend=self.device.touch_backend)
            info=DeviceInfo(serial,'安卓手机' if phone else 'MuMu 模拟器','phone' if phone else 'emulator',
                '%d×%d'%image.size,'已连接')
            scanned=[replace(item,state='已连接' if item.serial==serial else '可连接')
                     for item in self._ui_device_state.scanned]
            if not any(item.serial==serial for item in scanned):scanned.append(info)
            self._device_emit(status='connected',device=info,scanned=scanned,connected_at=time.time(),
                touch=self.device.touch_backend,game=foreground,game_region=game_region,
                region=region,message=self.device.touch_backend_reason)
            self._device_frame(image,device=candidate,generation=generation)
            self._device_persist()
            self.log('%s %s · 触控 %s' % ('已自动连接' if automatic else '已连接', serial, self.device.touch_backend),level='ok')
        return self._device_work('连接设备',connect,connected)

    def disconnect(self):
        if self.active:return self._device_work('断开设备',lambda:None)
        self.cancel_rescue()
        self.set_live(False)
        def close():
            with self._ui_device_lock:
                old=self.device;self.device=self.game=self.vision=None
                self._ui_generation+=1;self._ui_image=None
                self._ui_image_generation=self._ui_image_device=None
            self.emit('frame',None)
            if old is not None:old.close()
        def closed(_):
            self._device_emit(status='disconnected',device=None,connected_at=None,
                game='unknown',game_region=None,message='',
                scanned=[replace(item,state='可连接') for item in self._ui_device_state.scanned])
            self.emit('frame',None)
            self.log('设备已断开')
        return self._device_work('断开设备',close,closed)

    def set_region(self,region):
        if region not in PACKAGES:raise ValueError('区服必须是cn或jp')
        def change():
            vision=self._device_vision(region) if self.device is not None else None
            if self.device is not None and self.device.touch_backend=='mumu_sdk':self.device.disable_minitouch()
            if self.game is not None:self.game.set_region(region)
            return vision
        def changed(vision):
            self.region=region;self.settings['region']=region
            if self.device is not None:
                self.settings['backend']=self.device.touch_backend
                self._device_emit(touch=self.device.touch_backend,message=self.device.touch_backend_reason)
            self.vision=vision
            self._device_emit(region=region,game='unknown',game_region=None)
            self._device_persist()
        return self._device_work('切换目标区服',change,changed)

    def launch_game(self,region):
        if region not in PACKAGES:raise ValueError('区服必须是cn或jp')
        def launch():
            self._device_cancelled()
            # Prepare local recognition before sending an explicit launch.
            # GameControl.switch_region mutates its target before am start;
            # restore that target if the command fails so all owners agree.
            previous_region=self.region
            vision=self._device_vision(region)
            try:
                if self.device.touch_backend=='mumu_sdk':self.device.disable_minitouch()
                self.game.switch_region(region,launch=True)
                self._device_cancelled()
            except BaseException:
                self.game.set_region(previous_region)
                raise
            try:foreground=self._device_foreground(self.game)
            except (OSError,RuntimeError) as exc:
                # A successful launch request can still be cold-starting. A
                # status-query failure does not undo the applied target.
                foreground=('unknown',None)
                self.log('启动请求已发送，暂未确认前台状态：'+str(exc),level='warn')
            return vision,foreground
        def launched(result):
            self.vision,(foreground,actual_region)=result
            self.region=region;self.settings['region']=region
            if self.device is not None:
                self.settings['backend']=self.device.touch_backend
                self._device_emit(touch=self.device.touch_backend,message=self.device.touch_backend_reason)
            self._device_emit(region=region,game=foreground,game_region=actual_region)
            self._device_persist()
            self.log('已发送启动所选区服的请求；前台状态已重新读取')
        return self._device_work('启动所选游戏',launch,launched,True)

    def mumu_sdk_roots(self):
        from mumu_touch_backend import discover_sdk_roots
        return discover_sdk_roots()

    def prepare_mumu_sdk_binding(self,root,index,confirmed=False):
        """Validate an explicit binding without changing memory or disk."""
        if self.active:raise ValueError('请先停止任务')
        if self.device is None or self.device.phone:raise ValueError('请先连接所选MuMu')
        if confirmed is not True:raise ValueError('请核对MuMu多开器实例编号并勾选绑定确认')
        from mumu_touch_backend import verified_sdk
        root=Path(root).expanduser().resolve()
        verified_sdk(root)  # static hash/PE check; never load SDK here
        try:index=int(str(index))
        except (ValueError,TypeError):raise ValueError('实例编号必须为非负整数')
        if index<0:raise ValueError('实例编号必须为非负整数')
        return {'root':str(root),'index':index,
            'serial':self.device.serial,'package':self.game.package,'confirmed':True}

    def configure_mumu_sdk(self,root,index,confirmed=False):
        """Standalone explicit bind; settings form uses one atomic save instead."""
        binding=self.prepare_mumu_sdk_binding(root,index,confirmed)
        previous=copy.deepcopy(self.settings)
        try:self.settings={**self.settings,'mumu_sdk':binding};self._device_persist()
        except Exception:self.settings=previous;raise

    def _apply_mumu_sdk(self,device,game):
        config=self.settings.get('mumu_sdk') or {}
        if (device.phone or config.get('confirmed') is not True or
            config.get('serial')!=device.serial or config.get('package')!=game.package):
            raise ValueError('SDK配置未绑定当前MuMu设备与区服，请重新人工核对实例')
        if game.current_foreground()!=game.package:
            raise ValueError('当前前台并非所选游戏，未启用SDK')
        return device.enable_mumu_sdk(config['root'],config['index'],game.package)

    def apply_touch_backend(self,name):
        if name not in ('scrcpy','minitouch','mumu_sdk'):raise ValueError('未知触控后端')
        if self.device is None:
            if self.active:return self._device_work('选择触控后端',lambda:None)
            self.settings['backend']=name
            self._device_emit(touch=name,message='连接时应用所选触控方式')
            self._device_persist()
            return
        def apply():
            self._device_cancelled()
            if name=='mumu_sdk':self._apply_mumu_sdk(self.device,self.game)
            elif name=='minitouch':self.device.auto_minitouch()
            else:self.device.disable_minitouch()
            return self.device.touch_backend,self.device.touch_backend_reason
        def applied(result):
            actual,reason=result
            self.settings['backend']=actual
            self._device_emit(touch=actual,message=reason)
            self._device_persist()
            self.log('实际触控后端：%s · %s'%(actual,reason),level='ok' if actual==name else 'warn')
        return self._device_work('切换触控后端',apply,applied,True)

    def snapshot(self):
        def capture():
            self._device_cancelled()
            with self._ui_device_lock:device,generation=self.device,self._ui_generation
            return device.frame(),device,generation
        def captured(result):
            image,device,generation=result
            self._device_frame(image,device=device,generation=generation)
        return self._device_work('截取设备画面',capture,captured,True)

    def set_live(self,on):
        if not on:
            self._ui_live=False;self._ui_live_stop.set()
            return
        if (self._ui_live_thread is not None and self._ui_live_thread.is_alive()
                and not self._ui_live_stop.is_set()):
            self._ui_live=True;return
        if self.device is None:
            self.log('请先连接设备。',level='warn');return
        self._ui_live=True
        stop=self._ui_live_stop=threading.Event()
        def preview():
            last=None
            while not stop.wait(.16):
                if self.active or not self._ui_live:continue
                with self._ui_device_lock:
                    device=self.device;generation=self._ui_generation
                if device is None:break
                # Never consume frame_fast/frame_time/_taken. Rendering is also
                # paused while the one exclusive device worker owns the session.
                try:
                    with device._frames:
                        sequence=device._sequence
                        image=device._latest.copy() if device._latest is not None else None
                    key=(generation,sequence)
                    if image is None or key==last:continue
                    if stop.is_set() or self.active or self.device is not device:continue
                    last=key;self._device_frame(image,device=device,generation=generation)
                except (AttributeError,RuntimeError):
                    break  # No existing decoded stream: explicit snapshot remains available.
        self._ui_live_thread=threading.Thread(target=preview,name='ui-shared-preview',daemon=True)
        self._ui_live_thread.start()

    def screen_size(self):
        with self._ui_device_lock:
            if (self._ui_image is not None and self._ui_image_device is self.device
                    and self._ui_image_generation==self._ui_generation):return self._ui_image.size
        return (1280,720)

    def _device_point(self,x,y,size):
        if any(isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value)
               for value in (x,y)) or not(0<=x<=size[0] and 0<=y<=size[1]):
            raise ValueError('点击坐标必须在设备画面内')
        return x/size[0],y/size[1]

    def tap(self,x,y):
        image,owner,generation=self._device_image_ticket()
        size=image.size;point=self._device_point(x,y,size)
        def send():
            self._device_cancelled()
            self._device_check_ticket(owner,generation)
            device=owner
            if device.frame().size!=size:raise ValueError('设备画面尺寸已改变，请重新截图')
            self._device_cancelled()
            try:device.tap(*point)
            finally:device.release()
        return self._device_work('手动点击',send,needs_device=True)

    def drag(self,x1,y1,x2,y2,ms):
        image,owner,generation=self._device_image_ticket()
        size=image.size;start=self._device_point(x1,y1,size);end=self._device_point(x2,y2,size)
        if isinstance(ms,bool) or not isinstance(ms,(int,float)) or not math.isfinite(ms) or not 30<=ms<=5000:
            raise ValueError('拖动时长必须为30到5000毫秒')
        def send():
            self._device_cancelled()
            self._device_check_ticket(owner,generation)
            device=owner
            if device.frame().size!=size:raise ValueError('设备画面尺寸已改变，请重新截图')
            self._device_cancelled()
            steps=max(2,min(400,math.ceil(ms/12)))
            try:
                device.touch('down',0,*start);device.commit()
                for index in range(1,steps+1):
                    if self.cancel_event.wait(ms/1000/steps):raise Cancelled()
                    device.touch('move',0,start[0]+(end[0]-start[0])*index/steps,
                        start[1]+(end[1]-start[1])*index/steps)
                    device.commit()
                device.touch('up',0,*end);device.commit()
            finally:device.release()
        return self._device_work('手动拖动',send,needs_device=True)

    def _device_rect(self,rect,image):
        if not isinstance(rect,(list,tuple)) or len(rect)!=4:raise ValueError('区域应为(x,y,width,height)')
        x,y,w,h=rect
        if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in rect):
            raise ValueError('区域坐标必须为有限数值')
        if not(0<=x<x+w<=image.width and 0<=y<y+h<=image.height):raise ValueError('区域超出设备画面')
        return x/image.width,y/image.height,(x+w)/image.width,(y+h)/image.height

    def record_template(self,kind,name,rect,region):
        if region not in PACKAGES or kind not in ('按钮','歌曲识别区'):raise ValueError('模板类型或区服无效')
        name=str(name).strip()
        if not name:raise ValueError('请填写模板名称')
        image,owner,generation=self._device_image_ticket();box=self._device_rect(rect,image)
        sid=(int(name) if name.isdigit() else int(self.settings.get('song',0))) if kind=='歌曲识别区' else None
        def record():
            self._device_cancelled()
            self._device_check_ticket(owner,generation)
            vision=self.vision if self.vision is not None and self.region==region else self._device_vision(region)
            path=(vision.record_song(image,sid,box) if kind=='歌曲识别区' else vision.record_button(image,name,box))
            metadata={}
            if path.with_suffix('.json').is_file():metadata=json.loads(path.with_suffix('.json').read_text(encoding='utf-8'))
            metadata.update(label=name,original_rect=list(rect),screen_size=list(image.size))
            path.with_suffix('.json').write_text(json.dumps(metadata,ensure_ascii=False,indent=2),encoding='utf-8')
            return path
        def recorded(path):
            self.emit('templates',self._device_templates())
            self.log('已录制%s「%s」%s'%(kind,name,' · #'+str(sid) if kind=='歌曲识别区' else ''),level='ok')
        return self._device_work('录制模板',record,recorded,True)

    def set_content_region(self,rect):
        image,owner,generation=self._device_image_ticket();box=self._device_rect(rect,image)
        def apply():
            self._device_check_ticket(owner,generation)
            self.vision.calibrate_content(box)
        def applied(_):
            regions=dict(self.settings.get('content_regions',{}));regions[self.region]=list(box)
            self.settings['content_regions']=regions
            self._device_persist()
            self.log('识别范围已更新；轨道和手动控制仍按整个设备画面计算。',level='ok')
        return self._device_work('应用画面识别范围',apply,applied,True)

    def reset_content_region(self):
        def reset():self.vision.calibrate_content()
        def reset_done(_):
            regions=dict(self.settings.get('content_regions',{}));regions.pop(self.region,None)
            self.settings['content_regions']=regions
            self._device_persist()
            self.log('识别范围已恢复为全画面')
        return self._device_work('恢复全画面识别',reset,reset_done,True)

    def content_region(self):
        width,height=self.screen_size()
        box=self.vision.content_box if self.vision is not None else (0,0,1,1)
        l,t,r,b=box
        return tuple(round(v) for v in (l*width,t*height,(r-l)*width,(b-t)*height))

    def _device_templates(self):
        from ui.model import Template
        result=[]
        for region in ('cn','jp'):
            for folder,kind in (('buttons','按钮'),('songs','歌曲识别区')):
                for path in sorted((Path(self.output_root)/'模板'/region/folder).glob('*.png')):
                    metadata={}
                    try:metadata=json.loads(path.with_suffix('.json').read_text(encoding='utf-8'))
                    except (OSError,ValueError):pass
                    rect=metadata.get('original_rect',(0,0,0,0))
                    result.append(Template(str(metadata.get('label',path.stem)),kind,region,tuple(rect)))
        return result

    def asset_dirs(self):
        return {'game_data':str(Path(self.data_root).resolve()),
                'user':str((Path(self.output_root)/'素材').resolve())}
