"""游戏素材层：运行时从本机已有的游戏数据读取曲绘和角色插图。

* 内置素材从自用版 runtime_assets 读取；缺少文件或 Pillow 时返回 None，页面回退到
  纯色块 / 图标 / 示意图，界面布局不能依赖素材一定存在。
* 用户可以在「用户素材目录」（默认 自用版\\本地数据\\素材）放同名文件覆盖或补充：
      jackets\\<歌曲ID>.png        曲绘
      mascot_alert.png             提醒类插图（错误、需要修复、未连接）
      mascot_calm.png              空状态插图（暂无记录）
      bands\\<乐队ID>.png          乐队标志（预留）
* 每个尺寸只解码一次并缓存 PhotoImage；Tk 需要保持引用，所以缓存同时充当引用表。
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

try:
    from PIL import Image, ImageDraw, ImageTk
except ImportError:  # 没有 Pillow：所有方法返回 None
    Image = ImageDraw = ImageTk = None  # type: ignore[assignment]

JACKET_DIR = Path('assets/star/forassetbundle/startapp/musicjacket')
MASCOTS = {'alert': 'resources/log_bg.png', 'calm': 'resources/songlist_bg.png'}


def install_window_icon(root) -> None:
    """Own app mark, independent of unavailable game assets and icon fonts."""
    import tkinter as tk
    icon = tk.PhotoImage(master=root, width=32, height=32)
    icon.put('#EE3785', to=(0, 0, 32, 32))
    for box in ((12, 8, 15, 24), (23, 6, 26, 22), (12, 6, 26, 10),
                (7, 21, 15, 27), (18, 19, 26, 25)):
        icon.put('#FFFFFF', to=box)
    root.iconphoto(True, icon)
    root._app_icon = icon
    icon_path = Path(__file__).resolve().parent / 'resources' / 'app.ico'
    if icon_path.is_file():
        try:
            root.iconbitmap(default=str(icon_path))
            root.iconbitmap(str(icon_path))
        except tk.TclError:
            pass


class Assets:
    def __init__(self, dirs: Dict[str, str], scale: float = 1.0, master=None) -> None:
        self.master = master
        self.game = Path(dirs['game_data']) if dirs.get('game_data') else None
        self.user = Path(dirs['user']) if dirs.get('user') else None
        self.scale = scale
        self._names: Optional[Dict[int, str]] = None
        self._src: Dict[str, Any] = {}
        self._tk: Dict[Tuple[Any, ...], Any] = {}
        self._jacket_paths: Dict[int, Optional[Path]] = {}

    @property
    def enabled(self) -> bool:
        return Image is not None and (self.game is not None or self.user is not None)

    # ---- 文件定位 --------------------------------------------------------
    def _jacket_names(self) -> Dict[int, str]:
        if self._names is None:
            self._names = {}
            try:
                data = json.loads((self.game / 'all.5.json').read_text('utf-8')) if self.game else {}
                for sid, entry in data.items():
                    names = [x for x in entry.get('jacketImage', []) if x]
                    if names and sid.isdigit():
                        self._names[int(sid)] = names[0]
            except (OSError, ValueError, AttributeError):
                pass
        return self._names

    def jacket_file(self, song_id: int) -> Optional[Path]:
        if song_id in self._jacket_paths:
            return self._jacket_paths[song_id]
        path = self._find_jacket(song_id)
        self._jacket_paths[song_id] = path
        return path

    def _find_jacket(self, song_id: int) -> Optional[Path]:
        if self.user is not None:
            p = self.user / 'jackets' / ('%d.png' % song_id)
            if p.is_file():
                return p
        name = self._jacket_names().get(int(song_id))
        if not name or self.game is None:
            return None
        root = self.game / JACKET_DIR
        bucket = root / ('musicjacket%d' % (int(math.ceil(song_id / 10.0)) * 10)) / name / 'jacket.png'
        if bucket.is_file():
            return bucket
        found = next(iter(root.glob('*/%s/jacket.png' % name)), None) if root.is_dir() else None
        return found

    def mascot_file(self, kind: str) -> Optional[Path]:
        if self.user is not None:
            p = self.user / ('mascot_%s.png' % kind)
            if p.is_file():
                return p
        rel = MASCOTS.get(kind)
        if rel and self.game is not None and (self.game / rel).is_file():
            return self.game / rel
        return None

    # ---- 图像 ------------------------------------------------------------
    def _open(self, path: Optional[Path]) -> Any:
        if Image is None or path is None:
            return None
        key = str(path)
        if key not in self._src:
            try:
                self._src[key] = Image.open(path).convert('RGBA')
            except OSError:
                self._src[key] = None
        return self._src[key]

    def _photo(self, key: Tuple[Any, ...], img: Any, size: int, radius: int = 0, fit: str = 'cover') -> Any:
        if img is None:
            return None
        if key in self._tk:
            return self._tk[key]
        px = max(1, int(round(size * self.scale)))
        if fit == 'contain':
            im = img.copy()
            im.thumbnail((px, px), Image.LANCZOS)
        else:
            im = img.resize((px, px), Image.LANCZOS)
        if radius:
            mask = Image.new('L', im.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, im.size[0] - 1, im.size[1] - 1),
                                                   radius=int(radius * self.scale), fill=255)
            alpha = im.getchannel('A')
            from PIL import ImageChops
            im.putalpha(ImageChops.multiply(alpha, mask))
        photo = ImageTk.PhotoImage(im, master=self.master)
        self._tk[key] = photo
        return photo

    def jacket(self, song_id: Optional[int], size: int, radius: int = 6) -> Any:
        """曲绘 PhotoImage（size 为逻辑像素，内部按 DPI 放大）；没有则 None。"""
        if song_id is None or not self.enabled:
            return None
        return self._photo(('jacket', song_id, size, radius), self._open(self.jacket_file(int(song_id))), size, radius)

    def jacket_pil(self, song_id: Optional[int]) -> Any:
        if song_id is None or not self.enabled:
            return None
        return self._open(self.jacket_file(int(song_id)))

    def hero_image(self, song_id, w, h, base, accent):
        """Shared Pillow artwork for Qt and Tk banners."""
        if Image is None:
            return None
        from PIL import ImageFilter

        def rgb(c: str) -> Tuple[int, int, int]:
            return int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)

        src = self._open(self.jacket_file(int(song_id))) if song_id is not None and self.enabled else None
        if src is not None:
            im = src.convert('RGB')
            sw, sh = im.size
            target = w / float(h)
            if sw / float(sh) > target:
                cw = int(sh * target)
                im = im.crop(((sw - cw) // 2, 0, (sw - cw) // 2 + cw, sh))
            else:
                ch = int(sw / target)
                top = max(0, int((sh - ch) * 0.35))
                im = im.crop((0, top, sw, top + ch))
            small = im.resize((max(8, w // 6), max(8, h // 6)), Image.BILINEAR).filter(ImageFilter.GaussianBlur(3))
            im = small.resize((w, h), Image.BICUBIC)
            shade = Image.new('RGB', (w, h), rgb(base))
            # 左 82% → 右 45% 的深色遮罩
            grad = Image.linear_gradient('L').rotate(90).resize((w, h))
            mask = grad.point(lambda v: int(209 - v * 0.45))
            im = Image.composite(shade, im, mask)
        else:
            im = Image.new('RGB', (w, h), rgb(base))
            tint = Image.new('RGB', (w, h), rgb(accent))
            grad = Image.linear_gradient('L').rotate(90).resize((w, h))
            im = Image.composite(tint, im, grad.point(lambda v: int(v * 0.35)))
        return im

    def hero_bg(self, song_id: Optional[int], w: int, h: int, radius: int, outer: str, base: str, accent: str) -> Any:
        """头图底图：曲绘裁成横幅 → 模糊 → 压暗（左深右浅，保证白字可读）→ 圆角。

        没有曲绘时用 base→accent 的斜向渐变。w/h/radius 为实际像素。
        """
        if Image is None:
            return None
        key = ('hero', song_id, w, h, radius, outer, base, accent)
        if key in self._tk:
            return self._tk[key]
        im = self.hero_image(song_id, w, h, base, accent)
        # 圆角（4 倍超采样抗锯齿）
        s = 3
        m = Image.new('L', (w * s, h * s), 0)
        ImageDraw.Draw(m).rounded_rectangle((0, 0, w * s - 1, h * s - 1), radius=radius * s, fill=255)
        m = m.resize((w, h), Image.LANCZOS)
        out = Image.new('RGB', (w, h), outer)
        out.paste(im, (0, 0), m)
        photo = ImageTk.PhotoImage(out, master=self.master)
        # 头图尺寸随窗口变化，只保留最近几张，避免缓存无限增长
        heroes = [k for k in self._tk if k and k[0] == 'hero']
        if len(heroes) > 12:
            for k in heroes[:6]:
                self._tk.pop(k, None)
        self._tk[key] = photo
        return photo

    def mascot(self, kind: str, size: int) -> Any:
        """角色插图：alert（提醒、错误）或 calm（空状态）。"""
        if not self.enabled:
            return None
        return self._photo(('mascot', kind, size), self._open(self.mascot_file(kind)), size, 0, 'contain')
