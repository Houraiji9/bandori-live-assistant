"""设备：扫描、选择、连接 / 断开；区服；启动或切换游戏。"""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk
from typing import Optional, Tuple

from ..model import REGION_NAMES, Store
from ..theme import ICON
from ..widgets import KV, Btn, Card, Dot, Pill, Segmented, Table, divider, field
from .base import Page

GAME_STATE = {'foreground': ('游戏在前台', 'success'), 'background': ('游戏在后台', 'warning'),
              'starting': ('正在启动…', 'info'), 'not_running': ('游戏未运行', 'neutral'), 'unknown': ('未知', 'neutral')}


class DevicePage(Page):
    key, nav, icon = 'device', '设备', ICON.device
    title = '设备'
    subtitle = '扫描并连接 MuMu 模拟器或安卓手机，选择区服，启动或切换游戏。'

    def build(self, body: tk.Frame) -> None:
        t, c = self.t, self.t.c
        body.columnconfigure(0, weight=3, uniform='dev')
        body.columnconfigure(1, weight=2, uniform='dev')
        left = self.col(body)
        left.grid(row=0, column=0, sticky='nsew', padx=(0, t.px(16)))
        right = self.col(body)
        right.grid(row=0, column=1, sticky='nsew')

        # ---- 扫描与选择
        card = Card(left, t, '扫描与选择设备', ICON.refresh, '先打开 MuMu 或接好手机，再扫描。')
        card.pack(fill='both', expand=True)
        b = card.body
        row = tk.Frame(b, bg=card.bg)
        row.pack(fill='x')
        self.source = tk.StringVar(value=self.s.device.source)
        Segmented(row, t, ['MuMu 模拟器', '安卓手机'], self.source, command=self._source).pack(side='left')
        self.scan_btn = Btn(row, t, '扫描设备', icon=ICON.refresh, command=self._scan)
        self.scan_btn.pack(side='right')
        self.source_hint = tk.Label(b, text='', font=t.f['small'], fg=c['text2'], bg=card.bg, anchor='w', justify='left')
        self.source_hint.pack(fill='x', pady=(t.px(10), t.px(10)))
        self.table = Table(b, t, [('name', '设备', 220, 'w', True), ('serial', '序列号 / 地址', 150, 'w', False, 'mono'),
                                  ('res', '分辨率', 90, 'w', False, 'num'), ('state', '状态', 84, 'center', False, 'pill')],
                           height=5, on_select=lambda iid: self._sync_buttons(), empty='尚未扫描。点「扫描设备」查找可连接的设备。',
                           on_open=lambda iid: self._connect(), art=self.ctx.assets.mascot('calm', 72))
        self.table.pack(fill='both', expand=True)
        acts = tk.Frame(b, bg=card.bg)
        acts.pack(fill='x', pady=(t.px(12), 0))
        self.connect_btn = Btn(acts, t, '连接所选设备', icon=ICON.link, variant='primary', command=self._connect)
        self.connect_btn.pack(side='left')
        self.disconnect_btn = Btn(acts, t, '断开', icon=ICON.power, command=self.b.disconnect)
        self.disconnect_btn.pack(side='left', padx=(t.px(8), 0))
        manual = tk.Frame(acts, bg=card.bg)
        manual.pack(side='right')
        tk.Label(manual, text='手动地址', font=t.f['small'], fg=c['text2'], bg=card.bg).pack(side='left', padx=(0, t.px(6)))
        self.manual = tk.StringVar()
        ttk.Entry(manual, textvariable=self.manual, width=18).pack(side='left')
        Btn(manual, t, '连接', size='md', command=self._connect_manual,
            tip='例如 127.0.0.1:16384 或 USB 序列号').pack(side='left', padx=(t.px(6), 0))

        # ---- 连接状态
        st = Card(right, t, '连接状态', ICON.link)
        st.pack(fill='x')
        top = tk.Frame(st.body, bg=st.bg)
        top.pack(fill='x', pady=(0, t.px(12)))
        self.big_dot = Dot(top, t, 'neutral', 14)
        self.big_dot.pack(side='left')
        self.big = tk.Label(top, text='未连接', font=t.f['title_l'], fg=c['text'], bg=st.bg)
        self.big.pack(side='left', padx=(t.px(10), 0))
        self.mascot = tk.Label(top, bg=st.bg, image=self.ctx.assets.mascot('alert', 44) or '')
        self.kv = KV(st.body, t, ['设备名称', '序列号', '分辨率', '当前区服', '画面传输', '触控方式', '已连接'])
        self.kv.pack(fill='x')

        # ---- 区服与游戏
        gm = Card(right, t, '区服与游戏', ICON.game)
        gm.pack(fill='x', pady=(t.px(16), 0))
        f = field(gm.body, t, '目标区服')
        f.pack(fill='x')
        self.region = tk.StringVar(value=self.s.device.region)
        Segmented(f.slot, t, [('cn', '国服'), ('jp', '日服')], self.region, command=self.b.set_region, fill=True).pack(fill='x')
        line = tk.Frame(gm.body, bg=gm.bg)
        line.pack(fill='x', pady=(t.px(14), 0))
        tk.Label(line, text='游戏状态', font=t.f['small_b'], fg=c['text2'], bg=gm.bg).pack(side='left')
        self.game_pill = Pill(line, t, '未知', 'neutral', dot=True)
        self.game_pill.pack(side='right')
        acts = tk.Frame(gm.body, bg=gm.bg)
        acts.pack(fill='x', pady=(t.px(14), 0))
        acts.columnconfigure(0, weight=1, uniform='g')
        acts.columnconfigure(1, weight=1, uniform='g')
        self.launch_btn = Btn(acts, t, '启动游戏', icon=ICON.play, command=lambda: self.b.launch_game(self.region.get()))
        self.launch_btn.grid(row=0, column=0, sticky='ew', padx=(0, t.px(4)))
        self.switch_btn = Btn(acts, t, '切换区服并启动', icon=ICON.switch, command=self._switch)
        self.switch_btn.grid(row=0, column=1, sticky='ew', padx=(t.px(4), 0))
        tk.Label(gm.body, text='国服对邦入口为竞演演出，5v5 使用国服。按钮模板按区服分别保存。', font=t.f['small'],
                 fg=c['text3'], bg=gm.bg, anchor='w', justify='left', wraplength=t.px(320)).pack(fill='x', pady=(t.px(12), 0))
        self.s.on('device', self.refresh)

    # ---- 操作 ------------------------------------------------------------
    def _source(self, value: str) -> None:
        self.refresh()
        self.b.scan(value)

    def _scan(self) -> None:
        self.b.scan(self.source.get())

    def _connect(self) -> None:
        iid = self.table.selected()
        if iid:
            self.b.connect(iid, self.source.get())

    def _connect_manual(self) -> None:
        if self.manual.get().strip():
            self.b.connect(self.manual.get().strip(), self.source.get())

    def _switch(self) -> None:
        other = 'jp' if self.region.get() == 'cn' else 'cn'
        self.region.set(other)
        self.b.set_region(other)
        self.b.launch_game(other)

    def _sync_buttons(self) -> None:
        d = self.s.device
        iid = self.table.selected()
        sel = next((x for x in d.scanned if x.serial == iid), None)
        busy = d.status in ('connecting', 'scanning')
        self.connect_btn.set_enabled(bool(sel) and not busy and sel.state != '已连接')
        self.disconnect_btn.set_enabled(d.connected)
        self.scan_btn.set_enabled(not busy)
        self.scan_btn.set_text('扫描中…' if d.status == 'scanning' else '扫描设备')
        self.launch_btn.set_enabled(d.connected and d.game != 'starting')
        self.switch_btn.set_enabled(d.connected and d.game != 'starting')

    def refresh(self) -> None:
        t, c, d = self.t, self.t.c, self.s.device
        if self.source.get() != d.source and d.status != 'disconnected':
            self.source.set(d.source)
        if self.region.get() != d.region:
            self.region.set(d.region)
        if self.source.get() == '安卓手机':
            hint = '开启开发者选项中的 USB 调试并允许本机授权。手机只支持「单曲」模式，请等暂停图标出现后再开始。'
        else:
            hint = '先打开 MuMu 和游戏。首次使用建议 1280×720 横屏；多开时每个实例地址不同。'
        self.source_hint.configure(text=hint, wraplength=t.px(560))
        rows = []
        for x in d.scanned:
            tone = 'ok' if x.state == '已连接' else 'bad' if x.state in ('未授权', '离线') else ''
            rows.append((x.serial, (x.name, x.serial, x.resolution, x.state), tone))
        self.table.set_rows(rows)
        if d.device and not self.table.selected():
            self.table.select(d.device.serial)
        status = {'connected': ('已连接', 'success'), 'connecting': ('连接中…', 'info'), 'scanning': ('扫描中…', 'info'),
                  'error': ('连接失败', 'danger')}.get(d.status, ('未连接', 'neutral'))
        if d.status == 'scanning' and d.device:
            status = ('已连接', 'success')
        self.big.configure(text=status[0], fg=t.tone(status[1])[0] if status[1] != 'neutral' else c['text'])
        self.big_dot.set(status[1])
        if d.connected or self.mascot.cget('image') == '':
            self.mascot.pack_forget()
        else:
            self.mascot.pack(side='right')
        dev = d.device
        self.kv.set('设备名称', dev.name if dev else '—')
        self.kv.set('序列号', dev.serial if dev else '—')
        self.kv.set('分辨率', dev.resolution if dev else '—')
        self.kv.set('当前区服', REGION_NAMES.get(d.game_region or '', '—') if dev else '—')
        self.kv.set('画面传输', d.transport if dev else '—')
        self.kv.set('触控方式', d.touch if dev else '—')
        self.kv.set('已连接', _since(d.connected_at) if dev and d.connected_at else '—')
        g = GAME_STATE.get(d.game if dev else 'unknown', GAME_STATE['unknown'])
        label = g[0] if not dev or not d.game_region else '%s · %s' % (REGION_NAMES.get(d.game_region, ''), g[0])
        self.game_pill.set(label, g[1])
        self._sync_buttons()

    @classmethod
    def badge(cls, store: Store) -> Optional[Tuple[str, str]]:
        d = store.device
        return ('', 'success') if d.connected else ('', 'neutral')


def _since(ts: float) -> str:
    s = int(time.time() - ts)
    if s < 60:
        return '刚刚'
    if s < 3600:
        return '%d 分钟' % (s // 60)
    return '%d 小时 %d 分' % (s // 3600, s // 60 % 60)
