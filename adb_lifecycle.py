"""Manage the app's MuMu ADB and protect shared Windows ADB services."""
import atexit
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import socket
import subprocess
import threading
import time


_SERVER_OVERRIDES = ('ADB_SERVER_SOCKET', 'ANDROID_ADB_SERVER_PORT',
                     'ANDROID_ADB_SERVER_ADDRESS')


# Query the listener and its live clients in one TCP table snapshot.
_SNAPSHOT = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$rows=@(Get-NetTCPConnection -LocalPort ([int]$env:BANDORI_QUERY_ADB_PORT) -ErrorAction Stop)
$listen=@($rows | Where-Object { $_.State -eq 'Listen' })
if ($listen.Count -ne 1 -or $listen[0].LocalAddress -ne '127.0.0.1') {exit 1}
$ownerId=$listen[0].OwningProcess
$process=Get-CimInstance Win32_Process -Filter ("ProcessId = "+$ownerId)
if (-not $process.ExecutablePath -or -not $process.CreationDate) {exit 1}
$peers=@($rows | Where-Object {$_.State -eq 'Established' -and $_.OwningProcess -eq $ownerId} |
    ForEach-Object {[int]$_.RemotePort})
@{pid=[int]$ownerId;parent=[int]$process.ParentProcessId;path=$process.ExecutablePath;
  created=$process.CreationDate.ToFileTimeUtc().ToString();peers=$peers} | ConvertTo-Json -Compress
"""


def _snapshot(port):
    shell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    result = subprocess.run(
        [str(shell), '-NoProfile', '-NonInteractive', '-Command', _SNAPSHOT],
        env=dict(os.environ, BANDORI_QUERY_ADB_PORT=str(port)), capture_output=True, timeout=7,
        creationflags=subprocess.CREATE_NO_WINDOW)
    return json.loads(result.stdout.decode('utf-8-sig')) if result.returncode == 0 else None


def _read_exact(connection, count):
    result = bytearray()
    while len(result) < count:
        block = connection.recv(count - len(result))
        if not block:
            raise OSError('ADB closed the connection')
        result.extend(block)
    return bytes(result)


def _devices_empty(port):
    # A direct query cannot start a new daemon while the application is exiting.
    with socket.create_connection(('127.0.0.1', port), timeout=1) as connection:
        connection.sendall(b'000chost:devices')
        return _read_exact(connection, 4) == b'OKAY' and _read_exact(connection, 4) == b'0000'


def shared_alias_boot_id(executable, serial):
    """Read an existing legacy emulator alias without starting/replacing ADB."""
    if (os.name != 'nt' or Path(executable).name.lower() != 'adb.exe' or
            any(os.environ.get(key) for key in _SERVER_OVERRIDES)):
        return NotImplemented
    try:
        with socket.create_connection(('127.0.0.1', 5037), timeout=1) as connection:
            for request in (f'host:transport:{serial}', 'shell:cat /proc/sys/kernel/random/boot_id'):
                data = request.encode('ascii')
                connection.sendall(f'{len(data):04x}'.encode('ascii') + data)
                if _read_exact(connection, 4) != b'OKAY':
                    return b''
            result = bytearray()
            while len(result) < 64:
                block = connection.recv(64 - len(result))
                if not block:
                    break
                result.extend(block)
            return bytes(result)
    except OSError:
        return b''


def _open_kill_job():
    """Keep the foreground server tied to the Windows app's lifetime."""
    class BasicLimits(ctypes.Structure):
        _fields_ = [('process_time', ctypes.c_int64), ('job_time', ctypes.c_int64),
                    ('flags', wintypes.DWORD), ('minimum', ctypes.c_size_t),
                    ('maximum', ctypes.c_size_t), ('active', wintypes.DWORD),
                    ('affinity', ctypes.c_size_t), ('priority', wintypes.DWORD),
                    ('scheduling', wintypes.DWORD)]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [('basic', BasicLimits), ('io_counts', ctypes.c_uint64 * 6),
                    ('memory_limits', ctypes.c_size_t * 4)]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int,
                                               wintypes.LPVOID, wintypes.DWORD)
    kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    limits = ExtendedLimits()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
        error = ctypes.WinError(ctypes.get_last_error())
        kernel.CloseHandle(job)
        raise error
    return kernel, job


class PrivateAdb:
    """One app-owned loopback ADB for explicitly selected MuMu transports."""

    def __init__(self):
        self.lock = threading.Lock()
        self.port = None
        self.process = None
        self.job = None

    def command(self, executable, *arguments):
        if (os.name != 'nt' or Path(executable).name.lower() != 'adb.exe' or
                any(os.environ.get(key) for key in _SERVER_OVERRIDES)):
            return [executable, *arguments]
        with self.lock:
            if self.process is None or self.process.poll() is not None:
                self._close()
                self._start(executable)
            # A numeric host prevents the ADB client from auto-starting a
            # daemon if this private server dies before the command connects.
            return [executable, '-H', '127.0.0.1', '-P', str(self.port), *arguments]

    def _start(self, executable):
        with socket.socket() as candidate:
            candidate.bind(('127.0.0.1', 0))
            self.port = candidate.getsockname()[1]
        try:
            self.job = _open_kill_job()
            self.process = subprocess.Popen(
                [str(executable), '-L', f'tcp:{self.port}', 'server', 'nodaemon'],
                env=dict(os.environ, ADB_USB='0', ADB_EMU='0', ADB_MDNS='0',
                         ADB_MDNS_AUTO_CONNECT='0'),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW)
            kernel, job = self.job
            # Popen holds the original Windows process handle even if its PID exits.
            if not kernel.AssignProcessToJobObject(job, int(self.process._handle)):
                raise ctypes.WinError(ctypes.get_last_error())
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and self.process.poll() is None:
                try:
                    with socket.create_connection(('127.0.0.1', self.port), timeout=0.25) as connection:
                        connection.sendall(b'000chost:version')
                        if _read_exact(connection, 4) == b'OKAY':
                            break
                except OSError:
                    time.sleep(0.02)
            else:
                raise OSError('私有 ADB 服务启动超时或已退出')
            # The OS chooses a spare port before ADB binds it. Confirm our child
            # owns the listener before ever routing a client to this port.
            listener = _snapshot(self.port)
            if not listener or listener['pid'] != self.process.pid or self.process.poll() is not None:
                raise OSError('无法确认私有 ADB 服务的监听归属')
        except BaseException:
            self._close()
            raise

    def close(self):
        with self.lock:
            self._close()

    def _close(self):
        if self.job is not None:
            kernel, job = self.job
            kernel.CloseHandle(job)
            self.job = None
        if self.process is not None:
            if self.process.poll() is None:
                self.process.terminate()
            self.process.wait(timeout=3)
            self.process = None
        self.port = None


class OwnedAdb:
    def __init__(self, port=5037):
        self.port = port
        self.owner = None
        self.lock = threading.Lock()

    def observe(self, executable, launcher_pid, stderr):
        if (os.name != 'nt' or b'daemon started successfully' not in stderr or
                Path(executable).name.lower() != 'adb.exe' or
                any(os.environ.get(key) for key in _SERVER_OVERRIDES)):
            return
        try:
            snapshot = _snapshot(self.port)
            if (snapshot and snapshot['parent'] == launcher_pid and
                    Path(snapshot['path']).resolve() == Path(executable).resolve()):
                with self.lock:
                    self.owner = (snapshot['pid'], snapshot['created'], snapshot['path'])
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            pass

    def close_if_idle(self):
        with self.lock:
            if not self.owner:
                return False
            try:
                if not _devices_empty(self.port):
                    return False
                # The final command uses this already connected socket. If the
                # daemon is replaced it cannot reach its successor on the same port.
                with socket.create_connection(('127.0.0.1', self.port), timeout=1) as connection:
                    snapshot = _snapshot(self.port)
                    if (not snapshot or self.owner != (snapshot['pid'], snapshot['created'], snapshot['path'])
                            or snapshot['peers'] != [connection.getsockname()[1]]):
                        return False
                    connection.sendall(b'0009host:kill')
                self.owner = None
                return True
            except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                return False


session = OwnedAdb()
atexit.register(session.close_if_idle)
private = PrivateAdb()
atexit.register(private.close)

