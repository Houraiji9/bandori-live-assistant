"""Seed local catalog metadata and cache requested artwork from the Bestdori public site."""
import os
from pathlib import Path
import queue
import re
import tempfile
import threading
import time
from io import BytesIO
from urllib.request import Request, urlopen

from PIL import Image


def art_file(category, filename):
    from runtime_paths import APP_ROOT, PUBLIC_LIBRARY, RESOURCE_ROOT
    if PUBLIC_LIBRARY:
        return RESOURCE_ROOT / '界面插图' / category / filename
    return APP_ROOT / 'ui/resources/game' / category / filename


def install_seed(bundled, destination):
    """Never replace catalog files supplied by the user or an earlier download."""
    destination.mkdir(parents=True, exist_ok=True)
    for name in ('all.1.json', 'all.5.json'):
        target = destination / name
        if target.exists():
            continue
        data = (bundled / name).read_bytes()
        with tempfile.NamedTemporaryFile(dir=destination, suffix='.part', delete=False) as f:
            temporary = Path(f.name)
            try:
                f.write(data)
            except BaseException:
                f.close()
                temporary.unlink(missing_ok=True)
                raise
        try:
            try:
                if os.name == 'nt':
                    # Windows rename is atomic and refuses an existing target,
                    # including on drives without support for NTFS hard links.
                    os.rename(temporary, target)
                else:
                    os.link(temporary, target)
            except FileExistsError:
                pass
        finally:
            temporary.unlink(missing_ok=True)


def decoration(root, manifest, category, name):
    if category == 'stamp' and name in manifest.get('stamps', {}):
        asset = str(manifest['stamps'][name]['id'])
        if re.fullmatch(r'[0-9]{6}', asset) and re.fullmatch(r'[a-zA-Z0-9_-]+', name):
            return root / '界面插图' / 'stamp' / (name+'.png'), f'https://bestdori.com/assets/cn/stamp/01_rip/stamp_{asset}.png'
    if category == 'band' and name in manifest.get('bands', {}) and re.fullmatch(r'[0-9]{3}',name):
        return root / '界面插图' / 'band' / (name+'.png'), f'https://bestdori.com/assets/cn/band/logo/{name}_rip/logoL.png'
    return None


def jacket(root, sid, name):
    if type(sid) is not int or not 0 < sid < 1000000 or not isinstance(name, str) or not re.fullmatch(r'[a-zA-Z0-9_-]+', name):
        return None
    bucket = 'musicjacket%d' % (((sid + 9)//10)*10)
    rel = f'assets/star/forassetbundle/startapp/musicjacket/{bucket}/{name}/jacket.png'
    url = f'https://bestdori.com/assets/jp/musicjacket/{bucket}_rip/assets-star-forassetbundle-startapp-musicjacket-{bucket}-{name}-jacket.png'
    return root / rel, url


def fetch_art(target, url):
    if target.is_file():
        return
    limit = 4 * 1024 * 1024
    with urlopen(Request(url, headers={'User-Agent':'BandoriLiveAssistant/1.0'}), timeout=8) as response:
        data = response.read(limit+1)
    if len(data)>limit or not data.startswith(b'\x89PNG\r\n\x1a\n'):
        raise ValueError('未收到有效 PNG')
    with Image.open(BytesIO(data)) as im:
        if im.format!='PNG' or max(im.size)>4096:
            raise ValueError('封面尺寸无效')
        im.verify()
    target.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent,suffix='.part',delete=False) as out:
        temporary=Path(out.name)
        try:
            out.write(data)
            out.close()
            os.replace(temporary,target)
        finally:
            out.close()
            temporary.unlink(missing_ok=True)


class ArtworkDownloads:
    """GUI submissions are nonblocking. Only requested images enter the shared cache."""
    def __init__(self, notify):
        self.notify=notify
        self.pending=set()
        self.retry_after={}
        self.jobs=queue.Queue(maxsize=128)
        self.lock=threading.Lock()
        self.thread=None

    def request(self, item):
        if not item:
            return None
        path, url=item
        if path.is_file():
            return path
        with self.lock:
            if path in self.pending or time.monotonic()<self.retry_after.get(path,0) or self.jobs.full():
                return None
            self.pending.add(path)
            self.jobs.put_nowait(item)
            if self.thread is None:
                self.thread=threading.Thread(target=self._work,name='public-artwork',daemon=True)
                self.thread.start()
        return None

    def _work(self):
        while True:
            try:
                path,url=self.jobs.get(timeout=5)
            except queue.Empty:
                with self.lock:
                    if self.jobs.empty():
                        self.thread=None
                        return
                continue
            try:
                fetch_art(path,url)
                self.notify()
            except (OSError, ValueError, RuntimeError):
                with self.lock:
                    self.retry_after[path]=time.monotonic()+120
            finally:
                with self.lock:
                    self.pending.discard(path)
                self.jobs.task_done()
