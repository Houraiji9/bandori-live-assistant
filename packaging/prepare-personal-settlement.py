"""Prepare the local user's CN settlement runtime from their own distribution."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
from zipfile import ZipFile

from PyInstaller.archive.readers import CArchiveReader

SOURCE_HASH = '9ec4241e7a0402c4c40ae4ee73f871e3a79138c5c89c5d5e5f043a49e9f5d34c'
BUSINESS = {'app', 'app.widgets', 'app.core', 'app.widgets.nav_worker',
            'app.core.adb_utils', 'app.core.region', 'app.core.template_key',
            'app.widgets.auto_play_panel', 'app.widgets.screenshot_panel', 'app.widgets.song_matcher',
            'app.core.device_manager', 'app.core.star_data', 'app.core.touch_generator',
            'app.core.touch_worker', 'app.core.screenshot_worker'}


def prepare(distribution, python_dir, target):
    exe = distribution / 'AutoBangDream.exe'
    if hashlib.sha256(exe.read_bytes()).hexdigest() != SOURCE_HASH:
        raise ValueError('Original distribution differs from the verified sample')
    outer = CArchiveReader(str(exe))
    archive = outer.open_embedded_archive(next(k for k in outer.toc if k.endswith('.pyz')))
    with exe.open('rb') as stream:
        stream.seek(archive._start_offset + 4)
        magic = stream.read(4)
    with ZipFile(python_dir / 'python313.zip') as archive_stdlib:
        if archive_stdlib.read('os.pyc')[:4] != magic:
            raise ValueError('Python runtime and original bytecode do not match')
    if target.exists():
        raise FileExistsError(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        output = Path(temp) / 'bundle'
        lib = output / 'lib'
        internal = distribution / '_internal'
        shutil.copytree(python_dir, output / 'runtime')
        for name, (kind, _, _) in archive.toc.items():
            if name not in BUSINESS and name.split('.')[0] not in ('numpy', 'PySide6', 'shiboken6', 'typing_extensions', 'maa', 'strenum'):
                continue
            if kind not in (0, 1):
                continue
            path = lib.joinpath(*name.split('.'))
            path = path / '__init__.pyc' if kind == 1 else path.with_suffix('.pyc')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(magic + bytes(12) + archive.extract(name, raw=True))
        for name in ('numpy', 'numpy.libs', 'cv2', 'shiboken6'):
            shutil.copytree(internal / name, lib / name, dirs_exist_ok=True)
        shutil.copytree(internal / 'maa/bin', lib / 'maa/bin')
        for file in (internal / 'PySide6').iterdir():
            if file.is_file() and file.name.lower().startswith(('qt6core', 'qtcore.', 'qt6gui', 'qtgui.',
                    'qt6widgets', 'qtwidgets.', 'qt6network', 'qtnetwork.', 'pyside6.', 'msvcp')):
                shutil.copy2(file, lib / 'PySide6' / file.name)
        for name in ('vcruntime140_1.dll', 'vcruntime140.dll', 'msvcp140.dll'):
            shutil.copy2(internal / name, lib / name)
        for region in ('cn', 'jp'):
            shutil.copytree(internal / 'templates' / region / 'system', lib / 'templates' / region / 'system')
            complete = Path('templates') / region / 'music' / '歌曲已打完.png'
            (lib / complete.parent).mkdir(parents=True, exist_ok=True)
            shutil.copy2(internal / complete, lib / complete)
        localized = Path(__file__).with_name('cn-versus')
        shutil.copytree(localized, output / 'cn-versus')
        for name in ('对邦入口.png', '选择房间.png', '对邦ok.png'):
            dest = lib / 'templates/cn/system' / name
            if not dest.exists():
                shutil.copy2(localized / name, dest)
        shutil.copy2(Path(__file__).with_name('original-settlement-worker.py'), output / 'worker.py')
        shutil.copy2(Path(__file__).with_name('original-mode-worker.py'), output / 'mode_worker.py')
        module = lib / 'app/widgets/nav_worker.pyc'
        (output / 'provenance.json').write_text(json.dumps({
            'source': 'AutoBangDream.exe, PYZ/app.widgets.nav_worker',
            'source_sha256': SOURCE_HASH,
            'module_payload_sha256': hashlib.sha256(module.read_bytes()[16:]).hexdigest(),
            'panel_payload_sha256': hashlib.sha256((lib / 'app/widgets/auto_play_panel.pyc').read_bytes()[16:]).hexdigest(),
            'regions': ['cn', 'jp'], 'functions': ['run_settlement', 'run_settlement_team',
                'NavWorker._run_settlement', 'AutoPlayPanel._medley_loop_inner',
                'AutoPlayPanel._db_loop_inner', 'AutoPlayPanel._f5_solo_loop_inner',
                'AutoPlayPanel._f5_team_loop_inner']
        }, indent=2), encoding='utf8')
        output.rename(target)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('distribution', type=Path)
    parser.add_argument('embedded_python', type=Path)
    parser.add_argument('target', type=Path)
    args = parser.parse_args()
    prepare(args.distribution, args.embedded_python, args.target)
