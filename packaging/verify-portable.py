"""Launch a copied portable app with no developer tools on PATH; never connect devices."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import tempfile
import sys

root = Path(__file__).resolve().parent.parent
stamp = time.strftime('%Y%m%d-%H%M%S')
source = Path(sys.argv[1]).resolve() if len(sys.argv)>1 else root / 'dist/邦多利自用版'
evidence = root / 'verification' / ('portable-isolated-' + stamp + '-' + str(os.getpid()))
evidence.mkdir(parents=True)
data = evidence / '本地数据'
for name in ('构建清单.json', 'release-manifest.json'):
    if (source / name).is_file():
        shutil.copy2(source / name, evidence / name)


def verify(target):
    shutil.copytree(source, target)
    data.mkdir()
    (data / 'settings.json').write_text(json.dumps({'auto_connect_emulator': False}), encoding='utf-8')
    env = os.environ.copy()
    for key in list(env):
        if key.upper().startswith(('PYTHON', 'NODE_', 'QT_', 'QML')):
            env.pop(key, None)
    env['PATH'] = str(Path(env.get('SYSTEMROOT', 'C:/Windows')) / 'System32')
    env['HTTP_PROXY'] = env['HTTPS_PROXY'] = env['ALL_PROXY'] = 'http://127.0.0.1:9'
    env['NO_PROXY'] = ''
    env['QT_QPA_PLATFORM'] = 'offscreen'
    env['BANDORI_DATA_ROOT'] = str(data)
    env['BANDORI_INSTALL_ROOT'] = str(target)
    exe = target / '邦多利自用版.exe'
    selftest_file = data / '便携自检' / 'dependencies.json'
    selftest_env = dict(env, BANDORI_PORTABLE_SELFTEST=str(selftest_file))
    selftest_process = subprocess.run([str(exe)], cwd=str(target), env=selftest_env, timeout=90)
    if selftest_process.returncode != 0 or not selftest_file.is_file():
        raise RuntimeError('Frozen dependency self-test failed; inspect %s' % selftest_file)
    selftest = json.loads(selftest_file.read_text(encoding='utf-8'))
    assert selftest['passed'] is True and selftest['frozen'] is True
    process = subprocess.Popen([str(exe)], cwd=str(target), env=env)
    report = {'source': str(source), 'target': str(source), 'evidence': str(evidence), 'pid': process.pid, 'executable_sha256': hashlib.sha256(exe.read_bytes()).hexdigest(),
              'path': env['PATH'], 'qt_platform': 'offscreen', 'proxy': env['HTTPS_PROXY'],
              'auto_connect_emulator': False, 'python_installed_required': False, 'startup': None,
              'frozen_dependency_selftest': selftest}
    try:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            logs = list((data / '运行日志').glob('Qt窗口启动-*.json'))
            if logs:
                report['startup'] = json.loads(logs[-1].read_text(encoding='utf-8'))
                assert report['startup']['framework'] == 'Qt'
                assert report['startup']['device_connected'] is False
                break
            if process.poll() is not None:
                raise RuntimeError('Portable process exited before startup: %s' % process.returncode)
            time.sleep(.25)
        else:
            raise TimeoutError('No Qt app ready log within 60 seconds')
        report['passed'] = True
    finally:
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=10)
        report['test_process_exit_code'] = process.returncode
        output = root / 'verification' / ('portable-smoke-' + stamp + '.json')
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(str(output))


with tempfile.TemporaryDirectory(prefix='bandori-portable-') as isolated:
    verify(Path(isolated) / 'application')
