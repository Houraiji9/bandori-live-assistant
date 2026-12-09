"""Launch the actual stable CMD in an isolated, connection-disabled installation."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent.parent


def process_ids(executable):
    import ctypes.wintypes as w
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    kernel.OpenProcess.restype = w.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    pids = (w.DWORD * 32768)()
    used = w.DWORD()
    ctypes.WinDLL('psapi').EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(used))
    found = []
    for pid in pids[:used.value // ctypes.sizeof(w.DWORD)]:
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            continue
        try:
            text, size = ctypes.create_unicode_buffer(32768), w.DWORD(32768)
            if kernel.QueryFullProcessImageNameW(handle, 0, text, ctypes.byref(size)):
                if os.path.normcase(text.value) == os.path.normcase(str(executable)):
                    found.append(pid)
        finally:
            kernel.CloseHandle(handle)
    return found


def visible_windows(pid):
    user = ctypes.WinDLL('user32', use_last_error=True)
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    windows = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, unused):
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user.IsWindowVisible(hwnd):
            length = user.GetWindowTextLengthW(hwnd)
            title = ctypes.create_unicode_buffer(length + 1)
            user.GetWindowTextW(hwnd, title, length + 1)
            if title.value:
                windows.append({'hwnd': int(hwnd), 'title': title.value, 'visible': True})
        return True
    user.EnumWindows(callback_type(callback), 0)
    return windows


def main():
    source = Path(sys.argv[1]).resolve()
    stamp = time.strftime('%Y%m%d-%H%M%S')
    evidence = ROOT / 'verification' / ('friends-launch-' + stamp)
    evidence.mkdir(exist_ok=False)
    with tempfile.TemporaryDirectory(prefix='bandori-friend-launch-') as work:
        target = Path(work).resolve() / 'installation'
        verify_launch(source, target, evidence)


def verify_launch(source, target, evidence):
    shutil.copytree(source, target)
    data = target / '本地数据'
    if any(p.is_file() for p in data.rglob('*')):
        raise ValueError('Release seed unexpectedly contains user data')
    (data / 'settings.json').write_text(json.dumps({'auto_connect_emulator': False}), encoding='utf-8')
    pointer = json.loads((target / 'active-version.json').read_text(encoding='utf-8'))
    executable = (target / pointer['entrypoint']).resolve()
    assert executable.is_relative_to(target)
    env = dict(os.environ)
    for name in list(env):
        if name.upper().startswith(('QT_', 'QML', 'PYTHON', 'NODE_', 'BANDORI_')):
            env.pop(name, None)
    env['PATH'] = str(Path(env.get('SYSTEMROOT', 'C:/Windows')) / 'System32')
    report = {'source': str(source), 'evidence': str(evidence), 'entry': '启动邦多利.cmd', 'auto_connect_emulator': False,
              'passed': False, 'closed_test_pids': []}
    pids = []
    try:
        helper = subprocess.Popen(['cmd.exe', '/c', str(target / '启动邦多利.cmd')], cwd=str(target), env=env,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        helper.wait(timeout=20)
        assert helper.returncode == 0
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            pids = process_ids(executable)
            logs = list((data / '运行日志').glob('Qt窗口启动-*.json'))
            windows = [window for pid in pids for window in visible_windows(pid)]
            if logs and windows:
                ready = json.loads(logs[-1].read_text(encoding='utf-8'))
                assert ready['device_connected'] is False
                report.update(passed=True, pids=pids, windows=windows, startup=ready)
                break
            time.sleep(.3)
        else:
            raise TimeoutError('Stable CMD did not produce a visible ready Qt window')
    finally:
        for pid in process_ids(executable):
            # Exact unique copied executable path only, never a name-wide kill.
            subprocess.run(['taskkill.exe', '/PID', str(pid), '/F'], capture_output=True, check=True)
            report['closed_test_pids'].append(pid)
        if (data / '运行日志').is_dir():
            shutil.copytree(data / '运行日志', evidence / '运行日志')
        result = evidence.with_name(evidence.name + '-report.json')
        result.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(result)


if __name__ == '__main__':
    main()
