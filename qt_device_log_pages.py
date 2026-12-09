"""Device and log pages faithful to the accepted Tk layout, using the real backend."""
import time
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget,QFrame,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,
    QLineEdit,QCheckBox,QFormLayout,QButtonGroup,QTextEdit,QHeaderView,QScrollArea)
from PySide6.QtWidgets import QComboBox,QTableWidget,QTableWidgetItem,QAbstractItemView,QApplication

def combo(values):
    box=QComboBox()
    for value in values:
        key,label=value if isinstance(value,tuple) else (value,value)
        box.addItem(label,key)
    return box

class SessionPage(QWidget):
    def __init__(self,ctx):
        super().__init__();self.ctx=ctx;self.b=getattr(ctx,'backend',None) or ctx.b;self.s=getattr(ctx,'store',None) or ctx.s
        self.layout=QVBoxLayout(self);self.heading=QLabel(self.title);self.heading.setObjectName('pageTitle');self.layout.addWidget(self.heading)
        self.hint=QLabel(self.subtitle);self.hint.setWordWrap(True);self.hint.setObjectName('subtitle');self.layout.addWidget(self.hint)
        self.build();self.refresh()
    def invoke(self,fn):
        try:return fn()
        except (ValueError,RuntimeError,OSError,TypeError) as exc:self.b.log(str(exc),'error')
    def button(self,layout,label,fn):
        button=QPushButton(label);button.clicked.connect(lambda checked=False:self.invoke(fn));layout.addWidget(button)
        if label.startswith('连接所选'):button.setObjectName('primary')
        return button
    def busy(self):return self.s.run.phase.active or getattr(self.b,'active',False) is True or getattr(self.b,'_worker_busy',False) is True
    def table(self,layout,headers):
        table=QTableWidget(0,len(headers));table.setHorizontalHeaderLabels(headers);table.setEditTriggers(QAbstractItemView.NoEditTriggers);table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents);table.horizontalHeader().setStretchLastSection(True);layout.addWidget(table);return table
    @staticmethod
    def rows(table,rows):
        signature=tuple(tuple('未知' if v is None else str(v) for v in row) for row in rows);old=getattr(table,'_row_signature',None)
        if old==signature:return
        table._row_signature=signature;append=old is not None and len(signature)>=len(old) and signature[:len(old)]==old
        start=len(old) if append else 0;blocked=table.blockSignals(True);table.setUpdatesEnabled(False)
        try:
            if not append:table.setRowCount(0)
            table.setRowCount(len(signature))
            for i in range(start,len(signature)):
                for j,value in enumerate(signature[i]):table.setItem(i,j,QTableWidgetItem(value))
        finally:table.blockSignals(blocked);table.setUpdatesEnabled(True)



def card(title):
    frame=QFrame();frame.setObjectName('card');layout=QVBoxLayout(frame);layout.setContentsMargins(20,18,20,18);layout.setSpacing(12)
    if title:
        label=QLabel(title);label.setObjectName('cardTitle');layout.addWidget(label)
    return frame,layout


def segments(layout,box,items):
    box.hide();group=QButtonGroup(box);buttons={}
    for value,label in items:
        button=QPushButton(label);button.setCheckable(True);button.setProperty('segment',True);group.addButton(button);layout.addWidget(button);buttons[value]=button
        button.clicked.connect(lambda checked=False,k=value:box.setCurrentIndex(box.findData(k)))
    def sync(*_):
        if box.currentData() in buttons:buttons[box.currentData()].setChecked(True)
    box.currentIndexChanged.connect(sync);sync()
    return buttons


class DevicePage(SessionPage):
    key='device';title='设备';subtitle='扫描并连接 MuMu 或安卓手机，选好区服';topics='device run settings'
    def compact(self):pass
    def build(self):
        self.layout.setContentsMargins(28,8,28,16);self.layout.setSpacing(14)
        main=QHBoxLayout();main.setSpacing(16);self.layout.addLayout(main,1)
        left,scan=card('扫描与选择设备');main.addWidget(left,3)
        hint=QLabel('先打开 MuMu 或接好手机，再扫描。');hint.setObjectName('muted');scan.addWidget(hint)
        bar=QHBoxLayout();scan.addLayout(bar)
        self.source=combo(['MuMu 模拟器','安卓手机']);self.source.setCurrentText(self.s.device.source)
        self.source_buttons=segments(bar,self.source,[(x,x) for x in ('MuMu 模拟器','安卓手机')]);bar.addStretch()
        self.scan=self.button(bar,'扫描设备',lambda:self.b.scan(self.source.currentText()))
        hint=QLabel('建议 1280×720 横屏；多开时每个实例地址不同。');hint.setWordWrap(True);hint.setObjectName('hint');scan.addWidget(hint)
        self.devices=self.table(scan,['设备','序列号 / 地址','分辨率','状态']);self.devices.verticalHeader().hide();self.devices.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.devices.setSelectionMode(self.devices.SelectionMode.SingleSelection)
        assets=getattr(self.ctx,'assets',None);from qt_style import EmptyState
        self.devices_empty=EmptyState(self.devices,assets.stamp('what',92) if assets is not None and hasattr(assets,'stamp') else None,'还没有扫描到设备，点右上「扫描设备」')
        self.auto_connect=QCheckBox('启动时自动连接上次的模拟器');self.auto_connect.setProperty('toggle',True);self.auto_connect.setChecked(self.s.settings.get('auto_connect_emulator',True) is True)
        self.auto_connect.toggled.connect(lambda on:self.invoke(lambda:self.b.set_auto_connect_emulator(on)));scan.addWidget(self.auto_connect)
        last=QHBoxLayout();scan.addLayout(last);self.last_address=QLabel();self.last_address.setWordWrap(True);last.addWidget(self.last_address,1)
        self.retry=self.button(last,'重试上次地址',self.retry_saved)
        row=QHBoxLayout();scan.addLayout(row)
        self.connect_btn=self.button(row,'连接所选设备',lambda:self.connect(False));self.disconnect_btn=self.button(row,'断开',self.b.disconnect)
        row=QHBoxLayout();scan.addLayout(row);self.manual=QLineEdit();self.manual.setPlaceholderText('手动地址或 USB 序列号');row.addWidget(self.manual,1)
        self.manual_connect=self.button(row,'连接地址',lambda:self.connect(True))
        self.manual.returnPressed.connect(lambda:self.invoke(lambda:self.connect(True)))
        right_host=QWidget();right=QVBoxLayout(right_host);right.setContentsMargins(0,0,0,0);right.setSpacing(12)
        right_scroll=QScrollArea();right_scroll.setWidgetResizable(True);right_scroll.setFrameShape(QFrame.NoFrame);right_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff);right_scroll.setWidget(right_host);main.addWidget(right_scroll,2)
        status,content=card('连接状态');right.addWidget(status)
        status_row=QHBoxLayout();content.addLayout(status_row)
        self.mascot=QLabel();assets=getattr(self.ctx,'assets',None)
        art=assets.stamp('okay',76) if assets is not None and hasattr(assets,'stamp') else None
        if art is not None and not art.isNull():self.mascot.setPixmap(art)
        self.connection_state=QLabel();self.connection_state.setStyleSheet('font-size:23px;font-weight:700;');status_row.addWidget(self.connection_state,1);status_row.addWidget(self.mascot)
        form=QFormLayout();form.setVerticalSpacing(12);content.addLayout(form);self.facts={}
        for key,name in [('name','设备名称'),('serial','序列号'),('size','分辨率'),('region','当前区服'),('transport','画面传输'),('touch','触控方式'),('duration','已连接')]:
            value=QLabel();value.setWordWrap(True);self.facts[key]=value;form.addRow(name,value)
        self.info=QLabel();self.info.setWordWrap(True);content.addWidget(self.info)
        game,content=card('区服与游戏');right.addWidget(game);right.addStretch()
        content.addWidget(QLabel('目标区服'));bar=QHBoxLayout();content.addLayout(bar)
        self.region=combo([('cn','国服'),('jp','日服')]);self.region.setCurrentIndex(max(0,self.region.findData(self.s.device.region)))
        self._applied_region=self.s.device.region
        self.region_buttons=segments(bar,self.region,[('cn','国服'),('jp','日服')])
        self.game_state=QLabel();self.game_state.setWordWrap(True);content.addWidget(self.game_state)
        row=QHBoxLayout();content.addLayout(row);self.region_btn=self.button(row,'应用区服',lambda:self.b.set_region(self.region.currentData()))
        self.launch=self.button(row,'启动游戏',lambda:self.b.launch_game(self.s.device.region))
        self.switch=self.button(content,'切换区服并启动',lambda:self.b.launch_game('jp' if self.s.device.region=='cn' else 'cn'))
        self.button(content,'画面预览与校准',lambda:self.ctx.go('calibrate'))
        self.source.currentTextChanged.connect(self.refresh);self.manual.textChanged.connect(self.refresh);self.devices.itemSelectionChanged.connect(self.selection_changed)
        self._refreshing=False
    def selection_changed(self):
        if not self._refreshing:self.refresh()
    def connect(self,manual=None):
        # Explicit buttons keep typed drafts separate from the selected table row.
        serial=self.manual.text().strip() if manual is not False else ''
        row=self.devices.currentRow()
        if not serial and manual is not True and row>=0:serial=self.devices.item(row,1).text()
        if not serial:raise ValueError('请选择设备或填写地址')
        return self.b.connect(serial,self.source.currentText())
    def retry_saved(self):
        from device import saved_emulator_serial
        serial=saved_emulator_serial(self.s.settings)
        if not serial:raise ValueError('尚无已成功连接的模拟器地址，请先扫描连接。')
        return self.b.connect(serial,'MuMu 模拟器',remembered=True)
    def refresh(self,*_):
        if self._refreshing:return
        self._refreshing=True
        try:
            d=self.s.device
            if d.region!=self._applied_region:
                self._applied_region=d.region
                self.region.setCurrentIndex(max(0,self.region.findData(d.region)))
            busy=self.busy() or d.status in ('scanning','connecting')
            selected=self.devices.item(self.devices.currentRow(),1).text() if self.devices.currentRow()>=0 else None
            self.rows(self.devices,[(x.name,x.serial,x.resolution,x.state) for x in d.scanned])
            self.devices_empty.update(not d.scanned,'正在扫描…' if d.status=='scanning' else '还没有扫描到设备，点右上「扫描设备」')
            target=selected or (d.device.serial if d.connected else None)
            if not target and len(d.scanned)==1 and d.scanned[0].state in ('可连接','已连接'):target=d.scanned[0].serial
            for i,item in enumerate(d.scanned):
                if item.serial==target:self.devices.selectRow(i);break
            for control in (self.scan,self.source,self.manual,self.auto_connect):control.setEnabled(not busy)
            for control in self.source_buttons.values():control.setEnabled(not busy)
            row=self.devices.currentRow();can_select=0<=row<len(d.scanned) and d.scanned[row].state in ('可连接','已连接') and d.scanned[row].kind==('phone' if self.source.currentText()=='安卓手机' else 'emulator')
            self.connect_btn.setEnabled(not busy and can_select);self.manual_connect.setEnabled(not busy and bool(self.manual.text().strip()))
            self.disconnect_btn.setEnabled(d.connected and not busy)
            for control in (self.launch,self.switch):control.setEnabled(d.connected and not busy)
            self.region_btn.setEnabled(not busy);self.region.setEnabled(not busy)
            for control in self.region_buttons.values():control.setEnabled(not busy)
            from device import saved_emulator_serial
            saved=saved_emulator_serial(self.s.settings)
            self.last_address.setText('上次模拟器：'+(saved or '尚未记录'))
            self.retry.setEnabled(bool(saved) and not busy)
            blocked=self.auto_connect.blockSignals(True);self.auto_connect.setChecked(self.s.settings.get('auto_connect_emulator',True) is True);self.auto_connect.blockSignals(blocked)
            state={'connected':'● 已连接','connecting':'正在连接…','scanning':'正在扫描…','error':'连接失败','disconnected':'未连接'}.get(d.status,d.status)
            self.mascot.setVisible(not d.connected and not self.mascot.pixmap().isNull());self.connection_state.setText(state);self.connection_state.setStyleSheet('font-size:23px;font-weight:700;color:'+('#119b76' if d.connected else '#e94060' if d.status=='error' else '#8d849e')+';')
            facts=dict(name=d.device.name if d.device else '—',serial=d.device.serial if d.device else '—',size=d.device.resolution if d.device else '—',region='国服' if d.region=='cn' else '日服',transport=d.transport if d.connected else '—',touch=d.touch if d.connected else '—',duration=('%d 分钟'%max(0,int((time.time()-d.connected_at)/60))) if d.connected and d.connected_at else '—')
            for key,value in facts.items():self.facts[key].setText(value)
            self.info.setText(d.message or ('连接好了，可以去选谱面。' if d.connected else '先打开模拟器或接好手机，再扫描连接。'));self.info.setObjectName('hint')
            self.game_state.setText('游戏状态：'+{'foreground':'游戏在前台','background':'游戏在后台','not_running':'游戏未运行','starting':'正在启动','unknown':'尚未确认'}.get(d.game,d.game))
        finally:self._refreshing=False


class LogsPage(SessionPage):
    key='logs';title='运行记录';subtitle='每一步操作与识别结果；点错误看原因和建议';topics='logs'
    def compact(self):pass
    def build(self):
        self.layout.setContentsMargins(28,8,28,16);self.layout.setSpacing(14)
        bar=QHBoxLayout();self.layout.addLayout(bar)
        levels=[('all','全部'),('error','错误'),('warn','警告'),('ok','完成'),('info','信息')];self.level=combo(levels);self.level_buttons=segments(bar,self.level,levels)
        self.query=QLineEdit();self.query.setPlaceholderText('搜索记录内容');bar.addWidget(self.query,1)
        self.button(bar,'打开日志目录',lambda:self.b.open_path(self.b.log_dir()));self.button(bar,'复制所选',self.copy)
        main=QHBoxLayout();main.setSpacing(18);self.layout.addLayout(main,1)
        table_box,table_layout=card('');main.addWidget(table_box,3)
        self.records=self.table(table_layout,['时间','级别','阶段','内容']);self.records.verticalHeader().hide();self.records.horizontalHeader().setStretchLastSection(True)
        self.records.setWordWrap(False);self.records.setSelectionMode(self.records.SelectionMode.SingleSelection)
        from qt_style import EmptyState
        assets=getattr(self.ctx,'assets',None)
        self.records_empty=EmptyState(self.records,assets.stamp('witness',92) if assets is not None and hasattr(assets,'stamp') else None,'没有符合条件的记录')
        detail_box,detail_layout=card('记录详情');main.addWidget(detail_box,2)
        self.art=QLabel();assets=getattr(self.ctx,'assets',None);art=assets.stamp('emergency',76) if assets is not None and hasattr(assets,'stamp') else None
        if art is not None and not art.isNull():self.art.setPixmap(art)
        header=QHBoxLayout();self.detail_title=QLabel();self.detail_title.setWordWrap(True);header.addWidget(self.detail_title,1);header.addWidget(self.art,0,Qt.AlignTop);detail_layout.addLayout(header)
        self.detail=QTextEdit();self.detail.setReadOnly(True);self.detail.setFrameShape(QFrame.NoFrame);self.detail.setStyleSheet('QTextEdit {background:transparent;border:0;padding:0;}');detail_layout.addWidget(self.detail,1)
        self.file_button=self.button(detail_layout,'打开相关文件',self.open_file)
        self.counts=QLabel();self.counts.setObjectName('muted');self.layout.addWidget(self.counts)
        self._entries=[];self._selected_entry=None
        self.level.currentIndexChanged.connect(self.refresh);self.query.textChanged.connect(self.refresh);self.records.itemSelectionChanged.connect(self.show_detail)
    def entry(self):
        row=self.records.currentRow();return self._entries[row] if 0<=row<len(self._entries) else None
    def show_detail(self):
        from html import escape
        e=self.entry();self._selected_entry=e
        self.art.setVisible(e is not None and e.level=='error' and not self.art.pixmap().isNull())
        if e is None:
            self.detail_title.setText('选择一条记录查看详情');self.detail.setPlainText('');self._detail_html=None;self.file_button.setEnabled(False);return
        labels={'info':'信息','ok':'完成','warn':'警告','error':'错误'}
        color={'error':'#e94060','warn':'#bb891b','ok':'#119b76'}.get(e.level,'#8d849e')
        self.detail_title.setText(labels.get(e.level,e.level)+' · '+e.text);self.detail_title.setStyleSheet('font-weight:700;font-size:15px;color:'+color+';')
        sections=[f'<p>时间　{escape(e.time)}<br>阶段　{escape(e.stage or "—")}</p>']
        for key,title in [('detail','具体原因'),('hint','建议'),('file','相关文件')]:
            value=getattr(e,key,'')
            if value:sections.append('<h4>'+title+'</h4><p>'+escape(value).replace('\n','<br>')+'</p>')
        html=''.join(sections)
        if getattr(self,'_detail_html',None)!=html:self.detail.setHtml(html);self._detail_html=html
        self.file_button.setEnabled(bool(e.file))
    def copy(self):QApplication.clipboard().setText(self.detail_title.text()+'\n'+self.detail.toPlainText())
    def open_file(self):
        e=self.entry()
        if e and e.file:self.b.open_path(e.file)
    def refresh(self,*_):
        query=self.query.text().strip().casefold();level=self.level.currentData();selected=self._selected_entry
        entries=[e for e in self.s.logs if (level=='all' or e.level==level) and query in ' '.join((e.text,e.stage,e.detail,e.hint,e.file)).casefold()]
        self._entries=entries
        labels={'info':'信息','ok':'完成','warn':'警告','error':'错误'}
        blocked=self.records.blockSignals(True)
        self.rows(self.records,[(e.time,labels.get(e.level,e.level),e.stage,e.text) for e in entries]);self.records_empty.update(not entries)
        if selected in entries:self.records.selectRow(entries.index(selected))
        elif entries:
            errors=[i for i,e in enumerate(entries) if e.level=='error'];self.records.selectRow(errors[-1] if errors and level in ('all','error') else len(entries)-1)
        self.records.blockSignals(blocked);self.show_detail()
        self.counts.setText('共 %d 条 · 错误 %d · 警告 %d · 当前显示 %d 条'%(len(self.s.logs),sum(e.level=='error' for e in self.s.logs),sum(e.level=='warn' for e in self.s.logs),len(entries)))

from PySide6.QtWidgets import QApplication
