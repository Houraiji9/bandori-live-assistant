"""Manual-only history record & screenshot cleanup preview and confirmation."""
import queue
import threading

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QComboBox,
                               QPushButton, QTableWidget, QTableWidgetItem, QHeaderView, QMessageBox)
from screenshot_cleanup import size_text


class ScreenshotCleanupDialog(QDialog):
    def __init__(self, backend, session=None, parent=None):
        super().__init__(parent)
        self.backend = backend
        self.plan = None
        self.cleaned = False
        self.pending_scan = None
        self.generation = 0
        self.busy = False
        self.deleting = False
        self.results = queue.Queue()
        self.poll = QTimer(self)
        self.poll.setInterval(35)
        self.poll.timeout.connect(self._finish)
        self.setWindowTitle('手动清理历史记录')
        self.resize(780, 500)
        layout = QVBoxLayout(self)
        note = QLabel('默认清理所选范围内的全部历史记录（含结算截图、判定记录与运行日志）。\n'
                      '仅在你点击确认后删除；设置、微操方案、曲库和进行中的演出不受影响。')
        note.setWordWrap(True)
        layout.addWidget(note)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.scope = QComboBox()
        self.scope.addItem('全部历史记录', None)
        if session:
            self.scope.addItem('仅当前选中的记录', session)
        row.addWidget(self.scope)
        self.age = QComboBox()
        for title, spec in [
            ('全部清理（不保留）', (0, 0)),
            ('仅保留最近 10 条', (0, 10)),
            ('仅保留最近 20 条', (0, 20)),
            ('仅清理 7 天前', (7, 0)),
            ('仅清理 30 天前', (30, 0)),
        ]:
            self.age.addItem(title, spec)
        row.addWidget(self.age)
        row.addStretch()
        self.info = QLabel()
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(['分类', '记录目录', '内容', '大小'])
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        layout.addWidget(self.table)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        buttons.addStretch()
        self.cancel = QPushButton('关闭')
        self.cancel.clicked.connect(self.reject)
        buttons.addWidget(self.cancel)
        self.remove = QPushButton('清理以上记录')
        self.remove.setObjectName('danger')
        self.remove.clicked.connect(self.apply)
        buttons.addWidget(self.remove)
        self.scope.currentIndexChanged.connect(self.scan)
        self.age.currentIndexChanged.connect(self.scan)
        self.scan()

    def scan(self):
        self.remove.setEnabled(False)
        self.plan = None
        self.table.setRowCount(0)
        days, keep_recent = self.age.currentData()
        self.age.setEnabled(self.scope.currentData() is None)
        self.generation += 1
        selected = self.scope.currentData()
        self.pending_scan = (self.generation, (selected, days if selected is None else 0,
                                                keep_recent if selected is None else 0))
        self.info.setText('正在统计历史记录…')
        if not self.busy:
            self._scan_latest()

    def _scan_latest(self):
        generation, args = self.pending_scan
        self.pending_scan = None
        self._start(generation, self.backend.history_cleanup_preview, args)

    def _start(self, generation, action, args):
        self.busy = True
        results = self.results
        def work():
            try:
                result = action(*args)
            except Exception as exc:
                results.put((generation, None, str(exc)))
            else:
                results.put((generation, result, None))
        threading.Thread(target=work, name='history-cleanup', daemon=True).start()
        self.poll.start()

    def _finish(self):
        try:
            generation, result, error = self.results.get_nowait()
        except queue.Empty:
            return
        self.busy = False
        self.poll.stop()
        if self.deleting:
            self.deleting = False
            self.scope.setEnabled(True)
            self.cancel.setEnabled(True)
            if error:
                QMessageBox.warning(self, '未完成清理', error)
            else:
                self._show_deletion(result)
            self.scan()
        elif self.pending_scan:
            self._scan_latest()
        elif generation == self.generation:
            if error:
                self.info.setText(error)
            else:
                self.plan = result
                self._show_preview()

    def _show_preview(self):
        rows = self.plan['sessions']
        self.table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            summary = '%s 局 · %s 图' % (row['rounds'], row['images'])
            for col, value in enumerate((row['category'], row['name'], summary, size_text(row['bytes']))):
                cell = QTableWidgetItem(value)
                cell.setToolTip(str(row['path']))
                self.table.setItem(i, col, cell)
        self.info.setText(
            '历史记录共占用 %s；本次将清理 %s 条记录（含 %s 张截图、%s 个文件），释放 %s。'
            % (size_text(self.plan['total_bytes']), len(rows), self.plan['images'],
               self.plan['files'], size_text(self.plan['bytes']))
        )
        self.remove.setEnabled(bool(rows))

    def apply(self):
        if not self.plan or not self.plan['sessions']:
            return
        rows = self.plan['sessions']
        message = ('确定删除列表中的 %s 条历史记录（含 %s 张截图），释放 %s？\n'
                   '删除后无法恢复；设置、微操方案与曲库不受影响。'
                   % (len(rows), self.plan['images'], size_text(self.plan['bytes'])))
        if QMessageBox.question(self, '确认清理历史记录', message,
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.remove.setEnabled(False)
        self.deleting = True
        self.cancel.setEnabled(False)
        self.scope.setEnabled(False)
        self.age.setEnabled(False)
        self.info.setText('正在重新核对并清理选中的记录…')
        self._start(self.generation, self.backend.history_cleanup_apply, (self.plan,))

    def reject(self):
        if not self.deleting:
            self.poll.stop()
            super().reject()

    def closeEvent(self, event):
        if self.deleting:
            event.ignore()
        else:
            super().closeEvent(event)

    def _show_deletion(self, result):
        self.cleaned = self.cleaned or result['deleted_sessions'] > 0
        message = ('已清理 %s 条历史记录（%s 个文件），释放 %s。'
                   % (result['deleted_sessions'], result['deleted_files'], size_text(result['bytes'])))
        if result['errors']:
            message += '\n%s 条记录已变化或无法删除，已保留。' % len(result['errors'])
        QMessageBox.information(self, '清理完成', message)
