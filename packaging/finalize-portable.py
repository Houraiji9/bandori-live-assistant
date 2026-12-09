"""Record the explicit package inventory without reading or copying user data."""
import hashlib
import json
from pathlib import Path
import time
import sys

root = Path(__file__).resolve().parent.parent
bundle = Path(sys.argv[1]).resolve() if len(sys.argv)>1 else root / 'dist/邦多利自用版'
assert bundle.is_relative_to(root)
assert (bundle / '邦多利自用版.exe').is_file()
assert not (bundle / '本地数据').exists(), 'Never build over a package already containing user data'
(bundle / '使用说明.txt').write_text(
    '双击「邦多利自用版.exe」启动。无需另装 Python、Node.js 或原版程序。\n'
    '请保留整个文件夹，不能只复制 exe；_internal 中是运行库与只读曲库。\n'
    '首次启动不会继承旧版设置、设备或演出记录。设置与记录会保存到 exe 同级「本地数据」。\n'
    '如需保留原有资料，请先单独备份，再选择性迁移；此便携包不含个人历史或账号信息。\n'
    '安卓设备或 MuMu 的连接与真实演出仍须在设备上验证。\n', encoding='utf-8-sig')
inventory = []
for file in sorted(bundle.rglob('*')):
    if file.is_file() and file.name != '构建清单.json':
        assert file.name.lower() != 'autobangdream.exe'
        inventory.append({'path': file.relative_to(bundle).as_posix(), 'bytes': file.stat().st_size,
                          'sha256': hashlib.sha256(file.read_bytes()).hexdigest()})
sources = {file.name: hashlib.sha256(file.read_bytes()).hexdigest()
           for file in sorted(root.glob('*.py')) if not file.name.startswith('test_')}
manifest = {'created': time.strftime('%Y-%m-%dT%H:%M:%S'), 'entry': '邦多利自用版.exe',
            'python': '3.9.13 x64', 'builder': 'PyInstaller 6.22.3 isolated .build-venv',
            'source_sha256': sources, 'files': inventory,
            'dependency_lock': (root / 'packaging/build-requirements.lock.txt').read_text(encoding='utf-8-sig'),
            'user_data_included': False, 'original_application_included': False}
original_modules = bundle / '_internal/vendor/original-settlement/provenance.json'
if original_modules.is_file():
    manifest['original_settlement'] = json.loads(original_modules.read_text(encoding='utf-8'))
(bundle / '构建清单.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps({'files': len(inventory), 'bytes': sum(entry['bytes'] for entry in inventory)}, ensure_ascii=False))
