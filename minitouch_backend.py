"""Independent STF-compatible minitouch transport; no root escalation.

Minitouch raw input axes are not screen axes. A confirmed affine calibration
for the current display size and SurfaceOrientation is required before touch.
Unconfirmed/unknown mappings fail closed so Device can retain scrcpy control.
Binary provenance is checked against vendor/minitouch/来源与SHA256.json.
Protocol: https://github.com/DeviceFarmer/minitouch
Prebuilt distribution: https://github.com/MaaXYZ/MaaAgentBinary
"""
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import re
import secrets
import socket
import subprocess
import tempfile
import threading
import time

from device import DeviceError


@dataclass(frozen=True)
class TouchCalibration:
    display_size: tuple
    surface_rotation: int
    # raw_normalized_x=a*x+b*y+c; raw_normalized_y=d*x+e*y+f.
    matrix: tuple
    confirmed: bool = False

    def map(self, x, y):
        if not self.confirmed or len(self.matrix) != 6:
            raise DeviceError('minitouch 需要先确认坐标校准')
        a, b, c, d, e, f = self.matrix
        u, v = a*x+b*y+c, d*x+e*y+f
        if not all(math.isfinite(value) and -1e-8 <= value <= 1+1e-8 for value in (u, v)):
            raise DeviceError('minitouch 校准映射超出设备触摸轴范围')
        return min(1, max(0, u)), min(1, max(0, v))


def surface_rotation(adb):
    result = adb('shell', 'dumpsys', 'input', timeout=3).decode('utf-8', 'replace')
    matches = re.findall(r'SurfaceOrientation:\s*([0-3])', result)
    unique = set(matches)
    if len(unique) != 1:
        raise DeviceError('无法唯一确认设备触摸旋转方向')
    return int(next(iter(unique)))


def verify_binary(binary):
    binary = Path(binary)
    manifest = binary.parent.parent / '来源与SHA256.json'
    if not manifest.is_file():
        raise DeviceError('minitouch 缺少来源哈希清单')
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    records = json.loads(manifest.read_text(encoding='utf-8-sig'))
    if not any(record.get('abi') == binary.parent.name and record.get('sha256') == digest
               and str(record.get('source', '')).startswith('https://github.com/MaaXYZ/MaaAgentBinary/')
               for record in records):
        raise DeviceError('minitouch 来源或哈希不匹配')
    return digest


def derive_calibration(input_dump, capabilities, display_size):
    """Invert AOSP TouchInputMapper for one unambiguous direct touchscreen.

    Only identity affine, zero translation, full-screen internal viewport,
    zero-based raw axes and matched minitouch capabilities are accepted.
    https://android.googlesource.com/platform/frameworks/native/+/refs/heads/android12-release/services/inputflinger/reader/mapper/TouchInputMapper.cpp
    TouchInputMapper::rotateAndScale swaps axes for ORIENTATION_90 and inverts
    raw X; 270 swaps axes and inverts raw Y. Unknown/custom mapping fails closed.
    """
    blocks = input_dump.split('Touch Input Mapper (mode - DIRECT):')[1:]
    matches = []
    for block in blocks:
        block = block.split('\n  Device ')[0]
        x = re.search(r'Raw Touch Axes:\s*X: min=(\d+), max=(\d+)', block)
        y = re.search(r'Raw Touch Axes:.*?\n\s*Y: min=(\d+), max=(\d+)', block, re.S)
        if not x or not y or int(x[1]) != 0 or int(y[1]) != 0:
            continue
        if (int(x[2]), int(y[2])) != (capabilities['max_x'], capabilities['max_y']):
            continue
        if not re.search(r'OrientationAware:\s*true', block):
            continue
        rotation = re.search(r'SurfaceOrientation:\s*([0-3])', block)
        viewport = re.search(r'Viewport INTERNAL: displayId=0,.*?orientation=([0-3]), logicalFrame=\[0, 0, (\d+), (\d+)\], physicalFrame=\[0, 0, (\d+), (\d+)\]', block)
        if not rotation or not viewport or int(rotation[1]) != int(viewport[1]):
            continue
        w, h = map(int, viewport.group(2, 3))
        if (w, h) != tuple(display_size) or viewport.group(2, 3) != viewport.group(4, 5):
            continue
        affine = re.search(r'Affine Transformation:(.*?)Viewport', block, re.S)
        if not affine:
            continue
        expected = {'X scale': 1., 'X ymix': 0., 'X offset': 0.,
                    'Y xmix': 0., 'Y scale': 1., 'Y offset': 0.}
        if any(not re.search(re.escape(key) + r':\s*([-\d.]+)', affine[1]) or
               abs(float(re.search(re.escape(key) + r':\s*([-\d.]+)', affine[1])[1])-value) > 1e-6
               for key, value in expected.items()):
            continue
        factors = re.search(r'Translation and Scaling Factors:(.*)', block, re.S)
        if not factors or any(not re.search(axis + r'Translate:\s*0\.0+\b', factors[1]) for axis in ('X', 'Y')):
            continue
        rotation = int(rotation[1])
        if rotation != capabilities['surface_rotation']:
            continue
        raw_w = re.search(r'RawSurfaceWidth:\s*(\d+)px', block)
        raw_h = re.search(r'RawSurfaceHeight:\s*(\d+)px', block)
        natural = (h, w) if rotation % 2 else (w, h)
        if not raw_w or not raw_h or (int(raw_w[1]), int(raw_h[1])) != natural:
            continue
        scales_ok = True
        for axis, physical, maximum in (('X', natural[0], int(x[2])), ('Y', natural[1], int(y[2]))):
            scale = re.search(axis + r'Scale:\s*([\d.]+)', factors[1])
            if not scale or abs(float(scale[1]) - physical/(maximum+1)) > .0011:
                scales_ok = False
        if not scales_ok:
            continue
        matrices = {0: (1, 0, 0, 0, 1, 0), 1: (0, -1, 1, 1, 0, 0),
                    2: (-1, 0, 1, 0, -1, 1), 3: (0, 1, 0, -1, 0, 1)}
        matrix = matrices[rotation]
        # frame_fast rotates portrait clockwise; undo that view transform first.
        if w < h:
            a,b,c,d,e,f = matrix
            matrix = (-b,a,b+c,-e,d,e+f)
        matches.append(TouchCalibration(tuple(display_size), rotation, matrix, True))
    if len(matches) != 1:
        raise DeviceError('InputReader触摸映射不唯一或不满足可靠自动映射条件')
    return matches[0]


class MinitouchBackend:
    def __init__(self, owner, binary, calibration=None):
        self.owner, self.binary, self.calibration = owner, Path(binary), calibration
        self.socket = None
        self.process = None
        self.log = None
        self.port = None
        self.remote = None
        self.pid = None
        self.capabilities = None
        self.rotation = None
        self._planned, self._active, self._pending = {}, {}, []
        self._rotation_stop = threading.Event()
        self._fault = None

    def open(self):
        verify_binary(self.binary)
        self.rotation = surface_rotation(self.owner._adb)
        token = secrets.token_hex(6)
        self.remote = '/data/local/tmp/bandori-minitouch-' + token
        try:
            self.owner._adb('push', self.binary, self.remote, timeout=15)
            self.owner._adb('shell', 'chmod', '755', self.remote)
            self.port = int(self.owner._adb('forward', 'tcp:0', 'localabstract:bandori-' + token).strip())
            self.log = tempfile.TemporaryFile()
            command = self.owner.adb_command('-s', self.owner.serial,
                                             'shell', self.remote, '-n', 'bandori-' + token)
            self.process = subprocess.Popen(command, stdout=self.log,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            end = time.monotonic() + 5
            while time.monotonic() < end:
                if self.process.poll() is not None:
                    self.log.seek(0)
                    raise DeviceError('minitouch 不可用：' + self.log.read(2048).decode('utf-8', 'replace'))
                candidate = None
                try:
                    candidate = socket.create_connection(('127.0.0.1', self.port), .5)
                    candidate.settimeout(1)
                    candidate.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    header = b''
                    while header.count(b'\n') < 3 and len(header) < 1024:
                        part = candidate.recv(1)
                        if not part:
                            raise OSError('minitouch header EOF')
                        header += part
                    lines = header.decode('ascii').splitlines()
                    if lines[0] != 'v 1':
                        raise DeviceError('不支持的minitouch协议')
                    values = lines[1].split()
                    if len(values) != 5 or values[0] != '^':
                        raise DeviceError('无效minitouch触摸轴描述')
                    contacts, mx, my, pressure = map(int, values[1:])
                    if not (1 <= contacts <= 256 and mx > 0 and my > 0 and pressure >= 0):
                        raise DeviceError('无效minitouch触摸能力：' + repr(values))
                    self.pid = int(lines[2].split()[1])
                    self.capabilities = {'contacts': min(contacts, 10), 'max_x': mx,
                        'max_y': my, 'pressure': pressure, 'surface_rotation': self.rotation,
                        'calibration_required': not bool(self.calibration and self.calibration.confirmed)}
                    self.socket = candidate
                    return self
                except OSError:
                    if candidate is not None:
                        candidate.close()
                    time.sleep(.05)
            raise DeviceError('minitouch 连接超时；保留scrcpy控制')
        except Exception:
            self.close()
            raise

    def validate_mapping(self, display_size):
        if self._fault:
            raise DeviceError(self._fault)
        calibration = self.calibration
        if calibration is None or not calibration.confirmed:
            raise DeviceError('触摸轴方向未经校准，保留scrcpy控制')
        if tuple(calibration.display_size) != tuple(display_size) or calibration.surface_rotation != self.rotation:
            raise DeviceError('分辨率或旋转已变化，minitouch校准失效')
        for point in ((0, 0), (0, 1), (1, 0), (1, 1)):
            calibration.map(*point)

    def start_rotation_guard(self):
        stop = self._rotation_stop = threading.Event()
        def watch():
            while not stop.wait(.75):
                try:
                    current = surface_rotation(self.owner._adb)
                    if current != self.rotation:
                        self._fault = '设备旋转改变，minitouch校准已失效；停止演出'
                        return
                except Exception:
                    self._fault = '无法继续确认设备旋转；停止minitouch演出'
                    return
        threading.Thread(target=watch, name='minitouch-rotation', daemon=True).start()

    def touch(self, action, finger, x, y):
        self.validate_mapping(self.owner._size)
        if self.socket is None:
            raise DeviceError('minitouch 尚未连接')
        if not 0 <= finger < self.capabilities['contacts']:
            raise DeviceError('手指超过minitouch设备能力')
        if (action == 0) == (finger in self._planned):
            raise DeviceError('minitouch手指按下/抬起状态不匹配')
        # Caller coordinates already refer to the landscape frame. Calibration
        # maps that exact view to raw axes; no additional guessed rotation.
        u, v = self.calibration.map(x, y)
        if action == 1:
            command = 'u %d\n' % finger
            self._planned.pop(finger)
        else:
            command = '%s %d %d %d %d\n' % ('d' if action == 0 else 'm', finger,
                round(u*self.capabilities['max_x']), round(v*self.capabilities['max_y']),
                min(50, self.capabilities['pressure']))
            self._planned[finger] = (u, v)
        if len(self._pending) >= 4096:
            raise DeviceError('minitouch待提交触摸超过上限')
        self._pending.append((finger, command))

    def commit(self):
        self.validate_mapping(self.owner._size)
        if not self._pending:
            return
        commands, touched = [], set()
        for finger, command in self._pending:
            if finger in touched:
                commands.append('c\n')
                touched.clear()
            commands.append(command)
            touched.add(finger)
        commands.append('c\n')
        try:
            self.socket.sendall(''.join(commands).encode('ascii'))
        except OSError as exc:
            self._active = dict(self._planned)
            self.release()
            raise DeviceError('minitouch 传输中断，请停止演出') from exc
        self._active = dict(self._planned)
        self._pending.clear()

    def release(self):
        self._pending.clear()
        if self.socket is not None and self._active:
            try:
                self.socket.sendall(b'r\n')
            except OSError:
                pass
        self._active.clear()
        self._planned.clear()

    def close(self):
        self._rotation_stop.set()
        self.release()
        if self.socket is not None:
            self.socket.close()
            self.socket = None
        if self.pid is not None and self.remote:
            try:
                cmdline = self.owner._adb('exec-out', 'cat', '/proc/%d/cmdline' % self.pid, timeout=2)
                if self.remote.encode() in cmdline.split(b'\0'):
                    self.owner._adb('shell', 'kill', str(self.pid), timeout=2)
            except DeviceError:
                pass
            self.pid = None
        if self.process is not None:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
            self.process = None
        if self.log is not None:
            self.log.close()
            self.log = None
        for args in ([('forward', '--remove', 'tcp:%d' % self.port)] if self.port else []):
            try:
                self.owner._adb(*args, timeout=2)
            except DeviceError:
                pass
        self.port = None
        if self.remote:
            try:
                self.owner._adb('shell', 'rm', '-f', self.remote, timeout=2)
            except DeviceError:
                pass
            self.remote = None
