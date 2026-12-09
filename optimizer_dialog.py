"""Explicit real-team inputs for the public Bestdori algorithm; no device I/O."""
import json
from pathlib import Path
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from optimizer_official import calculate, card_catalog


def completion_status(on_complete,value):
    """The callback must acknowledge durable save; prediction is not a receipt."""
    if on_complete(value) is not True:
        return False,'未保存、未启用。请查看日志中的运行状态、谱面或保存失败原因。'
    return True,'官网模型预测 %s → %s；%s处偏移。方案已保存，未自动启用。' % (value['baseline_score'],value['score'],len(value['offsets']))


def open_optimizer_dialog(parent, on_complete, *, song_id, difficulty, song_level,
                          cache_dir, chart=None):
    window = tk.Toplevel(parent)
    window.title('Bestdori 公开算法计算')
    window.transient(parent)
    body = ttk.Frame(window, padding=16)
    body.pack(fill='both', expand=True)
    ttk.Label(body, text='曲目 #%s / %s / Lv%s' % (song_id, str(difficulty).upper(), song_level)).grid(row=0, column=0, columnspan=4, sticky='w')
    ttk.Label(body, text='填写实际队伍；从左到右，第3位是队长。卡牌ID可在Bestdori卡牌详情查看。', wraplength=570).grid(row=1, column=0, columnspan=4, sticky='w', pady=8)
    ttk.Label(body, text='位置').grid(row=2, column=0)
    ttk.Label(body, text='实际卡牌ID').grid(row=2, column=1)
    ttk.Label(body, text='技能等级(1–5)').grid(row=2, column=2)
    entries = []
    catalog = []

    def search_card(target):
        dialog = tk.Toplevel(window)
        dialog.title('按卡牌ID、角色或卡名检索')
        query = tk.StringVar()
        ttk.Entry(dialog, textvariable=query, width=65).pack(fill='x', padx=10, pady=8)
        box = tk.Listbox(dialog, width=95, height=18)
        box.pack(fill='both', expand=True, padx=10)
        selected = []
        pending = []
        label = ttk.Label(dialog, text='正在读取官网公开卡牌目录…')
        label.pack()

        def refresh(*args):
            words = query.get().casefold().split()
            selected[:] = [item for item in catalog if all(word in (str(item['card_id'])+' '+item['label']+' '+item['search']).casefold() for word in words)][:300]
            box.delete(0, 'end')
            for item in selected:
                box.insert('end', item['label'])
            label.config(text='显示前%s项；请结合卡名确认，不按角色猜卡。' % len(selected))

        def choose(*args):
            indexes = box.curselection()
            if indexes:
                target.set(str(selected[indexes[0]]['card_id']))
                dialog.destroy()
        ttk.Button(dialog, text='使用所选卡牌', command=choose).pack(pady=8)
        box.bind('<Double-Button-1>', choose)
        query.trace_add('write', refresh)
        if catalog:
            refresh()
        else:
            def load():
                try:
                    pending.append(card_catalog(cache_dir))
                except Exception as exc:
                    pending.append(exc)
            threading.Thread(target=load, daemon=True).start()
            def loaded():
                if not dialog.winfo_exists():
                    return
                if pending:
                    result = pending.pop()
                    if isinstance(result, Exception):
                        label.config(text='目录读取失败：'+str(result))
                    else:
                        catalog[:] = result
                        refresh()
                else:
                    dialog.after(100, loaded)
            dialog.after(100, loaded)

    for i in range(5):
        card, level = tk.StringVar(), tk.StringVar(value='5')
        ttk.Label(body, text=str(i+1)).grid(row=3+i, column=0)
        ttk.Entry(body, textvariable=card, width=15).grid(row=3+i, column=1, padx=5, pady=3)
        ttk.Entry(body, textvariable=level, width=10).grid(row=3+i, column=2)
        ttk.Button(body, text='检索卡名', command=lambda target=card: search_card(target)).grid(row=3+i, column=3)
        entries.append((card, level))
    server, power, order = tk.StringVar(value='CN'), tk.StringVar(), tk.StringVar(value='自动搜索')
    ttk.Label(body, text='服务器').grid(row=8, column=0)
    ttk.Combobox(body, textvariable=server, values=['JP','EN','TW','CN','KR'], state='readonly', width=12).grid(row=8, column=1)
    ttk.Label(body, text='实际综合力').grid(row=9, column=0)
    ttk.Entry(body, textvariable=power, width=15).grid(row=9, column=1)
    ttk.Label(body, text='含实际区域/活动加成；不从卡面估算').grid(row=9, column=2, columnspan=2, sticky='w')
    ttk.Label(body, text='前5次技能顺序').grid(row=10, column=0)
    ttk.Entry(body, textvariable=order, width=18).grid(row=10, column=1)
    ttk.Label(body, text='自动搜索 或 4,1,5,2,3,3；末次须为队长3').grid(row=10, column=2, columnspan=2, sticky='w')
    ap, step = tk.BooleanVar(value=True), tk.StringVar(value='0.5')
    ttk.Checkbutton(body, text='仅在官网PERFECT窗口内搜索', variable=ap).grid(row=11, column=0, columnspan=3, sticky='w')
    ttk.Label(body, text='步长(BD帧)').grid(row=12, column=0)
    ttk.Combobox(body, textvariable=step, values=['0.5','1'], state='readonly', width=12).grid(row=12, column=1)
    ttk.Label(body, text='进阶范围(JSON，可空；BD帧；如 {"tap":[-2,2]})').grid(row=13, column=0, columnspan=4, sticky='w')
    ranges = tk.StringVar()
    ttk.Entry(body, textvariable=ranges, width=70).grid(row=14, column=0, columnspan=4, sticky='ew')
    ttk.Label(body, text='逐判定约束(JSON，可空；编号从1起；如 {"843":[-2,2]})').grid(row=15, column=0, columnspan=4, sticky='w')
    restrictions = tk.StringVar()
    ttk.Entry(body, textvariable=restrictions, width=70).grid(row=16, column=0, columnspan=4, sticky='ew')

    def edit_range():
        dialog = tk.Toplevel(window)
        dialog.title('添加搜索范围（官网BD帧）')
        kind, note = tk.StringVar(value='普通点'), tk.StringVar()
        lo, hi = tk.StringVar(value='-2'), tk.StringVar(value='2')
        kinds = {'普通点':'tap','滑键起点':'slideStart','滑键中继':'slideTick','滑键尾点':'slideEnd','滑键尾甩':'slideFlick','长按起点':'longStart','长按尾点':'longEnd','长按尾甩':'longFlick','甩键':'flick','方向甩键':'directionalFlick'}
        ttk.Label(dialog, text='按类型限制；如填判定编号，则只限制这一判定。').pack(padx=12,pady=8)
        ttk.Combobox(dialog,textvariable=kind,values=list(kinds),state='readonly').pack()
        ttk.Label(dialog,text='判定编号（可空，从1起）').pack()
        ttk.Entry(dialog,textvariable=note).pack()
        ttk.Label(dialog,text='最早 / 最晚 BD帧（1帧=16.667ms，范围须包含0）').pack()
        ttk.Entry(dialog,textvariable=lo).pack()
        ttk.Entry(dialog,textvariable=hi).pack()
        def save():
            try:
                a,b=float(lo.get()),float(hi.get())
                if not -30 <= a <= 0 <= b <= 30:
                    raise ValueError('范围须包含0，且不超过±30帧')
                variable = restrictions if note.get().strip() else ranges
                key = str(int(note.get())) if note.get().strip() else kinds[kind.get()]
                if note.get().strip() and int(key)<1:
                    raise ValueError('编号从1开始')
                data=json.loads(variable.get() or '{}');data[key]=[a,b]
                variable.set(json.dumps(data,ensure_ascii=False))
                dialog.destroy()
            except Exception as exc:
                messagebox.showerror('范围无效',str(exc),parent=dialog)
        ttk.Button(dialog,text='添加/替换此范围',command=save).pack(pady=10)
    ttk.Button(body,text='用表单添加类型/判定范围',command=edit_range).grid(row=17,column=0,columnspan=4,sticky='w')
    ttk.Label(body, text='预测分数不是游戏成绩。等级为游戏技能等级1–5，顺序按队伍位置而非卡ID。\n官网模型技能若重叠，后技能从前技能结束后0.75秒起算；请核对实际模式和顺序。\n同乐队/同属性特殊条件按所选卡牌自动推导。首用下载固定版本公开资料，不读取账号。', wraplength=620).grid(row=18, column=0, columnspan=4, sticky='w', pady=8)
    status = tk.StringVar(value='计算后保存为待启用方案，仍需预检和手动启用。')
    ttk.Label(body, textvariable=status, wraplength=570).grid(row=19, column=0, columnspan=4, sticky='w')
    messages = []
    running = [False]

    def poll():
        if not window.winfo_exists():
            return
        if messages:
            kind, value = messages.pop(0)
            running[0] = False
            button.config(state='normal')
            if kind == 'error':
                status.set('计算失败，未生成方案')
                messagebox.showerror('计算失败', value, parent=window)
            else:
                try:
                    _,message=completion_status(on_complete,value)
                except Exception as exc:
                    status.set('未保存、未启用：'+str(exc))
                    messagebox.showerror('保存失败', str(exc), parent=window)
                    window.after(100,poll)
                    return
                status.set(message)
        window.after(100, poll)

    def start():
        try:
            sequence = order.get().strip()
            parsed_order = None if sequence == '自动搜索' else [int(x.strip()) for x in sequence.replace('> ', ',').replace('>', ',').replace('，', ',').split(',')]
            if parsed_order is not None and len(parsed_order) == 6:
                if parsed_order[-1] != 3:
                    raise ValueError('第6次技能须为队长位置3')
                parsed_order = parsed_order[:5]
            request = dict(song_id=song_id, difficulty=difficulty, song_level=song_level,
                           server=server.get(), total_power=int(power.get()),
                           team=[dict(card_id=int(c.get()), skill_level=int(l.get())) for c,l in entries],
                           skill_order_slots=parsed_order,
                           step=float(step.get()), ap_only=ap.get(),
                           ranges=json.loads(ranges.get() or '{}'), restrictions=json.loads(restrictions.get() or '{}'))
            if chart is not None:
                request['chart'] = chart
        except Exception as exc:
            messagebox.showerror('参数不完整', str(exc), parent=window)
            return
        running[0] = True
        button.config(state='disabled')
        status.set('正在下载校验公开资料并计算；窗口关闭不会应用计算结果。')
        def worker():
            try:
                result = calculate(request, Path(cache_dir), timeout=180)
                messages.append(('ok', result))
            except Exception as exc:
                messages.append(('error', str(exc)))
        threading.Thread(target=worker, daemon=True, name='BestdoriOptimizer').start()

    button = ttk.Button(body, text='按实际队伍计算并送入预检', command=start)
    button.grid(row=20, column=0, columnspan=4, pady=10)
    window.after(100, poll)
    return window
