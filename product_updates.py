"""Opt-in public GitHub Release downloads into a new, independent directory.

Never touches the running application or its user data and never launches or
terminates a process. Song/chart updates live separately in updates.py.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass

PRODUCT = 'bandori-helper'
MAX_ZIP = 2 * 1024**3
MAX_EXPANDED = 6 * 1024**3


class ProductUpdateError(ValueError):
    pass


def validate_version(version):
    """Same Windows directory rule as Test-ReleaseVersion in the launcher."""
    if (not isinstance(version, str) or
            re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', version) is None or
            '..' in version or version.endswith('.') or
            re.fullmatch(r'(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?', version, re.I)):
        raise ProductUpdateError('发行版本号须为1至64位字母/数字开头的字母、数字、点、横线或下划线，不能含连续点、尾点或Windows设备名。')
    return version


def installation_root():
    if os.environ.get('BANDORI_INSTALL_ROOT'):
        return Path(os.environ['BANDORI_INSTALL_ROOT']).resolve()
    return Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parent


def data_root():
    return Path(os.environ.get('BANDORI_DATA_ROOT', installation_root() / '本地数据')).resolve()


@dataclass(frozen=True)
class UpdateSource:
    owner: str
    repo: str
    asset_name: str

    def __post_init__(self):
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9-]{0,38}', self.owner or ''):
            raise ProductUpdateError('尚未配置有效的 GitHub 仓库所有者。')
        if not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}', self.repo or '') or self.repo in ('.', '..'):
            raise ProductUpdateError('尚未配置有效的 GitHub 仓库名称。')
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,150}\.zip', self.asset_name or ''):
            raise ProductUpdateError('更新附件必须是明确命名的 ZIP。')


def load_source(root=None):
    path = Path(root) / 'update-source.json' if root else data_root() / 'update-source.json'
    if not path.exists() and root is None:
        path = installation_root() / 'update-source.json'
    try:
        raw = json.loads(path.read_text('utf-8-sig'))
        return UpdateSource(raw.get('owner', ''), raw.get('repo', ''), raw.get('asset_name', ''))
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        if isinstance(exc, ProductUpdateError):
            raise
        raise ProductUpdateError('尚未配置更新来源。请在程序旁的 update-source.json 填入发行者提供的公开 GitHub 仓库。') from exc


def save_source(source):
    _atomic_json(data_root() / 'update-source.json', source.__dict__)


def _atomic_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.' + path.name, dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as output:
            json.dump(payload, output, ensure_ascii=False, indent=2)
            output.flush()
            os.fsync(output.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def current_version(root=None):
    try:
        here = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parent
        raw = json.loads((Path(root or here) / 'release-manifest.json').read_text('utf-8-sig'))
        return str(raw['version']) if raw.get('product') == PRODUCT else '开发版'
    except (OSError, ValueError, KeyError, TypeError):
        return '开发版'


def release_channel(root=None):
    base = Path(root or installation_root()).resolve()
    here = base if root is not None else (Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else base)
    manifest = here / 'release-manifest.json'
    if not manifest.is_file() and (base / 'active-version.json').is_file():
        try:
            pointer = json.loads((base / 'active-version.json').read_text('utf-8-sig'))
        except (ValueError, OSError) as exc:
            raise ProductUpdateError('当前版本指针无法读取，请先核对安装渠道。') from exc
        token = pointer.get('version') if isinstance(pointer, dict) else None
        if token:
            manifest = base / 'versions' / validate_version(token) / 'release-manifest.json'
    if manifest.is_file():
        try:
            data = json.loads(manifest.read_text('utf-8-sig'))
        except (ValueError, OSError) as exc:
            raise ProductUpdateError('当前版本的产品清单无法读取。') from exc
        if not isinstance(data, dict) or data.get('product') != PRODUCT:
            raise ProductUpdateError('当前版本的产品清单无效。')
        if (manifest.parent / '_internal/vendor/original-settlement/mode_worker.py').is_file():
            return 'local-personal'
        if 'channel' in data:
            return data['channel']
        return 'public'
    return 'public'


def check_source_channel(source):
    if source.asset_name == 'bandori-friends-windows.zip' and release_channel() == 'local-personal':
        raise ProductUpdateError('当前是私有安装渠道，配置的附件属于公开版。请使用与当前版本同渠道的更新包。')


def _check_channel(manifest, expected):
    channel = manifest.get('channel', 'public')
    if expected not in ('public', 'local-personal') or channel != expected:
        raise ProductUpdateError('更新包发行渠道不匹配，请使用与当前版本相同渠道的安装包。')


def is_older_version(candidate, current):
    if all(re.fullmatch(r'[0-9]+(?:\.[0-9]+)*', v) for v in (candidate, current)):
        left, right = (list(map(int, v.split('.'))) for v in (candidate, current))
        length = max(len(left), len(right))
        return (left + [0] * (length - len(left))) < (right + [0] * (length - len(right)))
    return False


def _allowed_url(url):
    parsed = urllib.parse.urlsplit(url)
    return (parsed.scheme == 'https' and parsed.hostname in
            {'api.github.com', 'github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com'}
            and parsed.username is None and parsed.password is None and parsed.port in (None, 443))


class _GitHubRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _allowed_url(newurl):
            raise ProductUpdateError('GitHub 下载跳转到了不允许的地址。')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download(url, limit, output=None):
    if not _allowed_url(url):
        raise ProductUpdateError('不是允许的 GitHub HTTPS 下载地址。')
    request = urllib.request.Request(url, headers={
        'User-Agent': 'BandoriHelper-ReleaseUpdater', 'Accept': 'application/vnd.github+json' if '/api.github.com/' in url else 'application/octet-stream',
        'X-GitHub-Api-Version': '2026-03-10', 'Accept-Encoding': 'identity'})
    opener = urllib.request.build_opener(_GitHubRedirect())
    started, count, chunks = time.monotonic(), 0, []
    try:
        with opener.open(request, timeout=20) as response:
            if response.status != 200:
                raise ProductUpdateError('GitHub 返回了非正常下载状态。')
            declared = response.headers.get('Content-Length')
            if declared and int(declared) > limit:
                raise ProductUpdateError('更新文件超过下载上限。')
            reader = getattr(response, 'read1', response.read)
            while True:
                if time.monotonic() - started > 900:
                    raise ProductUpdateError('下载超时，请稍后重试。')
                block = reader(min(1024 * 1024, limit + 1 - count))
                if not block:
                    break
                count += len(block)
                if count > limit:
                    raise ProductUpdateError('更新文件超过下载上限。')
                if output is not None:
                    output.write(block)
                else:
                    chunks.append(block)
            if declared and int(declared) != count:
                raise ProductUpdateError('下载不完整。')
        return b''.join(chunks) if output is None else count
    except (OSError, ValueError) as exc:
        if isinstance(exc, ProductUpdateError):
            raise
        raise ProductUpdateError('GitHub 下载失败：' + str(exc)) from exc


@dataclass(frozen=True)
class Release:
    source: UpdateSource
    version: str
    page_url: str
    zip_url: str
    checksum_url: str
    digest: str | None


def check_latest(source, fetch=None):
    fetch = fetch or _download
    url = f'https://api.github.com/repos/{source.owner}/{source.repo}/releases/latest'
    try:
        raw = json.loads(fetch(url, 2 * 1024 * 1024))
        if raw.get('draft') is not False or raw.get('prerelease') is not False:
            raise ProductUpdateError('更新来源没有正式公开版本。')
        version = validate_version(raw['tag_name'])
        prefix = f'https://github.com/{source.owner}/{source.repo}/releases/download/'
        page = f'https://github.com/{source.owner}/{source.repo}/releases/tag/{urllib.parse.quote(version, safe="")}'
        assets = raw['assets']
        matches = [[a for a in assets if a.get('name') == name and a.get('state') == 'uploaded']
                   for name in (source.asset_name, source.asset_name + '.sha256')]
        if any(len(items) != 1 for items in matches):
            raise ProductUpdateError('发行附件缺少唯一的程序 ZIP 或同名 .sha256 校验文件。')
        archive, checksum = (items[0] for items in matches)
        for item in (archive, checksum):
            expected = prefix + urllib.parse.quote(version, safe='') + '/' + urllib.parse.quote(item['name'], safe='')
            if item['browser_download_url'] != expected:
                raise ProductUpdateError('发行附件地址与配置仓库、版本或文件名不一致。')
        digest = archive.get('digest')
        if digest is not None and not re.fullmatch(r'sha256:[0-9a-fA-F]{64}', digest):
            raise ProductUpdateError('GitHub 附件 SHA256 格式无效。')
        return Release(source, version, page, archive['browser_download_url'], checksum['browser_download_url'], digest)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        if isinstance(exc, ProductUpdateError):
            raise
        raise ProductUpdateError('GitHub 发行信息不完整或格式无效。') from exc


def _expected_sha(raw, name):
    text = raw.decode('utf-8-sig').strip()
    match = re.fullmatch(r'([0-9a-fA-F]{64})(?:[ \t]+\*?([^\r\n]+))?', text)
    if not match or (match[2] is not None and match[2] != name):
        raise ProductUpdateError('SHA256 文件必须只包含此 ZIP 的校验值和可选文件名。')
    return match[1].lower()


def _extract(archive, destination, version):
    with zipfile.ZipFile(archive) as bundle:
        infos = bundle.infolist()
        if not infos or len(infos) > 60000 or sum(i.file_size for i in infos) > MAX_EXPANDED:
            raise ProductUpdateError('ZIP 内容数量或展开大小超过上限。')
        seen = set()
        for info in infos:
            name = info.filename
            parts = PurePosixPath(name).parts
            if ('\\' in name or ':' in name or not parts or name.startswith('/') or
                    any(p in ('..', '.') or p.endswith(('.', ' ')) or any(ord(c) < 32 for c in p) or
                        re.fullmatch(r'(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?', p) for p in parts) or
                    any(p.casefold() in ('本地数据', 'userdata') for p in parts) or
                    stat.S_ISLNK(info.external_attr >> 16) or info.flag_bits & 1):
                raise ProductUpdateError('ZIP 包含不安全路径、链接、用户数据或加密文件。')
            key = '/'.join(parts).casefold()
            if key in seen:
                raise ProductUpdateError('ZIP 包含重名路径。')
            seen.add(key)
            target = destination.joinpath(*parts)
            if not target.resolve().is_relative_to(destination.resolve()):
                raise ProductUpdateError('ZIP 路径越界。')
        for info in infos:
            target = destination.joinpath(*PurePosixPath(info.filename).parts)
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(info) as src, target.open('xb') as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)
    try:
        manifest = json.loads((destination / 'release-manifest.json').read_text('utf-8-sig'))
        _check_channel(manifest, release_channel())
        entry = manifest['entrypoint']
        if (manifest.get('product') != PRODUCT or manifest.get('version') != version or
                not isinstance(entry, str) or not re.fullmatch(r'[^/\\:]+\.exe', entry, re.I) or
                not (destination / entry).is_file()):
            raise ProductUpdateError('发行清单与此产品、版本或启动文件不一致。')
    except (OSError, ValueError, KeyError, TypeError) as exc:
        if isinstance(exc, ProductUpdateError):
            raise
        raise ProductUpdateError('ZIP 根目录缺少有效的 release-manifest.json。') from exc
    return entry


def _file_hash(path):
    hasher = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            hasher.update(block)
    return hasher.hexdigest()


def _tree_hashes(directory):
    result = {}
    for path in directory.rglob('*'):
        if path.is_symlink():
            raise ProductUpdateError('已准备版本中存在符号链接。')
        if path.is_file() and path.name != '.verified-update.json':
            result[path.relative_to(directory).as_posix()] = _file_hash(path)
    return result


def prepare_release(release, parent=None, fetch=None):
    """Download and validate, then atomically expose a new directory; never run it."""
    fetch = fetch or _download
    token = validate_version(release.version)
    check_source_channel(release.source)
    parent = Path(parent).resolve() if parent else installation_root() / 'versions'
    parent.mkdir(parents=True, exist_ok=True)
    if parent.is_relative_to(data_root()):
        raise ProductUpdateError('更新程序目录不能放入本地数据目录。')
    final = parent / token
    try:
        expected = _expected_sha(fetch(release.checksum_url, 4096), release.source.asset_name)
        if release.digest and release.digest.lower() != 'sha256:' + expected:
            raise ProductUpdateError('GitHub 与校验文件的 SHA256 不一致。')
        if final.exists():
            try:
                receipt = json.loads((final / '.verified-update.json').read_text('utf-8'))
                if receipt['sha256'] == expected and receipt['files'] == _tree_hashes(final):
                    manifest = json.loads((final / 'release-manifest.json').read_text('utf-8-sig'))
                    _check_channel(manifest, release_channel())
                    entry = manifest['entrypoint']
                    if (manifest.get('product') == PRODUCT and manifest.get('version') == release.version and
                            isinstance(entry, str) and re.fullmatch(r'[^/\\:]+\.exe', entry, re.I) and
                            (final / entry).is_file()):
                        return final / entry
            except (OSError, ValueError, KeyError, TypeError):
                pass
            raise ProductUpdateError('此版本目录已存在且无法确认完整性；未覆盖，请保留现有版本并联系发行者。')
        with tempfile.TemporaryDirectory(prefix='.bandori-update-', dir=parent) as temporary:
            work = Path(temporary)
            archive = work / 'release.zip'
            with archive.open('xb') as output:
                fetch(release.zip_url, MAX_ZIP, output)
            digest = _file_hash(archive)
            if digest != expected:
                raise ProductUpdateError('ZIP 的 SHA256 校验失败；已保留现有版本。')
            extracted = work / 'program'
            extracted.mkdir()
            entry = _extract(archive, extracted, release.version)
            _atomic_json(extracted / '.verified-update.json', {'sha256': expected, 'files': _tree_hashes(extracted)})
            # rename fails rather than merging into an existing directory.
            os.rename(extracted, final)
            return final / entry
    except (OSError, zipfile.BadZipFile, UnicodeError, RuntimeError) as exc:
        raise ProductUpdateError('更新未准备完成，当前版本未改动：' + str(exc)) from exc


def activate_next_launch(entrypoint, root=None):
    """User-requested pointer change only. A stable launcher reads this next time."""
    root = Path(root or installation_root()).resolve()
    entrypoint = Path(entrypoint).resolve()
    versions = root / 'versions'
    if not entrypoint.is_relative_to(versions) or not entrypoint.is_file():
        raise ProductUpdateError('只能启用安装目录内已经准备好的版本。')
    manifest = json.loads((entrypoint.parent / 'release-manifest.json').read_text('utf-8-sig'))
    validate_version(manifest.get('version'))
    _check_channel(manifest, release_channel(root))
    if (manifest.get('product') != PRODUCT or manifest.get('entrypoint') != entrypoint.name or
            entrypoint.parent.parent != versions or manifest.get('version') != entrypoint.parent.name):
        raise ProductUpdateError('待启用版本的清单无效。')
    receipt = json.loads((entrypoint.parent / '.verified-update.json').read_text('utf-8'))
    if receipt.get('files') != _tree_hashes(entrypoint.parent):
        raise ProductUpdateError('待启用版本的文件已变化，请重新准备。')
    _atomic_json(root / 'active-version.json', {'entrypoint': entrypoint.relative_to(root).as_posix(),
                                             'version': manifest['version']})
