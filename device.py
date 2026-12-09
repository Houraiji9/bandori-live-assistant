"""Independent Android transport (Python 3.9+, Pillow).

Uses only official adb and scrcpy-server-v3.3.1 from data_root (or its
_internal directory). No original application modules are imported. Both MuMu
and USB phones use scrcpy's persistent, rootless multitouch control protocol;
phone is retained as a caller hint, not a switch to slower single-touch input.

frame() captures a fresh PNG through adb, returns RGB, and rotates portrait
screens clockwise. All coordinates refer to that returned landscape view.
If optional PyAV is installed, open() also starts a low-latency H.264 stream;
frame_fast() waits for a newly decoded frame rather than polling PNG images.
Call frame() after an orientation change before submitting further touches.
Touch events are queued until commit(); up to 10 pointers, numbered 0..9.
close() drops queued events and releases submitted fingers before disconnect.
Screenshot throughput depends on PNG encoding/USB/adb, not a 60 FPS guarantee.
Protocol reference: https://github.com/Genymobile/scrcpy/tree/v3.3.1/server/src/main/java/com/genymobile/scrcpy/control
"""
from __future__ import annotations

import io
import importlib.util
import hashlib
import json
import math
import os
import re
from pathlib import Path
import secrets
import socket
import struct
import subprocess
import threading
import time
from typing import Dict, List, Tuple

from PIL import Image


class DeviceError(RuntimeError):
    pass


def _run(command, timeout=8):
    from adb_lifecycle import session
    try:
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as process:
            try:
                output, errors = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                process.kill()
                _, errors = process.communicate()
                session.observe(command[0], process.pid, errors)
                raise
            session.observe(command[0], process.pid, errors)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DeviceError(str(exc)) from exc
    if process.returncode:
        raise DeviceError(errors.decode('utf-8', 'replace').strip()
                          or 'adb command failed')
    return output


def adb_command(executable, *arguments, mumu=False):
    if mumu:
        from adb_lifecycle import private
        try:
            return private.command(executable, *arguments)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
            raise DeviceError(str(exc)) from exc
    return [executable, *arguments]


def _assets(data_root):
    root = Path(data_root)
    roots = (root, root / '_internal')
    adb = next((r / 'adb' / 'adb.exe' for r in roots
                if (r / 'adb' / 'adb.exe').is_file()), None)
    if adb is None:
        adb = next((r / 'adb' for r in roots if (r / 'adb').is_file()), None)
    server = next((r / 'scrcpy-server-v3.3.1' for r in roots
                   if (r / 'scrcpy-server-v3.3.1').is_file()), None)
    if adb is None:
        raise DeviceError('找不到官方 adb：请选择包含 adb/adb.exe 的资源目录')
    _verify_vendor(root)
    return str(adb), server


def _verify_vendor(root):
    """Standard product vendor tools are verified before every adb launch.

    Legacy external resource roots retain the API for compatibility/offline
    fixtures, and are explicitly marked unverified by resource_verification.
    """
    root = Path(root)
    manifest = root / '来源与SHA256.json'
    is_product = root.resolve() == (Path(__file__).resolve().parent / 'vendor')
    if not manifest.is_file():
        if is_product or root.name.lower() == 'vendor':
            raise DeviceError('官方工具来源清单缺失；拒绝运行vendor工具')
        return False
    try:
        records = json.loads(manifest.read_text(encoding='utf-8-sig'))['files']
        records = {key.replace('\\', '/'): value.lower() for key, value in records.items()}
        for relative in ('adb/adb.exe', 'adb/AdbWinApi.dll', 'adb/AdbWinUsbApi.dll',
                         'scrcpy-server-v3.3.1'):
            expected = records.get(relative)
            if not isinstance(expected, str) or len(expected) != 64:
                raise DeviceError('官方工具来源清单不完整')
            with (root / relative).open('rb') as source:
                digest = hashlib.sha256()
                for block in iter(lambda: source.read(1024*1024), b''):
                    digest.update(block)
            if digest.hexdigest() != expected:
                raise DeviceError('官方工具校验失败：' + relative)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise DeviceError('官方工具清单或文件无效；拒绝运行') from exc
    return True


def _scrcpy_failure(raw):
    """Map diagnostic logs to fixed public messages, never expose log text."""
    value = raw.lower()
    if 'permission' in value or 'securityexception' in value:
        reason = 'Android调试或控制权限不足'
    elif 'version' in value and ('match' in value or 'unsupported' in value):
        reason = 'scrcpy版本不匹配'
    elif 'encoder' in value or 'codec' in value:
        reason = '设备视频编码不可用'
    else:
        reason = '控制服务未就绪，请检查设备连接'
    return 'scrcpy控制连接失败：' + reason


def _mumu_ports(port=None):
    """Only known adb ports owned by a running MuMu process, never a LAN scan."""
    if os.name != 'nt':
        return []
    if port is not None and (type(port) is not int or not 1 <= port <= 65535):
        return []
    ports = ('-LocalPort %d' % port) if port is not None else ''
    match = '$true' if port is not None else '($_.LocalPort -eq 7555 -or ($_.LocalPort -ge 16384 -and $_.LocalPort -le 17408 -and ($_.LocalPort-16384)%32 -eq 0))'
    script = r"""
$owners = @(Get-Process -ErrorAction SilentlyContinue | Where-Object {
    $_.ProcessName -match '^(MuMu|Nemu|MuMuVMM)'
} | Select-Object -ExpandProperty Id)
if ($owners.Count -gt 0) {
    @(Get-NetTCPConnection -State Listen PORT_OPTION -ErrorAction SilentlyContinue |
      Where-Object { $_.OwningProcess -in $owners -and
        $_.LocalAddress -in @('127.0.0.1','0.0.0.0','::','::1') -and
        PORT_MATCH } |
      Select-Object -ExpandProperty LocalPort -Unique) | ConvertTo-Json -Compress
}
""".replace('PORT_OPTION', ports).replace('PORT_MATCH', match)
    try:
        raw = _run(['powershell.exe', '-NoProfile', '-NonInteractive',
                    '-Command', script], timeout=8).decode('utf-8-sig').strip()
        value = json.loads(raw) if raw else []
        return [int(x) for x in (value if isinstance(value, list) else [value])]
    except (DeviceError, ValueError, TypeError):
        return []


def local_emulator_serial(serial, tcp_only=False):
    if not isinstance(serial, str):
        return False
    match = re.fullmatch(r'(?:127\.0\.0\.1|localhost):([0-9]{1,5})', serial)
    if match is None and not tcp_only:
        match = re.fullmatch(r'emulator-([0-9]{1,5})', serial)
    return match is not None and 0 < int(match.group(1)) <= 65535


def stable_mumu_endpoint(serial):
    if not local_emulator_serial(serial, tcp_only=True):
        return False
    port=int(serial.rsplit(':',1)[1])
    return port==7555 or 16384<=port<=17408 and (port-16384)%32==0


def emulator_installation_id(data_root, serial):
    """Read the guest identity before starting a control connection."""
    adb,_=_assets(data_root)
    mumu = local_emulator_serial(serial, tcp_only=True)
    _run(adb_command(adb, 'connect', serial, mumu=mumu), timeout=4)
    value = _run(adb_command(adb, '-s', serial, 'shell', 'settings', 'get', 'secure',
                             'android_id', mumu=mumu), timeout=5).strip().lower()
    if not re.fullmatch(rb'[0-9a-f]{16}',value) or value in (b'0000000000000000',b'9774d56d682e549c'):
        raise DeviceError('无法读取可靠的模拟器标识，请检查当前实例的 ADB 调试。')
    return hashlib.sha256(value).hexdigest()


def saved_emulator_serial(settings):
    serial = settings.get('last_emulator_serial')
    if not serial and settings.get('source', 'MuMu 模拟器') == 'MuMu 模拟器':
        serial = settings.get('serial')
    return serial if stable_mumu_endpoint(serial) else ''


def resolve_mumu_target(data_root, serial):
    """Validate the port owner and convert a manually chosen adb alias once."""
    if local_emulator_serial(serial, tcp_only=True):
        port = int(serial.rsplit(':',1)[1])
        if port in _mumu_ports(port):
            return serial
        raise DeviceError('此地址没有正在监听的 MuMu 实例，请打开对应模拟器后重试。')
    if not local_emulator_serial(serial):
        raise DeviceError('请选择 MuMu 的本机端口。USB 或网络手机请切换到「安卓手机」。')
    # A numbered adb alias can change across boots. For an explicit manual
    # connection only, compare the live guest boot ID to MuMu-owned endpoints.
    from adb_lifecycle import shared_alias_boot_id
    adb, _ = _assets(data_root)
    def boot_id(target, mumu=False):
        try:
            value = NotImplemented if mumu else shared_alias_boot_id(adb, target)
            if value is NotImplemented:
                command = adb_command(adb, '-s', target, 'shell', 'cat',
                                      '/proc/sys/kernel/random/boot_id', mumu=mumu)
                value = _run(command, timeout=3)
        except DeviceError:
            return None
        value = value.strip().lower()
        return value if re.fullmatch(rb'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',value) else None
    guest = boot_id(serial)
    matches = [ep for ep in Device.scan(data_root,source='mumu') if guest and boot_id(ep, mumu=True)==guest]
    # 7555 can be a compatibility alias for the same dedicated instance port.
    dedicated = [ep for ep in matches if ep!='127.0.0.1:7555']
    targets = dedicated or matches
    if len(targets)==1:
        return targets[0]
    raise DeviceError('无法唯一确认这个序列号对应的 MuMu，请扫描后选择具体的 127.0.0.1 端口。')


class Device:
    @staticmethod
    def scan(data_root, source=None) -> List[str]:
        """List authorized adb devices; auto-connect local MuMu adb listeners.

        Does not capture, inject input, start apps, or change device settings.
        USB authorization must be granted by the user on the phone itself.
        """
        adb, _ = _assets(data_root)
        def listed(mumu=False):
            raw = _run(adb_command(adb, 'devices', mumu=mumu), timeout=8).decode('utf-8', 'replace')
            return list(dict.fromkeys(line.split()[0] for line in raw.splitlines()
                                      if len(line.split()) >= 2 and line.split()[1] == 'device'))

        if source == 'phone':
            return [serial for serial in listed() if not local_emulator_serial(serial)]
        endpoints = ['127.0.0.1:%d' % port for port in _mumu_ports()]
        for endpoint in endpoints:
            try:
                _run(adb_command(adb, 'connect', endpoint, mumu=True), timeout=2)
            except DeviceError:
                pass
        owned = [serial for serial in listed(mumu=True) if serial in endpoints] if endpoints else []
        return owned if source == 'mumu' else list(dict.fromkeys(listed() + owned))

    def __init__(self, data_root, serial, phone=False):
        self.data_root = Path(data_root)
        self.adb, self.server = _assets(data_root)
        self.resource_verification = ('verified-vendor' if (self.data_root / '来源与SHA256.json').is_file()
                                      else 'unverified-compatibility-or-test-resource')
        if not serial or '\x00' in str(serial):
            raise ValueError('必须选择一个设备序列号')
        self.serial = str(serial)
        self.phone = bool(phone)
        self._lock = threading.RLock()
        self._sock = None
        self._process = None
        self._port = None
        self._remote = None
        self._log = None
        self._size = None
        self._active = {}  # submitted state, finger -> normalized view coords
        self._pending = []
        self._planned = {}
        self._video = None
        self._video_thread = None
        self._video_stop = threading.Event()
        self._frames = threading.Condition()
        self._latest = None
        self._latest_decoded = None
        self._sequence = 0
        self._taken = 0
        self._video_error = None
        self.frame_time = None  # host perf_counter/QPC decode/capture completion
        self._av = None
        self._latest_diagnostics = {}
        self._guard_stop = threading.Event()
        self._guard_ready = threading.Event()
        self._guard_lock = threading.Lock()
        self._guard_state = {}
        self._guard_thread = None
        self._minitouch = None
        self._mumu_sdk = None
        self.touch_backend = 'scrcpy'
        self.touch_backend_reason = '默认兼容控制；minitouch需确认触摸轴校准'

    def _adb(self, *args, timeout=8):
        _verify_vendor(self.data_root)
        return _run(self.adb_command('-s', self.serial, *map(str, args)), timeout)

    def adb_command(self, *arguments):
        return adb_command(self.adb, *arguments,
                           mumu=not self.phone and local_emulator_serial(self.serial, tcp_only=True))

    def open(self):
        with self._lock:
            if self._sock is not None:
                return self
            if self.server is None:
                raise DeviceError('资源目录中缺少 scrcpy-server-v3.3.1')
            try:
                # adb forgets TCP transports across restarts. Register only the
                # saved local instance, even when several MuMu instances run.
                if not self.phone and local_emulator_serial(self.serial, tcp_only=True):
                    _verify_vendor(self.data_root)
                    _run(self.adb_command('connect', self.serial), timeout=4)
                if self._adb('get-state').strip() != b'device':
                    raise DeviceError('设备未就绪；请检查 USB 调试与授权')
                self._capture()  # establishes real current display dimensions
                scid = '%08x' % secrets.randbits(31)
                self._remote = '/data/local/tmp/bandori-%s.jar' % scid
                self._adb('push', self.server, self._remote, timeout=20)
                self._port = int(self._adb('forward', 'tcp:0',
                                          'localabstract:scrcpy_' + scid).strip())
                if importlib.util.find_spec('av') is not None:
                    import av
                    self._av = av
                command = self.adb_command('-s', self.serial, 'shell',
                           'CLASSPATH=' + self._remote, 'app_process', '/',
                           'com.genymobile.scrcpy.Server', '3.3.1',
                           'scid=' + scid, 'video=' + ('true' if self._av else 'false'),
                           'audio=false', 'video_codec=h264', 'max_fps=60',
                           'video_bit_rate=12000000',
                           'control=true', 'tunnel_forward=true',
                           'send_device_meta=false', 'clipboard_autosync=false',
                           'power_on=false', 'cleanup=false')
                # A real file avoids pipe backpressure; bounded session logs are
                # deleted automatically when this session is closed.
                import tempfile
                self._log = tempfile.TemporaryFile()
                _verify_vendor(self.data_root)
                self._process = subprocess.Popen(command, stdout=self._log,
                    stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    if self._process.poll() is not None:
                        break
                    candidate = None
                    try:
                        candidate = socket.create_connection(('127.0.0.1', self._port), 0.5)
                        candidate.settimeout(0.5)
                        if candidate.recv(1) != b'\x00':
                            raise OSError('scrcpy handshake failed')
                        candidate.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                        candidate.settimeout(2)
                        if self._av is not None:
                            self._video = candidate
                            self._sock = socket.create_connection(('127.0.0.1', self._port), 2)
                            self._sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                            self._sock.settimeout(2)
                            self._video_stop = threading.Event()
                            self._video_error = None
                            self._video_thread = threading.Thread(
                                target=self._read_video,
                                args=(self._video, self._video_stop),
                                name='bandori-video', daemon=True)
                            self._video_thread.start()
                        else:
                            self._sock = candidate
                        return self
                    except OSError:
                        if candidate is not None:
                            candidate.close()
                        time.sleep(0.05)
                self._log.seek(0)
                detail = self._log.read(8192).decode('utf-8', 'replace')
                raise DeviceError(_scrcpy_failure(detail))
            except Exception:
                self.close()
                raise

    def _capture(self):
        raw = self._adb('exec-out', 'screencap', '-p', timeout=6)
        try:
            with Image.open(io.BytesIO(raw)) as source:
                picture = source.convert('RGB')
        except Exception as exc:
            raise DeviceError('无法解码设备截图') from exc
        with self._lock:
            size = picture.size
            if self._size is not None and size != self._size:
                self._release()
            self._size = size
        if picture.width < picture.height:
            # ROTATE_270 is clockwise; inverse coordinates are handled below.
            picture = picture.transpose(Image.ROTATE_270)
        self.frame_time = time.perf_counter()
        return picture

    def frame(self) -> Image.Image:
        with self._lock:
            self._require_open()
        return self._capture()

    @staticmethod
    def _read_exact(connection, count):
        result = bytearray()
        while len(result) < count:
            try:
                part = connection.recv(count - len(result))
            except socket.timeout:
                continue  # Preserve partially received header/payload bytes.
            if not part:
                raise DeviceError('scrcpy 视频流已断开')
            result.extend(part)
        return bytes(result)

    def _read_video(self, connection=None, stop=None):
        connection = connection if connection is not None else self._video
        stop = stop if stop is not None else self._video_stop
        try:
            codec_id, width, height = struct.unpack('>III', self._read_exact(connection, 12))
            if codec_id != 0x68323634:  # ASCII h264
                raise DeviceError('不支持的 scrcpy 视频编码')
            codec = self._av.CodecContext.create('h264', 'r')
            codec.thread_count = 1
            codec.options = {'flags': '+low_delay'}
            configuration = b''
            while not stop.is_set():
                try:
                    header = self._read_exact(connection, 12)
                except socket.timeout:
                    # No moving screen may legitimately produce no new packets.
                    continue
                flags_pts, size = struct.unpack('>QI', header)
                if not 0 < size <= 32 * 1024 * 1024:
                    raise DeviceError('无效视频数据长度')
                payload = self._read_exact(connection, size)
                received = time.perf_counter()
                if flags_pts & (1 << 63):
                    configuration = payload
                    continue
                # scrcpy already sends complete MediaCodec access units. Its
                # official client uses avcodec_send_packet, not an H264 parser
                # which waits for the next access unit and adds one frame.
                packet = self._av.Packet(configuration + payload)
                configuration = b''
                packet.pts = flags_pts & ((1 << 62) - 1)
                packet.dts = packet.pts
                from fractions import Fraction
                packet.time_base = Fraction(1, 1000000)
                for frame in codec.decode(packet):
                        picture = frame.to_image().convert('RGB')
                        stamp = time.perf_counter()
                        # Control-only receives raw physical coordinates, while
                        # video mode maps coordinates against video dimensions.
                        with self._lock:
                            if stop.is_set():
                                return
                            if self._size is not None and picture.size != self._size:
                                self._release()
                            self._size = picture.size
                        if picture.width < picture.height:
                            picture = picture.transpose(Image.ROTATE_270)
                        with self._frames:
                            self._latest = picture
                            self._latest_decoded = frame
                            self._sequence += 1
                            self._latest_time = stamp
                            self._latest_diagnostics = {
                                'decoder': 'direct-av.Packet',
                                'device_pts_us': packet.pts,
                                'packet_received': received,
                                'decoded': stamp,
                                'decode_convert_ms': (stamp - received) * 1000,
                                'end_to_end_latency_ms': None,
                            }
                            self._frames.notify_all()
        except Exception as exc:
            if not stop.is_set():
                with self._frames:
                    self._video_error = str(exc)
                    self._frames.notify_all()

    def latest_video_sample(self):
        """Read the published immutable image without advancing any frame consumer."""
        with self._frames:
            if self._latest is not None:
                return self._latest_time, self._latest
        return None

    def frame_fast(self, timeout=2.0) -> Image.Image:
        """Wait for a fresh latest frame, bounded by timeout (seconds).

        Requires optional PyAV; without PyAV uses a fresh adb PNG. With PyAV,
        timeout/disconnection raises DeviceError instead of returning stale data.
        frame_time is host perf_counter/QPC completion, not Android sensor time.
        """
        with self._lock:
            self._require_open()
            streaming = self._av is not None
        if not streaming:
            result = self.frame()
            self.frame_time = time.perf_counter()
            return result
        return self._next_video_frame(timeout, raw=False)

    def public_opening_plane(self, timeout=2.0):
        from public_opening import decoded_plane
        with self._lock:
            self._require_open()
            if self._av is None:
                raise DeviceError('国服公开协力首拍需要 H.264 解码画面')
        return decoded_plane(self._next_video_frame(timeout, raw=True))

    def check_public_opening_stream(self):
        # Verify this connection before the first room action.
        plane = self.public_opening_plane()
        if plane.shape[0] < 14 or plane.shape[1] < 50:
            raise DeviceError('国服公开协力的视频尺寸不足以检测首拍')

    def _next_video_frame(self, timeout, *, raw):
        deadline = time.perf_counter() + timeout
        with self._frames:
            while self._sequence <= self._taken:
                if self._video_error:
                    raise DeviceError('视频帧读取失败：' + self._video_error)
                if self._video_stop.is_set():
                    raise DeviceError('设备已经关闭')
                remaining = deadline - time.perf_counter()
                if remaining <= 0:
                    raise DeviceError('等待新视频帧超时')
                self._frames.wait(remaining)
            self._taken = self._sequence
            self.frame_time = self._latest_time
            return self._latest_decoded if raw else self._latest.copy()

    def frame_stats(self):
        """Host receive/decode diagnostics; PTS is not synchronized to host."""
        with self._frames:
            result = dict(self._latest_diagnostics)
            result['sequence'] = self._sequence
            result['frame_age_ms'] = ((time.perf_counter() - self._latest_time) * 1000
                                      if self._latest is not None else None)
            return result

    def start_foreground_guard(self, expected_package, stop_event=None, interval=0.75):
        """Start a background-only adb check; never query adb in touch/commit.

        Await wait_foreground_guard() before starting a song. On focus loss or
        query failure, stop_event is set; caller stops playback and releases
        touches. No app is launched or restarted. foreground_ok() reads cache.
        """
        if not isinstance(expected_package, str) or not expected_package or not all(
                c.isalnum() or c in '._' for c in expected_package):
            raise ValueError('无效前台包名')
        if not 0.5 <= interval <= 1.0:
            raise ValueError('前台检测间隔必须是0.5到1秒')
        self.stop_foreground_guard()
        from game_control import GameControl
        game = GameControl(self.data_root, self.serial)
        # Keep these subprocess calls off the timing thread and bound failures.
        game._adb = lambda *args, **kwargs: self._adb(*args, timeout=2).decode('utf-8', 'replace')
        stop = self._guard_stop = threading.Event()
        self._guard_ready = threading.Event()
        with self._guard_lock:
            self._guard_state = {'expected': expected_package, 'checked': None,
                                 'foreground': None, 'ok': False, 'error': None}
        def check():
            while not stop.is_set():
                started = time.monotonic()
                error = None
                try:
                    foreground = game.current_foreground()
                except Exception as exc:
                    foreground, error = None, str(exc)
                if stop.is_set():
                    return
                ok = foreground == expected_package and error is None
                with self._guard_lock:
                    self._guard_state.update(checked=time.monotonic(),
                        foreground=foreground, ok=ok, error=error)
                self._guard_ready.set()
                if not ok:
                    if stop_event is not None:
                        stop_event.set()
                    return  # loss is latched until explicitly rearmed
                stop.wait(max(0, interval - (time.monotonic() - started)))
        self._guard_thread = threading.Thread(target=check,
            name='bandori-foreground', daemon=True)
        self._guard_thread.start()

    def foreground_status(self):
        with self._guard_lock:
            result = dict(self._guard_state)
        checked = result.get('checked')
        result['age'] = time.monotonic() - checked if checked is not None else None
        return result

    def foreground_ok(self, max_age=3.0):
        state = self.foreground_status()
        return bool(not self._guard_stop.is_set() and state.get('ok') and
                    state['age'] is not None and state['age'] <= max_age)

    def wait_foreground_guard(self, timeout=4.0):
        return self._guard_ready.wait(timeout) and self.foreground_ok()

    def stop_foreground_guard(self):
        self._guard_stop.set()
        self._guard_ready.set()

    def _require_open(self):
        if self._sock is None:
            raise DeviceError('设备尚未打开，或连接已经关闭')

    def _minitouch_binary(self):
        abi = self._adb('shell', 'getprop', 'ro.product.cpu.abi').decode('ascii').strip()
        if abi not in ('x86', 'x86_64', 'arm64-v8a', 'armeabi-v7a'):
            raise DeviceError('不支持的minitouch架构')
        return self.data_root / 'minitouch' / abi / 'minitouch'

    def probe_minitouch(self):
        """Read-only binary/capability handshake. Never sends a touch/reset."""
        from minitouch_backend import MinitouchBackend
        candidate = MinitouchBackend(self, self._minitouch_binary())
        try:
            candidate.open()
            return dict(candidate.capabilities)
        finally:
            candidate.close()

    def enable_minitouch(self, calibration=None):
        """Use a confirmed raw-axis calibration, otherwise retain scrcpy.

        Call between songs. Phones retain rootless scrcpy. Video capture is
        unaffected. Read touch_backend/reason to show the actual selection.
        """
        with self._lock:
            self._require_open()
            self.disable_minitouch()
            if self.phone:
                self.touch_backend_reason = '手机使用scrcpy控制'
                return False
            if calibration is None or not calibration.confirmed:
                self.touch_backend_reason = 'minitouch轴映射未确认；使用scrcpy'
                return False
            from minitouch_backend import MinitouchBackend
            candidate = None
            try:
                candidate = MinitouchBackend(self, self._minitouch_binary(), calibration)
                candidate.open()
                candidate.validate_mapping(self._size)
            except (DeviceError, OSError, ValueError) as exc:
                if candidate is not None:
                    candidate.close()
                self.touch_backend_reason = 'minitouch不可用；使用scrcpy：' + str(exc)
                return False
            self._minitouch = candidate
            candidate.start_rotation_guard()
            self.touch_backend = 'minitouch'
            self.touch_backend_reason = 'MaaAgentBinary公开minitouch；当前旋转/分辨率校准已确认'
            return True

    def auto_minitouch(self):
        """Explicit UI choice only: derive strict AOSP mapping, send no touches.

        Returns False and keeps scrcpy on unknown axes, permissions, provenance,
        multiple screens or unsupported affine mappings. Never called by open.
        Derived mapping is source-based, not a completed gameplay acceptance.
        """
        with self._lock:
            self._require_open()
            self.disable_minitouch()
            if self.phone:
                self.touch_backend_reason = '手机保持scrcpy控制'
                return False
            from minitouch_backend import MinitouchBackend, derive_calibration
            candidate = None
            try:
                candidate = MinitouchBackend(self, self._minitouch_binary())
                candidate.open()
                dump = self._adb('shell', 'dumpsys', 'input', timeout=3).decode('utf-8', 'replace')
                candidate.calibration = derive_calibration(dump, candidate.capabilities, self._size)
                candidate.validate_mapping(self._size)
                candidate.start_rotation_guard()
                self._minitouch = candidate
                self.touch_backend = 'minitouch'
                self.touch_backend_reason = ('公开MaaAgentBinary；依据InputReader/AOSP推导映射%s，'
                    '尚待实际排练验收' % (candidate.calibration.matrix,))
                return True
            except (DeviceError, OSError, ValueError) as exc:
                if candidate is not None:
                    candidate.close()
                self.touch_backend_reason = '自动minitouch不可用；保留scrcpy：' + str(exc)
                return False

    def enable_mumu_sdk(self, install_root, instance_index, package):
        """Explicit opt-in only; no screenshot/touch on setup, video stays scrcpy.

        instance_index/package must be selected by caller. No atomic native
        commit exists. Re-enable after app restart or display changes.
        """
        with self._lock:
            self._require_open()
            if self.phone:
                self.touch_backend_reason='手机不使用MuMu SDK';return False
            if (self._size is None or self._latest is None or tuple(self._latest.size)!=tuple(self._size)
                or time.perf_counter()-getattr(self,'_latest_time',0)>1):
                raise DeviceError('启用SDK前需要当前连接已解码的真实横屏帧，未发送试点')
            self.disable_minitouch()
            from mumu_touch_backend import MuMuTouchBackend
            candidate=None
            try:
                candidate=MuMuTouchBackend(install_root,instance_index,package,tuple(self._size));candidate.open()
            except (DeviceError,OSError,ValueError,AttributeError) as exc:
                if candidate is not None:candidate.close()
                self.touch_backend_reason='MuMu SDK不可用，保留scrcpy：'+str(exc)
                return False
            self._mumu_sdk=candidate;self.touch_backend='mumu_sdk'
            self.touch_backend_reason='官方SDK独立1至10触点，串行逐调用，无原子commit；光标共存待实测'
            return True

    use_mumu_sdk = enable_mumu_sdk

    def disable_minitouch(self):
        with self._lock:
            if self._release() is False:raise DeviceError('SDK触点尚未确认释放，禁止切换后端续打')
            if self._mumu_sdk is not None:
                if not self._mumu_sdk.close():raise DeviceError('SDK清理未确认，未切换后端')
                self._mumu_sdk=None
            if self._minitouch is not None:
                self._minitouch.close()
                self._minitouch = None
            self.touch_backend = 'scrcpy'

    @staticmethod
    def _coords(x, y):
        x, y = float(x), float(y)
        if not math.isfinite(x) or not math.isfinite(y) or not (0 <= x <= 1 and 0 <= y <= 1):
            raise ValueError('触摸坐标必须是 0 到 1 的有限数值')
        return x, y

    def _packet(self, action, finger, x, y):
        width, height = self._size
        if width < height:
            x, y = y, 1 - x
        return struct.pack('>BBQiiHHHII', 2, action, finger,
            round(x * (width - 1)), round(y * (height - 1)),
            width, height, 0 if action == 1 else 65535, 0, 0)

    def touch(self, action, finger, x, y):
        """Queue 'down'/'move'/'up' (or Android action 0/2/1)."""
        names = {'down': 0, 'd': 0, 'move': 2, 'm': 2, 'up': 1, 'u': 1}
        action = names.get(action, action)
        if action not in (0, 1, 2):
            raise ValueError('未知触摸动作')
        if isinstance(finger, bool) or not isinstance(finger, int) or not 0 <= finger < 10:
            raise ValueError('手指编号必须是 0 到 9 的整数')
        x, y = self._coords(x, y)
        with self._lock:
            self._require_open()
            if action == 0 and finger in self._planned:
                raise ValueError('该手指已经按下')
            if action != 0 and finger not in self._planned:
                raise ValueError('该手指尚未按下')
            if len(self._pending) >= 4096:
                raise DeviceError('待提交触摸过多，请调用 commit')
            if self._mumu_sdk is not None:
                if tuple(self._size)!=self._mumu_sdk.size:
                    self._release();raise DeviceError('SDK逻辑显示尺寸变化，停止本局并重新确认')
                self._mumu_sdk.touch(action,finger,x,y)
            elif self._minitouch is not None:
                self._minitouch.touch(action, finger, x, y)
            self._pending.append((action, finger, x, y))
            if action == 1:
                del self._planned[finger]
            else:
                self._planned[finger] = (x, y)

    def commit(self):
        with self._lock:
            self._require_open()
            if not self._pending:
                return
            if self._mumu_sdk is not None:
                try:self._mumu_sdk.commit()
                except DeviceError:
                    self._release();self.touch_backend_reason='SDK提交失败，本局停止，未自动回退续打';raise
                self._active=dict(self._planned);self._pending=[];return
            if self._minitouch is not None:
                self._minitouch.commit()
                self._active = dict(self._planned)
                self._pending = []
                return
            # Send one combined batch through a persistent TCP connection.
            events = self._pending
            try:
                self._sock.sendall(b''.join(self._packet(*event) for event in events))
            except OSError as exc:
                # Delivery may be partial. Release the union of submitted and
                # planned pointers best-effort, then make the session unusable.
                for _, finger, x, y in events:
                    self._active[finger] = (x, y)
                self.close()
                raise DeviceError('触控连接中断，已停止本次控制') from exc
            self._active = dict(self._planned)
            self._pending = []

    def tap(self, x, y, *, hold_seconds=0):
        with self._lock:
            self._require_open()
            finger = next((i for i in range(10) if i not in self._planned), None)
            if finger is None:
                raise DeviceError('全部十根手指都在使用中')
            self.touch('down', finger, x, y)
            self.commit()
            if hold_seconds:
                time.sleep(hold_seconds)
            self.touch('up', finger, x, y)
            self.commit()

    def tap_lanes(self, lanes, y, *, hold_seconds, cancelled):
        """Issue one manual tap per lane without borrowing a chart's held fingers."""
        points = [self._coords(x, y) for x in lanes]
        until = time.monotonic() + .25
        while points:
            with self._lock:
                if cancelled():
                    return
                self._require_open()
                limit = self._minitouch.capabilities['contacts'] if self._minitouch else 10
                free = [finger for finger in range(limit) if finger not in self._active]
                # The player can be between touch() and commit(). It still owns that batch.
                if free and not self._pending:
                    group = list(zip(free, points))
                    try:
                        for finger, (x, touch_y) in group:
                            self.touch('down', finger, x, touch_y)
                        self.commit()
                        time.sleep(hold_seconds)
                        for finger, (x, touch_y) in group:
                            self.touch('up', finger, x, touch_y)
                        self.commit()
                    except Exception:
                        self._release()
                        raise
                    del points[:len(group)]
                    until = time.monotonic() + .25
                    continue
            if time.monotonic() >= until:
                raise DeviceError('触点仍由演出占用，无法完成本次七轨点击')
            time.sleep(.002)

    def _release(self):
        self._pending = []
        sdk_ok=True
        if self._mumu_sdk is not None:
            sdk_ok=self._mumu_sdk.release()
        elif self._minitouch is not None:
            self._minitouch.release()
        elif self._sock is not None and self._active:
            try:
                self._sock.sendall(b''.join(self._packet(1, finger, *xy)
                                          for finger, xy in self._active.items()))
            except OSError:
                pass
        self._active.clear()
        self._planned.clear()
        return sdk_ok

    def release(self):
        """Drop queued events and release all submitted fingers; keep connected.

        Safe to call repeatedly, including after close(). Use this at song end
        or an emergency stop so a subsequent song can reuse the same session.
        """
        with self._lock:
            if self._release() is False:raise DeviceError('SDK仍有未确认释放触点，停止并人工检查')

    def close(self):
        self.stop_foreground_guard()
        with self._lock:
            self._release()
            if self._mumu_sdk is not None:
                if not self._mumu_sdk.close():self.touch_backend_reason='SDK关闭时有未确认释放触点，请人工检查'
                self._mumu_sdk=None;self.touch_backend='scrcpy'
            if self._minitouch is not None:
                self._minitouch.close()
                self._minitouch = None
                self.touch_backend = 'scrcpy'
            self._video_stop.set()
            with self._frames:
                self._latest = None
                self._latest_decoded = None
                self._sequence = self._taken = 0
                self._frames.notify_all()
            if self._video is not None:
                try:
                    self._video.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                self._video.close()
                self._video = None
            # Do not join under _lock: decoder may be waiting to publish size.
            # Closing its socket/event makes the daemon exit immediately.
            self._video_thread = None
            if self._sock is not None:
                try:
                    self._sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                self._sock.close()
                self._sock = None
            if self._process is not None:
                try:
                    self._process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    self._process.terminate()
                    try:
                        self._process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        self._process.kill()
                        self._process.wait(timeout=2)
                self._process = None
            if self._log is not None:
                self._log.close()
                self._log = None
            if self._port is not None:
                try:
                    self._adb('forward', '--remove', 'tcp:%d' % self._port, timeout=2)
                except DeviceError:
                    pass
                self._port = None
            if self._remote is not None:
                try:
                    self._adb('shell', 'rm', '-f', self._remote, timeout=2)
                except DeviceError:
                    pass
                self._remote = None
            self._size = None

    def __enter__(self):
        return self.open()

    def __exit__(self, *args):
        self.close()
