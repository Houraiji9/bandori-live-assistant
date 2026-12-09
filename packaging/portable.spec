"""Explicit portable Qt build. User histories and the original application are excluded."""
from pathlib import Path
import os
import runpy
import sys
import PyInstaller
from PyInstaller.utils.hooks import collect_all

root = Path(SPECPATH).parent
if sys.version_info[:2] == (3, 9) and PyInstaller.__version__ == '6.22.3':
    from PyInstaller.lib.modulegraph import util as modulegraph_util
    modulegraph_util.iterate_instructions = runpy.run_path(
        str(root / 'packaging/modulegraph_wordcode.py')
    )['iterate_instructions']
datas = []
public = os.environ.get('BANDORI_PUBLIC_BUILD') == '1'
def add_tree(relative):
    directory = root / relative
    if not directory.is_dir():
        raise FileNotFoundError(directory)
    for path in sorted(directory.rglob('*')):
        if path.is_file() and '__pycache__' not in path.parts:
            if path.name in ('early_ap_reference.json', 'bestdori_example.json'):
                continue
            datas.append((str(path), str(path.parent.relative_to(root))))

for directory in (() if public else ('runtime_assets', 'presets', 'ui/resources')) + ('vendor/adb',
                  'vendor/minitouch', 'vendor/maabang', 'vendor/maabangdream', 'vendor/node'):
    add_tree(directory)
if public:
    for relative, destination in (('packaging/public-seed', 'runtime_assets'),
                                  ('packaging/generated/public-data/presets', 'presets')):
        directory = root / relative
        if not directory.is_dir(): raise FileNotFoundError(directory)
        for path in sorted(directory.rglob('*')):
            if path.is_file() and '__pycache__' not in path.parts:
                datas.append((str(path), str(Path(destination) / path.parent.relative_to(directory))))
    for relative in ('ui/resources/app.ico', 'ui/resources/game/manifest.json'):
        datas.append((str(root / relative), str(Path(relative).parent)))
else:
    datas.append((str(root / 'packaging/generated/early_ap_reference.json'), 'presets/cn/challenge_789'))
for filename in ('vendor/scrcpy-server-v3.3.1', 'vendor/来源与SHA256.json',
                 'vendor/ssm/ssm-helper.exe', 'vendor/ssm/LICENSE.upstream',
                 'vendor/ssm/SOURCE.json', 'vendor/ssm/README.md',
                 'vendor/ssm/ssm-helper.build.json'):
    source = root / ('packaging/generated/public-data/' + filename) if public and filename.endswith('.build.json') else root / filename
    datas.append((str(source), str(Path(filename).parent)))

ocr_data, ocr_bins, ocr_hidden = collect_all('rapidocr_onnxruntime')
datas += ocr_data
local_modules = [p.stem for p in root.glob('*.py')
                 if not p.name.startswith('test_') and p.stem not in
                 ('app', 'desktop', 'ssm_build', 'audio_sync_experiment')]
a = Analysis([str(root / 'qt_desktop.py')], pathex=[str(root)],
             binaries=ocr_bins, datas=datas,
             hiddenimports=ocr_hidden + local_modules + ['av', 'onnxruntime'],
             runtime_hooks=[str(root / 'packaging/portable-selftest-hook.py')],
             excludes=['pytest', 'IPython', 'matplotlib', 'pandas', 'scipy',
                       'PyQt5', 'PyQt6', 'PySide2', 'torch', 'tensorflow'],
             noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True,
          name='邦多利自用版', debug=False, bootloader_ignore_signals=False,
          strip=False, upx=False, console=False,
          icon=str(root / 'ui/resources/app.ico'))
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='邦多利自用版')
