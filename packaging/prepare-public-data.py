"""Create sanitized public packaging inputs without editing functional originals."""
import json
from pathlib import Path, PureWindowsPath
import re
import shutil

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / 'packaging/generated/public-data'


def sanitize(value, key=''):
    if isinstance(value, dict):
        return {name: sanitize(item, name) for name, item in value.items()}
    if isinstance(value, list):
        return [sanitize(item, key) for item in value]
    if isinstance(value, str):
        if key in ('reviewed_by', 'device_serial', 'serial', 'device_name', 'username', 'hostname'):
            return 'redacted-for-distribution'
        if re.search(r'(?i)(?:^[a-z]:[\\/]|^\\\\[^\\]+\\)', value):
            return 'local-reference/' + PureWindowsPath(value).name
        if key in ('path', 'chart_path', 'source') and (value.startswith(('tmp/', 'tmp\\', '验证/', '验证\\'))):
            return 'local-reference/' + PureWindowsPath(value).name
    return value


def main():
    presets = TARGET / 'presets'
    presets.mkdir(parents=True, exist_ok=True)
    count = 0
    for path in (ROOT / 'presets').rglob('*'):
        if not path.is_file() or '__pycache__' in path.parts or path.name == 'bestdori_example.json':
            continue
        target = presets / path.relative_to(ROOT / 'presets')
        target.parent.mkdir(parents=True, exist_ok=True)
        if path.name == 'early_ap_reference.json':
            source = ROOT / 'packaging/generated/early_ap_reference.json'
            if not source.is_file():
                raise FileNotFoundError('Run prepare-calibration.py first')
            shutil.copyfile(source, target)
        elif path.suffix.lower() == '.json':
            payload = sanitize(json.loads(path.read_text(encoding='utf-8-sig')))
            target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
            count += 1
        else:
            shutil.copyfile(path, target)
    vendor = TARGET / 'vendor/ssm'
    vendor.mkdir(parents=True, exist_ok=True)
    source = ROOT / 'vendor/ssm/ssm-helper.build.json'
    (vendor / source.name).write_text(json.dumps(sanitize(json.loads(source.read_text(encoding='utf-8'))),
        ensure_ascii=False, indent=2), encoding='utf-8')
    print('Sanitized public JSON inputs:', count)


if __name__ == '__main__':
    main()
