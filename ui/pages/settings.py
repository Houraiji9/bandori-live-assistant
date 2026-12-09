"""演出设置：轨道几何、检测与触发、滑动时序、触控；保存与默认值。"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Dict, List, Optional, Tuple

from ..drawing import draw_game, fit_16_9
from ..theme import ICON
from ..widgets import Banner, Btn, Card, Dot, Segmented, Slider, Toggle, divider
from .base import Page

# (key, 标签, 说明, 单位, 类型)；类型：ratio = 0–1 小数，ms = 整数毫秒
GROUPS: List[Tuple[str, str, str, List[Tuple[str, str, str, str, str]]]] = [
    ('轨道几何', ICON.region, '坐标为画面比例 0–1。不同分辨率、手机布局和音符皮肤需要各自校准。', [
        ('center', '中央轨位置', '七轨中央的横向位置', '', 'ratio'),
        ('gap', '轨道间距', '相邻两轨中心的横向距离', '', 'ratio'),
        ('touch_y', '判定线位置', '触摸落点所在的高度', '', 'ratio'),
        ('detect_y', '首音符检测位置', '首音符检测高度，应略高于判定线', '', 'ratio'),
    ]),
    ('检测与触发', ICON.flash, '', [
        ('sensitivity', '检测灵敏度', '0–1，越大越容易触发', '', 'ratio'),
        ('delay_ms', '触发延迟', '负值提前发送', 'ms', 'ms'),
        ('tap_hold_ms', '普通点按时长', 'AP 策略中普通点按与孤立点的按住时长', 'ms', 'ms'),
    ]),
    ('滑动时序', ICON.touch, '', [
        ('slide_settle_ms', '滑尾提前到位', '滑尾移动到终点的提前量', 'ms', 'ms'),
        ('slide_head_hold_ms', '短滑起点驻留', '短滑条在起点停留的时长', 'ms', 'ms'),
        ('slide_release_ms', '移动滑尾保持', '移动滑尾到位后保持的时长', 'ms', 'ms'),
    ]),
    ('触控', ICON.mouse, '', [
        ('jitter', '触摸时间抖动', '±毫秒随机偏移，0 为关闭', '±ms', 'ms'),
    ]),
]
FIELD_KEYS = [f[0] for g in GROUPS for f in g[3]]
KIND = {f[0]: f[4] for g in GROUPS for f in g[3]}
LABEL = {f[0]: f[1] for g in GROUPS for f in g[3]}
EXTRA_KEYS = ('backend', 'live_sync')


class SettingsPage(Page):
    key, nav, icon = 'settings', '演出设置', ICON.sliders
    title = '演出设置'
    subtitle = '轨道位置、检测、触发与触控时序。修改后点「保存设置」才会生效。'

    def build(self, body: tk.Frame) -> None:
        t, c = self.t, self.t.c
        # 底部固定操作条（在滚动区外）
        foot = tk.Frame(self, bg=c['surface'])
        foot.pack(side='bottom', fill='x', before=self.scroller)
        divider(foot, t).pack(fill='x', side='top')
        fb = tk.Frame(foot, bg=c['surface'])
        fb.pack(fill='x', padx=t.px(28), pady=t.px(10))
        self.dirty_dot = Dot(fb, t, 'warning', 8)
        self.dirty_dot.pack(side='left')
        self.dirty = tk.Label(fb, text='', font=t.f['base'], fg=c['text2'], bg=c['surface'])
        self.dirty.pack(side='left', padx=(t.px(8), 0))
        self.save_btn = Btn(fb, t, '保存设置', icon=ICON.save, variant='primary', command=self._save)
        self.save_btn.pack(side='right')
        self.revert_btn = Btn(fb, t, '撤销修改', icon=ICON.restore, variant='ghost', command=self._revert)
        self.revert_btn.pack(side='right', padx=(0, t.px(8)))

        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, minsize=t.px(340))
        left = self.col(body)
        left.grid(row=0, column=0, sticky='nsew', padx=(0, t.px(16)))
        right = self.col(body)
        right.grid(row=0, column=1, sticky='nsew')
        self.error = Banner(left, t, 'danger', ICON.error, '有设置无法保存', '')

        draft: Dict[str, object] = self.s.options.pop('_settings_draft', None) or {}  # type: ignore[assignment]
        self.vars: Dict[str, tk.StringVar] = {}
        self.marks: Dict[str, Dot] = {}
        self.entries: Dict[str, ttk.Entry] = {}
        for gi, (title, icon, sub, fields) in enumerate(GROUPS):
            card = Card(left, t, title, icon, sub or None)
            card.pack(fill='x', pady=(0 if gi == 0 else t.px(16), 0))
            grid = tk.Frame(card.body, bg=card.bg)
            grid.pack(fill='x')
            for i in range(2):
                grid.columnconfigure(i, weight=1, uniform='f')
            for i, (key, label, hint, unit, kind) in enumerate(fields):
                cell = tk.Frame(grid, bg=card.bg)
                cell.grid(row=i // 2, column=i % 2, sticky='new', padx=(0 if i % 2 == 0 else t.px(16), 0), pady=(0, t.px(12)))
                head = tk.Frame(cell, bg=card.bg)
                head.pack(fill='x')
                tk.Label(head, text=label, font=t.f['small_b'], fg=c['text2'], bg=card.bg).pack(side='left')
                mark = Dot(head, t, 'accent', 7)
                self.marks[key] = mark
                row = tk.Frame(cell, bg=card.bg)
                row.pack(fill='x', pady=(t.px(4), 0))
                var = tk.StringVar(value=str(draft.get(key, self.s.settings.get(key, ''))))
                var.trace_add('write', lambda *a: self._changed())
                self.vars[key] = var
                e = ttk.Entry(row, textvariable=var, width=10, justify='right')
                e.pack(side='left')
                self.entries[key] = e
                if unit:
                    tk.Label(row, text=unit, font=t.f['small'], fg=c['text2'], bg=card.bg).pack(side='left', padx=(t.px(6), 0))
                if key == 'sensitivity':
                    sc = Slider(row, t, command=self._from_scale)
                    sc.pack(side='left', fill='x', expand=True, padx=(t.px(12), 0))
                    self.scale = sc
                tk.Label(cell, text=hint, font=t.f['small'], fg=c['text3'], bg=card.bg, anchor='w', justify='left',
                         wraplength=t.px(240)).pack(fill='x', pady=(t.px(3), 0))
            if title == '触控':
                tk.Frame(card.body, bg=card.bg, height=t.px(4)).pack(fill='x')
                row = tk.Frame(card.body, bg=card.bg)
                row.pack(fill='x')
                tk.Label(row, text='模拟器触控方式', font=t.f['small_b'], fg=c['text2'], bg=card.bg).pack(anchor='w')
                line = tk.Frame(row, bg=card.bg)
                line.pack(fill='x', pady=(t.px(4), 0))
                self.backend = tk.StringVar(value=str(draft.get('backend', self.s.settings.get('backend', 'minitouch'))))
                self.backend.trace_add('write', lambda *a: self._changed())
                Segmented(line, t, ['scrcpy', 'minitouch', 'mumu_sdk'], self.backend).pack(side='left')
                Btn(line, t, '立即应用', size='sm', command=self._apply_backend,
                    tip='立刻切换已连接模拟器的触控方式；保存设置后下次启动也使用它。').pack(side='left', padx=(t.px(10), 0))
                tk.Label(row, text='手机使用 scrcpy；SDK 为可选实验，尚未验证与鼠标触点共存。', font=t.f['small'], fg=c['text3'],
                         bg=card.bg).pack(anchor='w', pady=(t.px(3), t.px(12)))
                tk.Label(row,text='谱面手势引擎',font=t.f['small_b'],fg=c['text2'],bg=card.bg).pack(anchor='w')
                self.gesture_engine=tk.StringVar(value=str(draft.get('gesture_engine',self.s.settings.get('gesture_engine','标准'))))
                self.gesture_engine.trace_add('write',lambda *a:self._changed())
                Segmented(row,t,['标准','SSM'],self.gesture_engine).pack(anchor='w')
                tk.Label(row,text='SSM 用上游动作演奏本地谱面；微操和 JSON 谱使用标准手势。',font=t.f['small'],fg=c['text3'],bg=card.bg,wraplength=t.px(440),justify='left').pack(anchor='w',pady=(0,t.px(10)))
                config = self.s.settings.get('mumu_sdk') or {}
                self.sdk_root = tk.StringVar(value=str(config.get('root','')))
                self.sdk_index = tk.StringVar(value=str(config.get('index','')))
                self.sdk_confirm = tk.BooleanVar(value=False)
                Btn(row,t,'查找已核验安装目录',size='sm',command=self._find_sdk).pack(anchor='w')
                for label,var in (('MuMu安装根目录',self.sdk_root),('多开器实例编号（不由adb序列号推测）',self.sdk_index)):
                    tk.Label(row,text=label,font=t.f['small'],fg=c['text2'],bg=card.bg).pack(anchor='w')
                    ttk.Entry(row,textvariable=var).pack(fill='x',pady=(0,t.px(5)))
                Toggle(row,t,'已人工核对该编号对应当前所选MuMu',self.sdk_confirm,
                       hint='启用时绑定当前设备和区服；换设备需重新确认。').pack(anchor='w')
                self.live_sync = tk.BooleanVar(value=bool(draft.get('live_sync', self.s.settings.get('live_sync', False))))
                self.live_sync.trace_add('write', lambda *a: self._changed())
                Toggle(card.body, t, '实时画面校时（试验）', self.live_sync,
                       hint='每首重新测首拍。AP 模式根据本局多轨音符调整后续触控；启用匹配的实测开局参考时使用该参考。').pack(anchor='w')

                self.timing_options = {}
                for key, label, hint in (
                    ('precise_wait', '高精度计时', '缩短 Windows 唤醒延迟，按谱面时刻发送触摸。'),
                    ('early_sync', '开局画面校时', '曲目和设备参数匹配时，用已取得 AP 的开局画面作为参考。'),
                ):
                    flag = tk.BooleanVar(value=bool(draft.get(key, self.s.settings.get(key, False))))
                    self.timing_options[key] = flag
                    flag.trace_add('write', lambda *a: self._changed())
                    Toggle(card.body, t, label, flag, hint=hint).pack(anchor='w')

        # ---- 右栏
        dia = Card(right, t, '轨道示意', ICON.eye, '随左侧数值即时变化（示意，不是设备画面）')
        dia.pack(fill='x')
        self.dia = tk.Canvas(dia.body, height=t.px(178), bg=dia.bg, highlightthickness=0)
        self.dia.pack(fill='x')
        self.dia.bind('<Configure>', lambda e: self._draw())
        legend = tk.Frame(dia.body, bg=dia.bg)
        legend.pack(fill='x', pady=(t.px(8), 0))
        for color, text in (('#3FD0E0', '判定线'), ('#F2B84B', '首音符检测'), ('#C38BFF', '中央轨')):
            tk.Frame(legend, bg=color, width=t.px(14), height=t.px(3)).pack(side='left', padx=(0, t.px(5)))
            tk.Label(legend, text=text, font=t.f['small'], fg=c['text2'], bg=dia.bg).pack(side='left', padx=(0, t.px(12)))
        Btn(dia.body, t, '到画面中核对', icon=ICON.screen, size='sm', variant='ghost',
            command=lambda: self.ctx.go('calibrate')).pack(anchor='w', pady=(t.px(8), 0))

        de = Card(right, t, '默认值', ICON.restore, '只填入轨道、灵敏度和延迟六项；保存后生效。')
        de.pack(fill='x', pady=(t.px(16), 0))
        for kind, label in (('emulator', 'MuMu 模拟器默认值'), ('phone', '安卓手机默认值')):
            vals = self.b.defaults(kind)
            row = tk.Frame(de.body, bg=de.bg)
            row.pack(fill='x', pady=(0, t.px(10)))
            Btn(row, t, label, size='sm', command=lambda k=kind: self._defaults(k)).pack(anchor='w')
            tk.Label(row, text='中央 %s · 间距 %s · 判定线 %s · 检测 %s · 灵敏度 %s · 延迟 %s ms' % (
                vals['center'], vals['gap'], vals['touch_y'], vals['detect_y'], vals['sensitivity'], vals['delay_ms']),
                font=t.f['small'], fg=c['text3'], bg=de.bg, anchor='w', justify='left', wraplength=t.px(300)).pack(
                fill='x', pady=(t.px(4), 0))

        ap = Card(right, t, '界面', ICON.screen)
        ap.pack(fill='x', pady=(t.px(16), 0))
        self.theme_var = tk.StringVar(value='深色' if t.dark else '浅色')
        Segmented(ap.body, t, ['浅色', '深色'], self.theme_var, command=self._theme).pack(anchor='w')

        lg = Card(right, t, '运行记录与错误', ICON.history)
        lg.pack(fill='x', pady=(t.px(16), 0))
        self.log_hint = tk.Label(lg.body, text='', font=t.f['small'], fg=c['text2'], bg=lg.bg, anchor='w', justify='left',
                                 wraplength=t.px(300))
        self.log_hint.pack(fill='x')
        Btn(lg.body, t, '查看运行记录', icon=ICON.chevron_right, size='sm', command=lambda: self.ctx.go('logs')).pack(
            anchor='w', pady=(t.px(8), 0))
        self.s.on('settings', self._load)
        self.s.on('logs', self._logs)
        self._logs()

    # ---- 数据 ------------------------------------------------------------
    def _find_sdk(self):
        roots=self.b.mumu_sdk_roots()
        if len(roots)==1:self.sdk_root.set(roots[0])
        else:self.b.log('未唯一找到已核验MuMu目录，请填写安装根目录；实例编号请在多开器核对。','warn')

    def _apply_backend(self):
        try:
            if self.backend.get()=='mumu_sdk':
                self.b.configure_mumu_sdk(self.sdk_root.get(),self.sdk_index.get(),self.sdk_confirm.get())
            self.b.apply_touch_backend(self.backend.get())
        except (ValueError,OSError,RuntimeError) as exc:
            self.b.log('触控方式未应用：'+str(exc),'error')

    def _values(self) -> Dict[str, object]:
        out: Dict[str, object] = {k: v.get().strip() for k, v in self.vars.items()}
        out['backend'] = self.backend.get()
        out['gesture_engine'] = self.gesture_engine.get()
        out['live_sync'] = bool(self.live_sync.get())
        out.update({k: bool(v.get()) for k, v in getattr(self, 'timing_options', {}).items()})
        if hasattr(self, 'theme_var'):
            out['theme'] = self.theme_var.get()
        return out

    def _diff_keys(self) -> List[str]:
        saved = self.s.saved_settings
        vals = self._values()
        out = []
        for k, v in vals.items():
            sv = saved.get(k, '标准' if k=='gesture_engine' else '')
            if isinstance(v, bool):
                if bool(sv) != v:
                    out.append(k)
            elif _norm(str(v)) != _norm(str(sv)):
                out.append(k)
        return out

    def _changed(self) -> None:
        if not hasattr(self, 'save_btn'):
            return
        diff = self._diff_keys()
        for k, mark in self.marks.items():
            if k in diff:
                mark.pack(side='left', padx=(t_px(self.t, 6), 0))
            else:
                mark.pack_forget()
        if diff:
            self.dirty.configure(text='有 %d 项未保存的修改' % len(diff), fg=self.t.c['warning'])
            self.dirty_dot.pack(side='left', before=self.dirty)
        else:
            self.dirty.configure(text='所有修改已保存', fg=self.t.c['text3'])
            self.dirty_dot.pack_forget()
        self.save_btn.set_enabled(bool(diff))
        self.revert_btn.set_enabled(bool(diff))
        try:
            self.scale.set(float(self.vars['sensitivity'].get()))
        except (ValueError, AttributeError, tk.TclError):
            pass
        self._draw()

    def _from_scale(self, v: str) -> None:
        text = ('%.2f' % float(v)).lstrip('0') or '0'
        if self.vars['sensitivity'].get() != text and abs(_f(self.vars['sensitivity'].get()) - float(v)) > 0.004:
            self.vars['sensitivity'].set(text)

    def _validate(self) -> List[str]:
        bad = []
        for k, var in self.vars.items():
            text = var.get().strip()
            ok = True
            try:
                if KIND[k] == 'ratio':
                    ok = 0.0 <= float(text) <= 1.0
                else:
                    ok = -500 <= int(text) <= 500
            except ValueError:
                ok = False
            self.entries[k].state(['invalid'] if not ok else ['!invalid'])
            if not ok:
                bad.append(LABEL[k] + ('（0–1 的小数）' if KIND[k] == 'ratio' else '（−500 到 500 的整数）'))
        return bad

    def _save(self) -> None:
        bad = self._validate()
        if bad:
            self.error.set(text='请修正：' + '、'.join(bad))
            self.error.pack(fill='x', pady=(0, t_px(self.t, 16)), before=self.error.master.winfo_children()[1])
            return
        self.error.pack_forget()
        if self.backend.get()=='mumu_sdk':
            try:self.b.configure_mumu_sdk(self.sdk_root.get(),self.sdk_index.get(),self.sdk_confirm.get())
            except (ValueError,OSError,RuntimeError) as exc:
                self.b.log('SDK设置未保存：'+str(exc),'error');return
        self.b.save_settings(self._values())

    def _revert(self) -> None:
        saved_theme = str(self.s.settings.get('theme', '浅色'))
        self._load()
        if saved_theme != self.theme_var.get():
            self.ctx.set_theme('dark' if saved_theme == '深色' else 'light')

    def _load(self) -> None:
        st = self.s.settings
        for k, var in self.vars.items():
            if var.get() != str(st.get(k, '')):
                var.set(str(st.get(k, '')))
        self.backend.set(str(st.get('backend', 'minitouch')))
        self.gesture_engine.set(str(st.get('gesture_engine','标准')))
        self.live_sync.set(bool(st.get('live_sync', False)))
        for key, flag in self.timing_options.items():
            flag.set(bool(st.get(key, False)))
        self.error.pack_forget()
        self._changed()

    def _defaults(self, kind: str) -> None:
        for k, v in self.b.defaults(kind).items():
            if k in self.vars:
                self.vars[k].set(str(v))

    def _theme(self, value: str) -> None:
        # 主题立即生效（整窗重建）；和其他设置一样，点「保存设置」后才写入。
        self.s.options['_settings_draft'] = self._values()
        self.ctx.set_theme('dark' if value == '深色' else 'light')

    def _logs(self) -> None:
        errors = [e for e in self.s.logs if e.level == 'error']
        warns = [e for e in self.s.logs if e.level == 'warn']
        if errors:
            text = '最近错误（%s）：%s' % (errors[-1].time, errors[-1].text)
        else:
            text = '没有错误。共 %d 条记录，%d 条警告。' % (len(self.s.logs), len(warns))
        self.log_hint.configure(text=text, fg=self.t.c['danger'] if errors else self.t.c['text2'])

    def _draw(self) -> None:
        if not hasattr(self, 'dia'):
            return
        cv = self.dia
        cv.delete('all')
        w, h = cv.winfo_width(), cv.winfo_height()
        if w < 20:
            return
        vals = {k: v.get() for k, v in self.vars.items()}
        safe = {k: (v if _is_ratio(v) else '') for k, v in vals.items()}
        draw_game(cv, fit_16_9(w, h), self.t, safe, {'lanes': True, 'touch': True, 'detect': True, 'center': True},
                  notes=False, title='轨道示意')

    def refresh(self) -> None:
        self._changed()


def _norm(text: str) -> str:
    try:
        return repr(float(text))
    except ValueError:
        return text.strip()


def _f(text: str) -> float:
    try:
        return float(text)
    except ValueError:
        return -1.0


def _is_ratio(text: str) -> bool:
    try:
        return 0.0 < float(text) <= 1.0
    except ValueError:
        return False


def t_px(t: object, n: int) -> int:
    return t.px(n)  # type: ignore[attr-defined]
