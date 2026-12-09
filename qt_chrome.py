"""Shared window furniture transcribed from the delivered Claude desktop layout."""
import time


from PySide6.QtCore import Qt, QSize, Signal
from PySide6.QtGui import QFont, QFontMetrics, QPainter, QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QWidget, QFrame, QLabel, QPushButton, QComboBox, QHBoxLayout, QVBoxLayout,
    QStackedWidget, QProgressBar, QSizePolicy,
)
from ui.theme import ICON, DIFF_COLORS
from ui.model import MODE_BY_KEY

PAGE_GROUPS = (
    ('连接与准备', (('device','设备',ICON.device), ('charts','谱面',ICON.chart))),
    ('演出', (('perform','演出控制',ICON.play), ('results','每局结果',ICON.report))),
    ('工具', (('calibrate','画面与校准',ICON.screen), ('settings','演出设置',ICON.sliders),
             ('micro','微操方案',ICON.flash), ('logs','运行记录',ICON.history))),
)
PAGE_KEYS = tuple(key for _, items in PAGE_GROUPS for key, _, _ in items)
# 侧栏底部的两个工具入口；不占 Ctrl+数字 快捷键。
EXTRA_NAV = (('system', '系统设置', ''), ('guide', '新手引导', ''))


def footer_phase(run, live_mode=False):
    """Terminal/stop phases take precedence over a stale live-song event."""
    phase=run.phase
    tone='warning' if phase.name in ('STOPPED','INSUFFICIENT') else phase.tone
    if not phase.active or phase.name=='STOPPING':return phase.label,tone
    live={
        'waiting':('等待识曲','info'), 'recognizing':('正在识曲','info'),
        'recognized':('识别成功','success'), 'playing':('演奏中','accent'),
        'reading':('读取结算','info'), 'failed':('识曲 / 演出失败','danger'),
    }
    return live.get(getattr(run,'live_status',''),(phase.label,tone)) if live_mode else (phase.label,tone)


def label(text, name):
    widget = QLabel(text)
    widget.setObjectName(name)
    return widget


def apply_style(widget, value):
    if widget.styleSheet()!=value:
        widget.setStyleSheet(value)


def glyph_icon(char, color, size=18, ratio=1):
    pix = QPixmap(round(size*ratio), round(size*ratio))
    pix.setDevicePixelRatio(ratio)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.TextAntialiasing)
    font = QFont('Segoe MDL2 Assets')
    font.setPixelSize(size-2)
    painter.setFont(font)
    painter.setPen(QColor(color))
    painter.drawText(0, 0, size, size, Qt.AlignCenter, char)
    painter.end()
    return QIcon(pix)


class LinkPanel(QPushButton):
    """Clickable panel with individually styled text, accessible as one button."""
    def __init__(self, name, callback):
        super().__init__()
        self.setObjectName(name)
        self.setCursor(Qt.PointingHandCursor)
        self.clicked.connect(callback)

    def sizeHint(self):
        layout=self.layout()
        return layout.sizeHint() if layout is not None else super().sizeHint()

    def minimumSizeHint(self):
        layout=self.layout()
        return layout.minimumSize() if layout is not None else super().minimumSizeHint()

    def parts(self, layout):
        for child in self.findChildren(QWidget):
            child.setAttribute(Qt.WA_TransparentForMouseEvents)
        return layout


class Chrome:
    def build_chrome(self):
        host = QWidget()
        host.setObjectName('host')
        self.setCentralWidget(host)
        outer = QVBoxLayout(host)
        outer.setContentsMargins(0,0,0,0)
        outer.setSpacing(0)
        row = QHBoxLayout()
        row.setSpacing(0)
        outer.addLayout(row,1)
        nav = QFrame()
        nav.setObjectName('sidebar')
        nav.setFixedWidth(224)
        side = QVBoxLayout(nav)
        side.setContentsMargins(10,20,10,15)
        side.setSpacing(0)
        brand = QHBoxLayout()
        brand.setContentsMargins(8,0,0,0)
        logo = label(ICON.chart, 'logo')
        logo.setFixedSize(38,38)
        logo.setAlignment(Qt.AlignCenter)
        brand.addWidget(logo)
        brand.addSpacing(5)
        words = QVBoxLayout()
        words.setSpacing(1)
        words.addWidget(label('自用演出助手','brand'))
        words.addWidget(label('邦多利 · BanG Dream!','navHint'))
        brand.addLayout(words,1)
        side.addLayout(brand)
        side.addSpacing(6)
        self._nav_icons = {}
        self._nav_glyphs = {}
        self._badges = {}
        for group, items in PAGE_GROUPS:
            side.addSpacing(10)
            title = label(group, 'navGroup')
            title.setFixedHeight(22)
            title.setContentsMargins(14,0,0,2)
            side.addWidget(title)
            for key, name, symbol in items:
                button = LinkPanel('nav',lambda checked=False, k=key:self.go(k))
                button.setAccessibleName(name)
                button.setCheckable(True)
                button.setFixedHeight(40)
                button.setToolTip('Ctrl+'+str((PAGE_KEYS.index(key)+1)%10))
                content = QHBoxLayout(button)
                content.setContentsMargins(12,0,14,0)
                content.setSpacing(8)
                icon = label('', 'navIcon')
                icon.setFixedWidth(20)
                caption = label(name, 'navCaption')
                content.addWidget(icon)
                content.addWidget(caption,1)
                badge = label('', 'navBadge')
                content.addWidget(badge)
                button.parts(content)
                side.addWidget(button)
                side.addSpacing(2)
                self.nav[key] = button
                self._nav_icons[key] = icon
                self._nav_glyphs[key] = symbol
                self._badges[key] = badge
        side.addSpacing(8)
        side.addStretch(1)
        side.addSpacing(8)
        extra = QHBoxLayout()
        extra.setSpacing(6)
        for key, name, symbol in EXTRA_NAV:
            button = LinkPanel('nav', lambda checked=False, k=key: self.go(k))
            button.setAccessibleName(name)
            button.setCheckable(True)
            button.setFixedHeight(38)
            content = QHBoxLayout(button)
            content.setContentsMargins(9, 0, 4, 0)
            content.setSpacing(5)
            icon = label('', 'navIcon')
            icon.setFixedWidth(17)
            caption = label(name, 'navCaption')
            content.addWidget(icon)
            content.addWidget(caption, 1)
            badge = label('', 'navBadge')
            content.addWidget(badge)
            button.parts(content)
            extra.addWidget(button)
            self.nav[key] = button
            self._nav_icons[key] = icon
            self._nav_glyphs[key] = symbol
            self._badges[key] = badge
        side.addLayout(extra)
        row.addWidget(nav)
        body=QVBoxLayout()
        body.setSpacing(0)
        row.addLayout(body,1)
        header=QWidget()
        header.setFixedHeight(66)
        header_layout=QVBoxLayout(header);header_layout.setContentsMargins(28,8,28,2);header_layout.setSpacing(0)
        bar=QHBoxLayout();header_layout.addLayout(bar)
        bar.setContentsMargins(0,0,0,0)
        bar.setSpacing(10)
        # 说明独占第二行的完整宽度，最小窗口也不被设备与预览控件挤掉。
        titles=QVBoxLayout();titles.setContentsMargins(0,0,0,0);titles.setSpacing(0)
        self.page_title=label('','headerTitle')
        titles.addWidget(self.page_title)
        self.page_sub=label('','headerSub')
        self.page_sub.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        self.page_sub.setMinimumWidth(0)
        header_layout.addWidget(self.page_sub)
        bar.addLayout(titles,1)
        if self.backend.is_preview:
            tag=label('ⓘ 示例数据','previewTag')
            tag.setSizePolicy(QSizePolicy.Fixed,QSizePolicy.Fixed)
            bar.addWidget(tag,0,Qt.AlignVCenter)
        chip=LinkPanel('deviceChip',lambda:self.go('device'))
        chip.setToolTip('前往设备，查看连接状态与区服')
        chip_layout=QHBoxLayout(chip)
        chip_layout.setContentsMargins(12,5,12,5)
        self.hdot=label('●','deviceDot')
        self.header=label('','deviceName')
        self.hstate=label('','muted')
        self.hregion=label('','regionTag')
        for widget in (self.hdot,self.header,self.hstate,self.hregion):
            chip_layout.addWidget(widget)
        chip.parts(chip_layout)
        bar.addWidget(chip)
        self.device_chip=chip
        if self.backend.is_preview and callable(getattr(self.backend,'scenarios',None)):
            bar.addWidget(label('预览场景','muted'))
            self.scenario=QComboBox()
            self.scenario.setMaximumWidth(200)
            self.scenario.addItems(self.backend.scenarios())
            self.scenario.currentTextChanged.connect(self._load_scenario)
            bar.addWidget(self.scenario)
        body.addWidget(header)
        self.stack=QStackedWidget()
        body.addWidget(self.stack,1)
        self._seen_log_errors=set()
        self._last_icons=None

        footer=QFrame()
        footer.setObjectName('footer')
        footer.setFixedHeight(76)
        outer.addWidget(footer)
        foot=QVBoxLayout(footer)
        foot.setContentsMargins(0,0,0,0)
        foot.setSpacing(0)
        self.line=QProgressBar()
        self.line.setObjectName('runLine')
        self.line.setRange(0,1000)
        self.line.setTextVisible(False)
        self.line.setFixedHeight(3)
        foot.addWidget(self.line)
        bottom=QHBoxLayout()
        bottom.setContentsMargins(20,7,20,8)
        bottom.setSpacing(14)
        foot.addLayout(bottom,1)
        face=LinkPanel('footerLink',lambda:self.go('charts'))
        face.setAccessibleName('当前演出谱面')
        face.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Expanding)
        facebox=QHBoxLayout(face)
        facebox.setContentsMargins(0,0,0,0)
        facebox.setSpacing(12)
        self.cover=label('','cover')
        self.cover.setFixedSize(46,46)
        facebox.addWidget(self.cover)
        ft=QVBoxLayout()
        ft.setSpacing(2)
        self.status=label('','barTitle')
        self.status.setMinimumWidth(0)
        self.status.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        ft.addWidget(self.status)
        meta=QHBoxLayout()
        meta.setSpacing(6)
        self.diff_dot=label('','diffDot')
        self.diff_dot.setFixedSize(7,7)
        self.meta=label('','barHint')
        meta.addWidget(self.diff_dot)
        meta.addWidget(self.meta,1)
        ft.addLayout(meta)
        facebox.addLayout(ft,1)
        face.parts(facebox)
        bottom.addWidget(face,4)
        center=QVBoxLayout()
        center.setSpacing(4)
        top=QHBoxLayout()
        self.phase_badge=label('','phaseBadge')
        self.run_title=label('','barTitle')
        top.addWidget(self.phase_badge)
        top.addWidget(self.run_title,1)
        center.addLayout(top)
        self.run_detail=label('','barHint')
        self.run_detail.setWordWrap(True)  # 最多两行，超出部分省略，完整内容看悬停提示
        self.run_detail.setMinimumWidth(0)
        self.run_detail.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        center.addWidget(self.run_detail)
        bottom.addLayout(center,10)
        offsets=QVBoxLayout()
        offsets.setSpacing(3)
        offsets.addWidget(label('实时偏移 · 正值提前','barHint'))
        edits=QHBoxLayout()
        edits.setSpacing(6)
        for key in ('−10','offset','+10','归零'):
            if key=='offset':
                self.offset=label('0 ms','offset')
                self.offset.setAlignment(Qt.AlignCenter)
                self.offset.setMinimumWidth(45)
                edits.addWidget(self.offset)
            else:
                button=QPushButton(key)
                button.setObjectName('barButton')
                callback={'−10':lambda:self.backend.adjust_offset(-10),'+10':lambda:self.backend.adjust_offset(10),'归零':self.backend.reset_offset}[key]
                button.clicked.connect(callback)
                edits.addWidget(button)
        offsets.addLayout(edits)
        bottom.addLayout(offsets)
        self.rescue_button=QPushButton('紧急救场')
        self.rescue_button.setObjectName('barButton')
        self.rescue_button.setFixedSize(104,43)
        self.rescue_button.setAutoRepeat(False)
        self.rescue_button.setToolTip('按下一次立即补一次七轨点击；无需识曲，设备连接即可使用。')
        self.rescue_button.pressed.connect(lambda:self.backend.emergency_tap())
        bottom.addWidget(self.rescue_button)
        bottom.addSpacing(8)
        self.stop_button=QPushButton('停止  Esc')
        self.stop_button.setObjectName('barStop')
        self.stop_button.setFixedSize(124,43)
        self.stop_button.clicked.connect(self.backend.stop)
        bottom.addWidget(self.stop_button)
        self._last_cover=None


    def _load_scenario(self,name):
        self._locked_chart=None
        page=self.backend.load_scenario(name)
        self.pump()
        feedback=getattr(self,'feedback',None)
        if feedback is not None:feedback.last=None  # 预览切换场景不算「完成」，重新记基线
        if page in self.page_types:self.go(page)

    def _assets_ready(self):
        # A missing jacket may arrive for the same song after first render.
        self._last_cover=object()
        self.request_refresh()

    def _chrome(self):
        s,c=self.store,self.colors
        device,run=s.device,s.run
        self.rescue_button.setEnabled(device.connected)
        icons=(self.current,self.theme,self.devicePixelRatioF())
        if icons!=self._last_icons:
            for key,box in self._nav_icons.items():
                color=c['accent' if key==self.current else 'nav_text']
                box.setPixmap(glyph_icon(self._nav_glyphs[key],color,18,icons[2]).pixmap(QSize(18,18),icons[2]))
                caption=self.nav[key].findChild(QLabel,'navCaption')
                caption.setStyleSheet('color:%s;font-weight:%d;'%(c['nav_active' if key==self.current else 'nav_text'],700 if key==self.current else 400))
            self.stop_button.setIcon(glyph_icon(ICON.stop,c['bar_text'],17,icons[2]))
            self._last_icons=icons
        errors={id(e) for e in s.logs if e.level=='error'}
        self._seen_log_errors.intersection_update(errors)
        if self.current=='logs':self._seen_log_errors=errors
        unread=len(errors-self._seen_log_errors)
        for key,badge in self._badges.items():
            tone=None
            value=''
            if key=='device' and device.connected:tone,value='success','●'
            elif key=='logs' and unread:tone,value='danger',str(unread)
            elif key=='perform' and run.phase.active:tone,value=run.phase.tone,'●'
            badge.setText(value)
            if tone:
                apply_style(badge,'color:'+c.get(tone,c['nav_text'])+';')
        name=(device.device.name+' · '+device.device.serial if device.connected else device.source)
        states={'connected':'已连接','connecting':'连接中…','disconnected':'未连接','scanning':'扫描中…','error':'连接失败'}
        state=states.get(device.status,device.status)
        if not device.connected and '失败' in (device.message or ''):state='连接失败'
        self.header.setText(name)
        self.hstate.setText(state)
        apply_style(self.hstate,'color:'+c['success' if device.connected else 'danger' if state=='连接失败' else 'text2']+';')
        apply_style(self.hdot,'color:'+c['success' if device.connected else 'text3']+';')
        self.hregion.setText('国服' if device.region=='cn' else '日服')
        chip_width=self.device_chip.layout().sizeHint().width()
        if self.device_chip.minimumWidth()!=chip_width:
            self.device_chip.setMinimumWidth(chip_width)
            self.device_chip.updateGeometry()
        self.device_chip.setAccessibleName(name+' · '+state+' · '+self.hregion.text())
        self.device_chip.setToolTip(device.message or '前往设备')
        active=bool(getattr(self.backend,'run_active',False) or run.phase.active)
        live_status=getattr(run,'live_status','')
        live_mode=run.kind=='perform' and (bool(live_status) or run.mode in ('coop','convoy',MODE_BY_KEY['coop'].label,MODE_BY_KEY['convoy'].label)) and run.phase.name!='IDLE'
        if live_mode:
            self._locked_chart=None
            chart=getattr(run,'live_chart',None)
        else:
            if active and self._locked_chart is None:self._locked_chart=getattr(self.backend,'run_chart',None) or s.chart
            if not active:self._locked_chart=None
            chart=self._locked_chart or s.chart
        live_label,phase_tone=footer_phase(run,live_mode)
        sid=chart.song.id if chart else None
        if sid!=self._last_cover:
            self._last_cover=sid
            self.cover.setPixmap(self.ctx.assets.jacket(sid,46,8)) if sid else self.cover.clear()
        caption=('#%s  %s'%(sid,chart.song.title)) if chart else live_label if live_mode else '未选择谱面'
        self.status.setText(QFontMetrics(self.status.font()).elidedText(caption,Qt.ElideRight,max(60,self.status.width())))
        self.status.setToolTip(caption)
        self.meta.setText('%s · %s 判定'%(chart.diff_label,chart.notes or '—') if chart else '等待当前局歌曲识别' if live_mode else '在「谱面」中选择')
        apply_style(self.diff_dot,'background:'+DIFF_COLORS.get(chart.diff if chart else '',c['bar_soft'])+';')
        title={'none':'没有运行中的任务','perform':'演出控制','ap':'历史排练','cp':'活动演出','activity':'活动演出'}.get(run.kind,run.kind)
        if run.mode and run.kind in ('perform','ap'):
            mode=MODE_BY_KEY.get(run.mode)
            title+=' · '+(mode.label if mode else run.mode)
        self.run_title.setText(title)
        self.phase_badge.setText('● '+live_label)
        self.phase_badge.setAccessibleName('运行状态：'+live_label)
        if self.phase_badge.property('footerTone')!=phase_tone:
            self.phase_badge.setProperty('footerTone',phase_tone)
            self.phase_badge.style().unpolish(self.phase_badge)
            self.phase_badge.style().polish(self.phase_badge)
        self.line.setValue(round(1000*min(1,max(0,run.progress))) if active else 1000 if run.phase.tone=='success' else 0)
        detail=run.reason or getattr(run,'live_detail','') or run.detail or (s.logs[-1].text if s.logs else '就绪')
        metrics=QFontMetrics(self.run_detail.font());room=max(100,self.run_detail.width())
        self.run_detail.setMaximumHeight(metrics.lineSpacing()*2+2)
        self.run_detail.setText(metrics.elidedText(detail,Qt.ElideRight,room*2-metrics.averageCharWidth()*4))
        self.run_detail.setToolTip(detail)
        self.offset.setText(('%+d ms'%run.offset_ms) if run.offset_ms else '0 ms')
        if self.stop_button.property('running')!=active:
            self.stop_button.setProperty('running',active)
            self.stop_button.style().unpolish(self.stop_button)
            self.stop_button.style().polish(self.stop_button)
