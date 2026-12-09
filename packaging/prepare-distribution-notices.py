"""Collect actual build-environment notices and offline SSM corresponding source."""
import json
from pathlib import Path
import shutil
import stat
import sys
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / 'packaging/generated/distribution'


def copy_source(source, target):
    """Go module cache sources are read-only; copied release sources stay writable."""
    target = Path(target)
    if target.exists():
        target.chmod(target.stat().st_mode | stat.S_IWRITE)
    shutil.copyfile(source, target)
    return str(target)


def prepare():
    TARGET.mkdir(parents=True, exist_ok=True)
    notices = TARGET / 'THIRD_PARTY_NOTICES'
    notices.mkdir(exist_ok=True)
    site_packages = Path(sys.prefix) / 'Lib/site-packages'
    for package in sorted(site_packages.glob('*.dist-info')):
        for file in package.rglob('*'):
            if file.is_file() and any(word in file.name.lower() for word in ('license', 'licence', 'copying', 'notice')):
                target = notices / 'python' / package.name / file.relative_to(package)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(file, target)
    for name in ('node/LICENSE', 'maabang/LICENSE', 'maabangdream/LICENSE', 'adb/NOTICE.txt'):
        source = ROOT / 'vendor' / name
        target = notices / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    sources = {
        'scrcpy/LICENSE': 'https://raw.githubusercontent.com/Genymobile/scrcpy/v3.3.1/LICENSE',
        'minitouch/LICENSE.upstream': 'https://raw.githubusercontent.com/openstf/minitouch/master/LICENSE',
        'minitouch/LICENSE.Apache-2.0': 'https://www.apache.org/licenses/LICENSE-2.0.txt',
        'minitouch/MaaAgentBinary-README.md': 'https://raw.githubusercontent.com/MaaXYZ/MaaAgentBinary/main/README.md',
        'paddleocr/LICENSE': 'https://raw.githubusercontent.com/PaddlePaddle/PaddleOCR/v2.7.0/LICENSE',
        'qt/LGPL-3.0.txt': 'https://raw.githubusercontent.com/qt/qtbase/v6.8.3/LICENSES/LGPL-3.0-only.txt',
        'qt/GPL-3.0.txt': 'https://raw.githubusercontent.com/qt/qtbase/v6.8.3/LICENSES/GPL-3.0-only.txt',
        'rapidocr/LICENSE': 'https://raw.githubusercontent.com/RapidAI/RapidOCR/v1.4.4/LICENSE',
    }
    for name, url in sources.items():
        target = notices / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            with urllib.request.urlopen(url, timeout=45) as response:
                content = response.read()
            if not content or len(content) > 2_000_000:
                raise ValueError('Unexpected notice response: ' + url)
            target.write_bytes(content)
    (notices / 'sources.json').write_text(json.dumps(sources, indent=2), encoding='utf-8')
    for name in ('onnxruntime/LICENSE', 'onnxruntime/ThirdPartyNotices.txt'):
        source = site_packages / name
        if source.is_file():
            target = notices / 'python' / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
    (notices / 'qt/SOURCE_AND_REPLACEMENT.txt').write_text(
        'Qt/PySide6/shiboken6 6.8.3 are used under their open-source license options.\n'
        'Copyright The Qt Company Ltd. and other contributors. No warranty is provided.\n'
        'PySide source: https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.8.3-src/\n'
        'Qt source: https://download.qt.io/official_releases/qt/6.8/6.8.3/single/\n'
        'Unmodified dynamic Qt/PySide libraries are under versions/<version>/_internal.\n'
        'You may replace them with ABI-compatible modified versions, and reverse-engineer\n'
        'this application as necessary to debug modifications to these libraries.\n'
        'Preserve a backup before replacing libraries. Upstream build instructions:\n'
        'https://doc.qt.io/qtforpython-6/building_from_source/index.html\n', encoding='utf-8')
    helper = TARGET / 'ssm-corresponding-source'
    helper.mkdir(exist_ok=True)
    shutil.copytree(ROOT / 'vendor/ssm/upstream', helper / 'upstream', dirs_exist_ok=True, copy_function=copy_source)
    shutil.copyfile(ROOT / 'ssm_helper/main.go', helper / 'main.go')
    shutil.copyfile(ROOT / 'vendor/ssm/LICENSE.upstream', helper / 'LICENSE')
    shutil.copyfile(ROOT / 'ssm_helper/build/go.sum', helper / 'go.sum')
    shutil.copyfile(ROOT / 'vendor/ssm/SOURCE.json', helper / 'SOURCE.json')
    dependency = ROOT / 'tmp/upstream-ssm/modcache/golang.org/x/text@v0.33.0'
    if not dependency.is_dir():
        raise FileNotFoundError('Exact x/text dependency source is missing')
    shutil.copytree(dependency, helper / 'x-text', dirs_exist_ok=True, copy_function=copy_source)
    (helper / 'go.mod').write_text(
        'module local.bandori/ssm-offline-helper\n\ngo 1.25\n\n'
        'require github.com/kvarenzn/ssm v0.3.3-0.20260925115047-8682c11e80d5\n'
        'require golang.org/x/text v0.33.0\n\n'
        'replace github.com/kvarenzn/ssm => ./upstream\n'
        'replace golang.org/x/text => ./x-text\n', encoding='utf-8')
    (helper / 'BUILD.txt').write_text(
        'ssm-helper.exe corresponding source; GPL-3.0-or-later.\n'
        'Original upstream files are preserved. Local addition: upstream/scores/local_ssmc_bridge.go.\n'
        'The local main.go provides the JSON subprocess interface.\n'
        'With Go >=1.25 on Windows x64: set CGO_ENABLED=0; set GOTOOLCHAIN=local;\n'
        'go build -p 2 -trimpath -o ssm-helper.exe .\n'
        'Exact dependency x/text v0.33.0 is supplied locally, with its own LICENSE.\n', encoding='utf-8')
    (notices / 'README.txt').write_text(
        'Third-party notices for the portable build. Each component retains its own license.\n'
        'SSM helper: GPL-3.0-or-later; corresponding source is supplied alongside notices.\n'
        'Qt/PySide6: dynamically loaded libraries; LGPL/GPL/commercial terms are in python notices.\n'
        'MaaBanG: MIT. MaaBanGDream images: PolyForm Noncommercial 1.0.0, required notice retained.\n'
        'minitouch binary source chain: MaaAgentBinary -> openatx/stf-binaries -> openstf/minitouch.\n'
        'No permission is inferred for game imagery, charts, or Bestdori website bundles.\n', encoding='utf-8')
    print(TARGET)


if __name__ == '__main__':
    prepare()
