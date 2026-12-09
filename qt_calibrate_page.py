"""Qt screen calibration using the same device and template store as playback."""
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF, QFont
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QPushButton, QScrollArea,
    QSizePolicy, QVBoxLayout, QWidget, QFrame, QButtonGroup, QTableWidget,
    QTableWidgetItem, QHeaderView, QAbstractItemView, QGridLayout)


def preview_frame(settings,title,overlays=None):
    """Reproduce the original draw_game illustration for SampleBackend only."""
    from PIL import Image
    overlays={'lanes','touch','detect'} if overlays is None else overlays
    w,h=1280,720;image=QImage(w,h,QImage.Format_RGB888);p=QPainter(image);p.setRenderHint(QPainter.Antialiasing)
    for i in range(6):
        k=i/6;a=(21,24,38);b=(42,33,64);p.fillRect(0,int(h*i/6),w,int(h/6)+1,QColor(*(round(x+(y-x)*k) for x,y in zip(a,b))))
    touch=float(settings.get('touch_y',.821) or .821);detect=float(settings.get('detect_y',.795) or .795)
    center=float(settings.get('center',.5) or .5);gap=float(settings.get('gap',.1154) or .1154)
    def x(lane,y):
        k=.22+.78*max(0,min(1.2,(y-.08)/max(touch-.08,.01)))
        return (center+(lane-3)*gap*k)*w
    poly=QPolygonF([QPointF(x(-.5,.08),h*.08),QPointF(x(6.5,.08),h*.08),QPointF(x(6.5,1),h),QPointF(x(-.5,1),h)])
    p.setPen(Qt.NoPen);p.setBrush(QColor('#0d0f18'));p.drawPolygon(poly)
    p.setPen(QPen(QColor('#3b4160'),1))
    for i in range(8) if 'lanes' in overlays else ():p.drawLine(QPointF(x(i-.5,.08),h*.08),QPointF(x(i-.5,1),h))
    for lane,phase in [(0,.05),(3,.17),(6,.29),(2,.41),(4,.41),(1,.55),(5,.66),(3,.78),(0,.9)]:
        y=.08+phase*(touch+.06-.08)
        if y>touch+.03:continue
        half=(x(lane+.42,y)-x(lane-.42,y))/2;hh=max(2,h*.012*(.4+y))
        p.setPen(QColor('#9fd8ff'));p.setBrush(QColor('#e9edf7'));p.drawRoundedRect(QRectF(x(lane,y)-half,y*h-hh,half*2,hh*2),hh,hh)
    p.setFont(QFont('Microsoft YaHei UI',15))
    for value,color,caption,below in [(touch,'#3fd0e0','判定线',True),(detect,'#f2b84b','首音符检测',False)]:
        if ('touch' if below else 'detect') not in overlays:continue
        p.setPen(QPen(QColor(color),2,Qt.SolidLine if below else Qt.DashLine));p.drawLine(QPointF(x(-.5,value),value*h),QPointF(x(6.5,value),value*h))
        text=caption+' %.3f'%value
        p.drawText(QRectF(x(-.5,value),value*h+(3 if below else -30),x(6.5,value)-x(-.5,value),28),Qt.AlignRight if below else Qt.AlignLeft,text)
    if 'center' in overlays:
        p.setPen(QPen(QColor('#c38bff'),1,Qt.DashLine));p.drawLine(QPointF(center*w,.08*h),QPointF(center*w,h))
    p.fillRect(0,0,w,int(h*.065),QColor('#0b0d15'));p.setPen(QColor('#e7eaf0'));p.setFont(QFont('Microsoft YaHei UI',15,QFont.Bold));p.drawText(QRectF(25,0,w-50,h*.065),Qt.AlignVCenter,title)
    p.setFont(QFont('Microsoft YaHei UI',14));p.setPen(QColor('#7c849c'));p.drawText(QRectF(14,h-38,w-28,30),Qt.AlignLeft,'预览画面 · 非游戏截图');p.end()
    return Image.frombytes('RGB',(w,h),bytes(image.constBits()),'raw','RGB',image.bytesPerLine())


class DeviceCanvas(QWidget):
    selectionChanged = Signal()
    gesture = Signal(tuple, tuple)
    positionChanged = Signal(str)

    def __init__(self):
        super().__init__()
        self.image = QImage()
        self.frame = None
        self.selection = self.start = None
        self.tool = 'view'
        self.overlays = set()
        self.settings = {}
        self.region = None
        self.setMouseTracking(True)
        self.setMinimumSize(180, 115)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_frame(self, frame):
        if frame is self.frame:
            return
        old_size=self.frame.size if self.frame is not None else None
        self.frame = frame
        if frame is None or frame.size!=old_size:
            self.start = self.selection = None
        self.image = QImage()
        if frame is not None:
            rgb = frame.convert('RGB')
            self.image = QImage(rgb.tobytes(), rgb.width, rgb.height, rgb.width * 3,
                                QImage.Format_RGB888).copy()
        self.update()

    def bounds(self):
        if self.image.isNull():
            return QRectF()
        w, h = self.image.width(), self.image.height()
        scale = min(self.width()/w, self.height()/h)
        return QRectF((self.width()-w*scale)/2, (self.height()-h*scale)/2, w*scale, h*scale)

    def point(self, position):
        b = self.bounds()
        if b.isEmpty() or not b.contains(position):
            return None
        return (min(self.image.width()-1, int((position.x()-b.x())*self.image.width()/b.width())),
                min(self.image.height()-1, int((position.y()-b.y())*self.image.height()/b.height())))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('#12101c'))
        b = self.bounds()
        if b.isEmpty():
            painter.setPen(QColor('#c4becc'))
            painter.drawText(self.rect(), Qt.AlignCenter, '连接设备后，点击截图查看画面')
            return
        painter.drawImage(b, self.image)
        painter.save()
        painter.setClipRect(b)
        painter.translate(b.topLeft())
        painter.scale(b.width()/self.image.width(), b.height()/self.image.height())
        w, h = self.image.width(), self.image.height()
        def pen(color, style=Qt.SolidLine):
            p = QPen(QColor(color), 1, style)
            p.setCosmetic(True)
            painter.setPen(p)
        def number(key, fallback):
            try:return float(self.settings.get(key, fallback))
            except (TypeError, ValueError):return fallback
        center = number('center', .5)
        if 'lanes' in self.overlays or 'center' in self.overlays:
            for lane in range(-3,4):
                if 'lanes' not in self.overlays and lane != 0:continue
                pen('#ffd162' if lane==0 and 'center' in self.overlays else '#9288b1', Qt.DashLine)
                x = w*(center+lane*number('gap', .1154))
                painter.drawLine(QPointF(x, 0), QPointF(x, h))
        for key, setting, default, color in [('touch','touch_y',.821,'#53e7ac'),('detect','detect_y',.795,'#f4bc58')]:
            if key in self.overlays:
                pen(color)
                y = h*number(setting,default)
                painter.drawLine(QPointF(0,y), QPointF(w,y))
        if self.region and tuple(self.region)!=(0,0,w,h):
            pen('#62c6ff', Qt.DashLine)
            painter.drawRect(QRectF(*self.region))
        if self.selection:
            color='#f2b84b' if self.tool=='region' else '#7c89ff'
            pen(color);painter.drawRect(QRectF(*self.selection))
            x,y,sw,sh=self.selection
            for a,b in ((x,y),(x+sw,y),(x,y+sh),(x+sw,y+sh)):
                painter.fillRect(QRectF(a-3,b-3,6,6),QColor(color))
            painter.setFont(QFont('Microsoft YaHei UI',17));painter.drawText(QPointF(x,y+sh+28),'%d×%d'%(sw,sh))
        painter.restore()

    def mousePressEvent(self, event):
        if event.button()==Qt.LeftButton:self.start=self.point(event.position())

    def mouseMoveEvent(self, event):
        point=self.point(event.position())
        self.positionChanged.emit('(%d, %d)' % point if point else '')
        if self.start and point and self.tool!='view':
            self.set_rect(point)

    def set_rect(self, point):
        x,y=self.start
        a,b=point
        self.selection=(min(x,a),min(y,b),abs(a-x),abs(b-y))
        self.selectionChanged.emit()
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button()!=Qt.LeftButton or self.start is None:return
        point=self.point(event.position())
        if point and self.tool=='view':
            self.gesture.emit(self.start,point)
        elif point:
            self.set_rect(point)
            if min(self.selection[2:])<4:self.selection=None
        else:self.selection=None
        self.start=None
        self.selectionChanged.emit()
        self.update()


class CalibratePage(QWidget):
    key='calibrate'
    title='画面与校准'

    def __init__(self, ctx):
        super().__init__()
        self.b, self.s = ctx.backend, ctx.store
        self.preview = getattr(self.b,'is_preview',False) is True
        self.preview_key = None
        self.preview_image = None
        self.last_templates = None
        self.last_device = None
        self.canvas = DeviceCanvas()
        self.canvas.selectionChanged.connect(self.selection_state)
        self.canvas.gesture.connect(self.send_gesture)
        layout=QVBoxLayout(self)
        layout.setContentsMargins(28,8,28,8)
        heading=QLabel(self.title)
        heading.setObjectName('pageTitle')
        layout.addWidget(heading)
        self.header_hint='截图、圈选并录制模板、调整识别区域'
        subtitle=QLabel(self.header_hint)
        subtitle.setObjectName('subtitle')
        subtitle.setWordWrap(True)
        layout.addWidget(subtitle)
        layout.setContentsMargins(28,8,28,16)
        toolbar=QHBoxLayout()
        toolbar.setSpacing(8)
        layout.addLayout(toolbar)
        self.snapshot=QPushButton('截图')
        self.snapshot.clicked.connect(lambda:self.invoke(self.b.snapshot))
        self.live=QCheckBox('实时预览');self.live.setProperty('toggle',True)
        self.live.toggled.connect(lambda on:self.invoke(self.b.set_live,on))
        self.tools=QComboBox()
        for key,name in [('view','查看'),('button','圈选按钮'),('song','圈选歌曲'),('region','识别区域')]:
            self.tools.addItem(name,key)
        self.tools.currentIndexChanged.connect(self.change_tool)
        self.tools.hide()  # Retain the common tool API for other pages and tests.
        self.tool_buttons={}
        self.tool_group=QButtonGroup(self)
        for widget in (self.snapshot,self.live):toolbar.addWidget(widget)
        toolbar.addSpacing(10)
        toolbar.addWidget(QLabel('工具'))
        for key,name in [('view','查看'),('button','圈选按钮'),('song','圈选歌曲'),('region','识别区域')]:
            button=QPushButton(name);button.setCheckable(True);button.setProperty('calibrateTool',True)
            self.tool_group.addButton(button);self.tool_buttons[key]=button
            button.clicked.connect(lambda checked=False,k=key:self.tools.setCurrentIndex(self.tools.findData(k)))
            toolbar.addWidget(button)
        self.tool_buttons['view'].setChecked(True)
        toolbar.addSpacing(10)
        self.mouse=QCheckBox('鼠标控制设备');self.mouse.setProperty('toggle',True)
        self.mouse.toggled.connect(self.mouse_warning)
        toolbar.addWidget(self.mouse)
        toolbar.addStretch()
        body=QHBoxLayout()
        layout.addLayout(body,1)
        screen=QFrame();screen.setObjectName('calibrationScreen')
        screen.setStyleSheet('QFrame#calibrationScreen {background:#12101c;border-radius:18px;} QFrame#calibrationScreen QLabel, QFrame#calibrationScreen QCheckBox {color:#b7afc9;}')
        view=QVBoxLayout(screen);view.setContentsMargins(12,12,12,12)
        body.addWidget(screen,1)
        view.addWidget(self.canvas,1)
        row=QHBoxLayout()
        self.status,self.position=QLabel(),QLabel()
        self.status.setWordWrap(True)
        self.canvas.positionChanged.connect(self.position.setText)
        row.addWidget(self.status,1)
        row.addWidget(self.position)
        view.addLayout(row)
        self.mouse_hint=QLabel('鼠标控制已开启：点按和拖动会发送到设备')
        self.mouse_hint.setWordWrap(True);self.mouse_hint.setStyleSheet('color:#f2b84b;');self.mouse_hint.hide()
        view.addWidget(self.mouse_hint)
        self.overlay_row=QHBoxLayout();self.overlay_row.setSpacing(16);view.addLayout(self.overlay_row)
        scroll=QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(360)
        scroll.setMaximumWidth(410)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body.addWidget(scroll)
        panel=QWidget()
        scroll.setWidget(panel)
        side=QVBoxLayout(panel);side.setContentsMargins(0,0,0,0);side.setSpacing(12)
        def card(title,stretch=0):
            box=QFrame();box.setObjectName('card')
            content=QVBoxLayout(box);content.setContentsMargins(16,12,16,12);content.setSpacing(8)
            title_label=QLabel(title);title_label.setObjectName('cardTitle');content.addWidget(title_label)
            side.addWidget(box,stretch)
            return content
        sel=card('选区')
        self.coordinates=QLabel();self.coordinates.setWordWrap(True)
        sel.addWidget(self.coordinates)
        form=QGridLayout();form.setHorizontalSpacing(10);form.setVerticalSpacing(4)
        sel.addLayout(form)
        self.name=QLineEdit();self.name.setMinimumHeight(36)
        self.name.setPlaceholderText('例如 final_cost200')
        self.name.textChanged.connect(self.selection_state)
        self.region=QComboBox();self.region.setMinimumHeight(36)
        for key,label in [('cn','国服'),('jp','日服')]:self.region.addItem(label,key)
        name_caption=QLabel('模板名称');name_caption.setObjectName('muted');region_caption=QLabel('区服');region_caption.setObjectName('muted')
        form.addWidget(name_caption,0,0);form.addWidget(region_caption,0,1)
        form.addWidget(self.name,1,0);form.addWidget(self.region,1,1);form.setColumnStretch(0,3);form.setColumnStretch(1,2)
        self.record=QPushButton('录制按钮模板')
        self.record.setObjectName('primary')
        self.record.clicked.connect(self.record_template)
        sel.addWidget(self.record)
        self.selection_hint=QLabel();self.selection_hint.setWordWrap(True);self.selection_hint.setObjectName('hint');sel.addWidget(self.selection_hint)
        content=card('画面识别区域')
        self.applied=QLabel()
        self.applied.setWordWrap(True)
        content.addWidget(self.applied)
        self.apply=QPushButton('应用所选区域')
        self.apply.clicked.connect(lambda:self.invoke(self.b.set_content_region,self.canvas.selection))
        self.reset=QPushButton('恢复默认');self.apply.setObjectName('soft')
        self.reset.clicked.connect(lambda:self.invoke(self.b.reset_content_region))
        region_row=QHBoxLayout();region_row.addWidget(self.apply);region_row.addWidget(self.reset);content.addLayout(region_row)
        self.overlay_row.addWidget(QLabel('叠加'))
        self.lines={}
        for key,name in [('lanes','轨道'),('touch','判定线'),('detect','首音符检测线'),('center','中央轨')]:
            cb=QCheckBox(name)
            cb.setChecked(key!='center')
            self.lines[key]=cb
            cb.toggled.connect(self.update_overlays)
            self.overlay_row.addWidget(cb)
        templates=card('已录制模板',1)
        self.templates=QTableWidget(0,3);self.templates.setHorizontalHeaderLabels(['名称','类型','区服'])
        self.templates.verticalHeader().hide();self.templates.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.templates.setEditTriggers(QAbstractItemView.NoEditTriggers);self.templates.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.templates.setMinimumHeight(84)
        templates.addWidget(self.templates,1)
        self.refresh()

    def mouse_warning(self,on):
        self.mouse_hint.setVisible(on)

    def invoke(self, fn, *args):
        try:return fn(*args)
        except (ValueError, OSError, RuntimeError) as exc:self.b.log(str(exc),'warn')

    def change_tool(self):
        self.canvas.tool=self.tools.currentData()
        self.tool_buttons[self.canvas.tool].setChecked(True)
        self.canvas.selection=self.canvas.start=None
        if self.canvas.tool!='view':
            self.live.setChecked(False)
            self.mouse.setChecked(False)
        self.selection_state()
        self.canvas.update()

    def update_overlays(self):
        selected={key for key,box in self.lines.items() if box.isChecked()}
        if self.preview and self.s.frame is None:
            title=self.s.chart.song.title if self.s.chart else 'WHAT AN EXPLOSION'
            key=(title,tuple((k,self.s.settings.get(k)) for k in ('center','gap','touch_y','detect_y')),tuple(sorted(selected)))
            if key!=self.preview_key:
                self.preview_key=key;self.preview_image=preview_frame(self.s.settings,title,selected);self.canvas.set_frame(self.preview_image)
            selected=set()
        if self.canvas.overlays!=selected:
            self.canvas.overlays=selected
            self.canvas.update()

    def send_gesture(self,start,end):
        if not self.mouse.isChecked() or not self.mouse.isEnabled():return
        x,y=start
        a,b=end
        if abs(a-x)+abs(b-y)<6:self.invoke(self.b.tap,x,y)
        else:self.invoke(self.b.drag,x,y,a,b,300)

    def record_template(self):
        if self.record.isEnabled():
            kind='歌曲识别区' if self.canvas.tool=='song' else '按钮'
            self.invoke(self.b.record_template,kind,self.name.text().strip(),self.canvas.selection,self.region.currentData())

    def selection_state(self):
        ready=(self.s.device.connected or self.preview) and self.canvas.frame is not None and not getattr(self.b,'active',False)
        sel=self.canvas.selection
        if sel and self.canvas.frame:
            x,y,w,h=sel;fw,fh=self.canvas.frame.size
            self.coordinates.setText('(%d, %d) · %d × %d　比例 %.3f, %.3f, %.3f, %.3f' % (x,y,w,h,x/fw,y/fh,w/fw,h/fh))
        else:self.coordinates.setText('还没有圈选')
        tool=self.canvas.tool
        self.selection_hint.setText('拖框圈出独有的按钮或标识，起名后录制（国服、日服分开保存）' if tool in ('button','song') else '先在上方选「圈选按钮 / 圈选歌曲 / 识别区域」，再在画面上拖框')
        self.mouse.setEnabled(ready and tool=='view')
        self.live.setEnabled(self.s.device.connected and tool=='view')
        self.record.setText('录制歌曲模板' if tool=='song' else '录制按钮模板')
        self.record.setEnabled(bool(ready and sel and tool in ('song','button') and self.name.text().strip()))
        self.apply.setEnabled(bool(ready and sel and tool=='region'))
        self.reset.setEnabled(ready)

    def set_selection(self,tool,rect,name=''):
        self.tools.setCurrentIndex(self.tools.findData(tool))
        self.canvas.selection=tuple(rect)
        self.name.setText(name)
        self.selection_state()
        self.canvas.update()

    def refresh(self):
        device=self.s.device
        key=(getattr(device.device,'serial',None),device.connected_at,device.region)
        if key!=self.last_device:
            self.last_device=key
            self.mouse.setChecked(False)
            self.live.setChecked(False)
            self.region.setCurrentIndex(max(0,self.region.findData(device.region)))
            self.canvas.set_frame(None)
        frame=self.s.frame if device.connected else None
        if frame is None and self.preview:
            title=self.s.chart.song.title if self.s.chart else 'WHAT AN EXPLOSION'
            overlays={key for key,box in self.lines.items() if box.isChecked()}
            key=(title,tuple((k,self.s.settings.get(k)) for k in ('center','gap','touch_y','detect_y')),tuple(sorted(overlays)))
            if key!=self.preview_key:
                self.preview_key=key;self.preview_image=preview_frame(self.s.settings,title,overlays)
            frame=self.preview_image
        self.canvas.set_frame(frame)
        region=self.b.content_region() if self.canvas.frame is not None else None
        geometry={k:self.s.settings.get(k) for k in ('center','gap','touch_y','detect_y') if self.s.settings.get(k) is not None}
        if self.canvas.settings!=geometry or self.canvas.region!=region:
            self.canvas.settings=geometry
            self.canvas.region=region
            self.canvas.update()
        self.snapshot.setEnabled(device.connected and not getattr(self.b,'active',False))
        self.applied.setText('当前范围  %d, %d · %d × %d' % self.canvas.region if self.canvas.region else '等待设备画面')
        self.status.setText('%d × %d  ·  %s' % (*self.canvas.frame.size,'预览示意 · 非游戏截图' if self.preview and self.s.frame is None else '实时预览' if self.live.isChecked() else '截图') if self.canvas.frame is not None else '暂无截图')
        templates=tuple((t.name,t.kind,t.region) for t in self.s.templates)
        if templates!=self.last_templates:
            self.templates.setRowCount(len(templates))
            for row,(name,kind,region) in enumerate(templates):
                for col,value in enumerate((name,kind,'国服' if region=='cn' else '日服')):
                    self.templates.setItem(row,col,QTableWidgetItem(value))
            self.last_templates=templates
        self.update_overlays()
        self.selection_state()

    def hideEvent(self,event):
        self.live.setChecked(False)
        self.mouse.setChecked(False)
        self.canvas.start=None
        super().hideEvent(event)


CALIBRATE_PAGES={'calibrate':CalibratePage}
