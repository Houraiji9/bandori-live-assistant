"""Qt session pages. Only invoke the shared Backend; never own device threads.

Context: backend, store, go(key). Store notifications must be pumped on the Qt
GUI thread by the shell. Constructor supports legacy context.b/context.s too.
"""
from public_vote_page import COOP_VOTE_CHOICES, vote_display
from PySide6.QtCore import Qt,QSize,QRect,QRectF
from PySide6.QtGui import QPixmap,QPainter,QColor,QFont,QLinearGradient,QFontMetrics
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QLabel,
    QPushButton,QComboBox,QLineEdit,QSpinBox,QCheckBox,QGroupBox,QTableWidget,QGridLayout,QProgressBar,
    QTableWidgetItem,QTextEdit,QHeaderView,QAbstractItemView,QApplication,QScrollArea,QSizePolicy,QLayout,QFrame)
from ui.model import MODES,MODE_BY_KEY,MATCH_MODES,REFILL_MODES,BOOST_REFILL_METHODS,JUDGMENTS,ROOMS,MODE_PRESETS,FIXED_CHARTS,Phase
from live_boost_refill import (format_refill_hint, format_refill_session_label,
                               format_refill_summary, format_refill_tooltip)
from ui.theme import PALETTES
from dataclasses import replace
from pathlib import Path
import re

GAME_DIR=Path(__file__).resolve().parent/'ui'/'resources'/'game'
# 每种演出模式在「本次演出」卡上的贴纸（名字见 ui/resources/game/manifest.json）。
MODE_STICKERS={'single':'go','practice':'ready','mining':'unstoppable','challenge':'fever','coop':'support',
               'convoy':'cheer','versus':'heartbeat','medley':'banzai','v5':'start'}


class ModeTile(QPushButton):
    """模式卡：自绘圆角块；选中为粉色渐变白字，悬停加深。"""
    def __init__(self,ctx,mode):
        super().__init__();self.ctx=ctx;self.mode_def=mode;self.setCheckable(True);self.setObjectName('modeTile');self.setAccessibleName(mode.label)
        self.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed);self.setFixedHeight(72);self.setMinimumWidth(0);self.setAttribute(Qt.WA_Hover)
        self.setToolTip(mode.desc);self.setCursor(Qt.PointingHandCursor)
    def sizeHint(self):return QSize(170,72)
    def minimumSizeHint(self):return QSize(0,72)
    def paintEvent(self,event):
        c=getattr(self.ctx,'colors',PALETTES['light']);p=QPainter(self);p.setRenderHint(QPainter.Antialiasing)
        rect=QRectF(self.rect()).adjusted(.5,.5,-.5,-.5);on=self.isChecked();down=self.isDown() and self.isEnabled()
        if down:
            # 按下：卡片略缩一圈、颜色加深、文字下沉 1px，松手即恢复。
            rect=rect.adjusted(2,2,-2,-2);p.translate(0,1)
        if on:
            top,bottom=QColor(c['accent']).lighter(112),QColor(c['accent'])
            if down:top,bottom=top.darker(112),bottom.darker(112)
            g=QLinearGradient(rect.topLeft(),rect.bottomRight());g.setColorAt(0,top);g.setColorAt(1,bottom);p.setBrush(g)
        elif down:p.setBrush(QColor(c['pressed']).darker(112))
        else:p.setBrush(QColor(c['pressed'] if self.underMouse() and self.isEnabled() else c['sunken']))
        p.setPen(Qt.NoPen);p.drawRoundedRect(rect,14,14)
        if not self.isEnabled():p.setOpacity(.55)
        font=QFont(self.font());font.setBold(True);font.setPixelSize(14);p.setFont(font)
        p.setPen(QColor('white' if on else c['text']));p.drawText(QRect(13,9,self.width()-26,22),Qt.AlignLeft|Qt.AlignVCenter,self.mode_def.label)
        font.setBold(False);font.setPixelSize(12);p.setFont(font);p.setPen(QColor(255,255,255,215) if on else QColor(c['text2']))
        p.drawText(QRect(13,34,self.width()-26,32),Qt.AlignLeft|Qt.AlignTop|Qt.TextWordWrap,self.mode_def.desc)
        if self.mode_def.tag:
            font.setPixelSize(10);font.setBold(True);p.setFont(font);tw=p.fontMetrics().horizontalAdvance(self.mode_def.tag)+12
            pill=QRectF(self.width()-tw-10,11,tw,18);p.setPen(Qt.NoPen);p.setBrush(QColor(255,255,255,60) if on else QColor(c['surface']))
            p.drawRoundedRect(pill,9,9);p.setPen(QColor('white' if on else c['text2']));p.drawText(pill,Qt.AlignCenter,self.mode_def.tag)
        if self.hasFocus():p.setPen(QColor(c['accent']));p.setBrush(Qt.NoBrush);p.drawRoundedRect(rect.adjusted(1,1,-1,-1),13,13)


class ElidedCombo(QComboBox):
    """当前项太长时以「…」收尾，完整名字在下拉列表和悬停提示里。"""
    def paintEvent(self,event):
        from PySide6.QtWidgets import QStylePainter,QStyleOptionComboBox,QStyle
        painter=QStylePainter(self);option=QStyleOptionComboBox();self.initStyleOption(option)
        painter.drawComplexControl(QStyle.CC_ComboBox,option)
        field=self.style().subControlRect(QStyle.CC_ComboBox,option,QStyle.SC_ComboBoxEditField,self)
        option.currentText=self.fontMetrics().elidedText(option.currentText,Qt.ElideRight,max(20,field.width()-4))
        painter.drawControl(QStyle.CE_ComboBoxLabel,option)


def combo(values,editable=False):
    box=QComboBox();box.setEditable(editable)
    for value in values:
        if isinstance(value,tuple):box.addItem(value[1],value[0])
        else:box.addItem(value,value)
    return box

def text(value):return '未知' if value is None else str(value)

def chart_caption(chart):
    return '#%s  %s · %s · %s判定'%(chart.song.id,chart.song.title,chart.diff_label,text(chart.notes)) if chart else '尚未选择谱面'


class ChartHero(QLabel):
    """曲绘模糊横幅 + 曲名 + 右侧状态贴纸。"""
    def __init__(self,ctx):
        super().__init__();self.ctx=ctx;self.setMinimumHeight(104);self.setMaximumHeight(118)
        self.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed);self.setMinimumWidth(0)
        self.setStyleSheet('background: #211d30; border-radius: 14px;');self.setScaledContents(True)
        row=QHBoxLayout(self);row.setContentsMargins(14,10,8,10);row.setSpacing(12);self.cover=QLabel();self.cover.setFixedSize(66,66);row.addWidget(self.cover)
        # 曲名单行省略，不换行撑高卡片；窄时收起贴纸。
        self.caption=QLabel();self.caption.setWordWrap(False);self.caption.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred);self.caption.setMinimumWidth(0)
        self.caption.setStyleSheet('color: white; background: transparent; font-weight: 600;');row.addWidget(self.caption,1)
        self.sticker=QLabel();self.sticker.setStyleSheet('background: transparent;');self.sticker.setFixedHeight(84);row.addWidget(self.sticker,0,Qt.AlignVCenter);self._sticker=None;self._chart=None;self._placeholder=None
    def setText(self,value):self.caption.setText(value)
    def _fit(self):
        has_art=self.sticker.pixmap() is not None and not self.sticker.pixmap().isNull()
        self.sticker.setVisible(has_art and self.width()>=300)
        chart=self._chart
        if not chart:
            self.caption.setWordWrap(False)
            self.caption.setToolTip('')
            if self._placeholder:
                from html import escape
                self.setText('<span style="font-size:15px;font-weight:800">%s</span><br><span style="font-size:12px">%s</span>'%tuple(escape(v) for v in self._placeholder));return
            self.setText('<span style="font-size:15px;font-weight:800">还没有选择谱面</span><br><span style="font-size:12px">点「更换谱面」去挑一首</span>');return
        from html import escape
        font=QFont(self.font());font.setPixelSize(17);font.setBold(True);metrics=QFontMetrics(font)
        room=max(60,self.width()-14-66-12-8-(self.sticker.width()+12 if self.sticker.isVisible() else 0)-6)
        meta='<span style="font-size:12px">%s · %s 判定</span>'%(chart.diff_label,text(chart.notes))
        if metrics.horizontalAdvance(chart.song.title)<=room:
            self.caption.setWordWrap(False);self.caption.setToolTip('')
            self.setText('<span style="color:#cfc8e0;font-size:12px">#%s</span><br><span style="font-size:17px;font-weight:800">%s</span><br>%s'%(chart.song.id,escape(chart.song.title),meta))
        else:
            # 窄的时候曲名最多两行（省掉编号行），卡片高度不变。
            title=metrics.elidedText(chart.song.title,Qt.ElideRight,room*2-metrics.averageCharWidth()*2)
            self.caption.setWordWrap(True);self.caption.setToolTip(chart.song.title)
            self.setText('<span style="font-size:16px;font-weight:800">%s</span><br><span style="font-size:12px">#%s</span> · %s'%(escape(title),chart.song.id,meta))
    def resizeEvent(self,event):
        super().resizeEvent(event);self._fit()
    def minimumSizeHint(self):return QSize(0,104)
    def sizeHint(self):return QSize(300,110)
    def set_sticker(self,name):
        if name==self._sticker:return
        self._sticker=name;assets=getattr(self.ctx,'assets',None)
        art=assets.stamp(name,84) if assets is not None and name and hasattr(assets,'stamp') else None
        if isinstance(art,QPixmap) and not art.isNull():self.sticker.setPixmap(art)
        else:self.sticker.clear()
        self._fit()
    def update_chart(self,chart,placeholder=None):
        changed=chart!=self._chart
        self._chart=chart;self._placeholder=placeholder
        if changed or chart is None:
            QLabel.clear(self);self.cover.clear()
        self._fit()
        assets=getattr(self.ctx,'assets',None)
        if assets is None or chart is None:self.cover.clear();return
        try:
            cover=assets.jacket(chart.song.id,66,10)
            if isinstance(cover,QPixmap):self.cover.setPixmap(cover)
            banner=assets.banner(chart.song.id,max(self.width(),320),110)
            if isinstance(banner,QPixmap):self.setPixmap(banner)
        except (AttributeError,TypeError,OSError):pass

def titled_box(title):
    """圆角卡片：标题是普通 QLabel（可加粗放大），不用 QGroupBox 自带标题。"""
    group=QGroupBox();group.setObjectName('card');group.setAccessibleName(title);layout=QVBoxLayout(group)
    if title:head=QLabel(title);head.setObjectName('cardTitle');layout.addWidget(head)
    return group,layout


class WrappingStatus(QLabel):
    def __init__(self):
        super().__init__();self.setWordWrap(True);self.setMinimumWidth(0);self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Minimum)
    def resizeEvent(self,event):
        super().resizeEvent(event)
        needed=max(self.fontMetrics().lineSpacing(),self.heightForWidth(max(80,event.size().width())))
        if self.minimumHeight()!=needed:self.setMinimumHeight(needed)
    def setText(self,value):
        super().setText(value)
        self.setMinimumHeight(max(self.fontMetrics().lineSpacing(),self.heightForWidth(max(80,self.width()))))


class SessionPage(QWidget):
    def __init__(self,ctx):
        super().__init__();self.ctx=ctx
        self.b=getattr(ctx,'backend',None) or ctx.b
        self.s=getattr(ctx,'store',None) or ctx.s
        self.layout=QVBoxLayout(self);self.layout.setContentsMargins(28,8,28,16);self.layout.setSpacing(16)
        # 标题与说明显示在主窗口顶栏；这里保留对象但不占位置。
        self.heading=QLabel(self.title,self);self.heading.setObjectName('pageTitle');self.heading.hide()
        self.hint=QLabel(self.subtitle,self);self.hint.setWordWrap(True);self.hint.setObjectName('subtitle');self.hint.hide()
        self.build();self.compact();self.refresh()
    def compact(self):
        for label in self.findChildren(QLabel):label.setMinimumWidth(0)
        for table in self.findChildren(QTableWidget):table.setMinimumSize(0,70)

    def card(self,title):
        group,layout=titled_box(title);self.layout.addWidget(group);return layout
    def button(self,layout,label,fn):
        button=QPushButton(label)
        if label.startswith('开始') or label.startswith('连接所选'):button.setObjectName('primary')
        if label=='停止':button.setObjectName('danger')
        button.clicked.connect(lambda checked=False:self.invoke(fn));layout.addWidget(button);return button
    def invoke(self,fn):
        try:return fn()
        except (ValueError,RuntimeError,OSError,TypeError) as exc:self.b.log(str(exc),'error')
    def busy(self):
        return self.s.run.phase.active or getattr(self.b,'active',False) is True or getattr(self.b,'_worker_busy',False) is True
    def state(self,layout):
        self.status=QLabel();self.status.setWordWrap(True);layout.addWidget(self.status)
    def run_status(self):
        run=self.s.run
        self.status.setText('%s · 第%s首\n%s'%(run.phase.label,run.round,(run.reason or run.detail)+' · 当前偏移 '+str(run.offset_ms)+' ms'))
    def table(self,layout,headers):
        table=QTableWidget(0,len(headers));table.setHorizontalHeaderLabels(headers)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers);table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        table.horizontalHeader().setStretchLastSection(True);layout.addWidget(table);return table
    @staticmethod
    def rows(table,rows):
        signature=tuple(tuple(text(v) for v in row) for row in rows)
        old=getattr(table,'_row_signature',None)
        if old==signature:return
        table._row_signature=signature
        append=old is not None and len(signature)>=len(old) and signature[:len(old)]==old
        start=len(old) if append else 0
        follow=table.verticalScrollBar().value()==table.verticalScrollBar().maximum()
        signals=table.blockSignals(True);table.setUpdatesEnabled(False)
        try:
            if not append:table.setRowCount(0)
            table.setRowCount(len(signature))
            for i in range(start,len(signature)):
                for j,value in enumerate(signature[i]):table.setItem(i,j,QTableWidgetItem(value))
        finally:table.blockSignals(signals);table.setUpdatesEnabled(True)
        if append and follow:table.scrollToBottom()


class PerformPage(SessionPage):
    key='perform';title='演出控制';subtitle='选模式 → 核对 → 开始，Esc 随时停止。';header_hint='选模式 → 核对 → 开始 · Esc 随时停止';topics='device chart chart_recognized run micro rounds'
    def build(self):
        modes=self.card('演出模式');self.mode=combo([(m.key,m.label) for m in MODES]);self.mode.hide()
        grid=QGridLayout();grid.setHorizontalSpacing(6);grid.setVerticalSpacing(3);modes.addLayout(grid);self.mode_tiles={}
        for i,m in enumerate(MODES):
            tile=ModeTile(self.ctx,replace(m,desc='选 CP 档位与首数，或持续演出。',tag='CP') if m.key=='challenge' else m)
            tile.clicked.connect(lambda checked=False,k=m.key:self.select_mode(k));grid.addWidget(tile,i//3,i%3);self.mode_tiles[m.key]=tile
        for i in range(3):grid.setColumnStretch(i,1)
        self.mode.setCurrentIndex(max(0,self.mode.findData(self.s.options.get('mode','single'))))
        self.prep=QLabel();self.prep.setWordWrap(True);self.prep.setObjectName('note');self.prep.setTextFormat(Qt.RichText)
        self.form=QFormLayout();self.controls={}
        for key,values in [('count',None),('judgment',JUDGMENTS),('speed',['高能','摸鱼']),('room',ROOMS),('coop_diff',['请选择难度','EASY','NORMAL','HARD','EXPERT']),('coop_pick',list(COOP_VOTE_CHOICES)),('convoy_diff',['沿用当前谱面','EASY','NORMAL','HARD','EXPERT']),('pick',['不指定歌曲','直接点确定']),('match',['单人匹配','车队模式']),('mining_queue',None),('auto_restart',False),('auto_song',False),('third_key',['正常打完','末键 MISS'])]:
            if values is False:w=QCheckBox();w.setProperty('toggle',True);w.setChecked(bool(self.s.options.get(key)))
            elif values:w=combo(values);w.setCurrentText(str(vote_display(self.s.options.get(key,'')) if key=='coop_pick' else self.s.options.get(key,'')))
            elif key=='count':w=QSpinBox();w.setRange(0,99999);w.setValue(int(self.s.options.get(key,1)));w.setSpecialValueText('连续')
            else:w=QLineEdit(str(self.s.options.get(key,'')));w.setPlaceholderText('歌曲 ID，逗号分隔；空 = 当前列表')
            self.controls[key]=w
            if isinstance(w,QCheckBox):w.toggled.connect(lambda value,k=key:self.option_changed(k,value))
            elif isinstance(w,QSpinBox):w.valueChanged.connect(lambda value,k=key:self.option_changed(k,value))
            elif isinstance(w,QComboBox):w.currentTextChanged.connect(lambda value,k=key:self.option_changed(k,value))
            else:w.textChanged.connect(lambda value,k=key:self.option_changed(k,value))
            self.form.addRow({'count':'自动首数','judgment':'判定策略','speed':'导航速度','room':'协力房间','coop_diff':'协力难度','coop_pick':'协力投票','convoy_diff':'车队难度','pick':'车队选曲','match':'匹配方式','mining_queue':'挖矿队列','auto_restart':'异常时重启','auto_song':'自动识曲','third_key':'第三首末键'}[key],w)
        self.controls['count'].setToolTip('0 = 连续演出，直到手动停止')
        self.controls['coop_pick'].setToolTip('「随机选曲」点游戏内置随机按钮直接提交；「当前谱面」为一次性选歌，选完一次后自动切换为「直接确认（当前选曲）」')
        # 协力跳车保体力（国服）：总开关 + 三项可自由勾选的判定条件（少技能 / 少人 / 未达指定分数）
        self.bailout_box=QWidget();bailout_v=QVBoxLayout(self.bailout_box);bailout_v.setContentsMargins(0,0,0,0);bailout_v.setSpacing(4)
        bailout_top=QHBoxLayout();bailout_top.setContentsMargins(0,0,0,0);bailout_top.setSpacing(8)
        bailout_toggle=QCheckBox();bailout_toggle.setProperty('toggle',True);bailout_toggle.setChecked(bool(self.s.options.get('coop_bailout',False)))
        self.bailout_hint=QLabel();self.bailout_hint.setObjectName('hint');self.bailout_hint.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        bailout_top.addWidget(bailout_toggle,0,Qt.AlignVCenter);bailout_top.addWidget(self.bailout_hint,1,Qt.AlignVCenter)
        bailout_v.addLayout(bailout_top)
        bailout_rules=QHBoxLayout();bailout_rules.setContentsMargins(0,0,0,0);bailout_rules.setSpacing(6)
        bailout_skill=QCheckBox('少技能');bailout_skill.setChecked(bool(self.s.options.get('coop_bailout_skill',True)))
        bailout_short=QCheckBox('少人');bailout_short.setChecked(bool(self.s.options.get('coop_bailout_short',True)))
        bailout_score=QCheckBox('未达分数');bailout_score.setChecked(bool(self.s.options.get('coop_bailout_score',False)))
        bailout_min_score=QSpinBox();bailout_min_score.setRange(100,5000);bailout_min_score.setSingleStep(50);bailout_min_score.setSuffix(' 万')
        bailout_min_score.setStyleSheet('QSpinBox { padding: 3px 20px 3px 6px; }')
        bailout_min_score.setFixedWidth(max(92,bailout_min_score.fontMetrics().horizontalAdvance('5000 万')+34));bailout_min_score.setFixedHeight(30)
        bailout_min_score.setValue(max(100,min(5000,int(self.s.options.get('coop_bailout_min_score',1500)))))
        bailout_rules.addWidget(bailout_skill,0,Qt.AlignVCenter);bailout_rules.addWidget(bailout_short,0,Qt.AlignVCenter)
        bailout_rules.addWidget(bailout_score,0,Qt.AlignVCenter);bailout_rules.addWidget(bailout_min_score,0,Qt.AlignVCenter);bailout_rules.addStretch(1)
        bailout_v.addLayout(bailout_rules)
        self.controls['coop_bailout']=bailout_toggle;self.controls['coop_bailout_skill']=bailout_skill
        self.controls['coop_bailout_short']=bailout_short;self.controls['coop_bailout_score']=bailout_score
        self.controls['coop_bailout_min_score']=bailout_min_score
        bailout_toggle.toggled.connect(lambda value:self.option_changed('coop_bailout',value))
        bailout_skill.toggled.connect(lambda value:self.option_changed('coop_bailout_skill',value))
        bailout_short.toggled.connect(lambda value:self.option_changed('coop_bailout_short',value))
        bailout_score.toggled.connect(lambda value:self.option_changed('coop_bailout_score',value))
        bailout_min_score.valueChanged.connect(lambda value:self.option_changed('coop_bailout_min_score',value))
        bailout_tip='默认关闭。开启后在国服协力中命中任意已勾选条件即保体力退房：\n1. 少技能：返场处核对累计发动技能不足 6 个\n2. 少人：返场时分数条缺色或单人色条极短（如队友掉线/死血）\n3. 未达分数：曲末实时总分低于设定阈值（单位：万分，如 1500 万）'
        self.bailout_box.setToolTip(bailout_tip);bailout_toggle.setToolTip(bailout_tip)
        bailout_skill.setToolTip('返场处核对累计发动技能数，确证不足 6 个立即跳车')
        bailout_short.setToolTip('返场时核对左上角 5 色分数条：缺色或单人色条 ≤22px 且不足其余 4 人中位 24% 时立即跳车')
        bailout_score.setToolTip('尾音前约 1.5 秒核对左上角实时得分，低于设定阈值立即跳车')
        bailout_min_score.setToolTip('目标分数阈值（单位：万分，例如 1500 万 = 15,000,000）')
        self.form.addRow('跳车保体力',self.bailout_box)
        for mode, choices in MODE_PRESETS.items():
            key=mode+'_preset'; w=combo(list(choices)); w.setCurrentText(str(self.s.options.get(key,choices[0])))
            self.controls[key]=w;w.currentTextChanged.connect(lambda value,k=key:self.option_changed(k,value));self.form.addRow('组曲曲目' if mode=='medley' else '车队固定曲目',w)
        for key,label in [('versus_diff','对邦难度'),('v5_diff','5v5 难度'),('mining_diff','挖矿难度')]: 
            w=combo(['沿用当前谱面','EASY','NORMAL','HARD','EXPERT']+(['SPECIAL'] if key=='mining_diff' else []));w.setCurrentText(str(self.s.options.get(key,'沿用当前谱面')))
            self.controls[key]=w;w.currentTextChanged.connect(lambda value,k=key:self.option_changed(k,value));self.form.addRow(label,w)
        for key,label,choices in [('versus_room','对邦房型',['活动歌曲','自由选曲']),('versus_pick','对邦选歌',['不指定歌曲','直接点确定'])]:
            w=combo(choices);w.setCurrentText(str(self.s.options.get(key,'自由选曲' if key=='versus_room' else '不指定歌曲')))
            self.controls[key]=w;w.currentTextChanged.connect(lambda value,k=key:self.option_changed(k,value));self.form.addRow(label,w)
        # 自动补火（协力 / 组曲 / 对邦 / 5v5）：单行紧凑控件，避免左栏撑出滚动条。
        self.refill_row=QWidget();refill_layout=QHBoxLayout(self.refill_row);refill_layout.setContentsMargins(0,0,0,0);refill_layout.setSpacing(5)
        refill_toggle=QCheckBox();refill_toggle.setProperty('toggle',True);refill_toggle.setChecked(bool(self.s.options.get('auto_refill',False)))
        refill_method=combo(list(BOOST_REFILL_METHODS));refill_method.setStyleSheet('QComboBox { padding: 4px 24px 4px 10px; }')
        refill_method.setFixedWidth(max(122,refill_method.fontMetrics().horizontalAdvance('100星石')+62));refill_method.setFixedHeight(32);refill_method.setCurrentText(str(self.s.options.get('refill_method','小火罐')))
        refill_amount=QSpinBox();refill_amount.setRange(1,90);refill_amount.setSuffix(' 火');refill_amount.setStyleSheet('QSpinBox { padding: 4px 22px 4px 9px; }')
        refill_amount.setFixedWidth(max(94,refill_amount.fontMetrics().horizontalAdvance('90 火')+46));refill_amount.setFixedHeight(32);refill_amount.setValue(max(1,min(90,int(self.s.options.get('refill_amount',10)))))
        self.refill_hint=QLabel();self.refill_hint.setObjectName('hint');self.refill_hint.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        refill_layout.addWidget(refill_toggle,0,Qt.AlignVCenter);refill_layout.addWidget(refill_method,0,Qt.AlignVCenter);refill_layout.addWidget(refill_amount,0,Qt.AlignVCenter);refill_layout.addWidget(self.refill_hint,1,Qt.AlignVCenter)
        self.controls['auto_refill']=refill_toggle;self.controls['refill_method']=refill_method;self.controls['refill_amount']=refill_amount
        refill_toggle.toggled.connect(lambda value:self.option_changed('auto_refill',value))
        refill_method.currentTextChanged.connect(lambda value:self.option_changed('refill_method',value))
        refill_amount.valueChanged.connect(lambda value:self.option_changed('refill_amount',value))
        refill_tip='默认关闭。国服协力/组曲/对邦/5v5 打完不足 3 火时，自动按所选形式（小火罐 +1、大火罐 +10、100星石 +10）与补火量补充（上限 99 火）'
        self.refill_row.setToolTip(refill_tip);refill_toggle.setToolTip(refill_tip)
        self.form.addRow('自动补火',self.refill_row)
        self.cp_cost=combo(['','200','400','800','1600'],True);self.cp_cost.setCurrentText(str(self.s.options.get('cp_cost') or ''));self.cp_cost.lineEdit().setPlaceholderText('选择游戏里的档位');self.form.addRow('每局 CP',self.cp_cost)
        self.cp_count=QSpinBox();self.cp_count.setRange(1,99999);self.cp_count.setValue(int(self.s.options.get('activity_count',1)));self.form.addRow('本次首数',self.cp_count)
        self.cp_drain=QCheckBox('打到不能再开新一局');self.cp_drain.setProperty('toggle',True);self.cp_drain.setChecked(self.s.options.get('activity_drain',False) is True);self.form.addRow('',self.cp_drain)
        self.cp_cost.currentTextChanged.connect(lambda value:self.cp_draft_changed('cp_cost',value));self.cp_count.valueChanged.connect(lambda value:self.cp_draft_changed('activity_count',value));self.cp_drain.toggled.connect(lambda value:self.cp_draft_changed('activity_drain',value))
        # 微操：嵌在「本次演出」卡里的浅色小面板
        self.micro_panel=QGroupBox('微操方案');self.micro_panel.setObjectName('microPanel');self.micro_panel.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Minimum);micro=QVBoxLayout(self.micro_panel);micro.setSizeConstraint(QLayout.SetMinimumSize);micro.setSpacing(8)
        self.micro_plan=ElidedCombo();self.micro_plan.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed);self.micro_plan.setMinimumHeight(36)
        self.micro_link=QPushButton('编辑');self.micro_link.setFixedWidth(60);self.micro_link.setObjectName('ghost');self.micro_link.setMinimumHeight(36);self.micro_link.clicked.connect(lambda checked=False:self.invoke(lambda:self.ctx.go('micro')))
        micro_row=QHBoxLayout();micro_row.addWidget(self.micro_plan,1);micro_row.addWidget(self.micro_link);micro.addLayout(micro_row)
        # 开关和状态放同一行，状态文字与开关文字垂直居中对齐。
        toggle_row=QHBoxLayout();toggle_row.setSpacing(14);micro.addLayout(toggle_row)
        self.micro_toggle=QCheckBox('演出时应用');self.micro_toggle.setProperty('toggle',True);self.micro_toggle.setMinimumHeight(24);toggle_row.addWidget(self.micro_toggle,0,Qt.AlignVCenter)
        self.micro_status=WrappingStatus();self.micro_status.setObjectName('hint');self.micro_status.setMinimumHeight(18);self.micro_status.setAlignment(Qt.AlignLeft|Qt.AlignVCenter);toggle_row.addWidget(self.micro_status,1,Qt.AlignVCenter)
        self._micro_choices={};self._micro_chart=None;self._micro_pending=None;self._micro_error='';self.micro_plan.currentIndexChanged.connect(self.micro_selected);self.micro_toggle.toggled.connect(self.toggle_micro)
        self._last_run_token=None;self._chart_at_terminal=None;self._recognized_at_terminal=None;self._live_chart_dismissed=False
        self.mode.currentIndexChanged.connect(self.mode_changed)
        run=self.card('本次演出');run.setAlignment(Qt.AlignTop);self.target=ChartHero(self.ctx);run.addWidget(self.target)
        row=QHBoxLayout();row.setSpacing(8);run.addLayout(row)
        for caption,fn in (('更换谱面',lambda:self.ctx.go('charts')),('从画面识别',self.b.recognize_song)):
            self.button(row,caption,fn).setObjectName('soft')
        run.addWidget(self.micro_panel)
        # 匹配模式赛前临时 AP 开关：待机与运行中赛前阶段（匹配/投票/准备页/结算等待）均可随时点击。
        self.temp_ap_panel=QFrame();self.temp_ap_panel.setObjectName('soft');self.temp_ap_panel.setFixedHeight(38)
        temp_ap_row=QHBoxLayout(self.temp_ap_panel);temp_ap_row.setContentsMargins(10,0,10,0);temp_ap_row.setSpacing(10)
        self.temp_ap=QCheckBox('临时 AP（仅本局）');self.temp_ap.setProperty('toggle',True);self.temp_ap.setMinimumHeight(24)
        self.temp_ap.setToolTip('赛前可按。开启后下一首匹配演出将临时按 AP（0 抖动）演奏，本首结束后自动恢复原判定策略')
        self.temp_ap.clicked.connect(self.toggle_temp_ap)
        self.temp_ap_status=QLabel('赛前可按 · 结束后恢复');self.temp_ap_status.setObjectName('hint');self.temp_ap_status.setWordWrap(False);self.temp_ap_status.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        self.temp_ap_status.setToolTip('赛前可按。开启后下一首匹配演出将临时按 AP（0 抖动）演奏，本首结束后自动恢复原判定策略')
        temp_ap_row.addWidget(self.temp_ap,0,Qt.AlignVCenter);temp_ap_row.addWidget(self.temp_ap_status,1,Qt.AlignVCenter)
        run.addWidget(self.temp_ap_panel)
        # 匹配模式选歌/赛前单次切难度：待机、选歌投票、抽选及点准备前均可一键切换，仅本局生效，打完自动恢复默认。
        self.temp_diff_panel=QFrame();self.temp_diff_panel.setObjectName('soft');self.temp_diff_panel.setFixedHeight(38)
        temp_diff_row=QHBoxLayout(self.temp_diff_panel);temp_diff_row.setContentsMargins(10,0,10,0);temp_diff_row.setSpacing(6)
        self.temp_diff_label=QLabel('临时难度');self.temp_diff_label.setWordWrap(False)
        temp_diff_tip='选歌/赛前可一键单次切换下一首难度（含 SPECIAL，若曲目无 SP 自动回退默认），本首结束后自动恢复默认难度；再次点击已选中按钮可取消'
        self.temp_diff_panel.setToolTip(temp_diff_tip);self.temp_diff_label.setToolTip(temp_diff_tip)
        temp_diff_row.addWidget(self.temp_diff_label,0,Qt.AlignVCenter)
        diff_pills=QHBoxLayout();diff_pills.setContentsMargins(0,0,0,0);diff_pills.setSpacing(3)
        self.temp_diff_buttons={}
        for key,short in (('easy','EZ'),('normal','NM'),('hard','HD'),('expert','EX'),('special','SP')):
            btn=QPushButton(short);btn.setObjectName('diffPill');btn.setCheckable(True);btn.setFixedSize(28,24)
            btn.setToolTip(f'单次切换本局为 {key.upper()}（再次点击恢复默认）')
            btn.clicked.connect(lambda checked=False,d=key:self.select_temp_diff(d))
            self.temp_diff_buttons[key]=btn;diff_pills.addWidget(btn,0,Qt.AlignVCenter)
        temp_diff_row.addLayout(diff_pills,0)
        self.temp_diff_status=QLabel('选歌期可切');self.temp_diff_status.setObjectName('hint');self.temp_diff_status.setWordWrap(False);self.temp_diff_status.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        self.temp_diff_status.setToolTip(temp_diff_tip)
        temp_diff_row.addWidget(self.temp_diff_status,1,Qt.AlignVCenter)
        run.addWidget(self.temp_diff_panel)
        self.start=self.button(run,'开始演出',self.start_run);self.start.setMinimumHeight(46)
        # 拦截提示和对应的处理按钮放在同一行，省一行高度。
        links=QHBoxLayout();links.setSpacing(8);run.addLayout(links)
        self.warning=QLabel();self.warning.setWordWrap(True);self.warning.setObjectName('chip');self.warning.setProperty('tone','warning');links.addWidget(self.warning,1)
        self.device_link=self.button(links,'去连接设备',lambda:self.ctx.go('device'))
        self.region_link=self.button(links,'切换所需区服',lambda:self.b.set_region(MODE_BY_KEY[self.mode.currentData()].region))
        self.phone_link=self.button(links,'改用单曲',lambda:self.select_mode('single'))
        self.refill_review=self.button(links,'核对补火',self.review_refill)
        self.refill_review.hide()
        for b in (self.device_link,self.region_link,self.phone_link,self.refill_review):b.setObjectName('soft')
        self.checks=QLabel();self.checks.setWordWrap(True);self.checks.setTextFormat(Qt.RichText);run.addWidget(self.checks)
        run.addWidget(self.prep)
        self.stop_btn=self.button(run,'停止',self.b.stop);self.stop_btn.hide()
        self.state(run);self.status.hide()
    def compact(self):
        cards=[self.layout.itemAt(i).widget() for i in range(self.layout.count()) if isinstance(self.layout.itemAt(i).widget(),QGroupBox)]
        modes,run_card=cards;self.perform_cards=cards
        for i in range(self.layout.count()-1,-1,-1):
            if self.layout.itemAt(i).spacerItem():self.layout.takeAt(i)
        for card in cards:self.layout.removeWidget(card);card.setMinimumWidth(0);card.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Minimum);card.layout().setSpacing(6);card.layout().setContentsMargins(14,8,14,10)
        modes.layout().setContentsMargins(14,3,14,4)
        self.form.setHorizontalSpacing(14);self.form.setVerticalSpacing(1);self.form.setLabelAlignment(Qt.AlignLeft|Qt.AlignVCenter)
        options,options_layout=titled_box('选项');options_layout.setContentsMargins(14,3,14,3);options_layout.setSpacing(4);options_layout.addLayout(self.form)
        column=QWidget();stack=QVBoxLayout(column);stack.setContentsMargins(0,0,0,0);stack.setSpacing(4);stack.addWidget(modes);stack.addWidget(options);stack.addStretch()
        scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setFrameShape(QScrollArea.NoFrame);scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff);scroll.setWidget(column);scroll.setMinimumSize(0,0)
        self.perform_columns=row=QHBoxLayout();row.setSpacing(16);self.layout.addLayout(row,1);row.addWidget(scroll,57)
        right=QWidget();right.setMinimumWidth(0);right.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Expanding);right_layout=QVBoxLayout(right);right_layout.setContentsMargins(0,0,0,0);right_layout.setSpacing(10);right_layout.addWidget(run_card);right_layout.addStretch()
        right_scroll=QScrollArea();right_scroll.setWidgetResizable(True);right_scroll.setFrameShape(QScrollArea.NoFrame);right_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff);right_scroll.setMinimumSize(0,0);right_scroll.setWidget(right);row.addWidget(right_scroll,42)
        self.perform_live,live=titled_box('运行状态');live.setContentsMargins(14,12,14,14);live.setSpacing(8)
        self.perform_phase=QLabel();self.perform_phase.setObjectName('cardTitle');live.addWidget(self.perform_phase)
        self.perform_progress=QProgressBar();self.perform_progress.setRange(0,100);self.perform_progress.setTextVisible(False);live.addWidget(self.perform_progress)
        self.perform_detail=QLabel();self.perform_detail.setWordWrap(True);self.perform_detail.setObjectName('hint');live.addWidget(self.perform_detail)
        self.perform_refill=QLabel();self.perform_refill.setWordWrap(True);self.perform_refill.setObjectName('hint');self.perform_refill.hide();live.addWidget(self.perform_refill)
        self.manual_bailout_btn=QPushButton('主动跳车')
        self.manual_bailout_btn.setObjectName('soft')
        self.manual_bailout_btn.setMinimumHeight(32)
        self.manual_bailout_btn.setToolTip('监管时提前发现缺技能或队友掉线等异常，可手动立即触发保体力跳车（先尝试快捷退房，确认网络和游戏页面后才点击；无法安全完成时回退到重启恢复）')
        self.manual_bailout_btn.clicked.connect(lambda checked=False:self.invoke(self.trigger_manual_bailout))
        self.manual_bailout_btn.hide()
        live.addWidget(self.manual_bailout_btn)
        right_layout.insertWidget(0,self.perform_live)
        for label in self.findChildren(QLabel):label.setMinimumWidth(0)
    def run_status(self):
        super().run_status()
    def mode_changed(self):
        self.s.options['mode']=self.mode.currentData();self.remember_options();self.refresh()
    def option_changed(self,key,value):
        self.s.options[key]=value;self.remember_options()
        if key in ('convoy_diff','coop_diff','auto_song','coop_pick','convoy_preset','judgment',
                   'coop_bailout','coop_bailout_skill','coop_bailout_short','coop_bailout_score','coop_bailout_min_score',
                   'auto_refill','refill_method','refill_amount'):self.refresh()
    def review_refill(self):
        from PySide6.QtWidgets import QMessageBox
        from refill_journal import pending_payment, reconcile_payment
        if self.busy() or getattr(self.b, 'is_preview', False) is True:
            return
        root = Path(self.b.output_root)
        entry = pending_payment(root)
        if not entry:
            QMessageBox.information(self, '核对补火', '当前没有待核对的补火。')
            return
        pay = entry['payment']
        box = QMessageBox(self)
        box.setWindowTitle('核对补火')
        box.setText(f"{pay['started_at']} · {pay['method']} × {pay['units']}。请先核对游戏内余额和消费记录。")
        received = box.addButton('已扣除并到账', QMessageBox.AcceptRole)
        declined = box.addButton('确认未消费', QMessageBox.DestructiveRole)
        cancel = box.addButton('暂不处理', QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        if box.clickedButton() in (received, declined):
            reconcile_payment(root, entry, box.clickedButton() is received)
            self.b.refresh_sessions()
            self.refresh()
            QMessageBox.information(self, '核对补火', '核对结果已保存。')

    def _has_pending_refill(self):
        if getattr(self.b, 'is_preview', False) is True:
            return False
        if any(bool((getattr(s, 'refill', None) or {}).get('pending'))
               for s in (getattr(self.s, 'sessions', None) or ())):
            return True
        raw_root = getattr(self.b, 'output_root', None)
        if not isinstance(raw_root, (str, Path)):
            return False
        journal_file = Path(raw_root) / '补火核对.json'
        if not journal_file.is_file():
            return False
        try:
            import json
            data = json.loads(journal_file.read_text(encoding='utf-8-sig'))
            return bool(isinstance(data, dict) and data.get('pending'))
        except (OSError, ValueError, TypeError):
            return False

    def toggle_temp_ap(self,checked):
        fn=getattr(self.b,'set_temp_ap',None)
        if callable(fn):
            if fn(bool(checked)) is False:
                self.refresh()
        else:
            self.s.run.temp_ap=bool(checked)
            self.refresh()
    def _current_default_diff(self):
        m=self.mode.currentData()
        key={'coop':'coop_diff','convoy':'convoy_diff','versus':'versus_diff','v5':'v5_diff'}.get(m)
        if not key or key not in self.controls:
            return ''
        raw=self.controls[key].currentText().strip()
        if raw in ('沿用当前谱面','请选择难度',''):
            return self.s.chart.diff.lower() if (raw=='沿用当前谱面' and self.s.chart) else ''
        return raw.lower()
    def select_temp_diff(self,diff):
        cur=str(getattr(self.s.run,'temp_diff','') or '').lower()
        default_diff=self._current_default_diff()
        want='' if (diff==cur or (default_diff and diff==default_diff)) else diff
        if want==cur:
            self.refresh()
            return
        fn=getattr(self.b,'set_temp_diff',None)
        if callable(fn):
            if fn(want) is False:
                self.refresh()
        else:
            self.s.run.temp_diff=want
            self.refresh()
    def trigger_manual_bailout(self):
        fn=getattr(self.b,'trigger_manual_bailout',None)
        if callable(fn):
            fn()
    def remember_options(self):
        save=getattr(self.b,'save_perform_options',None)
        if callable(save):save(dict(self.s.options))
    def cp_draft_changed(self,key,value):self.s.options[key]=value;self.remember_options();self.refresh()
    def cp_values(self):
        try:cost=int(self.cp_cost.currentText())
        except ValueError:raise ValueError('请选择游戏当前可见的 CP 档位')
        if not 0<cost<=1000000:raise ValueError('CP 档位须为正整数')
        return cost,0 if self.cp_drain.isChecked() else self.cp_count.value()
    def effective_micro_id(self):
        if self._micro_pending:
            before,requested=self._micro_pending
            if self.s.micro.active!=before or self.s.micro.active==requested:self._micro_pending=None
            else:return requested
        return self.s.micro.active
    def apply_micro(self,plan_id):
        before=self.s.micro.active;self._micro_error=''
        try:
            result=self.b.set_active_micro(plan_id)
            if result is False:
                error=getattr(self.b,'micro_error','')
                self._micro_error=error if isinstance(error,str) and error else '微操方案切换失败，保留实际已启用方案。'
                self._micro_pending=None;return False
            self._micro_pending=(before,plan_id);return True
        except (ValueError,RuntimeError,OSError,TypeError) as exc:
            self._micro_pending=None;self._micro_error=str(exc);self.b.log(str(exc),'error');return False
    def micro_selected(self,*args):
        chosen=self.micro_plan.currentData();chart=self.s.chart;key=(chart.song.id,chart.diff) if chart else None
        active=next((p for p in self.s.micro.plans if p.id==self.effective_micro_id()),None)
        if key:self._micro_choices[key]=chosen
        self._micro_error=''
        if self.micro_toggle.isChecked() and active and key==(active.song_id,active.diff) and chosen!=active.id:
            if self.busy():self._micro_error='运行中不能切换微操方案；可先停用，下一次演出前再选择。'
            elif not self.apply_micro(chosen):self._micro_choices[key]=active.id
        self.refresh_micro()
    def toggle_micro(self,on):
        if not on:
            if self._micro_chart is not None:
                self._micro_choices[self._micro_chart]=self.micro_plan.currentData()
            self.apply_micro(None)
        else:
            chart=self.s.chart;plan=next((p for p in self.s.micro.plans if p.id==self.micro_plan.currentData()),None)
            if self.busy():self._micro_error='运行中不能启用微操'
            elif not chart or not plan or (plan.song_id,plan.diff)!=(chart.song.id,chart.diff):self._micro_error='请选这首歌、这个难度的方案'
            else:self.apply_micro(plan.id)
        self.refresh_micro()
    def refresh_micro(self):
        chart=self.s.chart;key=(chart.song.id,chart.diff) if chart else None;plans=[p for p in self.s.micro.plans if key==(p.song_id,p.diff)]
        active=next((p for p in self.s.micro.plans if p.id==self.effective_micro_id()),None)
        if key!=self._micro_chart:self._micro_error=''
        selected=active.id if active in plans else self._micro_choices.get(key)
        if selected not in [p.id for p in plans]:
            conservative=[(i,p) for i,p in enumerate(plans) if '保守' in p.name]
            selected=max(conservative,key=lambda item:(item[1].created or '',item[0]))[1].id if conservative else plans[0].id if plans else None
        self._micro_chart=key;signature=(key,chart.song.title if chart else '',tuple((p.id,p.name,len(p.offsets)) for p in plans))
        if getattr(self,'_micro_signature',None)!=signature:
            self._micro_signature=signature;self.micro_plan.blockSignals(True);self.micro_plan.clear()
            for p in plans:
                name=p.name
                if chart:
                    prefix=r'^'+re.escape(chart.song.title)+r'\s+'+re.escape(chart.diff)+r'(?:\s+\d+)?\s*·\s*'
                    shortened=re.sub(prefix,'',name,count=1,flags=re.IGNORECASE)
                    if shortened.strip():name=shortened.strip()
                if not re.search(r'\d+\s*(?:项|处)',name):name+=' · %s项偏移'%len(p.offsets)
                self.micro_plan.addItem(name,p.id);self.micro_plan.setItemData(self.micro_plan.count()-1,p.name,Qt.ToolTipRole)
            if not plans:self.micro_plan.addItem('这首歌还没有方案',None)
            self.micro_plan.blockSignals(False)
        self.micro_plan.blockSignals(True);self.micro_plan.setCurrentIndex(max(0,self.micro_plan.findData(selected)));self.micro_plan.blockSignals(False)
        plan=next((p for p in plans if p.id==selected),None);enabled=bool(plan and active and plan.id==active.id)
        self.micro_plan.setToolTip(plan.name if plan else '')
        self.micro_toggle.blockSignals(True);self.micro_toggle.setChecked(enabled);self.micro_toggle.blockSignals(False)
        self.micro_plan.setEnabled(bool(plans) and not self.busy());self.micro_toggle.setEnabled(bool(plan) and (enabled or not self.busy()))
        if enabled:message='已启用 · 演出时调整 %d 处'%len(plan.offsets)
        elif active:message='启用中的「%s」属于 #%s %s，这首歌不应用'%(active.name,active.song_id,active.diff.upper())
        elif plan:message='找到匹配方案，打开开关才会应用'
        else:message='这首歌还没有微操方案'
        if self.busy() and enabled:message+=' · 现在关掉，下一局起用原谱'
        if self._micro_error:message=self._micro_error+'\n'+message
        self.micro_status.setText(message)
    def select_mode(self,key):self.mode.setCurrentIndex(self.mode.findData(key))
    def warnings(self):
        m=MODE_BY_KEY[self.mode.currentData()];d=self.s.device;ch=self.s.chart;out=[]
        if not d.connected:out.append('未连接设备')
        if m.region and d.region!=m.region:out.append('模式要求区服：'+m.region)
        if d.is_phone and not m.phone_ok:out.append('手机仅支持单曲模式')
        fixed = m.key in MODE_PRESETS and self.controls[m.key+'_preset'].currentText() in FIXED_CHARTS
        if m.needs_chart and not fixed and (not ch or not ch.difficulty or not ch.difficulty.local):out.append('请选择已下载的对应谱面')
        if m.key=='coop' and self.controls['coop_diff'].currentText() not in ('EASY','NORMAL','HARD','EXPERT'):out.append('请选择本次协力难度')
        if m.key=='coop' and self.controls['coop_pick'].currentText()=='当前谱面' and not ch:out.append('请选择要投票的歌曲谱面')
        if (m.key=='coop' and self.s.device.region=='cn' and self.controls['coop_bailout'].isChecked()
                and not (self.controls['coop_bailout_skill'].isChecked()
                         or self.controls['coop_bailout_short'].isChecked()
                         or self.controls['coop_bailout_score'].isChecked())):
            out.append('开启跳车保体力后请至少勾选一项判定条件')
        if m.key=='convoy' and not fixed:
            if self.controls['convoy_diff'].currentText()=='沿用当前谱面' and (not ch or ch.diff not in ('easy','normal','hard','expert')):
                out.append('请选择本次车队难度')
            if not self.controls['auto_song'].isChecked() and not ch:
                out.append('关闭自动识曲时须先选择固定曲目')
        if m.key=='challenge':
            if d.region not in ('cn','jp'):out.append('挑战演出支持国服/日服')
            if d.is_phone:out.append('挑战演出当前支持 MuMu 模拟器')
            try:self.cp_values()
            except ValueError as exc:out.append(str(exc))
        if self.busy():out.append('已有演出或后台设备任务在运行')
        return out
    def start_run(self):
        if self.warnings():raise ValueError('；'.join(self.warnings()))
        m=MODE_BY_KEY[self.mode.currentData()]
        if m.key=='challenge':
            cost,count=self.cp_values();self.s.options.update(cp_cost=cost,activity_count=self.cp_count.value(),activity_drain=self.cp_drain.isChecked())
            return self.b.start_activity('cp_challenge',cost,count,True,drain=self.cp_drain.isChecked(),**({'auto_restart':True} if self.controls['auto_restart'].isChecked() else {}))
        values={}
        for key in m.options:
            w=self.controls[key];values[key]=w.isChecked() if isinstance(w,QCheckBox) else w.value() if isinstance(w,QSpinBox) else w.currentText() if isinstance(w,QComboBox) else w.text()
        self.s.options.update(values);self.b.start_perform(m.key,values)
    def refresh(self):
        desired=self.s.options.get('mode',self.mode.currentData())
        if self.s.run.kind in ('activity','cp') and self.s.run.phase.active:desired='challenge'
        elif self.s.run.kind=='perform' and self.s.run.phase.active:
            desired=next((m.key for m in MODES if self.s.run.mode in (m.key,m.label)),desired)
        if desired!=self.mode.currentData() and self.mode.findData(desired)>=0:
            self.mode.blockSignals(True);self.mode.setCurrentIndex(self.mode.findData(desired));self.mode.blockSignals(False)
        m=MODE_BY_KEY[self.mode.currentData()];active=self.busy()
        self.form.labelForField(self.controls['count']).setText('组曲轮数（三首一轮）' if m.key=='medley' else '自动首数')
        preparation='游戏里停在同一首歌、同一难度的挑战选曲页，CP 档位和这里一致。' if m.key=='challenge' else m.prep
        from html import escape
        self.prep.setText('<b>游戏里先准备好</b>　'+escape(preparation));self.mode.setEnabled(not active)
        run=self.s.run;mine=run.kind in ('perform','activity','cp')
        live_status=getattr(run,'live_status','')
        run_mode_key=('challenge' if run.kind in ('activity','cp')
                      else next((item.key for item in MODES if run.mode in (item.key,item.label)),''))
        run_is_live_room=run.kind=='perform' and (bool(live_status) or run.mode in ('coop','convoy',MODE_BY_KEY['coop'].label,MODE_BY_KEY['convoy'].label))
        run_token=(run.kind,run.mode,run.started_at,run.ended_at,run.phase.name,live_status)
        chart_key=(self.s.chart.song.id,self.s.chart.diff) if self.s.chart else None
        rec_rev=(self.s.chart_recognized or {}).get('revision') if isinstance(self.s.chart_recognized,dict) else None
        if run.phase.active or run_token!=self._last_run_token:
            self._last_run_token=run_token;self._live_chart_dismissed=False
            self._chart_at_terminal=chart_key;self._recognized_at_terminal=rec_rev
        elif run_is_live_room and not run.phase.active:
            if chart_key!=self._chart_at_terminal or rec_rev!=self._recognized_at_terminal:
                self._live_chart_dismissed=True
        same_live_mode=run.phase.active or (m.key==run_mode_key) or (not run_mode_key and m.key in ('coop','convoy'))
        live_mode=run_is_live_room and run.phase.name!='IDLE' and same_live_mode and not self._live_chart_dismissed
        self.perform_live.setVisible(mine and run.phase.name!='IDLE' and (run.phase.active or not run_mode_key or m.key==run_mode_key))
        status_label={'waiting':'等待识曲','recognizing':'正在识曲','recognized':'识别成功','playing':'演奏中','reading':'读取结算','failed':'识曲 / 演出失败'}.get(live_status,run.phase.label) if live_mode else run.phase.label
        if not run.phase.active and run.phase.name!='IDLE':status_label=run.phase.label
        detail=run.reason or getattr(run,'live_detail','') or run.detail
        if live_mode:
            current=getattr(run,'live_chart',None)
            self.target.update_chart(current,(status_label if live_status else '等待识曲','等待当前局歌曲识别'))
        else:self.target.update_chart(self.s.chart)
        count_text=('已完成 %s%s 首'%(run.round,' / %s'%run.total if run.total else '')) if (live_mode or run_is_live_room) else ('第 %s%s 首'%(run.round,' / %s'%run.total if run.total else ''))
        if run.mode in ('medley', MODE_BY_KEY['medley'].label):
            count_text='已完成 %s%s 轮'%(run.round,' / %s'%run.total if run.total else '')
        self.perform_phase.setText('%s · %s'%(status_label,count_text));self.perform_progress.setValue(int(run.progress*100));self.perform_detail.setText(detail)
        run_refill=getattr(run,'refill',None)
        refill_text=format_refill_summary(run_refill) if run_refill else ''
        self.perform_refill.setText(refill_text)
        self.perform_refill.setToolTip(format_refill_tooltip(run_refill) if run_refill else '')
        self.perform_refill.setVisible(bool(refill_text))
        is_active_cn_coop=(run.phase.active and run.kind=='perform'
                           and run_mode_key=='coop' and self.s.device.region=='cn')
        bailout_pending=bool(getattr(run,'manual_bailout_pending',False))
        can_bailout_now=(is_active_cn_coop and not bailout_pending
                         and (live_status in ('recognized','playing') or run.phase==Phase.PLAYING))
        has_pending_refill = (not active and m.key in REFILL_MODES and self.s.device.region != 'jp'
                              and (bool((run_refill or {}).get('pending')) or self._has_pending_refill()))
        self.refill_review.setVisible(has_pending_refill)
        self.refill_review.setEnabled(has_pending_refill)
        self.manual_bailout_btn.setVisible(is_active_cn_coop)
        self.manual_bailout_btn.setEnabled(can_bailout_now)
        if bailout_pending:self.manual_bailout_btn.setText('正在主动跳车…')
        elif can_bailout_now:self.manual_bailout_btn.setText('主动跳车（保体力退房）')
        else:self.manual_bailout_btn.setText('主动跳车（开局后可点）')
        c=getattr(self.ctx,'colors',PALETTES['light'])
        checks=[]
        if self.s.device.connected:checks.append(('success','✓ %s · %s'%((self.s.device.device.name if self.s.device.device else '设备'),'国服' if self.s.device.region=='cn' else '日服')))
        if m.needs_chart and self.s.chart:checks.append(('success','✓ 谱面 #%s · %s'%(self.s.chart.song.id,self.s.chart.diff_label)))
        elif m.key=='convoy' and not self.s.options.get('auto_song',True):
            if self.s.chart:checks.append(('success','✓ 固定曲目 · '+self.s.chart.song.title))
        elif not m.needs_chart:checks.append(('text2','ⓘ 开始后自动识曲'))
        self.checks.setText('　'.join('<span style="color:%s">%s</span>'%(c.get(tone,c['text2']),escape(line)) for tone,line in checks))
        self.checks.setVisible(bool(checks))
        for key,tile in self.mode_tiles.items():tile.setChecked(key==m.key);tile.setEnabled(not active)
        self.device_link.setVisible(not self.s.device.connected);self.region_link.setVisible(bool(m.region and self.s.device.region!=m.region));self.region_link.setEnabled(not active)
        self.phone_link.setVisible(self.s.device.is_phone and not m.phone_ok)
        for key,w in self.controls.items():
            # Store receives the saved settings after the page's first build.
            # User edits also update Store immediately, so a later refresh does
            # not replace an unfinished draft with the startup defaults.
            value=self.s.options.get(key);value=vote_display(value) if key=='coop_pick' else value;blocked=w.blockSignals(True)
            try:
                if isinstance(w,QCheckBox):w.setChecked(value is True or str(value).lower() in ('1','true'))
                elif isinstance(w,QSpinBox):w.setValue(int(value))
                elif isinstance(w,QComboBox):
                    if w.currentText()!=str(value):w.setCurrentText(str(value))
                elif w.text()!=str(value):w.setText(str(value))
            finally:w.blockSignals(blocked)
            visible=key in m.options and (m.key!='challenge' or key=='auto_restart');w.setVisible(visible)
            label=self.form.labelForField(w)
            if label is not None:label.setVisible(visible)
            w.setEnabled(not active)
        show_bailout = m.key == 'coop' and self.s.device.region == 'cn'
        self.bailout_box.setVisible(show_bailout)
        bailout_label = self.form.labelForField(self.bailout_box)
        if bailout_label is not None:
            bailout_label.setVisible(show_bailout)
        bailout_on = self.controls['coop_bailout'].isChecked()
        self.controls['coop_bailout_skill'].setEnabled(not active and bailout_on)
        self.controls['coop_bailout_short'].setEnabled(not active and bailout_on)
        self.controls['coop_bailout_score'].setEnabled(not active and bailout_on)
        self.controls['coop_bailout_min_score'].setEnabled(not active and bailout_on and self.controls['coop_bailout_score'].isChecked())
        if not bailout_on:
            self.bailout_hint.setText('关闭')
        else:
            picked = []
            if self.controls['coop_bailout_skill'].isChecked(): picked.append('少技能')
            if self.controls['coop_bailout_short'].isChecked(): picked.append('少人')
            if self.controls['coop_bailout_score'].isChecked(): picked.append('<%d万' % self.controls['coop_bailout_min_score'].value())
            self.bailout_hint.setText('命中任一项即退房：' + ' / '.join(picked) if picked else '请至少勾选一项')
        show_refill=m.key in REFILL_MODES and self.s.device.region!='jp'
        self.refill_row.setVisible(show_refill)
        refill_label=self.form.labelForField(self.refill_row)
        if refill_label is not None:refill_label.setVisible(show_refill)
        refill_on=self.controls['auto_refill'].isChecked()
        self.controls['refill_method'].setEnabled(not active and refill_on)
        self.controls['refill_amount'].setEnabled(not active and refill_on)
        self.refill_hint.setText(format_refill_hint(self.controls['refill_method'].currentText(),self.controls['refill_amount'].value()) if refill_on else '关闭')
        for widget in (self.cp_cost,self.cp_count,self.cp_drain):
            widget.setVisible(m.key=='challenge');label=self.form.labelForField(widget)
            if label:label.setVisible(m.key=='challenge')
            widget.setEnabled(not active)
        self.cp_cost.blockSignals(True);self.cp_cost.setCurrentText(str(self.s.options.get('cp_cost') or ''));self.cp_cost.blockSignals(False)
        self.cp_count.blockSignals(True);self.cp_count.setValue(int(self.s.options.get('activity_count',1)));self.cp_count.blockSignals(False)
        self.cp_drain.blockSignals(True);self.cp_drain.setChecked(self.s.options.get('activity_drain',False) is True);self.cp_drain.blockSignals(False)
        self.cp_count.setEnabled(not active and not self.cp_drain.isChecked())
        fixed_convoy=m.key=='convoy' and (self.controls['convoy_preset'].currentText() in FIXED_CHARTS or not self.controls['auto_song'].isChecked())
        show_micro=not (m.key in ('coop','v5') or (m.key=='convoy' and not fixed_convoy))
        self.micro_panel.setVisible(show_micro)
        if show_micro:
            self.refresh_micro()
        is_match=m.key in MATCH_MODES
        self.temp_ap_panel.setVisible(is_match)
        temp_ap_on=bool(getattr(run,'temp_ap',False))
        temp_ap_locked=bool(getattr(run,'temp_ap_locked',False))
        can_temp_ap=is_match and (not active or (run.kind=='perform' and not temp_ap_locked and run.phase not in (Phase.PLAYING,Phase.STOPPING)))
        self.temp_ap.blockSignals(True);self.temp_ap.setChecked(temp_ap_on);self.temp_ap.blockSignals(False)
        self.temp_ap.setEnabled(can_temp_ap)
        if temp_ap_locked and temp_ap_on:self.temp_ap_status.setText('本局生效中')
        elif temp_ap_locked or (active and run.phase==Phase.PLAYING):self.temp_ap_status.setText('本曲已锁定')
        elif temp_ap_on:self.temp_ap_status.setText('已预约下首 AP')
        elif self.controls['judgment'].currentText()=='AP':self.temp_ap_status.setText('当前已为 AP')
        else:self.temp_ap_status.setText('赛前可按 · 自动恢复')
        self.temp_diff_panel.setVisible(is_match)
        temp_diff_val=str(getattr(run,'temp_diff','') or '').lower()
        temp_diff_locked=bool(getattr(run,'temp_diff_locked',False))
        can_temp_diff=is_match and (not active or (run.kind=='perform' and not temp_diff_locked and run.phase not in (Phase.PLAYING,Phase.STOPPING)))
        default_diff=self._current_default_diff()
        diff_short={'easy':'EZ','normal':'NM','hard':'HD','expert':'EX','special':'SP'}
        for key,btn in self.temp_diff_buttons.items():
            btn.blockSignals(True);btn.setChecked(temp_diff_val==key);btn.blockSignals(False)
            btn.setEnabled(can_temp_diff)
            if default_diff and key==default_diff:
                btn.setToolTip(f'{key.upper()}（当前默认难度；点击可取消临时切换）')
            else:
                btn.setToolTip(f'单次切换本局为 {key.upper()}（再次点击恢复默认）')
        if temp_diff_locked and temp_diff_val:self.temp_diff_status.setText('本局生效中')
        elif temp_diff_locked or (active and run.phase==Phase.PLAYING):self.temp_diff_status.setText('本局已锁定')
        elif temp_diff_val:self.temp_diff_status.setText('本局 '+diff_short.get(temp_diff_val,temp_diff_val.upper()))
        else:self.temp_diff_status.setText('选歌期可切')
        warnings=self.warnings()
        # 运行中：准备提示与核对项都已无意义，收起来，把位置让给「运行状态」。
        shown=[w for w in warnings if not (active and w=='已有演出或后台设备任务在运行')]
        self.warning.setText('；'.join(shown));self.warning.setVisible(bool(shown));self.start.setEnabled(not warnings)
        self.prep.setVisible(not active);self.checks.setVisible(bool(checks) and not active)
        self.start.setText('演出进行中 · 按 Esc 停止' if active else '开始演出 · '+m.label);self.stop_btn.setEnabled(active);self.run_status()
        phase=run.phase.name if mine else 'IDLE'
        # 结束状态用结果贴纸；其余时候每种模式各有一张贴纸。
        sticker={'GOAL':'perfect','DONE':'excellent','NEEDS_FIX':'nexttime','ERROR':'emergency','STOPPED':'seeyou','INSUFFICIENT':'thanks'}.get(phase)
        if sticker is None:sticker=MODE_STICKERS.get(m.key,'go')
        prefs=getattr(self.ctx,'prefs',None)
        if prefs is not None and prefs.get('stickers',True) is False:sticker=None
        self.target.set_sticker(sticker)


class ResultsPage(SessionPage):
    key='results';title='每局结果';subtitle='每局判定与结算截图';header_hint='每局判定与结算截图 · 没读到的成绩显示「—」';topics='sessions rounds run'
    def build(self):
        card=self.card('记录');self.sessions=QComboBox();card.addWidget(self.sessions);self.sessions.currentIndexChanged.connect(self.render)
        row=QHBoxLayout();card.addLayout(row);self.open=self.button(row,'打开记录目录',self.open_dir)
        self.cleanup=self.button(row,'手动清理记录',self.cleanup_shots)
        self.reason=QLabel();self.reason.setWordWrap(True);card.addWidget(self.reason)
        self.records=self.table(card,['局','结果','PERFECT','GREAT','GOOD','BAD','MISS','最高连击']);self.records.verticalHeader().hide()
        self.detail=QTextEdit();self.detail.setReadOnly(True);card.addWidget(self.detail);self.records.itemSelectionChanged.connect(self.show_detail)
        self.shot=self.button(card,'打开所选结算截图',self.open_shot)
        self.preview=QLabel('选择一局查看结算截图');self.preview.setAlignment(Qt.AlignCenter);self.preview.setMinimumHeight(100);card.addWidget(self.preview);self._shot_path=None;self._rounds=[]
        self._last_top_session_id=None;self._seen_sessions=False;self._last_run_active=False;self._last_run_started=0.0;self._rendered_session_key=None;self._rendered_round_count=0
    def compact(self):
        self.layout.setSpacing(12);card=self.records.parentWidget();root=card.layout()
        toolbar=next(root.itemAt(i).layout() for i in range(root.count()) if root.itemAt(i).layout() is not None and root.itemAt(i).layout().indexOf(self.open)>=0)
        root.removeItem(toolbar);toolbar.setParent(None);toolbar.setSpacing(8)
        root.removeWidget(self.sessions);toolbar.insertWidget(0,self.sessions,1);self.sessions.setMinimumHeight(36);self.open.setObjectName('soft');self.open.setText('打开记录目录')
        root.removeWidget(self.reason);self.layout.removeWidget(card);card.hide()
        self.reason.setObjectName('note');self.reason.setMinimumWidth(0)
        self.refill_info=QLabel();self.refill_info.setObjectName('note');self.refill_info.setWordWrap(True);self.refill_info.setMinimumWidth(0);self.refill_info.hide()
        self.layout.addLayout(toolbar);self.layout.addWidget(self.reason);self.layout.addWidget(self.refill_info)
        table_panel=QGroupBox();table_panel.setObjectName('card');table_layout=QVBoxLayout(table_panel);table_layout.setContentsMargins(12,12,12,12);table_layout.addWidget(self.records);self.records.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch);self.records.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        assets=getattr(self.ctx,'assets',None)
        from qt_style import EmptyState
        self.records_empty=EmptyState(self.records,assets.stamp('ready',92) if assets is not None and hasattr(assets,'stamp') else None,'还没有成绩，开一局就会出现在这里')
        details,detail_layout=titled_box('本局详情');detail_layout.setContentsMargins(18,16,18,16);detail_layout.setSpacing(10)
        self.result_heading=QLabel();self.result_heading.setObjectName('cardTitle');self.result_heading.setWordWrap(True);detail_layout.addWidget(self.result_heading)
        self.skill_order=QLabel();self.skill_order.setWordWrap(True);detail_layout.addWidget(self.skill_order);self.skill_order.hide()
        counts_panel=QFrame();counts_panel.setObjectName('soft');counts=QGridLayout(counts_panel);counts.setContentsMargins(12,10,12,10);counts.setHorizontalSpacing(8);counts.setVerticalSpacing(2);detail_layout.addWidget(counts_panel);self.count_values={}
        tints={'perfect':'#E9407F','great':'#F2A33A','good':'#2FB37A','bad':'#3D8BE0','miss':'#8C859D'}
        for i,(key,caption) in enumerate((('perfect','PERFECT'),('great','GREAT'),('good','GOOD'),('bad','BAD'),('miss','MISS'))):
            title=QLabel(caption);title.setStyleSheet('color:%s;font-size:11px;font-weight:800;background:transparent;'%tints[key]);counts.addWidget(title,0,i)
            value=QLabel('—');value.setStyleSheet('font-size:20px;font-weight:800;background:transparent;');counts.addWidget(value,1,i);self.count_values[key]=value;counts.setColumnStretch(i,1)
        form=QFormLayout();form.setHorizontalSpacing(16);form.setVerticalSpacing(6);detail_layout.addLayout(form);self.result_facts={}
        for key,caption in (('combo','最高连击'),('status','本局状态')):
            value=QLabel('—');value.setWordWrap(True);name=QLabel(caption);name.setObjectName('muted');form.addRow(name,value);self.result_facts[key]=value
        self.result_note=QLabel();self.result_note.setWordWrap(True);self.result_note.setObjectName('hint');detail_layout.addWidget(self.result_note)
        self.preview.setObjectName('shotPreview');self.preview.setMinimumHeight(150);detail_layout.addWidget(self.preview,1);self.detail.hide()
        self.shot.setObjectName('soft');self.shot.setText('打开结算截图');detail_layout.addWidget(self.shot)
        area=QHBoxLayout();area.setSpacing(16);area.addWidget(table_panel,3);area.addWidget(details,2);self.layout.addLayout(area,1)
    def selected(self):
        key=self.sessions.currentData();return next((s for s in self.s.sessions if s.id==key),None)
    @staticmethod
    def readable_note(value):
        account_rows=('最新核对余额','开局前余额','核对余额','当前CP余额','余额待核对','已确认提交','费用及当前余额未知')
        return '\n'.join(line for line in value.splitlines() if not line.strip().startswith(account_rows))
    def render(self,*args):
        session=self.selected();self._rounds=session.rounds if session else self.s.rounds
        session_key=session.id if session else None
        switched=(session_key!=getattr(self,'_rendered_session_key',None))
        grew=(not switched and len(self._rounds)>getattr(self,'_rendered_round_count',0))
        self._rendered_session_key=session_key;self._rendered_round_count=len(self._rounds)
        self.rows(self.records,[(r.round,'未读取' if r.ap is None else 'AP' if r.ap else '非 AP')+((None,)*6 if r.ap is None else (r.perfect,r.great,r.good,r.bad,r.miss,r.max_combo)) for r in self._rounds])
        reason=self.readable_note(session.reason) if session else self.readable_note(self.s.run.reason or self.s.run.detail)
        self.reason.setText(reason or ('游戏不能开启新一局，已停止。' if session and session.phase.name=='INSUFFICIENT' else session.phase.label if session else '当前演出记录'))
        self.open.setEnabled(bool(session));self.reason.setVisible(bool(self.reason.text()))
        active_refill=getattr(session,'refill',None) if session else getattr(self.s.run,'refill',None)
        refill_text=format_refill_summary(active_refill,detailed=True) if active_refill else ''
        if hasattr(self,'refill_info'):
            self.refill_info.setText(refill_text)
            self.refill_info.setToolTip(format_refill_tooltip(active_refill) if active_refill else '')
            self.refill_info.setVisible(bool(refill_text))
        empty=getattr(self,'records_empty',None)
        if empty is not None:empty.update(not self._rounds)
        if self._rounds and (switched or grew or self.records.currentRow()<0 or self.records.currentRow()>=len(self._rounds)):
            self.records.selectRow(len(self._rounds)-1)
            self.records.scrollToBottom()
        self.show_detail()
    def show_detail(self):
        row=self.records.currentRow();r=self._rounds[row] if 0<=row<len(self._rounds) else None
        self.result_heading.setText('第 %s 局 · %s · %s'%(r.round,r.title,r.diff.upper() if isinstance(r.diff,str) else r.diff) if r else '选一局看详情')
        self.result_heading.setToolTip(str(r.time) if r else '')
        for key,label in self.count_values.items():label.setText(text(getattr(r,key) if r.ap is not None else None) if r else '—')
        self.result_facts['combo'].setText(text(r.max_combo if r.ap is not None else None) if r else '—')
        self.result_facts['status'].setText('结算尚未读取' if r and r.ap is None else '已读取成绩' if r else '—')
        from skill_records import describe
        skill = getattr(r, 'skill_record', None)
        self.skill_order.setText('技能顺序　' + describe(skill) if skill else '')
        tooltip = []
        if skill:
            tooltip.append(' → '.join(n or '未识别' for n in skill.get('names', [])))
            if skill.get('power'):
                tooltip.append('对照队伍综合力 {:,}，技能等级 {}'.format(skill['power'], ' / '.join(map(str,skill['skill_levels']))))
            if skill.get('best_orders'):
                tooltip.append('最佳顺序　' + '、'.join(s.replace('>','→') for s in skill['best_orders']))
        self.skill_order.setToolTip('\n'.join(tooltip))
        self.skill_order.setVisible(bool(skill))
        note=('示例成绩，非真实游戏结果。\n' if r and r.preview else '')+(self.readable_note(r.note) if r else '选择一局查看判定与演出详情')
        self.result_note.setText(note);self.detail.setPlainText(note);self.shot.setEnabled(bool(r and r.screenshot));path=r.screenshot if r else ''
        if path!=self._shot_path:
            self._shot_path=path;image=QPixmap(path) if path else QPixmap()
            if image.isNull():
                from public_library import art_file
                self.preview.clear();art=art_file('stamp','what.png')
                self.preview.setText('<div align="center"><img src="%s" width="120"><br><span style="font-size:12px">这一局没有结算截图</span></div>'%art.as_posix() if art.exists() else '这一局没有结算截图')
            else:self.preview.setPixmap(image.scaled(360,203,Qt.KeepAspectRatio,Qt.SmoothTransformation))
    def open_dir(self):
        if self.selected():self.b.open_path(self.selected().path)
    def cleanup_shots(self):
        from qt_screenshot_cleanup import ScreenshotCleanupDialog
        session=self.selected()
        dialog=ScreenshotCleanupDialog(self.b,session.path if session else None,self)
        dialog.exec()
        self.refresh()
    def open_shot(self):
        row=self.records.currentRow()
        if 0<=row<len(self._rounds) and self._rounds[row].screenshot:self.b.open_path(self._rounds[row].screenshot)
    def refresh(self):
        run=self.s.run
        run_active=bool(run.phase.active)
        run_started=float(getattr(run,'started_at',0.0) or 0.0)
        new_run_started=run_active and (not self._last_run_active or (run_started and run_started!=self._last_run_started))
        self._last_run_active=run_active
        if run_started:self._last_run_started=run_started
        current_label=format_refill_session_label(getattr(run,'refill',None))
        signature=tuple((s.id,s.title) for s in self.s.sessions)
        top_id=self.s.sessions[0].id if self.s.sessions else None
        if getattr(self,'_session_signature',None)!=signature:
            self._session_signature=signature
            old=self.sessions.currentData()
            new_top_arrived=bool(top_id is not None and top_id!=self._last_top_session_id)
            self._last_top_session_id=top_id
            first_population=not self._seen_sessions
            self._seen_sessions=True
            self.sessions.blockSignals(True);self.sessions.clear();self.sessions.addItem(current_label,None)
            for session in self.s.sessions:self.sessions.addItem(session.title,session.id)
            if run_active:
                target_index=0
            elif self.s.sessions and (new_top_arrived or first_population or old is None):
                target_index=1
            else:
                found=self.sessions.findData(old)
                target_index=found if found>=0 else (1 if self.s.sessions else 0)
            self.sessions.setCurrentIndex(target_index);self.sessions.blockSignals(False)
        elif new_run_started:
            self.sessions.blockSignals(True);self.sessions.setCurrentIndex(0);self.sessions.blockSignals(False)
        if self.sessions.count()>0 and self.sessions.itemData(0) is None and self.sessions.itemText(0)!=current_label:
            self.sessions.setItemText(0,current_label)
        self.render()


from qt_device_log_pages import DevicePage, LogsPage


SESSION_PAGES={p.key:p for p in (DevicePage,PerformPage,ResultsPage,LogsPage)}


