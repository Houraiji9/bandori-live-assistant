"""Exercise the normal --data-dir Qt entry with a separate, connection-disabled seed."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

root=Path(__file__).resolve().parent.parent
baseline=max((root/'verification').glob('portable-smoke-*.json'),key=lambda path:path.stat().st_mtime)
smoke=json.loads(baseline.read_text(encoding='utf-8'))
assert smoke['passed']
bundle=Path(smoke.get('source') or smoke['target'])
seed=root/'verification'/('portable-seed-'+time.strftime('%Y%m%d-%H%M%S'))
seed.mkdir()
settings=json.loads((root/'本地数据/settings.json').read_text(encoding='utf-8-sig'))
for key in ('serial','last_emulator_serial','last_emulator_identity'):settings.pop(key,None)
settings['auto_connect_emulator']=False
(seed/'settings.json').write_text(json.dumps(settings,ensure_ascii=False,indent=2),encoding='utf-8')
for relative in ('微操方案.json','单曲偏移.json','曲库/all.5.json'):
    source=root/'本地数据'/relative
    if source.is_file():
        target=seed/relative;target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,target)
for song in (448,570,789):
    source=root/'本地数据/曲库/charts'/str(song)/'expert.json'
    target=seed/'曲库/charts'/str(song)/'expert.json'
    target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,target)
env=os.environ.copy()
for key in list(env):
    if key.upper().startswith(('PYTHON','NODE_','QT_','QML')):env.pop(key,None)
env['PATH']='C:/Windows/System32'
env['QT_QPA_PLATFORM']='offscreen'
env['HTTP_PROXY']=env['HTTPS_PROXY']=env['ALL_PROXY']='http://127.0.0.1:9'
env['NO_PROXY']=''
process=subprocess.Popen([str(bundle/'邦多利自用版.exe'),'--data-dir',str(seed)],cwd=str(bundle),env=env)
report={'seed':str(seed),'bundle':str(bundle),'command_data_dir':str(seed),'auto_connect_emulator':False,'passed':False}
try:
    deadline=time.monotonic()+60
    while time.monotonic()<deadline:
        logs=list((seed/'运行日志').glob('Qt窗口启动-*.json'))
        if logs:
            report['startup']=json.loads(logs[-1].read_text(encoding='utf-8'))
            assert report['startup']['device_connected'] is False
            report['passed']=True
            break
        if process.poll() is not None:raise RuntimeError('Seeded Qt entry exited: %s'%process.returncode)
        time.sleep(.25)
    else:raise TimeoutError('Seeded Qt entry did not become ready')
finally:
    if process.poll() is None:process.terminate()
    process.wait(timeout=10)
    output=seed.parent/(seed.name+'-report.json')
    output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(str(output))
