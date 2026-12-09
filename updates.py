"""Bounded downloads from fixed public Bestdori API endpoints only.

Storage: overlay/all.5.json and overlay/charts/{id}/{difficulty}.json.
Recreate SongBook(data_root, overlay) after updates. UI should expose catalog
entries with unavailable local charts and offer an explicit download action.
No unknown URLs, redirects, archives, executable downloads or original core.
"""
import json
import math
import os
import shutil
import subprocess
import queue
import threading
from pathlib import Path
import tempfile
import time
import urllib.error
import urllib.request

from songbook import ChartError, DIFFICULTIES, compile_bestdori, cache_bestdori_ssmc

CATALOG_URL = 'https://bestdori.com/api/songs/all.5.json'
CATALOG_LIMIT = 20 * 1024 * 1024
CHART_LIMIT = 8 * 1024 * 1024
SOCKET_TIMEOUT = 10
TOTAL_TIMEOUT = 30


class UpdateError(ValueError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise UpdateError('拒绝跳转至其他下载地址')


def _cancelled(stop):
    if stop is not None and stop.is_set():
        raise UpdateError('操作已停止')


def _fetch_urllib(url, limit, stop=None):
    _cancelled(stop)
    # All callers construct URLs internally; a second guard prevents accidental
    # reuse with arbitrary hosts or HTTP.
    if url != CATALOG_URL:
        import re
        if not re.fullmatch(r'https://bestdori\.com/api/charts/[1-9][0-9]{0,7}/(?:easy|normal|hard|expert|special)\.json', url):
            raise UpdateError('不允许的下载地址')
    request = urllib.request.Request(url, headers={
        'User-Agent': 'IndependentSongBook/1.0', 'Accept': 'application/json',
        'Accept-Encoding': 'identity'})
    opener = urllib.request.build_opener(_NoRedirect())
    started = time.monotonic()
    try:
        with opener.open(request, timeout=SOCKET_TIMEOUT) as response:
            size = response.headers.get('Content-Length')
            if size is not None and int(size) > limit:
                raise UpdateError('下载文件过大')
            chunks, total = [], 0
            while True:
                _cancelled(stop)
                if time.monotonic() - started > TOTAL_TIMEOUT:
                    raise UpdateError('下载总时长超时')
                # read1 performs at most one underlying read, allowing the
                # monotonic deadline to be checked even for a slow sender.
                reader = getattr(response, 'read1', response.read)
                part = reader(min(65536, limit + 1 - total))
                if not part:
                    break
                total += len(part)
                if total > limit:
                    raise UpdateError('下载文件过大')
                chunks.append(part)
            return b''.join(chunks)
    except (OSError, urllib.error.URLError, ValueError) as exc:
        if isinstance(exc, UpdateError):
            raise
        raise UpdateError('下载失败：' + str(exc)) from exc


def _fetch(url, limit, stop=None):
    try:
        return _fetch_urllib(url, limit, stop)
    except UpdateError as exc:
        # Windows system TLS/proxy access can succeed when urllib fails.
        # Keep the same fixed URLs and bounds; do not infer the failure cause.
        if not isinstance(exc.__cause__, (OSError, urllib.error.URLError)):
            raise
        curl = shutil.which('curl.exe') or shutil.which('curl')
        if not curl:
            raise
        _cancelled(stop)
        return _fetch_curl(curl, url, limit, stop)


def _fetch_curl(curl, url, limit, stop=None):
    """Bound stdout ourselves, including curl versions predating streaming caps.

    curl appends a small HTTP status trailer after the body. At most limit plus
    that fixed trailer and one sentinel byte are read, independent of headers.
    No response body is written to disk before validation.
    """
    _cancelled(stop)
    marker = b'\nBESTDORI_HTTP_STATUS:'
    cap = limit + len(marker) + 3
    process = subprocess.Popen([
        curl, '--disable', '--fail', '--proto', '=https', '--max-redirs', '0',
        '--connect-timeout', str(SOCKET_TIMEOUT), '--max-time', str(TOTAL_TIMEOUT),
        '--max-filesize', str(limit), '--silent', '--show-error',
        '--write-out', marker.decode('ascii') + '%{http_code}', '--output', '-', url],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    chunks = queue.Queue(maxsize=2)
    finished = threading.Event()
    errors = bytearray()

    def publish(item):
        while not finished.is_set():
            try:
                chunks.put(item, timeout=.05)
                return
            except queue.Full:
                pass

    def read_body():
        try:
            total = 0
            reader = getattr(process.stdout, 'read1', process.stdout.read)
            while not finished.is_set() and total <= cap:
                chunk = reader(min(65536, cap + 1 - total))
                if not chunk:
                    break
                total += len(chunk)
                publish(chunk)
            publish(None)
        except (OSError, ValueError) as exc:
            publish(exc)

    def drain_errors():
        try:
            reader = getattr(process.stderr, 'read1', process.stderr.read)
            while not finished.is_set():
                part = reader(4096)
                if not part:
                    break
                if len(errors) < 4096:
                    errors.extend(part[:4096-len(errors)])
        except (OSError, ValueError):
            pass

    readers = [threading.Thread(target=read_body, daemon=True),
               threading.Thread(target=drain_errors, daemon=True)]
    started = time.monotonic()
    body = bytearray()
    try:
        for reader in readers:
            reader.start()
        while True:
            _cancelled(stop)
            if time.monotonic() - started > TOTAL_TIMEOUT:
                raise UpdateError('Official download total timeout')
            try:
                part = chunks.get(timeout=.05)
            except queue.Empty:
                continue
            if part is None:
                break
            if isinstance(part, Exception):
                raise UpdateError('Official download pipe failed') from part
            if len(body) + len(part) > cap:
                raise UpdateError('Official download exceeds size limit')
            body.extend(part)
        while process.poll() is None:
            _cancelled(stop)
            if time.monotonic() - started > TOTAL_TIMEOUT:
                raise UpdateError('Official download total timeout')
            try:
                process.wait(timeout=.05)
            except subprocess.TimeoutExpired:
                continue
        readers[1].join(timeout=.2)
        if process.returncode:
            raise UpdateError('System download failed: ' + errors.decode('utf-8', errors='replace'))
        payload, separator, status = body.rpartition(marker)
        if not separator or status != b'200':
            raise UpdateError('Unexpected official download HTTP status: ' + status.decode('ascii', errors='replace'))
        if len(payload) > limit:
            raise UpdateError('Official download exceeds size limit')
        _cancelled(stop)
        return bytes(payload)
    finally:
        finished.set()
        if process.poll() is None:
            process.kill()
            process.wait(timeout=2)
        for reader in readers:
            if reader.ident is not None:
                reader.join(timeout=.5)
        process.stdout.close()
        process.stderr.close()



def _json(raw):
    try:
        return json.loads(raw.decode('utf-8-sig'), parse_constant=lambda value:
                          (_ for _ in ()).throw(ValueError('非有限数值')))
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise UpdateError('不是有效的 UTF-8 JSON') from exc


def _atomic_json(path, raw):
    data = json.dumps(raw, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(dir=str(path.parent), prefix='.' + path.name + '.',
                                         suffix='.tmp', delete=False) as target:
            name = target.name
            target.write(data)
            target.flush()
            os.fsync(target.fileno())
        os.replace(name, str(path))
    finally:
        if name is not None and os.path.exists(name):
            os.unlink(name)
    return path


def _target(overlay, sid, difficulty):
    if isinstance(sid, bool) or not str(sid).isdigit() or not 1 <= int(sid) <= 99999999:
        raise UpdateError('无效歌曲 ID')
    if difficulty not in DIFFICULTIES:
        raise UpdateError('无效难度')
    return Path(overlay) / 'charts' / str(int(sid)) / (difficulty + '.json')


def _validate_chart(raw):
    """Bound interpolation work before calling the chart compiler."""
    notes = raw.get('chart', raw.get('notes')) if isinstance(raw, dict) else raw
    if not isinstance(notes, list) or not 1 <= len(notes) <= 25000:
        raise UpdateError('谱面记录数无效或超过上限')
    try:
        tempos = [float(note['bpm']) for note in notes if isinstance(note, dict)
                  and 'bpm' in note]
        if not tempos or not all(math.isfinite(bpm) and bpm >= 1 for bpm in tempos):
            raise UpdateError('谱面 BPM 无效')
        spans = 0.0
        points = 0
        for note in notes:
            if not isinstance(note, dict):
                raise UpdateError('谱面记录无效')
            connections = note.get('connections', [])
            if not isinstance(connections, list):
                raise UpdateError('谱面连接点无效')
            points += len(connections)
            beats = [float(point['beat']) for point in connections]
            if not all(math.isfinite(beat) and 0 <= beat <= 100000 for beat in beats):
                raise UpdateError('谱面连接点拍数无效')
            spans += sum(max(0, right - left) for left, right in zip(beats, beats[1:]))
        if points > 50000 or spans * 60 * 120 / min(tempos) > 500000:
            raise UpdateError('谱面插值工作量超过上限')
        events = compile_bestdori(raw)
        if not events or events[-1].t > 3600 or any(event.finger >= 10 for event in events):
            raise UpdateError('空谱面、时长过长或触点超过十指')
    except (ChartError, KeyError, TypeError, ValueError, OverflowError) as exc:
        if isinstance(exc, UpdateError):
            raise
        raise UpdateError('谱面验证失败：' + str(exc)) from exc


def update_catalog(overlay, stop=None) -> int:
    raw = _json(_fetch(CATALOG_URL,CATALOG_LIMIT,stop))
    if not isinstance(raw, dict) or not raw or len(raw) > 100000:
        raise UpdateError('歌曲目录结构无效')
    for sid, info in raw.items():
        if not sid.isascii() or not sid.isdigit() or not 1 <= int(sid) <= 99999999:
            raise UpdateError('歌曲目录 ID 无效')
        if not isinstance(info, dict):
            raise UpdateError('歌曲目录条目无效')
        titles = info.get('musicTitle')
        if not isinstance(titles, list) or not all(title is None or isinstance(title, str) for title in titles):
            raise UpdateError('歌曲标题格式无效')
    _cancelled(stop)
    _atomic_json(Path(overlay) / 'all.5.json', raw)
    return len(raw)


def download_chart(overlay, sid, difficulty, stop=None) -> Path:
    _cancelled(stop)
    target = _target(overlay, sid, difficulty)
    if target.is_file():
        # Only missing charts are downloaded. Existing invalid data is surfaced
        # rather than silently overwritten or treated as playable.
        _validate_chart(_json(_read_local(target)))
        cache_bestdori_ssmc(target, Path(overlay) / 'generated-ssmc' / str(int(sid)) / (difficulty + '.ssmc'))
        return target
    url = 'https://bestdori.com/api/charts/%d/%s.json' % (int(sid), difficulty)
    raw = _json(_fetch(url,CHART_LIMIT,stop))
    _validate_chart(raw)
    _cancelled(stop)
    result = _atomic_json(target, raw)
    cache_bestdori_ssmc(result, Path(overlay) / 'generated-ssmc' / str(int(sid)) / (difficulty + '.ssmc'))
    return result


def _read_local(path):
    with Path(path).open('rb') as source:
        raw = source.read(CHART_LIMIT + 1)
    if len(raw) > CHART_LIMIT:
        raise UpdateError('本地谱面文件过大')
    return raw


def import_chart(overlay, sid, difficulty, path) -> Path:
    target = _target(overlay, sid, difficulty)
    raw = _json(_read_local(path))
    _validate_chart(raw)
    return _atomic_json(target, raw)
