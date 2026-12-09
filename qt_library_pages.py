"""Native Qt library/settings/micro pages; use the production backend only.

Pages take (backend, store, parent=None), expose refresh(), and never own a
device, run loop, persistence file, or Tk window. Host drains backend events
into Store on the Qt thread. Existing validation remains in the backend.
"""
from __future__ import annotations
import json
import html
import math
from pathlib import Path
import threading
import time
import uuid

from PySide6.QtCore import Qt, QObject, Signal, QAbstractTableModel, QModelIndex, QRectF, QTimer, QEvent
from PySide6.QtGui import QPixmap, QPainter, QColor, QPen, QDoubleValidator, QPainterPath
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QLineEdit, QTableWidget, QTableWidgetItem, QHeaderView,
    QAbstractItemView, QComboBox, QDoubleSpinBox, QSpinBox, QCheckBox, QSlider,
    QFormLayout, QGridLayout, QFrame, QGroupBox, QFileDialog, QScrollArea, QSplitter, QDialog,
    QPlainTextEdit, QDialogButtonBox, QListWidget, QTabWidget, QSizePolicy, QTableView)
from ui.micro import MicroPlan, NOTE_KINDS, parse_optimizer_text, check_plan, OPTIMIZER_URL


def fmt(value):
    return '—' if value is None else str(value)


def button(text, callback, parent=None):
    b=QPushButton(text,parent);b.clicked.connect(callback);return b


def label(text=''):
    w=QLabel(text);w.setWordWrap(True);return w


def table(headers):
    w=QTableWidget(0,len(headers));w.setHorizontalHeaderLabels(headers)
    w.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    w.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    w.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    w.verticalHeader().hide();w.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    w.horizontalHeader().setStretchLastSection(True);return w


def card(title=''):
    frame=QFrame();frame.setObjectName('card');layout=QVBoxLayout(frame);layout.setContentsMargins(20,18,20,18);layout.setSpacing(12)
    if title:
        head=label(title);head.setObjectName('cardTitle');layout.addWidget(head)
    return frame,layout


def disclosure(title):
    host=QWidget();layout=QVBoxLayout(host);layout.setContentsMargins(0,0,0,0)
    toggle=QPushButton('▸ '+title);toggle.setCheckable(True);layout.addWidget(toggle)
    body=QWidget();body_layout=QVBoxLayout(body);body_layout.setContentsMargins(0,6,0,0);body.hide();layout.addWidget(body)
    toggle.toggled.connect(lambda on:(body.setVisible(on),toggle.setText(('▾ ' if on else '▸ ')+title)))
    return host,body_layout,toggle


class ChartHero(QFrame):
    def __init__(self,page):
        super().__init__();self.page=page;self.setObjectName('chartHero');self.setStyleSheet('QFrame#chartHero {background:#242033;border-radius:14px;}')
    def paintEvent(self,event):
        super().paintEvent(event)
        chart=self.page.s.chart;assets=getattr(self.page.ctx,'assets',None)
        if chart and assets and hasattr(assets,'banner'):
            painter=QPainter(self);painter.setRenderHint(QPainter.RenderHint.Antialiasing);clip=QPainterPath();clip.addRoundedRect(QRectF(self.rect()),14,14);painter.setClipPath(clip);painter.drawPixmap(self.rect(),assets.banner(chart.song.id,self.width(),self.height()))


class SongModel(QAbstractTableModel):
    """Keep only references to catalog songs; format cells on demand in viewport.

    No per-cell QTableWidgetItem allocation or row-wide string materialization
    on a search keystroke. Column widths never scan the full model.
    """
    HEADERS=['ID','歌名','乐队','E · N · H · EX · SP','本地']
    def __init__(self,parent=None):super().__init__(parent);self.songs=[]
    def set_songs(self,songs):
        self.beginResetModel();self.songs=songs;self.endResetModel()
    def rowCount(self,parent=QModelIndex()):return 0 if parent.isValid() else len(self.songs)
    def columnCount(self,parent=QModelIndex()):return 0 if parent.isValid() else 5
    def headerData(self,section,orientation,role=Qt.ItemDataRole.DisplayRole):
        if role==Qt.ItemDataRole.DisplayRole and orientation==Qt.Orientation.Horizontal:return self.HEADERS[section]
        return None
    def data(self,index,role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or role!=Qt.ItemDataRole.DisplayRole or not 0<=index.row()<len(self.songs):return None
        song=self.songs[index.row()];column=index.column()
        if column==0:return str(song.id)
        if column==1:return song.title
        if column==2:return song.band
        if column==3:return ' · '.join(fmt(d.level) for d in song.diffs)
        return f'{sum(d.local for d in song.diffs)}/{len(song.diffs)}'


class SongTable(QTableView):
    itemSelectionChanged=Signal()
    def __init__(self,parent=None):
        super().__init__(parent);self.catalog_model=SongModel(self);self.setModel(self.catalog_model)
        self.selectionModel().selectionChanged.connect(lambda *_:self.itemSelectionChanged.emit())
    def set_songs(self,songs):self.catalog_model.set_songs(songs)
    def rowCount(self):return self.catalog_model.rowCount()
    def columnCount(self):return 5
    def currentRow(self):return self.currentIndex().row()
    def resizeEvent(self,event):
        super().resizeEvent(event)
        if self.columnCount()<5:return
        width=self.viewport().width()
        self.setColumnHidden(2,width<610);self.setColumnHidden(4,width<520)
        self.setColumnHidden(0,width<270)
        header=self.horizontalHeader();header.setMinimumSectionSize(24);header.setStretchLastSection(False)
        for col,size in [(0,48),(2,125),(3,130 if width>360 else 106),(4,48)]:
            header.setSectionResizeMode(col,QHeaderView.ResizeMode.Fixed);self.setColumnWidth(col,size)
        header.setSectionResizeMode(1,QHeaderView.ResizeMode.Stretch)


def scroll_content(widget):
    area=QScrollArea();area.setWidgetResizable(True);area.setFrameShape(QScrollArea.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff);area.setWidget(widget);return area


def set_rows(widget, rows):
    widget.setRowCount(len(rows))
    for i,row in enumerate(rows):
        for j,value in enumerate(row):widget.setItem(i,j,QTableWidgetItem(fmt(value)))


class GeometryPreview(QWidget):
    """Explicit illustration only: never uses or impersonates a device frame."""
    def __init__(self,fields,parent=None):
        super().__init__(parent);self.fields=fields;self.setMinimumHeight(190)
        for widget in fields.values():widget.textChanged.connect(self.update)

    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect=self.rect().adjusted(0,0,0,0);clip=QPainterPath();clip.addRoundedRect(QRectF(rect),12,12);p.setClipPath(clip);p.fillRect(rect,QColor('#1d1830'))
        def number(key,default):
            try:
                value=float(self.fields[key].text());return value if math.isfinite(value) and 0<=value<=1 else default
            except (ValueError,KeyError):return default
        center=number('center',.5);gap=number('gap',.1154)
        p.setClipRect(rect)
        for i in range(7):
            x=rect.left()+rect.width()*(center+(i-3)*gap)
            p.setPen(QPen(QColor('#e9407f') if i==3 else QColor('#5d5378'),2 if i==3 else 1));p.drawLine(int(rect.left()+rect.width()*(center+(i-3)*gap*.14)),rect.top()+16,int(x),rect.bottom())
        font=p.font();font.setPixelSize(12);font.setBold(True);p.setFont(font)
        for key,color in [('touch_y','#3fd0e0'),('detect_y','#f2b84b')]:
            y=rect.top()+rect.height()*number(key,.82)
            p.setPen(QPen(QColor(color),2));p.drawLine(rect.left()+16,int(y),rect.right()-16,int(y))
            caption=('判定线 ' if key=='touch_y' else '首音符检测 ')+str(number(key,.82))
            # 两条线通常很近：判定线文字放左下，检测线文字放右上，避免重叠。
            if key=='touch_y':p.drawText(rect.left()+20,int(y)+16,caption)
            else:p.drawText(rect.right()-20-p.fontMetrics().horizontalAdvance(caption),int(y)-6,caption)
        p.setClipping(False)


class OffsetTimeline(QWidget):
    def __init__(self,parent=None):
        super().__init__(parent);self.points=[];self.setMinimumHeight(95)
    def set_points(self,points):self.points=points;self.update()
    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing);page=getattr(self,'page',None);colors=getattr(getattr(page,'ctx',None),'colors',{});p.fillRect(self.rect(),QColor(colors.get('sunken','#f0edf5')));w=max(1,self.width()-30);mid=self.height()/2
        p.setPen(QColor('#748393'));p.drawLine(15,int(mid),int(w+15),int(mid));p.drawText(15,14,'延后');p.drawText(15,self.height()-3,'提前')
        maximum=max((t for t,offset,index in self.points),default=1) or 1
        for t,offset,index in self.points:
            x=15+w*t/maximum;y=mid-max(-1,min(1,offset/4.))*(mid-18)
            p.setPen(QPen(QColor('#ed3d83') if offset>=0 else QColor('#5365e7'),3));p.drawLine(int(x),int(mid),int(x),int(y));p.drawEllipse(int(x)-2,int(y)-2,4,4)


class LibraryPage(QWidget):
    def __init__(self,backend,store=None,parent=None):
        if store is None:
            self.ctx=backend;store=backend.store;backend=backend.backend
            parent=parent or getattr(self.ctx,'window',None)
        else:self.ctx=None
        super().__init__(parent);self.b,self.s=backend,store
        self.layout_=QVBoxLayout(self);self.layout_.setContentsMargins(28,8,28,8);self.layout_.setSpacing(14)
        title_row=QHBoxLayout();title=label(self.title);title.setObjectName('pageTitle');title_row.addWidget(title);title_row.addStretch();self.header_actions=QHBoxLayout();title_row.addLayout(self.header_actions);self.layout_.addLayout(title_row)
        self.message=label();self.message.setObjectName('pageMessage')

    def busy(self):
        return bool(getattr(self.b,'active',False) or self.s.run.phase.active)

    def call(self,fn,*args):
        try:return fn(*args)
        except Exception as exc:
            self.message.setText(str(exc));self.b.log(str(exc),'error');return None


class ChartsPage(LibraryPage):
    key='charts';title='谱面'
    def __init__(self,backend,store=None,parent=None):
        super().__init__(backend,store,parent);store=self.s
        self.header_hint='搜歌名、乐队或 ID · 双击设为演出谱面'
        actions=self.header_actions
        self.recognize=button('从画面识别',lambda:self.call(self.b.recognize_song));actions.addWidget(self.recognize)
        self.update=button('更新曲库',lambda:self.call(self.b.update_catalog));actions.addWidget(self.update)
        self.import_button=button('导入谱面',self.import_chart);actions.addWidget(self.import_button);self.import_button.setMinimumWidth(self.import_button.sizeHint().width())
        for w in (self.recognize,self.update,self.import_button):w.setObjectName('soft')
        self.hero=ChartHero(self);self.hero_layout=QVBoxLayout(self.hero);self.hero_layout.setContentsMargins(20,14,20,14);self.hero.setMinimumHeight(108)
        hero_row=QHBoxLayout();self.hero_layout.addLayout(hero_row)
        self.hero_jacket=QLabel();self.hero_jacket.setFixedSize(82,82);hero_row.addWidget(self.hero_jacket)
        self.hero_text=label();self.hero_text.setObjectName('heroTitle');self.hero_text.setStyleSheet('color:white;font-size:18px;font-weight:600;background:transparent;');hero_row.addWidget(self.hero_text,1)
        self.hero_logo=QLabel();self.hero_logo.setStyleSheet('background:transparent;');hero_row.addWidget(self.hero_logo);self.hero_badge=label();self.hero_badge.setMinimumWidth(85);self.hero_badge.setAlignment(Qt.AlignmentFlag.AlignCenter);self.hero_badge.setStyleSheet('color:white;background:transparent;');hero_row.addWidget(self.hero_badge);self.hero_notes=label();self.hero_notes.setStyleSheet('color:white;background:transparent;');hero_row.addWidget(self.hero_notes);self.hero_local=label();self.hero_local.setStyleSheet('color:white;background:transparent;');hero_row.addWidget(self.hero_local);self.layout_.addWidget(self.hero)
        self.query=QLineEdit();self.query.setPlaceholderText('⌕  歌名 / 乐队 / ID，例如 789 或 RAISE');self.query.setMinimumHeight(38)
        split=QSplitter();self.layout_.addWidget(split,1);self.split=split
        self.songs=SongTable()
        self.songs.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows);self.songs.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.songs.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers);self.songs.verticalHeader().hide();self.songs.verticalHeader().setDefaultSectionSize(38);self.songs.setMinimumWidth(190)
        left=QWidget();ll=QVBoxLayout(left);ll.setContentsMargins(0,0,0,0);ll.addWidget(self.query)
        list_card,list_layout=card();list_layout.setContentsMargins(10,8,10,8);list_layout.addWidget(self.songs);ll.addWidget(list_card,1)
        self.catalog=label();self.catalog.setObjectName('hint');ll.addWidget(self.catalog);split.addWidget(left)
        right,self.detail=card('歌曲详情');right.setMinimumWidth(260);right.setMaximumWidth(390)
        detail_scroll=scroll_content(right);detail_scroll.setMinimumWidth(340);detail_scroll.setMaximumWidth(380)
        split.addWidget(detail_scroll);split.setStretchFactor(0,3);split.setStretchFactor(1,2);split.setSizes([650,340]);split.setChildrenCollapsible(False)
        self.detail.setSpacing(8);self.detail.setContentsMargins(18,14,18,14)
        dh=QHBoxLayout();self.detail.addLayout(dh)
        self.jacket=QLabel();self.jacket.setFixedSize(92,92);dh.addWidget(self.jacket)
        self.heading=label();self.heading.setObjectName('cardTitle');dh.addWidget(self.heading,1)
        self.difficulties=QComboBox();self.difficulties.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon);self.difficulties.setMinimumContentsLength(10);self.difficulties.hide()
        diff_caption=label('难度');diff_caption.setObjectName('muted');self.detail.addWidget(diff_caption);self.diff_box=QWidget();self.diff_layout=QVBoxLayout(self.diff_box);self.diff_layout.setContentsMargins(0,0,0,0);self.diff_layout.setSpacing(6);self.detail.addWidget(self.diff_box);self.diff_buttons=[]
        self.apply=button('设为演出谱面',self.apply_chart);self.download=button('下载该难度',self.download_chart)
        self.apply.setObjectName('primary')
        chart_actions=QHBoxLayout();chart_actions.addWidget(self.apply,3);chart_actions.addWidget(self.download,2);self.detail.addLayout(chart_actions)
        self.delay_target=label();delay_host,delay_layout,self.delay_expand=disclosure('单曲偏移');self.delay_expand.setObjectName('ghost');self.detail.addWidget(delay_host);delay_layout.addWidget(self.delay_target)
        row=QHBoxLayout();delay_layout.addLayout(row)
        self.delay=QDoubleSpinBox();self.delay.setRange(-1000,1000);self.delay.setDecimals(3);self.delay.setSuffix(' ms');row.addWidget(self.delay)
        self.delay_save=button('保存本首',lambda:self.save_delay(self.delay.value()));row.addWidget(self.delay_save)
        self.delay_zero=button('本首归零',lambda:self.save_delay(0.));row.addWidget(self.delay_zero)
        delay_hint=label('正值延后、负值提前，只作用于这首歌的这个难度。');delay_hint.setObjectName('hint');delay_layout.addWidget(delay_hint)
        self.current=label();self.current.setObjectName('hint');self.current.hide();self.detail.addWidget(self.current);self.detail.addStretch();self.layout_.addWidget(self.message)
        self.results=[];self.song=None;self._signature=None
        self._jacket_identity=None;self._assets=None;self._delay_identity=None;self._seen_recognition=None
        self.query.textChanged.connect(self.search);self.songs.itemSelectionChanged.connect(self.select_song)
        self.songs.doubleClicked.connect(lambda index:self.apply_chart());self.difficulties.currentIndexChanged.connect(self.render_detail)
        self.refresh()

    def search(self):
        previous=self.song.id if self.song else self.s.chart.song.id if self.s.chart else None
        self.results=self.b.search(self.query.text());self.songs.blockSignals(True)
        self.songs.set_songs(self.results)
        target=next((i for i,s in enumerate(self.results) if s.id==previous),0)
        if self.results:self.songs.selectRow(target)
        self.songs.blockSignals(False);self.select_song()

    def select_song(self):
        row=self.songs.currentRow();previous=self.song
        self.song=self.results[row] if 0<=row<len(self.results) else None
        old=self.difficulties.currentData();self.difficulties.blockSignals(True);self.difficulties.clear()
        if self.song:
            for d in self.song.diffs:self.difficulties.addItem(f'{d.key.upper()}  Lv{fmt(d.level)} · {fmt(d.notes)} 判定 · '+('本地' if d.local else '需下载'),d.key)
            preferred=old if previous and previous.id==self.song.id else self.s.chart.diff if self.s.chart and self.s.chart.song.id==self.song.id else 'expert'
            index=self.difficulties.findData(preferred);self.difficulties.setCurrentIndex(max(0,index))
        self.difficulties.blockSignals(False)
        while self.diff_layout.count():
            item=self.diff_layout.takeAt(0)
            if item.widget():item.widget().deleteLater()
        self.diff_buttons=[]
        if self.song:
            for index,d in enumerate(self.song.diffs):
                w=button(f'{d.key.upper()}    {fmt(d.level)}    {fmt(d.notes)} 判定    '+('本地' if d.local else '需下载'),lambda checked=False,i=index:self.difficulties.setCurrentIndex(i))
                w.setMinimumHeight(34);w.setCheckable(True);w.setProperty('difficulty',d.key);self.diff_layout.addWidget(w);self.diff_buttons.append(w)
        self.render_detail()

    def render_detail(self):
        song=self.song;diff=self.difficulties.currentData();d=song.diff(diff) if song and diff else None;idle=not self.busy()
        for i,w in enumerate(self.diff_buttons):
            w.setChecked(i==self.difficulties.currentIndex())
            item=song.diffs[i];current=bool(self.s.chart and self.s.chart.song.id==song.id and self.s.chart.diff==item.key)
            w.setText(f'{item.key.upper()}    {fmt(item.level)}    {fmt(item.notes)} 判定    '+('当前' if current else '本地' if item.local else '需下载'))
        self.catalog.setText(f'曲库 {getattr(self.s.catalog,"songs",len(self.results))} 首 · 本地谱面 {getattr(self.s.catalog,"charts","—")} 份 · 目录更新于 {getattr(self.s.catalog,"updated","—")}')
        chart=self.s.chart
        self.hero_text.setText(f'<span style="font-size:11px;font-weight:normal">当前演出谱面</span><br><span style="font-size:23px;font-weight:bold">#{chart.song.id}  {html.escape(chart.song.title)}</span><br><span style="font-size:13px;font-weight:normal">{html.escape(chart.song.band)}</span>' if chart else '还没有演出谱面<br><span style="font-size:13px;font-weight:normal">在下方挑一首，双击即可</span>')
        self.hero.update()
        self.hero_badge.setText(chart.diff_label if chart else '')
        colors={'easy':'#3986ef','normal':'#20a65b','hard':'#db9c00','expert':'#ee3f6c','special':'#9558ce'}
        self.hero_badge.setStyleSheet('color:white;font-weight:bold;border-radius:6px;padding:7px;background:'+colors.get(chart.diff if chart else '', '#6b627b')+';')
        self.hero_notes.setText(f'{fmt(chart.difficulty.notes if chart.difficulty else None)} 个判定' if chart else '')
        self.hero_local.setText('本地 SSMC' if chart and chart.difficulty and chart.difficulty.local else '')
        if chart and self.ctx and getattr(self.ctx,'assets',None):self.hero_jacket.setPixmap(self.ctx.assets.jacket(chart.song.id,82,8))
        logo=self.ctx.assets.band_logo(chart.song.band,52) if chart and self.ctx and hasattr(getattr(self.ctx,'assets',None),'band_logo') else None
        if isinstance(logo,QPixmap) and not logo.isNull():self.hero_logo.setPixmap(logo);self.hero_logo.show()
        else:self.hero_logo.clear();self.hero_logo.hide()
        self.heading.setText(f'<b>{html.escape(song.title)}</b><br><span style="font-weight:normal;font-size:12px">{html.escape(song.band)}<br>#{song.id}</span>' if song else '未选择歌曲')
        self.apply.setEnabled(bool(d and d.local and idle));self.download.setEnabled(bool(d and not d.local and idle))
        self.import_button.setEnabled(bool(d and idle));self.recognize.setEnabled(idle);self.update.setEnabled(idle)
        region=getattr(self.b,'region',self.s.device.region)
        self.delay_target.setText(f'单曲偏移 · {region.upper()} / #{song.id} / {diff.upper()}' if d else '单曲偏移 · 请先选择谱面')
        supported=callable(getattr(self.b,'chart_delay_ms',None)) and callable(getattr(self.b,'set_chart_delay_ms',None))
        available=bool(d and d.local and idle and supported)
        try:
            identity=(song.id if song else None,diff,region,id(getattr(self.b,'book',None)))
            if identity!=self._delay_identity:
                self.delay.setValue(self.b.chart_delay_ms(song.id,diff) if d and d.local and supported else 0.)
                self._delay_identity=identity
        except Exception as exc:available=False;self.message.setText('偏移读取失败：'+str(exc))
        for widget in (self.delay,self.delay_save,self.delay_zero):widget.setEnabled(available)
        if not supported:self.delay_target.setText('单曲偏移 · 当前预览后端不提供保存接口')
        chart=self.s.chart;self.current.setText(f'当前演出谱面：#{chart.song.id} {chart.song.title} / {chart.diff_label}' if chart else '尚未设置演出谱面')
        identity=song.id if song else None
        if identity==self._jacket_identity:return
        self._jacket_identity=identity;self.jacket.clear()
        if song:
            try:
                if self.ctx and getattr(self.ctx,'assets',None):self.jacket.setPixmap(self.ctx.assets.jacket(song.id,92,8))
                else:
                    from ui.assets import Assets
                    if self._assets is None:self._assets=Assets({'game_data':str(getattr(self.b,'data_root','')),'user':str(getattr(self.b,'output_root',''))})
                    path=self._assets.jacket_file(song.id)
                    if path:self.jacket.setPixmap(QPixmap(str(path)).scaled(92,92,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
            except (OSError,ValueError):pass

    def apply_chart(self):
        if self.song and not self.busy():
            diff=self.difficulties.currentData();d=self.song.diff(diff)
            if d and d.local:self.call(self.b.select_chart,self.song.id,diff)

    def download_chart(self):
        if self.song and not self.busy():self.call(self.b.download_chart,self.song.id,self.difficulties.currentData())

    def save_delay(self,value):
        if self.song and not self.busy():
            self.call(self.b.set_chart_delay_ms,self.song.id,self.difficulties.currentData(),value)
            # A successful backend save replaces book and emits settings, which
            # changes the identity. Do not overwrite a pending edit every poll.

    def import_chart(self):
        if self.busy() or not self.song:return
        song_id=self.song.id;diff=self.difficulties.currentData()
        if not diff:return
        path,_=QFileDialog.getOpenFileName(self,f'导入到 #{song_id} {self.song.title} / {diff.upper()}','','谱面 (*.ssmc *.json);;所有文件 (*)')
        if path:self.call(self.b.import_chart,path,song_id,diff)

    def refresh(self):
        signature=(id(getattr(self.s,'songs',None)),getattr(self.s.catalog,'updated',None),getattr(self.s.chart,'diff',None),getattr(getattr(self.s.chart,'song',None),'id',None))
        if signature!=self._signature or not self.results:self._signature=signature;self.search()
        else:self.render_detail()
        self.focus_recognized()

    def focus_recognized(self):
        event=getattr(self.s,'chart_recognized',None)
        if not isinstance(event,dict) or not event.get('revision') or event['revision']==self._seen_recognition:return
        self._seen_recognition=event['revision']
        sid=event.get('song_id');diff=event.get('difficulty')
        # Confirm target exists before changing the user's query or browsing.
        target=next((song for song in self.b.search(str(sid)) if song.id==sid and song.diff(diff)),None)
        if target is None:return
        if not any(song.id==sid for song in self.results):
            self.query.blockSignals(True);self.query.clear();self.query.blockSignals(False);self.search()
        row=next((i for i,song in enumerate(self.results) if song.id==sid),None)
        if row is None:return
        self.songs.selectRow(row)
        # selectRow may be a no-op for the already selected song, so explicitly
        # apply the successful recognition's difficulty even for a repeated ID.
        self.select_song();self.difficulties.setCurrentIndex(self.difficulties.findData(diff))
        self.songs.scrollTo(self.songs.model().index(row,1),QAbstractItemView.ScrollHint.PositionAtCenter)


# Explicit fields mirror production settings, not a second settings store.
SETTING_FIELDS=(('轨道几何',(('center','中央轨位置'),('gap','轨道间距'),('touch_y','判定线位置'),('detect_y','首音符检测位置'))),
 ('检测与触发',(('sensitivity','检测灵敏度'),('delay_ms','触发延迟 ms'),('tap_hold_ms','点按时长 ms · 仅标准'))),
 ('滑动时序',(('slide_settle_ms','滑尾提前 ms · 标准 / SSM'),('slide_head_hold_ms','短滑驻留 ms · 仅标准'),('slide_release_ms','滑尾保持 ms · 仅标准'),('jitter','触摸抖动 ±ms'))))
RATIOS={'center','gap','touch_y','detect_y','sensitivity'}


class SettingsPage(LibraryPage):
    key='settings';title='演出设置'
    themeRequested=Signal(str)
    def __init__(self,backend,store=None,parent=None):
        super().__init__(backend,store,parent);store=self.s;self.loaded=None;self.fields={};self.field_labels={}
        self.header_hint='改完点右上「保存设置」才生效'
        self.tabs=QTabWidget();self.layout_.addWidget(self.tabs,1)
        first_grid=None
        for title,fields in SETTING_FIELDS:
            content=QWidget();grid=QVBoxLayout(content);box=QGroupBox(title);form=QFormLayout(box);grid.addWidget(box)
            self.tabs.addTab(scroll_content(content),title)
            if first_grid is None:first_grid=grid
            for key,text in fields:
                edit=QLineEdit();self.fields[key]=edit;form.addRow(text,edit)
                self.field_labels[key]=form.labelForField(edit)
                if key in ('tap_hold_ms','slide_head_hold_ms','slide_release_ms'):
                    edit.setToolTip('仅标准手势使用；SSM 上游动作不读取此值。可提前设置，切换标准或微操 / JSON 回退后使用。')
                elif key=='slide_settle_ms':edit.setToolTip('标准手势与 SSM 均可使用。SSM 仅适配两个同时向彼此靠近、到不同终点再一起上甩的尾键；其余滑尾保持上游原样，抬起时刻不变。')
                if key=='tap_hold_ms':
                    validator=QDoubleValidator(25,100,6,edit);validator.setNotation(QDoubleValidator.Notation.StandardNotation)
                    edit.setValidator(validator);edit.setPlaceholderText('25–100 ms');edit.setToolTip('仅标准手势：普通单点保持时长25到100毫秒。SSM不读取此值；可提前设置，标准或微操 / JSON 回退时使用。')
            grid.addStretch()
        self.geometry_preview=GeometryPreview(self.fields);first_grid.insertWidget(1,self.geometry_preview)
        content=QWidget();grid=QVBoxLayout(content);self.tabs.addTab(scroll_content(content),'触控与界面')
        box=QGroupBox('触控与手势');form=QFormLayout(box);grid.addWidget(box)
        self.backend_choice=QComboBox();self.backend_choice.addItems(['scrcpy','minitouch','mumu_sdk']);form.addRow('触控后端',self.backend_choice)
        self.apply_backend=button('立即应用触控后端',self.apply_touch_backend);form.addRow(self.apply_backend)
        self.gesture=QComboBox();self.gesture.addItems(['标准','SSM']);form.addRow('谱面手势引擎',self.gesture)
        self.engine_note=label('SSM 不读取「仅标准」时长；滑尾提前只作用于向彼此靠近、到不同终点再一起上甩的两个尾键，其余滑尾保持上游原样。微操 / JSON / 非 AP / 抖动时改用标准手势，标准参数可提前设置。手机用 scrcpy。')
        form.addRow(self.engine_note)
        self.sdk_root=QLineEdit();self.sdk_index=QLineEdit();self.sdk_confirm=QCheckBox('已核对：这个编号就是当前的 MuMu')
        form.addRow('MuMu 安装根目录',self.sdk_root);form.addRow('多开器实例编号',self.sdk_index);form.addRow(self.sdk_confirm)
        form.addRow(button('自动查找安装目录',self.find_sdk))
        self.flags={}
        for key,text in [('live_sync','实时画面校时 · 试验'),('precise_wait','高精度计时'),('early_sync','开局画面校时')]:
            w=QCheckBox(text);self.flags[key]=w;form.addRow(w)
        self.theme=QComboBox();self.theme.addItems(['浅色','深色']);form.addRow('界面主题',self.theme)
        self.theme.currentTextChanged.connect(lambda value:self.themeRequested.emit('dark' if value=='深色' else 'light'))
        # 保存条并入页面顶部的操作行，不再单独占一张卡片。
        actions=self.header_actions;actions.setSpacing(8)
        self.save=button('保存设置',self.save_settings);self.revert=button('撤销修改',self.load)
        self.save.setObjectName('primary');self.revert.setObjectName('ghost');self.save.setMinimumWidth(112)
        actions.addWidget(self.revert);actions.addWidget(self.save);self.layout_.addWidget(self.message)
        # 网格排卡片：同一行的两张卡等高、上下边对齐；字段说明放进悬停提示，常用尺寸下不出现滚动条。
        self.tabs.hide();self.layout_.removeWidget(self.tabs)
        body=QWidget();grid=QGridLayout(body);grid.setContentsMargins(0,0,0,0);grid.setHorizontalSpacing(16);grid.setVerticalSpacing(14)
        grid.setColumnStretch(0,1);grid.setColumnStretch(1,1);sections={}
        hints={'center':'七轨中央的横向位置（画面比例 0–1）','gap':'相邻两轨中心的横向距离','touch_y':'触摸落点所在的高度','detect_y':'首音符检测高度，应略高于判定线','sensitivity':'0–1，越大越容易触发','delay_ms':'负值提前发送','tap_hold_ms':'AP 策略中普通点按与孤立点的按住时长','jitter':'非零时回退标准手势'}
        for title,fields in SETTING_FIELDS:
            section,section_layout=card(title);section_layout.setSpacing(8);sections[title]=section
            cells=QGridLayout();cells.setHorizontalSpacing(18);cells.setVerticalSpacing(10);section_layout.addLayout(cells);section_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
            for index,(key,text) in enumerate(fields):
                cell=QWidget();cl=QVBoxLayout(cell);cl.setContentsMargins(0,0,0,0);cl.setSpacing(4)
                field_label=self.field_labels[key];field_label.setParent(cell);field_label.setObjectName('muted');cl.addWidget(field_label)
                edit=self.fields[key];edit.setParent(cell);edit.setMaximumWidth(190);edit.setMinimumHeight(34)
                tip=hints.get(key,'')
                if tip:
                    edit.setToolTip(chr(10).join(t for t in (edit.toolTip(),tip) if t));field_label.setToolTip(tip)
                if key=='sensitivity':
                    line=QHBoxLayout();edit.setMaximumWidth(78);line.addWidget(edit);self.sensitivity_slider=QSlider(Qt.Orientation.Horizontal);self.sensitivity_slider.setRange(0,1000);line.addWidget(self.sensitivity_slider,1);cl.addLayout(line)
                    self.sensitivity_slider.valueChanged.connect(lambda value:self.fields['sensitivity'].setText(f'{value/1000:g}'))
                    edit.textChanged.connect(self.sync_sensitivity_slider)
                    cells.addWidget(cell,0,0,1,2);continue
                else:cl.addWidget(edit)
                position=index+1 if title=='检测与触发' else index
                cells.addWidget(cell,position//2,position%2)
        preview,pl=card('轨道示意');self.geometry_preview.setParent(preview);self.geometry_preview.setMinimumHeight(140);self.geometry_preview.setToolTip('示意图，不是设备画面');pl.addWidget(self.geometry_preview,1)
        # 一键默认值：标题、说明、两个按钮排成一行，横跨两列。
        defaults,dl=card();dl.setContentsMargins(20,12,20,12);row=QHBoxLayout();row.setSpacing(12);dl.addLayout(row)
        defaults_title=label('一键默认值');defaults_title.setObjectName('cardTitle');defaults_title.setWordWrap(False);row.addWidget(defaults_title)
        defaults_hint=label('只填入轨道、灵敏度和延迟，保存后才生效');defaults_hint.setObjectName('hint');row.addWidget(defaults_hint,1)
        for kind,text in [('emulator','MuMu 模拟器'),('phone','安卓手机')]:
            preset=button(text,lambda checked=False,k=kind:self.defaults(k));preset.setObjectName('soft');row.addWidget(preset)
        grid.addWidget(sections['轨道几何'],0,0);grid.addWidget(preview,0,1)
        grid.addWidget(sections['检测与触发'],1,0);grid.addWidget(sections['滑动时序'],1,1)
        grid.addWidget(defaults,2,0,1,2)
        extra,extra_layout,self.extra_expand=disclosure('高级：触控后端与手势引擎')
        self.extra_expand.setObjectName('soft')
        # 复用原第四页（SDK 绑定、计时选项等）；界面主题移到「系统设置」。
        # 取出滚动区里的内容直接放进折叠区，避免滚动套滚动；QTabWidget 会把非当前页隐藏，取出后要重新显示。
        fourth_area=self.tabs.widget(3);self.tabs.removeTab(3);fourth=fourth_area.takeWidget();fourth_area.deleteLater()
        fourth.layout().setContentsMargins(0,4,0,0);extra_layout.addWidget(fourth);fourth.show();grid.addWidget(extra,3,0,1,2)
        for group in fourth.findChildren(QGroupBox):
            group.setTitle('');group.setObjectName('card');group.layout().setContentsMargins(18,14,18,14)
        # 展开后自动滚到高级区，收起时回到顶部。
        self.extra_expand.toggled.connect(lambda on:QTimer.singleShot(0,lambda:self.settings_scroll.ensureWidgetVisible(fourth,0,24) if on else self.settings_scroll.verticalScrollBar().setValue(0)))
        self.theme.hide()
        for form in fourth.findChildren(QFormLayout):
            theme_label=form.labelForField(self.theme)
            if theme_label is not None:theme_label.hide()
        self.engine_note.setObjectName('hint')
        grid.setRowStretch(4,1)
        self.settings_scroll=scroll_content(body);self.layout_.insertWidget(1,self.settings_scroll,1)
        self.dirty=label();self.dirty.setWordWrap(False);self.dirty.setObjectName('muted');actions.insertWidget(0,self.dirty)
        for edit in self.fields.values():edit.textChanged.connect(self.update_dirty)
        self.load()

    def sync_sensitivity_slider(self):
        try:value=round(float(self.fields['sensitivity'].text())*1000)
        except (ValueError,OverflowError):return
        blocked=self.sensitivity_slider.blockSignals(True);self.sensitivity_slider.setValue(max(0,min(1000,value)));self.sensitivity_slider.blockSignals(blocked)

    def update_dirty(self):
        if self.loaded is None:return
        count=sum(widget.text()!=self.loaded.get(key,'') for key,widget in self.fields.items())
        self.dirty.setText(f'● {count} 项未保存' if count else '✓ 与已保存一致')

    def load(self):
        self.sync_saved(force=True);self.refresh();self.update_dirty()

    def saved_values(self):
        st=self.s.settings
        defaults=self.b.defaults('emulator')
        result={key:str(st.get(key,defaults.get(key,25 if key=='tap_hold_ms' else 0))) for key in self.fields}
        result.update(backend=str(st.get('backend','scrcpy')),gesture_engine=str(st.get('gesture_engine','标准')),theme=str(st.get('theme','浅色')))
        for key in self.flags:
            value=st.get(key,False);result[key]=value.lower() in ('true','1') if isinstance(value,str) else bool(value)
        cfg=st.get('mumu_sdk') or {}
        result.update(sdk_root=str(cfg.get('root','')),sdk_index=str(cfg.get('index','')),
            device_identity=tuple(st.get(key) for key in ('source','serial','region')))
        return result

    def sync_saved(self,force=False):
        incoming=self.saved_values();previous=self.loaded
        def same(key):
            if previous is None:return False
            if key in self.fields:
                try:return float(previous[key])==float(incoming[key])
                except (ValueError,TypeError):pass
            return previous.get(key)==incoming[key]
        changed={key for key in incoming if force or not same(key)}
        for key,widget in self.fields.items():
            if key in changed:widget.setText(incoming[key])
        for key,widget in (('backend',self.backend_choice),('gesture_engine',self.gesture),('theme',self.theme)):
            if key in changed:
                blocked=widget.blockSignals(True);widget.setCurrentText(incoming[key]);widget.blockSignals(blocked)
        for key,widget in self.flags.items():
            if key in changed:widget.setChecked(incoming[key])
        for key,widget in (('sdk_root',self.sdk_root),('sdk_index',self.sdk_index)):
            if key in changed:widget.setText(incoming[key])
        # A different actual device/binding requires fresh manual SDK approval,
        # but unrelated settings must not discard the editable parameter draft.
        if changed.intersection(('sdk_root','sdk_index','device_identity')):self.sdk_confirm.setChecked(False)
        self.loaded=incoming

    def values(self):
        values={}
        for key,widget in self.fields.items():
            text=widget.text().strip();number=float(text) if key in RATIOS or key=='tap_hold_ms' else int(text)
            if key=='tap_hold_ms' and (not math.isfinite(number) or not 25<=number<=100):raise ValueError('普通单点保持时长必须为25到100毫秒')
            if not math.isfinite(number) or not ((0<=number<=1) if key in RATIOS else (-500<=number<=500)):raise ValueError('设置超出范围：'+key)
            values[key]=number
        values.update(backend=self.backend_choice.currentText(),gesture_engine=self.gesture.currentText(),theme=self.theme.currentText())
        values.update({key:widget.isChecked() for key,widget in self.flags.items()});return values

    def configure_sdk(self):
        if self.backend_choice.currentText()=='mumu_sdk':self.b.configure_mumu_sdk(self.sdk_root.text(),self.sdk_index.text(),self.sdk_confirm.isChecked())

    def save_settings(self):
        if self.busy():return
        try:
            values=self.values()
            if self.backend_choice.currentText()=='mumu_sdk':
                binding=dict(root=self.sdk_root.text(),index=self.sdk_index.text(),confirmed=self.sdk_confirm.isChecked())
                result=self.b.save_settings(values,sdk_binding=binding)
            else:result=self.b.save_settings(values)
            if result is False:raise ValueError('后端未确认保存，请查看日志')
        except Exception as exc:self.message.setText('未保存：'+str(exc));return
        self.message.setText('已保存 ✓')

    def apply_touch_backend(self):
        if self.busy():return
        try:self.configure_sdk();self.b.apply_touch_backend(self.backend_choice.currentText())
        except Exception as exc:self.message.setText(str(exc))

    def find_sdk(self):
        roots=self.call(self.b.mumu_sdk_roots)
        if roots and len(roots)==1:self.sdk_root.setText(roots[0])
        else:self.message.setText('没找到唯一的安装目录，请手动填写路径和实例编号。')

    def defaults(self,kind):
        for key,value in self.b.defaults(kind).items():
            if key in self.fields:self.fields[key].setText(str(value))

    def refresh(self):
        self.sync_saved()
        idle=not self.busy();self.save.setEnabled(idle);self.apply_backend.setEnabled(idle);self.update_dirty()


class TaskSignals(QObject):
    done=Signal(object);error=Signal(str)


def background(signals,fn):
    # Worker receives captured plain inputs. Qt signal delivery returns to GUI thread.
    def run():
        from shiboken6 import isValid
        try:
            value=fn()
            if isValid(signals):signals.done.emit(value)
        except Exception as exc:
            if isValid(signals):signals.error.emit(str(exc))
    threading.Thread(target=run,daemon=True,name='qt-official-optimizer').start()


class OptimizerDialog(QDialog):
    """Native form for the same pinned official calculation used by Tk UI."""
    RANGE_TYPES=('tap','flick','directionalFlick','longStart','longEnd','longFlick','slideStart','slideTick','slideEnd','slideFlick')
    RANGE_LABELS=('单键','粉键','方向滑键','长按起点','长按尾点','长按尾甩','滑条起点','滑条中继','滑条尾点','滑条尾甩')

    def __init__(self,page):
        super().__init__(page);self.page=page;self.b=page.b;self.chart=page.s.chart
        if self.chart is None:raise ValueError('请先选择谱面')
        self.context=self.b.optimizer_context(self.chart.song.id,self.chart.diff)
        self.setWindowTitle('按队伍计算微操');self.resize(690,740)
        outer=QVBoxLayout(self);scroll=QScrollArea();scroll.setWidgetResizable(True);outer.addWidget(scroll);self.scroll=scroll
        content=QWidget();self.form=QFormLayout(content);scroll.setWidget(content)
        self.form.addRow(label(f'#{self.chart.song.id} {self.chart.song.title} / {self.chart.diff_label}\n填写实际队伍；左起第 3 位为队长。'))
        self.cards=[];self.levels=[];self.card_catalog=[]
        for i in range(5):
            line=QHBoxLayout();card=QLineEdit();card.setPlaceholderText('实际卡牌 ID');level=QSpinBox();level.setRange(1,5);level.setValue(5);level.setPrefix('技能 Lv')
            line.addWidget(card);line.addWidget(level);line.addWidget(button('找卡',lambda checked=False,w=card:self.search_card(w)))
            self.form.addRow(f'位置 {i+1}'+(' · 队长' if i==2 else ''),line);self.cards.append(card);self.levels.append(level)
        self.server=QComboBox();self.server.addItems(['CN','JP','EN','TW','KR']);self.form.addRow('服务器',self.server)
        self.power=QLineEdit();self.power.setPlaceholderText('含加成');self.form.addRow('综合力',self.power)
        self.order=QLineEdit('自动搜索');self.form.addRow('技能顺序',self.order)
        self.order.setToolTip('填「自动搜索」或 4,1,5,2,3,3（最后一位必须是队长 3）')
        self.ap=QCheckBox('只搜 PERFECT 范围');self.ap.setChecked(True);self.form.addRow(self.ap)
        self.step=QComboBox();self.step.addItems(['0.5','1']);self.form.addRow('步长（BD 帧）',self.step)
        self.ranges={};self.restrictions={};self.range_summary=label('未附加范围限制')
        self._custom_ranges=None
        presets=QHBoxLayout()
        self.conservative_button=button('本地保守',self.use_conservative)
        self.official_button=button('官网默认',self.use_official)
        self.custom_button=button('还原自定义',self.restore_custom);self.custom_button.setEnabled(False)
        for control in (self.conservative_button,self.official_button,self.custom_button):presets.addWidget(control)
        self.form.addRow('搜索范围',presets)
        self.conservative_button.setToolTip('±1.5 BD 帧；滑条中继、尾甩 0～1.5；步长 0.5；只搜 PERFECT')
        self.edit_range_button=button('编辑类型 / 判定范围…',self.edit_range)
        self.form.addRow(self.edit_range_button);self.form.addRow(self.range_summary)
        self.advanced=QPlainTextEdit();self.advanced.setPlaceholderText('高级 JSON（可空）：{"ranges":{},"restrictions":{}}');self.advanced.setMaximumHeight(85);self.form.addRow('高级范围覆盖',self.advanced)
        self.status=label('算完会保存为方案；首次需要下载公开资料。');self.status.setObjectName('hint');outer.addWidget(self.status)
        self.start_button=button('开始计算',self.start);self.start_button.setObjectName('primary');self.start_button.setMinimumHeight(40);outer.addWidget(self.start_button)
        self.signals=TaskSignals(self);self.signals.done.connect(self.completed);self.signals.error.connect(self.failed)
        self.running=False;self.accept_results=True
        self.advanced.textChanged.connect(self.update_range_summary);self.ap.toggled.connect(self.update_range_summary)
        self.step.currentTextChanged.connect(self.update_range_summary);self.update_range_summary()

    def _advanced_values(self):
        value=json.loads(self.advanced.toPlainText().strip() or '{}')
        if not isinstance(value,dict):raise ValueError('高级 JSON 必须是对象')
        for key in ('ranges','restrictions'):
            if key in value and not isinstance(value[key],dict):raise ValueError(key+' 必须是对象')
        return value

    def _effective_limits(self):
        advanced=self._advanced_values()
        return dict(advanced.get('ranges',self.ranges)),dict(advanced.get('restrictions',self.restrictions))

    def _store_limits(self,ranges,restrictions=None):
        # A visible type edit/preset becomes the sole type-range source. Keep
        # advanced per-note restrictions (and unrelated keys) intact.
        advanced=self._advanced_values();advanced.pop('ranges',None)
        self.ranges={key:list(value) for key,value in ranges.items()}
        if restrictions is not None:
            self.restrictions={key:list(value) for key,value in restrictions.items()};advanced.pop('restrictions',None)
        self.advanced.setPlainText(json.dumps(advanced,ensure_ascii=False) if advanced else '')
        self.update_range_summary()

    def _remember_custom(self):
        ranges,_=self._effective_limits()
        if self._custom_ranges is None:
            self._custom_ranges=(ranges,self.ap.isChecked(),self.step.currentText())
            self.custom_button.setEnabled(True)

    def use_conservative(self):
        try:
            self._remember_custom()
            self._store_limits({key:([0,1.5] if key in ('slideTick','slideFlick') else [-1.5,1.5]) for key in self.RANGE_TYPES})
            self.ap.setChecked(True);self.step.setCurrentText('0.5');self.update_range_summary()
        except (ValueError,TypeError) as exc:self.status.setText('未更改范围：'+str(exc))

    def use_official(self):
        try:
            self._remember_custom();self._store_limits({})
        except (ValueError,TypeError) as exc:self.status.setText('未更改范围：'+str(exc))

    def restore_custom(self):
        if self._custom_ranges is None:return
        try:
            ranges,ap,step=self._custom_ranges;self._store_limits(ranges)
            self.ap.setChecked(ap);self.step.setCurrentText(step)
            self._custom_ranges=None;self.custom_button.setEnabled(False);self.update_range_summary()
        except (ValueError,TypeError) as exc:self.status.setText('未恢复自定义：'+str(exc))

    def update_range_summary(self,*args):
        try:
            ranges,restrictions=self._effective_limits()
            conservative={key:([0,1.5] if key in ('slideTick','slideFlick') else [-1.5,1.5]) for key in self.RANGE_TYPES}
            if not ranges:text='官网默认范围'
            elif ranges==conservative and self.ap.isChecked() and self.step.currentText()=='0.5':text='本地保守范围 · 官网计分 · 步长 0.5'
            else:text='自定义：'+json.dumps(ranges,ensure_ascii=False)
            self.range_summary.setText(text+(' · 逐键限制 %d 项'%len(restrictions) if restrictions else ''))
        except (ValueError,TypeError) as exc:self.range_summary.setText('高级 JSON 有误：'+str(exc))

    def reject(self):
        self.accept_results=False;super().reject()

    def closeEvent(self,event):
        self.accept_results=False;super().closeEvent(event)

    def edit_range(self):
        try:ranges,restrictions=self._effective_limits()
        except (ValueError,TypeError) as exc:self.status.setText('请先修正高级 JSON：'+str(exc));return
        dialog=QDialog(self);dialog.setWindowTitle('添加搜索范围');form=QFormLayout(dialog)
        kind=QComboBox()
        for key,text in zip(self.RANGE_TYPES,self.RANGE_LABELS):kind.addItem(text,key)
        note=QLineEdit();note.setPlaceholderText('可空；填写时只限制此判定，从 1 起')
        lo=QDoubleSpinBox();lo.setRange(-30,0);lo.setValue(-2);hi=QDoubleSpinBox();hi.setRange(0,30);hi.setValue(2)
        def show_bounds():
            key=kind.currentData();index=note.text().strip()
            defaults=([0,6.5] if key=='slideFlick' else [0,12.5] if key=='slideTick' else
                      [-3.5 if self.ap.isChecked() else -8.5,12.5] if key in ('slideStart','slideEnd') else
                      [-4.5,4.5] if self.ap.isChecked() and key in ('longEnd','longFlick') else
                      [-9.5,9.5] if key in ('longEnd','longFlick') else [-3.5,3.5] if self.ap.isChecked() else [-8.5,8.5])
            bounds=restrictions.get(index,ranges.get(key,defaults))
            try:lo.setValue(float(bounds[0]));hi.setValue(float(bounds[1]))
            except (ValueError,TypeError,IndexError):pass
        kind.currentIndexChanged.connect(show_bounds);note.textChanged.connect(show_bounds);show_bounds()
        form.addRow('类型',kind);form.addRow('判定编号',note);form.addRow('最早 BD 帧',lo);form.addRow('最晚 BD 帧',hi)
        result=label();form.addRow(result)
        def save():
            try:
                if note.text().strip():
                    index=int(note.text())
                    if not 1<=index<=self.context['notes_total']:raise ValueError('判定编号超出当前谱面')
                    restrictions[str(index)]=[lo.value(),hi.value()]
                    self._store_limits(ranges,restrictions)
                else:
                    ranges[kind.currentData()]=[lo.value(),hi.value()];self._store_limits(ranges)
                dialog.accept()
            except ValueError as exc:result.setText(str(exc))
        form.addRow(button('添加 / 替换',save));dialog.exec()

    def search_card(self,target):
        dialog=QDialog(self);dialog.setWindowTitle('检索实际卡牌');dialog.resize(650,500);layout=QVBoxLayout(dialog)
        query=QLineEdit();query.setPlaceholderText('ID / 角色 / 卡名');box=QListWidget();status=label('正在读取卡牌目录…')
        layout.addWidget(query);layout.addWidget(box);layout.addWidget(status)
        selected=[]
        def refresh():
            words=query.text().casefold().split();selected[:]=[r for r in self.card_catalog if all(w in (str(r['card_id'])+' '+r['label']+' '+r['search']).casefold() for w in words)][:300]
            box.clear();box.addItems([r['label'] for r in selected]);status.setText(f'找到 {len(selected)} 张')
        def choose():
            if 0<=box.currentRow()<len(selected):target.setText(str(selected[box.currentRow()]['card_id']));dialog.accept()
        layout.addWidget(button('使用所选卡牌',choose));box.itemDoubleClicked.connect(lambda _:choose());query.textChanged.connect(refresh)
        signals=TaskSignals(dialog)
        def loaded(value):self.card_catalog=value;refresh()
        signals.done.connect(loaded);signals.error.connect(status.setText)
        if self.card_catalog:refresh()
        else:
            from optimizer_official import card_catalog
            cache=Path(self.b.output_root)/'官方计算缓存';background(signals,lambda:card_catalog(cache))
        dialog.exec()

    def request(self):
        sequence=self.order.text().strip();order=None if sequence=='自动搜索' else [int(v.strip()) for v in sequence.replace('>',',').replace('，',',').split(',')]
        if order and len(order)==6:
            if order[-1]!=3:raise ValueError('第 6 次技能须为队长位置 3')
            order=order[:5]
        ranges,restrictions=self._effective_limits()
        return dict(song_id=self.chart.song.id,difficulty=self.chart.diff,song_level=self.chart.difficulty.level if self.chart.difficulty else None,
                    server=self.server.currentText(),total_power=int(self.power.text()),
                    team=[dict(card_id=int(c.text()),skill_level=l.value()) for c,l in zip(self.cards,self.levels)],
                    skill_order_slots=order,step=float(self.step.currentText()),ap_only=self.ap.isChecked(),
                    ranges=ranges,restrictions=restrictions,chart=self.context['chart'])

    def start(self):
        if self.running:return
        try:request=self.request()
        except Exception as exc:self.status.setText('参数不完整：'+str(exc));return
        from optimizer_official import calculate
        self.running=True;self.start_button.setEnabled(False);self.status.setText('正在计算…关闭窗口即取消')
        cache=Path(self.b.output_root)/'官方计算缓存';background(self.signals,lambda:calculate(request,cache,timeout=180))

    def completed(self,result):
        if not self.accept_results:return
        self.running=False;self.start_button.setEnabled(True)
        try:
            plan_id=self.b.save_optimizer_result(result,self.chart.song.id,self.chart.diff,self.context['chart_sha256'])
            if not plan_id:raise ValueError('后端未确认保存，请查看日志')
            self.page.selected_id=plan_id;self.page._pending_selected_id=plan_id;self.page.refresh()
            self.status.setText(f"预测 {result.get('baseline_score','—')} → {result.get('score','—')} · 已保存，未自动启用")
        except Exception as exc:self.status.setText('未保存、未启用：'+str(exc))

    def failed(self,message):
        if not self.accept_results:return
        self.running=False;self.start_button.setEnabled(True);self.status.setText('计算失败：'+message)


class MicroPage(LibraryPage):
    key='micro';title='微操 · 逐键偏移'
    def __init__(self,backend,store=None,parent=None):
        super().__init__(backend,store,parent);store=self.s;self.selected_id=None;self.dialogs=[];self._notes_cache={};self._render_signature=None;self._selection_chart=None;self._pending_selected_id=None
        self.header_hint='正值延后、负值提前 · 1 BD 帧 ≈ 16.7 ms'
        self.calculate=button('按队伍计算',self.open_calculate);self.paste=button('粘贴概要',self.open_paste)
        self.website=button('Bestdori ↗',lambda:self.call(self.b.open_url,OPTIMIZER_URL));self.delete=button('删除',self.delete_plan)
        self.calculate.setObjectName('soft');self.paste.setObjectName('primary');self.delete.setObjectName('ghost');self.website.setObjectName('soft')
        self.website.setToolTip('打开 Bestdori 歌曲最佳化计算');self.header_actions.addWidget(self.website)
        self.tabs=QTabWidget();self.tabs.hide()  # 旧版分页已合并为两列卡片，保留对象兼容旧调用
        # 方案列表：每行两行字（方案名完整显示 / 谱面与偏移数），不截断名字。
        self.plans=table(['名称','谱面','偏移','状态']);self.plans.setMinimumHeight(120)
        for column in (1,2,3):self.plans.setColumnHidden(column,True)
        self.plans.horizontalHeader().hide();self.plans.horizontalHeader().setSectionResizeMode(0,QHeaderView.ResizeMode.Stretch)
        self.plans.setWordWrap(True);self.plans.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.plans.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.summary=label();self.checks=label();self.checks.setTextFormat(Qt.TextFormat.RichText)
        self.timeline=OffsetTimeline();self.timeline.page=self
        self.notes_table=table(['判定','时间 原→调','轨道','类型','BD 帧 / ms','范围'])
        self.notes_table.setToolTip('偏移按 Bestdori 原值：正值延后、负值提前，叠加在「触发延迟」之上')
        self.notes_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff);self.notes_table.installEventFilter(self)
        notes_header=self.notes_table.horizontalHeader();notes_header.setStretchLastSection(False);notes_header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents);notes_header.setSectionResizeMode(3,QHeaderView.ResizeMode.Stretch)
        body=QWidget();cols=QHBoxLayout(body);cols.setContentsMargins(0,0,0,0);cols.setSpacing(16)
        left=QWidget();ll=QVBoxLayout(left);ll.setContentsMargins(0,0,0,0);ll.setSpacing(14)
        right=QWidget();rl=QVBoxLayout(right);rl.setContentsMargins(0,0,0,0);rl.setSpacing(14)
        plans_card,pcl=card('我的方案');plans_title=pcl.takeAt(0).widget();plans_head=QHBoxLayout();plans_head.addWidget(plans_title);plans_head.addStretch();plans_head.addWidget(self.delete);pcl.addLayout(plans_head);pcl.addWidget(self.plans,1)
        acts=QHBoxLayout();acts.setSpacing(8);acts.addWidget(self.paste,1);acts.addWidget(self.calculate,1)
        for action in (self.paste,self.calculate):action.setMinimumWidth(max(action.sizeHint().width(),action.fontMetrics().horizontalAdvance(action.text())+32));pcl.addLayout(acts)
        ll.addWidget(plans_card,1)
        checks_card,ccl=card('应用前核对');ccl.addWidget(self.checks);ll.addWidget(checks_card)
        summary_card,scl=card('方案概要');scl.setSpacing(8);scl.setContentsMargins(20,14,20,14);summary_title=scl.takeAt(0).widget();summary_head=QHBoxLayout();summary_head.addWidget(summary_title);summary_head.addStretch()
        self.active_badge=label();self.active_badge.setAlignment(Qt.AlignmentFlag.AlignCenter);summary_head.addWidget(self.active_badge);scl.insertLayout(0,summary_head)
        self.summary.setTextFormat(Qt.TextFormat.RichText);self.micro_jacket=QLabel();self.micro_jacket.setFixedSize(52,52)
        sr=QHBoxLayout();sr.setSpacing(12);sr.addWidget(self.micro_jacket);sr.addWidget(self.summary,1);scl.addLayout(sr)
        self.metrics=[];metrics_row=QHBoxLayout();metrics_row.setSpacing(8);scl.addLayout(metrics_row)
        for metric_title in ('预计分数','综合力','技能顺序','偏移'):
            tile=QFrame();tile.setObjectName('soft');cell=QVBoxLayout(tile);cell.setContentsMargins(12,8,12,8);cell.setSpacing(2)
            caption=label(metric_title);caption.setObjectName('muted');cell.addWidget(caption)
            if metric_title=='偏移':tile.setMinimumWidth(76);caption.setWordWrap(False)
            value=label('—');value.setObjectName('metric');cell.addWidget(value);metrics_row.addWidget(tile,1);self.metrics.append(value)
            if metric_title=='偏移':value.setWordWrap(False)
        timeline_caption=label('偏移分布 · 向上延后、向下提前');timeline_caption.setObjectName('hint');scl.addWidget(timeline_caption)
        self.timeline.setFixedHeight(64);scl.addWidget(self.timeline);rl.addWidget(summary_card)
        notes_card,ncl=card('逐键偏移');ncl.addWidget(self.notes_table,1);rl.addWidget(notes_card,1)
        cols.addWidget(left,4);cols.addWidget(right,6)
        self.micro_scroll=scroll_content(body);self.layout_.addWidget(self.micro_scroll,1)
        self.layout_.addWidget(self.message);self.plans.itemSelectionChanged.connect(self.select_plan)
        self.refresh()

    def fit_notes_columns(self):
        self.notes_table.setColumnHidden(5,self.notes_table.width()<580)
    def eventFilter(self,watched,event):
        # 表格自己的尺寸定下来之后再决定收不收「范围」列（页面 resize 时子控件还没重排）。
        if watched is getattr(self,'notes_table',None) and event.type()==QEvent.Type.Resize:self.fit_notes_columns()
        return super().eventFilter(watched,event)
    def plan(self):
        return next((p for p in self.s.micro.plans if p.id==self.selected_id),None)

    def select_plan(self):
        row=self.plans.currentRow()
        item=self.plans.item(row,0)
        if item is not None:self.selected_id=item.data(Qt.ItemDataRole.UserRole);self._pending_selected_id=None
        self.render_plan()

    def render_plan(self):
        plan=self.plan();chart=self.s.chart;busy=self.busy();notes=[]
        notes_error=''
        if plan:
            try:
                key=(id(getattr(self.b,'book',None)),plan.song_id,plan.diff)
                if key not in self._notes_cache:
                    self._notes_cache={key:self.b.chart_notes(plan.song_id,plan.diff)}
                notes=self._notes_cache[key]
            except Exception as exc:notes_error=str(exc)
        try:jitter=float(self.s.settings.get('jitter',0) or 0)
        except (ValueError,TypeError):jitter=float('nan')
        active=bool(plan and self.s.micro.active==plan.id)
        self.active_badge.setText('已启用' if active else '未启用');self.active_badge.setStyleSheet('color:#0b9876;background:#def4ed;font-weight:bold;border-radius:6px;padding:5px 10px;' if active else 'color:#8c859d;background:transparent;padding:5px;')
        self.delete.setEnabled(bool(plan and not busy))
        for w in (self.calculate,self.paste):w.setEnabled(bool(chart and not busy))
        if not plan:
            self.summary.setText('<b>还没有选中方案</b><br><span style="font-size:12px">点「粘贴概要」或「按队伍计算」</span>');self.checks.setText('选中一个方案后，这里会列出能否启用。')
            for widget in self.metrics:widget.setText('—')
            self.micro_jacket.clear();set_rows(self.notes_table,[]);self.timeline.set_points([]);return
        matches=bool(chart and chart.song.id==plan.song_id and chart.diff==plan.diff)
        state='已启用' if active and matches else '谱面不匹配 · 未应用' if active else '未启用'
        def metric(value):
            return f'{value:,}' if isinstance(value,(int,float)) else html.escape(fmt(value))
        self.summary.setText(f'<span style="font-size:15px;font-weight:800">{html.escape(plan.name)}</span><br><span style="font-size:12px">#{plan.song_id} {plan.diff.upper()} · {plan.notes_total} 个判定 · {state}</span>')
        for widget,value in zip(self.metrics,(metric(plan.score),metric(plan.power),plan.skill_order or '—',f'{len(plan.offsets)} 处')):widget.setText(str(value))
        if self.ctx and getattr(self.ctx,'assets',None):self.micro_jacket.setPixmap(self.ctx.assets.jacket(plan.song_id,48,6))
        checks=check_plan(plan,chart.song.id if chart else None,chart.diff if chart else None,notes,jitter)
        self.checks.setToolTip(chr(10).join(text for tone,text in checks if tone=='info'));checks=[(tone,text) for tone,text in checks if tone!='info']
        reasons=[]
        if not matches:reasons.append('先把演出谱面换成这首歌和难度')
        if plan.preview:reasons.append('这是预览数据，请导入真实概要或重新计算')
        if plan.unit!='bestdori_frame_60' or plan.semantics!='bestdori-83867b14-v1':reasons.append('方案格式过旧，请重新导入')
        if not notes:reasons.append('缺少官方谱面，请先下载这个难度'+('：'+notes_error if notes_error else ''))
        marks={'danger':('#e5484d','✕'),'warning':('#d99a0b','!'),'success':('#1f9d6b','✓')}
        lines=[('danger','无法启用：'+reason) for reason in reasons]+list(checks)
        self.checks.setText('<br>'.join('<span style="color:%s;font-weight:800">%s</span>&nbsp; %s'%(marks.get(tone,('#8c859d','·'))+(html.escape(text),)) for tone,text in lines))
        by_index={n.index:n for n in notes};rows=[]
        for offset in plan.offsets:
            n=by_index.get(offset.index);name,bounds=NOTE_KINDS.get(n.kind,('未知',(None,None))) if n else ('未知',(None,None))
            lane=(f'{n.lane:g}' if isinstance(n.lane,(int,float)) else n.lane) if n else None
            rows.append((offset.index,f'{n.time_s:.3f}→{n.time_s+offset.seconds:.3f}' if n else '—',lane,name,f'{offset.offset_frames:+g} / {offset.milliseconds:+.2f}',f'{fmt(bounds[0])}~{fmt(bounds[1])}'))
        set_rows(self.notes_table,rows)
        for row,values in enumerate(rows):
            # 窄窗口会收起「范围」列，所以在偏移格的悬停提示里也写上。
            self.notes_table.item(row,4).setToolTip('官网范围 '+values[5]);self.notes_table.item(row,3).setToolTip(values[3])
        self.fit_notes_columns()
        self.timeline.set_points([(by_index[o.index].time_s,o.offset_frames,o.index) for o in plan.offsets if o.index in by_index])

    def refresh(self):
        plans=self.s.micro.plans
        chart_key=(getattr(getattr(self.s.chart,'song',None),'id',None),getattr(self.s.chart,'diff',None))
        if self._pending_selected_id and any(p.id==self._pending_selected_id for p in plans):
            self.selected_id=self._pending_selected_id;self._pending_selected_id=None
        if chart_key!=self._selection_chart or (not self._pending_selected_id and not any(p.id==self.selected_id for p in plans)):
            matching=[p for p in plans if (p.song_id,p.diff)==chart_key]
            preferred=next((p for p in matching if p.id==self.s.micro.active),None) or (matching[0] if matching else None)
            self.selected_id=preferred.id if preferred else next((p.id for p in plans if p.id==self.selected_id),None) or self.s.micro.active or (plans[0].id if plans else None)
            self._selection_chart=chart_key
        signature=(tuple((p.id,p.name,p.song_id,p.diff,p.notes_total,tuple((o.index,o.offset_frames) for o in p.offsets),p.score,p.power,p.skill_order,p.preview,p.unit,p.semantics) for p in plans),
                   self.s.micro.active,self.selected_id,getattr(getattr(self.s.chart,'song',None),'id',None),getattr(self.s.chart,'diff',None),
                   str(self.s.settings.get('jitter',0)),self.busy(),id(getattr(self.b,'book',None)))
        if signature==self._render_signature:return
        self._render_signature=signature
        if not self._pending_selected_id and not any(p.id==self.selected_id for p in plans):self.selected_id=self.s.micro.active or (plans[0].id if plans else None)
        self.plans.blockSignals(True)
        set_rows(self.plans,[(p.name+chr(10)+f'#{p.song_id} {p.diff.upper()} · {len(p.offsets)} 处偏移'+(' · 已启用' if p.id==self.s.micro.active else ''),f'#{p.song_id} {p.diff.upper()}',len(p.offsets),'启用' if p.id==self.s.micro.active else '未启用') for p in plans])
        for i,p in enumerate(plans):
            self.plans.item(i,0).setData(Qt.ItemDataRole.UserRole,p.id);self.plans.item(i,0).setToolTip(p.name)
            if p.id==self.selected_id:self.plans.selectRow(i)
        self.plans.blockSignals(False);self.render_plan()

    def delete_plan(self):
        plan=self.plan()
        if plan and not self.busy():self.call(self.b.delete_micro_plan,plan.id)

    def open_paste(self):
        chart=self.s.chart
        if not chart or self.busy():return
        dialog=self.create_paste_dialog(chart);self.dialogs.append(dialog);dialog.exec()

    def create_paste_dialog(self,chart=None):
        chart=chart or self.s.chart
        dialog=QDialog(self);dialog.setWindowTitle('导入 Bestdori 概要');dialog.resize(600,480);layout=QVBoxLayout(dialog)
        head=label(f'<b>#{chart.song.id} {html.escape(chart.song.title)}</b> · {chart.diff_label}<br><span style="font-size:12px">把 Bestdori「概要」整段粘进来，保存后到「演出控制」启用。</span>');head.setTextFormat(Qt.TextFormat.RichText);layout.addWidget(head)
        text=QPlainTextEdit();text.setPlaceholderText('例如：+3.5 @ 105');layout.addWidget(text)
        name=QLineEdit(f'#{chart.song.id} {chart.diff.upper()} '+time.strftime('%m-%d %H:%M'));name.setPlaceholderText('方案名称');layout.addWidget(name)
        status=label();layout.addWidget(status)
        state={'pending':False,'open':True}
        dialog.finished.connect(lambda *_:state.update(open=False))
        def failed(message):
            if not state['open']:return
            state['pending']=False;save_button.setEnabled(True);status.setText('未保存：'+str(message))
        def persist(notes,offsets,meta):
            if not state['open']:return
            try:
                if self.busy():raise ValueError('演出进行中，请结束后保存')
                plan=MicroPlan('plan-'+uuid.uuid4().hex,name.text().strip() or '未命名方案',chart.song.id,chart.diff,len(notes),offsets,meta.get('score'),meta.get('power'),str(meta.get('skill_order','')),created=time.strftime('%Y-%m-%d %H:%M'))
                if self.b.save_micro_plan(plan) is not True:raise ValueError(getattr(self.b,'micro_error','') or '后端未确认保存，请查看日志')
                self._notes_cache.clear();self._render_signature=None
                self.selected_id=plan.id;self._pending_selected_id=plan.id;dialog.accept();self.refresh()
            except Exception as exc:failed(exc)
        def save():
            if state['pending'] or not state['open']:return
            try:
                if self.busy():raise ValueError('演出进行中，请结束后保存')
                offsets,meta=parse_optimizer_text(text.toPlainText())
                if not offsets:status.setText('没认出偏移，请检查粘贴内容。');return
                state['pending']=True;save_button.setEnabled(False)
                prepare=getattr(self.b,'prepare_micro_chart',None)
                if callable(prepare):
                    status.setText('正在准备谱面，请稍候…')
                    accepted=prepare(chart.song.id,chart.diff,lambda notes:persist(notes,offsets,meta),failed)
                    if accepted is False and state['pending']:failed(getattr(self.b,'micro_error','') or '官方谱面准备请求未受理，请重试')
                else:persist(self.b.chart_notes(chart.song.id,chart.diff),offsets,meta)
            except Exception as exc:failed(exc)
        save_button=button('保存方案',save);save_button.setObjectName('primary');layout.addWidget(save_button)
        dialog.summary_input=text;dialog.plan_name=name;dialog.status=status;dialog.save_button=save_button
        return dialog

    def open_calculate(self):
        if self.busy():return
        try:dialog=OptimizerDialog(self)
        except Exception as exc:self.message.setText(str(exc));return
        self.dialogs.append(dialog);dialog.show()


def build_library_pages(backend,store,parent=None):
    return {page.key:page(backend,store,parent) for page in (ChartsPage,SettingsPage,MicroPage)}


LIBRARY_PAGES={'charts':ChartsPage,'settings':SettingsPage,'micro':MicroPage}

