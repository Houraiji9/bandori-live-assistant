"""Explicit, non-disruptive GitHub Releases update flow."""
from __future__ import annotations

import queue
import threading

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout

import product_updates as updates


class ProductUpdateDialog(QDialog):
    def __init__(self, parent=None, preview=False):
        super().__init__(parent)
        self.setWindowTitle('程序更新')
        self.resize(580, 350)
        self.preview, self.busy, self.release, self.prepared = preview, False, None, None
        self.results = queue.Queue()
        body = QVBoxLayout(self)
        body.addWidget(QLabel('当前版本：' + updates.current_version()))
        hint = QLabel('仅在你点击后检查公开 GitHub Releases。新版在独立版本目录准备，\n本地数据保留。选择下次启动使用后，请自行结束演出并正常关闭旧版。')
        hint.setWordWrap(True)
        body.addWidget(hint)
        form = QFormLayout()
        self.owner, self.repo, self.asset = QLineEdit(), QLineEdit(), QLineEdit()
        for label, field in (('仓库所有者', self.owner), ('仓库名称', self.repo), ('更新 ZIP 附件名', self.asset)):
            form.addRow(label, field)
        try:
            if preview:
                raise updates.ProductUpdateError('预览不读取更新配置')
            source = updates.load_source()
            for field, value in ((self.owner, source.owner), (self.repo, source.repo), (self.asset, source.asset_name)):
                field.setText(value)
        except updates.ProductUpdateError:
            self.asset.setText('bandori-friends-windows.zip')
        body.addLayout(form)
        self.status = QLabel('预览模式不检查、不下载、不修改更新配置。' if preview else '确认仓库后点击「检查更新」。配置会保存在本地数据中。')
        self.status.setWordWrap(True)
        body.addWidget(self.status, 1)
        row = QHBoxLayout()
        self.check = QPushButton('检查更新')
        self.download = QPushButton('下载并校验')
        self.activate = QPushButton('下次启动使用')
        close = QPushButton('关闭')
        for button in (self.check, self.download, self.activate, close):
            row.addWidget(button)
        body.addLayout(row)
        self.check.clicked.connect(self.check_update)
        self.download.clicked.connect(self.download_update)
        self.activate.clicked.connect(self.activate_update)
        close.clicked.connect(self.close)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(100)
        self.update_controls()

    def update_controls(self):
        self.check.setEnabled(not self.busy and not self.preview)
        self.download.setEnabled(not self.busy and self.release is not None and not self.preview)
        self.activate.setEnabled(not self.busy and self.prepared is not None and not self.preview)
        for field in (self.owner, self.repo, self.asset):
            field.setEnabled(not self.busy and not self.preview)

    def run(self, kind, function):
        self.busy = True
        self.status.setText('正在检查…' if kind == 'check' else '正在准备并校验，请等待。当前演出继续运行。')
        self.update_controls()

        def worker():
            try:
                self.results.put((kind, function(), None))
            except Exception as exc:
                self.results.put((kind, None, str(exc)))
        threading.Thread(target=worker, name='program-update', daemon=True).start()

    def check_update(self):
        try:
            source = updates.UpdateSource(self.owner.text().strip(), self.repo.text().strip(), self.asset.text().strip())
            updates.check_source_channel(source)
            updates.save_source(source)
        except (ValueError, OSError) as exc:
            self.status.setText(str(exc))
            return
        self.release = self.prepared = None
        self.run('check', lambda: updates.check_latest(source))

    def download_update(self):
        release = self.release
        self.run('download', lambda: updates.prepare_release(release))

    def activate_update(self):
        prepared = self.prepared
        self.run('activate', lambda: updates.activate_next_launch(prepared))

    def poll(self):
        try:
            kind, result, error = self.results.get_nowait()
        except queue.Empty:
            return
        self.busy = False
        if error:
            self.status.setText(error)
        elif kind == 'check':
            self.release = result
            if result.version == updates.current_version():
                self.release = None
                self.status.setText('当前已是此仓库的最新正式版本：' + result.version)
            elif updates.is_older_version(result.version, updates.current_version()):
                self.release = None
                self.status.setText('本机版本高于仓库发布版本 ' + result.version)
            else:
                self.status.setText('最新正式版本：' + result.version + '\n' + result.page_url + '\n点击「下载并校验」准备版本，不会关闭当前演出。')
        elif kind == 'download':
            self.prepared = result
            self.status.setText('下载及 SHA256 校验完成：' + str(result.parent) + '\n点击「下次启动使用」才会修改启动选择。')
        else:
            self.prepared = None
            self.status.setText('已设为下次启动版本。请在演出结束后正常退出，再从原来的启动入口打开。当前程序不会关闭。')
        self.update_controls()

    def closeEvent(self, event):
        if self.busy:
            self.status.setText('下载或检查仍在进行，请等待完成。当前演出不受影响。')
            event.ignore()
        else:
            super().closeEvent(event)

    def reject(self):
        if self.busy:
            self.status.setText('操作仍在进行，请等待完成。当前演出不受影响。')
        else:
            super().reject()
