# SPDX-License-Identifier: GPL-3.0-or-later
"""High-DPI desktop for link extraction and local conversion."""
from pathlib import Path
from queue import Empty, Queue
import tempfile
import threading
from urllib.parse import urlsplit
import webbrowser

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog,
    QFileDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
    QSizePolicy, QStackedWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

import converter as core
from desktop_workflow import (
    BITRATES, FILE_PATTERNS, UNFINISHED, Task, apply_result, link_source,
    parse_links, process_jobs, readable_error, task_details,
)
from media_sources import (
    QUALITY_CHOICES, VIDEO_QUALITY_CHOICES, cobalt_link, inspect_source,
    platform_for_url, public_url,
)
from desktop_theme import FormatDropDown, MUTED, configure, icon


ALIGN = Qt.AlignmentFlag
DATA_ROLE = Qt.ItemDataRole.UserRole
STATUS_COLORS = {'完成': '#c2e3aa', '失败': '#ffc2ab', '部分完成': '#f4d59e',
                 '无法解码': '#f4d59e', '需要验证': '#f4d59e', '处理中': '#d8e9ca'}
MEDIA_FILTER = f'媒体文件 ({FILE_PATTERNS});;所有文件 (*)'


def label(text='', style=''):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    if style:
        widget.setObjectName(style)
    return widget


def button(text, action, *, role='', symbol=''):
    widget = QPushButton(text)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    widget.setAutoDefault(False)
    if role:
        widget.setProperty('role', role)
    if symbol:
        widget.setIcon(icon(symbol, color='#202a18' if role == 'primary' else MUTED))
        widget.setIconSize(QSize(16, 16))
    widget.clicked.connect(action)
    return widget


def combo(values, current=None):
    widget = FormatDropDown()
    widget.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
    if isinstance(values, dict):
        for key, title in values.items():
            widget.addItem(title, key)
    else:
        widget.addItems(values)
    if current is not None:
        widget.setCurrentText(current)
    return widget


def table(columns):
    widget = QTreeWidget()
    widget.setRootIsDecorated(False)
    widget.setUniformRowHeights(True)
    widget.setAlternatingRowColors(True)
    widget.setHeaderLabels(columns)
    widget.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    widget.setTextElideMode(Qt.TextElideMode.ElideRight)
    widget.setMinimumHeight(112)
    widget.header().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    return widget


class Workspace(QWidget):
    def __init__(self, parent, *, online):
        super().__init__(parent)
        self.setObjectName('workspace')
        self.online = online
        self.busy = False
        self.inspecting = False
        self.events = Queue()
        self.cancel = threading.Event()
        self.tasks = {}
        self.task_by_source = {}
        self.items = {}
        self.quality_overrides = {}
        self.next_task_id = 0
        self.input_directory = Path.home() / 'Music' if core.ON_MAC else core.APP_DIR
        self.setAcceptDrops(not online)
        self.form_controls = []
        self.format = combo(core.FORMATS, 'M4A' if online else 'WAV')
        self.format.setAccessibleName('输出格式')
        self.build_settings()
        self.format.currentTextChanged.connect(self.format_changed)
        self.format_changed()

        outer = QHBoxLayout(self)
        outer.setContentsMargins(28, 0, 28, 0)
        outer.setSpacing(0)
        center = QWidget()
        center.setMaximumWidth(780)
        center.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        outer.addStretch(1)
        outer.addWidget(center, 100)
        outer.addStretch(1)
        self.page = QVBoxLayout(center)
        self.page.setSpacing(0)
        self.page.setContentsMargins(0, 62, 0, 20)

        heading = self.heading = label('链接提取' if online else '本地转换', 'hero')
        heading.setAlignment(ALIGN.AlignCenter)
        self.page.addWidget(heading)
        hint = label(
            'YouTube  ·  SoundCloud  ·  Mixcloud  ·  Bandcamp' if online
            else '转换音频、提取视频音轨，或解码本地音乐。',
            'muted',
        )
        if online:
            self.platforms = hint
        hint.setAlignment(ALIGN.AlignCenter)
        self.page.addSpacing(7)
        self.page.addWidget(hint)
        self.page.addSpacing(27)
        self.header_space = self.page.itemAt(self.page.count() - 1).spacerItem()

        panel = QFrame()
        panel.setObjectName('composer')
        composer = QVBoxLayout(panel)
        composer.setContentsMargins(18, 17, 18, 14)
        composer.setSpacing(11)
        if online:
            self.build_link_form(composer)
        else:
            self.build_file_form(composer)
            self.build_destination(composer)
        self.page.addWidget(panel)
        if online:
            directory = button('结果目录', self.open_destination, role='quiet', symbol='folder')
            directory.setToolTip('打开保存目录')
            self.page.addSpacing(6)
            summary = QHBoxLayout()
            self.link_summary = label('', 'muted')
            summary.addWidget(self.link_summary, 1)
            summary.addWidget(directory)
            self.page.addLayout(summary)
            self.link.textChanged.connect(self.preview_links)
            self.playlists.toggled.connect(self.preview_links)
            self.preview_links()

        self.build_queue()
        self.update_controls()
        self.timer = QTimer(self)
        self.timer.setInterval(90)
        self.timer.timeout.connect(self.drain_events)
        self.timer.start()

    @property
    def video(self):
        return self.online and self.video_button.isChecked()

    def build_link_form(self, composer):
        row = QHBoxLayout()
        row.setSpacing(8)
        self.link = QPlainTextEdit()
        self.link.setObjectName('url')
        self.link.setAccessibleName('媒体链接')
        self.link.setPlaceholderText('粘贴一个或多个链接，可用换行或空格分隔')
        self.link.setFixedHeight(94)
        self.link.setTabChangesFocus(True)
        self.link.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        QShortcut(QKeySequence('Ctrl+Return'), self.link, activated=self.start)
        self.paste = button('粘贴', self.paste_links)
        self.enqueue = button('加入队列', self.queue_links)
        actions = QVBoxLayout()
        actions.addWidget(self.paste)
        actions.addWidget(self.enqueue)
        self.primary = button('开始提取', self.start, role='primary', symbol='download')
        self.start_key = '⌘+Return' if core.ON_MAC else 'Ctrl+Enter'
        self.primary.setToolTip(f'提取输入框和队列中的待处理链接 ({self.start_key})')
        self.primary.setObjectName('startOnline')
        row.addWidget(self.link, 1)
        row.addLayout(actions)
        composer.addLayout(row)

        choices = QHBoxLayout()
        choices.setSpacing(8)
        mode = QButtonGroup(self)
        self.audio_button = button('音频', self.mode_changed, role='mode')
        self.video_button = button('视频', self.mode_changed, role='mode')
        for control in (self.audio_button, self.video_button):
            control.setCheckable(True)
            mode.addButton(control)
            choices.addWidget(control)
        self.audio_button.setChecked(True)
        choices.addSpacing(6)
        choices.addWidget(self.format)
        self.quality_summary = label('最高可用', 'muted')
        choices.addWidget(self.quality_summary)
        choices.addStretch()
        choices.addWidget(button('更多选项', self.show_settings, role='quiet', symbol='sliders'))
        choices.addWidget(self.primary)
        composer.addLayout(choices)
        self.form_controls.extend((self.link, self.paste, self.enqueue, self.format, self.audio_button, self.video_button))

    def build_file_form(self, composer):
        drop = QFrame()
        drop.setObjectName('drop')
        contents = QVBoxLayout(drop)
        contents.setContentsMargins(20, 17, 20, 18)
        contents.setSpacing(10)
        title = label('拖入文件或文件夹', 'dropTitle')
        contents.addWidget(title, alignment=ALIGN.AlignHCenter)
        contents.addWidget(label('音频  ·  视频  ·  NCM  ·  QQ 音乐', 'muted'), alignment=ALIGN.AlignHCenter)
        actions = QHBoxLayout()
        self.add_files_button = button('添加文件', self.choose_files, symbol='plus')
        self.add_files_button.setObjectName('addFiles')
        self.add_folder_button = button('添加文件夹', self.choose_folder, role='quiet', symbol='folder')
        actions.addWidget(self.add_files_button)
        actions.addWidget(self.add_folder_button)
        contents.addLayout(actions)
        actions.setAlignment(ALIGN.AlignHCenter)
        composer.addWidget(drop)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(label('输出格式', 'muted'))
        row.addWidget(self.format)
        row.addWidget(button('更多选项', self.show_settings, role='quiet', symbol='sliders'))
        row.addStretch()
        self.primary = button('开始转换', self.start, role='primary')
        self.primary.setObjectName('startLocal')
        row.addWidget(self.primary)
        composer.addLayout(row)
        self.form_controls.extend((self.add_files_button, self.add_folder_button, self.format))

    def build_destination(self, composer, *, inline=True):
        line = QFrame()
        line.setObjectName('divider')
        line.setFixedHeight(1)
        composer.addWidget(line)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(label('保存到', 'muted'))
        default_dir = core.DEFAULT_OUTPUT.with_name('链接提取结果') if self.online else core.DEFAULT_OUTPUT
        self.output = QLineEdit(str(default_dir))
        self.output.setAccessibleName('保存目录')
        self.output.textChanged.connect(self.update_output_tooltip)
        self.update_output_tooltip()
        row.addWidget(self.output, 1)
        change = button('更改目录', self.choose_destination, role='quiet' if inline else '')
        row.addWidget(change)
        if inline:
            row.addWidget(button('打开', self.open_destination, role='quiet', symbol='folder'))
        composer.addLayout(row)
        self.form_controls.extend((self.output, change))

    def update_output_tooltip(self):
        self.output.setToolTip(self.output.text())

    def build_settings(self):
        self.settings = QDialog(self)
        self.settings.setWindowTitle('提取设置' if self.online else '转换设置')
        self.settings.setMinimumWidth(390)
        body = QVBoxLayout(self.settings)
        body.setContentsMargins(22, 20, 22, 17)
        body.setSpacing(14)
        self.bitrate = combo(BITRATES, '320')
        self.rate = combo(core.RATE_VALUES)
        self.depth = combo(('16', '24', '32'), '24')
        self.export_settings = QWidget()
        grid = QGridLayout(self.export_settings)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(15)
        grid.setVerticalSpacing(8)
        for row, (title, field) in enumerate((
            ('编码码率（kbps）', self.bitrate), ('采样率（Hz）', self.rate), ('位深（bit）', self.depth),
        )):
            grid.addWidget(label(title, 'muted'), row, 0)
            field.setAccessibleName(title)
            grid.addWidget(field, row, 1)
        grid.setColumnStretch(1, 1)

        if self.online:
            self.audio_quality = combo(QUALITY_CHOICES)
            self.audio_quality.setAccessibleName('音源规格')
            self.video_quality = combo(VIDEO_QUALITY_CHOICES)
            self.video_quality.setAccessibleName('视频清晰度')
            self.audio_quality.currentIndexChanged.connect(self.display_quality)
            self.video_quality.currentIndexChanged.connect(self.display_quality)
            self.audio_options = QWidget()
            audio_row = QHBoxLayout(self.audio_options)
            audio_row.setContentsMargins(0, 0, 0, 0)
            audio_row.addWidget(label('音源规格', 'muted'))
            audio_row.addWidget(self.audio_quality, 1)
            self.inspect_button = button('查看单条音源', self.inspect)
            audio_row.addWidget(self.inspect_button)
            body.addWidget(self.audio_options)
            self.video_options = QWidget()
            video_row = QHBoxLayout(self.video_options)
            video_row.setContentsMargins(0, 0, 0, 0)
            video_row.addWidget(label('清晰度', 'muted'))
            video_row.addWidget(self.video_quality, 1)
            self.video_options.hide()
            body.addWidget(self.video_options)
            self.playlists = QCheckBox('展开 YouTube 播放列表')
            body.addWidget(self.playlists)
            self.form_controls.extend((self.audio_quality, self.video_quality, self.playlists, self.inspect_button))
        body.addWidget(self.export_settings)
        if self.online:
            self.build_destination(body, inline=False)
        close = button('完成', self.settings.accept, role='primary')
        body.addWidget(close, alignment=ALIGN.AlignRight)

    def show_settings(self):
        self.settings.adjustSize()
        self.settings.show()
        self.settings.raise_()
        self.settings.activateWindow()

    def format_changed(self, *_):
        fmt = self.format.currentText()
        rates = core.RATE_VALUES[:-2] if fmt == 'MP3' else core.RATE_VALUES
        if self.rate.count() != len(rates):
            rate = self.rate.currentText()
            self.rate.clear()
            self.rate.addItems(rates)
            self.rate.setCurrentText(rate if rate in rates else rates[0])
        self.bitrate.setEnabled(not self.busy and fmt in ('MP3', 'M4A', 'OPUS'))
        self.rate.setEnabled(not self.busy and fmt not in ('OPUS', '原格式'))
        self.depth.setEnabled(not self.busy and fmt in ('WAV', 'AIFF'))

    def mode_changed(self):
        self.format.setVisible(not self.video)
        self.audio_options.setVisible(not self.video)
        self.video_options.setVisible(self.video)
        self.export_settings.setVisible(not self.video)
        self.platforms.setText('YouTube  ·  下载画面与声音' if self.video else 'YouTube  ·  SoundCloud  ·  Mixcloud  ·  Bandcamp')
        self.display_quality()
        self.settings.adjustSize()

    def display_quality(self, *_):
        control = self.video_quality if self.video else self.audio_quality
        self.quality_summary.setText('最高可用' if control.currentData() == 'best' else control.currentText())

    def build_queue(self):
        self.queue_panel = QWidget()
        queue_layout = QVBoxLayout(self.queue_panel)
        queue_layout.setContentsMargins(0, 0, 0, 0)
        queue_layout.setSpacing(8)
        toolbar = QHBoxLayout()
        toolbar.addWidget(label('提取队列' if self.online else '转换队列', 'section'))
        self.count = label('', 'count')
        toolbar.addWidget(self.count)
        toolbar.addStretch()
        self.fallback = button('备用网页', self.open_fallback, role='quiet') if self.online else None
        if self.fallback:
            toolbar.addWidget(self.fallback)
        self.retry = button('重试所选', lambda: self.start(selected_only=True), role='quiet')
        if self.online:
            self.remove_button = button('移除所选', self.remove_selected, role='quiet')
            toolbar.addWidget(self.remove_button)
        self.clear_button = button('清空', self.clear, role='quiet')
        toolbar.addWidget(self.retry)
        toolbar.addWidget(self.clear_button)
        queue_layout.addLayout(toolbar)
        self.tree = table(('链接 / 标题' if self.online else '文件', '状态', '结果'))
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(1, 90)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.tree.itemSelectionChanged.connect(self.update_controls)
        self.tree.itemActivated.connect(self.show_detail)
        queue_layout.addWidget(self.tree, 1)
        self.page.addSpacing(6 if self.online else 19)
        self.page.addWidget(self.queue_panel, 1)
        self.queue_spacer = self.page.count()
        self.page.addStretch(1)

        self.progress = QProgressBar()
        self.progress.setAccessibleName('任务进度')
        self.progress.setTextVisible(False)
        self.progress.hide()
        self.page.addWidget(self.progress)
        self.status_row = QWidget()
        row = QHBoxLayout(self.status_row)
        row.setContentsMargins(0, 6, 0, 0)
        self.status = label('', 'status')
        self.status.setWordWrap(True)
        row.addWidget(self.status, 1)
        self.stop = button('停止', self.request_stop, role='quiet')
        row.addWidget(self.stop)
        self.page.addWidget(self.status_row)
        self.set_status('')

    def set_status(self, message, *, problem=False):
        self.status.setText(message)
        self.status.setProperty('problem', problem)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.status_row.setVisible(bool(message) or self.busy)

    @property
    def selected_ids(self):
        return [item.data(0, DATA_ROLE) for item in self.tree.selectedItems()]

    def update_controls(self):
        self.queue_panel.setVisible(bool(self.tasks))
        self.page.setStretchFactor(self.queue_panel, 1 if self.tasks else 0)
        self.page.setStretch(self.queue_spacer, 0 if self.tasks else 1)
        top = (6 if self.online else 26) if self.tasks else 62
        self.page.setContentsMargins(0, top, 0, 12 if self.online and self.tasks else 20)
        self.count.setText(f'{len(self.tasks)} 项')
        self.retry.setEnabled(bool(self.selected_ids) and not self.busy)
        self.clear_button.setEnabled(bool(self.tasks) and not self.busy)
        if self.fallback:
            self.fallback.setVisible(bool(self.fallback_source()))
        self.stop.setVisible(self.busy)
        self.primary.setEnabled(not self.busy and (self.online or any(
            task.state in UNFINISHED for task in self.tasks.values()
        )))
        for control in self.form_controls:
            control.setEnabled(not self.busy)
        if self.online:
            self.heading.setVisible(not self.tasks)
            self.platforms.setVisible(not self.tasks)
            self.header_space.changeSize(0, 0 if self.tasks else 27)
            self.link.setFixedHeight(82 if self.tasks else 94)
            self.page.invalidate()
            self.remove_button.setEnabled(bool(self.selected_ids) and not self.busy)
            self.inspect_button.setEnabled(not self.busy and not self.inspecting)
        self.format_changed()

    def add(self, source, name):
        if source in self.task_by_source:
            return self.task_by_source[source]
        self.next_task_id += 1
        task_id = self.next_task_id
        self.tasks[task_id] = Task(source, name)
        self.task_by_source[source] = task_id
        item = QTreeWidgetItem((name, '等待', ''))
        item.setData(0, DATA_ROLE, task_id)
        item.setToolTip(0, name)
        self.items[task_id] = item
        self.tree.addTopLevelItem(item)
        return task_id

    def add_files(self, paths):
        if self.busy:
            return
        original_count = len(self.tasks)
        supported = 0
        for raw in paths:
            path = Path(raw).resolve()
            folder = path.is_dir()
            before = supported
            files = sorted(f for f in path.rglob('*') if f.suffix.lower() in core.INPUT_SUFFIXES) if folder else (path,)
            for file in files:
                if file.suffix.lower() in core.INPUT_SUFFIXES and file.is_file():
                    self.add(file, file.name)
                    supported += 1
            if supported > before:
                self.input_directory = path if folder else path.parent
        self.update_controls()
        added = len(self.tasks) - original_count
        self.set_status(f'已添加 {added} 项' if added else '所选文件已在队列中。' if supported else '未找到支持的媒体文件。',
                        problem=not supported)

    def choose_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self.window(), '添加媒体文件', str(self.input_directory), MEDIA_FILTER,
            options=QFileDialog.Option.HideNameFilterDetails,
        )
        if paths:
            self.add_files(paths)

    def choose_folder(self):
        directory = QFileDialog.getExistingDirectory(self.window(), '添加媒体文件夹', str(self.input_directory))
        if directory:
            self.add_files([directory])

    def dragEnterEvent(self, event):
        if not self.online and not self.busy and any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        if not self.online and not self.busy:
            paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
            if paths:
                self.add_files(paths)
                event.acceptProposedAction()

    def choose_destination(self):
        output = Path(self.output.text()).expanduser()
        initial = output if output.is_dir() else output.parent
        new_dir = QFileDialog.getExistingDirectory(self.window(), '选择保存目录', str(initial))
        if new_dir:
            self.output.setText(new_dir)

    def open_destination(self):
        folder = self.output.text().strip()
        if not folder:
            self.set_status('请选择保存目录。', problem=True)
            return
        try:
            path = Path(folder).expanduser().resolve()
            path.mkdir(parents=True, exist_ok=True)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                raise OSError('无法在资源管理器中打开保存目录。')
        except OSError as error:
            self.set_status(str(error), problem=True)

    def normalize_link(self, raw):
        return link_source(raw, expand_playlists=self.playlists.isChecked())

    def add_link(self, raw):
        url = self.normalize_link(raw)
        return self.add(url, f'{platform_for_url(url)}   {public_url(url)}')

    def paste_links(self):
        if self.busy:
            return
        text = QApplication.clipboard().text().strip()
        if text:
            self.link.appendPlainText(text)
        self.link.setFocus()

    def input_links(self):
        return parse_links(self.link.toPlainText(), expand_playlists=self.playlists.isChecked())

    def preview_links(self):
        links, invalid = self.input_links()
        if not links and not invalid:
            self.link_summary.setText(f'支持批量粘贴 · 自动去重 · {self.start_key} 开始提取')
            return
        total = len(set(links))
        summary = f'识别到 {total} 个链接'
        if total < len(links):
            summary += f' · 重复 {len(links) - total} 个'
        if invalid:
            summary += f' · 无法识别 {invalid} 项'
        self.link_summary.setText(summary)

    def queue_links(self):
        links, invalid = self.input_links()
        if not links:
            self.set_status('请粘贴有效的媒体链接。', problem=True)
            self.link.setFocus()
            return False
        before = len(self.tasks)
        for url in dict.fromkeys(links):
            if url not in self.task_by_source:
                self.add(url, f'{platform_for_url(url)}   {public_url(url)}')
        added = len(self.tasks) - before
        self.link.clear()
        self.update_controls()
        summary = f'已加入 {added} 个链接'
        if len(links) > added:
            summary += f' · 跳过重复 {len(links) - added} 个'
        if invalid:
            summary += f' · 跳过无效输入 {invalid} 项'
        self.set_status(summary, problem=bool(invalid))
        return True

    def remove_selected(self):
        if self.busy:
            return
        for task_id in self.selected_ids:
            item = self.items.pop(task_id)
            self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(item))
            source = self.tasks.pop(task_id).source
            del self.task_by_source[source]
            self.quality_overrides.pop(source, None)
        self.update_controls()
        self.set_status('')

    def clear(self):
        if not self.busy:
            self.tasks.clear()
            self.task_by_source.clear()
            self.items.clear()
            self.quality_overrides.clear()
            self.tree.clear()
            self.progress.hide()
            self.update_controls()
            self.set_status('')

    def fallback_source(self):
        if self.busy:
            return None
        tasks = [self.tasks[i] for i in self.selected_ids if i in self.tasks]
        for task in tasks or reversed(tuple(self.tasks.values())):
            if task.state in ('需要验证', '失败'):
                try:
                    if source := cobalt_link(task.source):
                        return source
                except ValueError:
                    continue
        return None

    def open_fallback(self):
        if source := self.fallback_source():
            QApplication.clipboard().setText(source)
            if webbrowser.open('https://cobalt.tools/', new=2):
                self.set_status('链接已复制，可在 Cobalt 粘贴。')
            else:
                self.set_status('链接已复制，可在浏览器打开 cobalt.tools。')

    def inspect(self):
        if self.busy or self.inspecting:
            return
        selected = self.selected_ids
        links, _ = self.input_links()
        if len(links) > 1:
            self.set_status('查看音源时请只输入一个链接，或加入队列后选中一项。', problem=True)
            return
        raw = links[0] if links else (self.tasks[selected[0]].source if selected else '')
        if not raw:
            self.set_status('请先粘贴链接或选中一项。', problem=True)
            return
        try:
            url = self.normalize_link(raw)
        except ValueError as error:
            self.set_status(str(error), problem=True)
            return
        self.settings.hide()
        self.inspecting = True
        self.update_controls()
        self.set_status('正在读取音源规格…')

        def read_formats():
            try:
                with tempfile.TemporaryDirectory(prefix='media-formats-') as temporary:
                    result = inspect_source(url, Path(temporary), core.ffmpeg_path(), core.RESOURCE_DIR,
                                            allow_playlist=urlsplit(url).path == '/playlist')
                self.events.put(('formats', url, result))
            except Exception as error:
                self.events.put(('formats_error', url, readable_error(error)))

        threading.Thread(target=read_formats, daemon=True).start()

    def show_formats(self, url, data):
        dialog = QDialog(self)
        dialog.setWindowTitle('选择音源')
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.resize(640, 390)
        body = QVBoxLayout(dialog)
        title = label(data['title'], 'section')
        title.setWordWrap(True)
        body.addWidget(title)
        sources = table(('编码', '码率（kbps）', '采样率（Hz）', '平台规格'))
        sources.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        sources.setColumnWidth(0, 158)
        sources.setColumnWidth(1, 110)
        sources.setColumnWidth(2, 110)
        follow = QTreeWidgetItem(('跟随全局规格', '', '', ''))
        sources.addTopLevelItem(follow)
        sources.setCurrentItem(follow)
        for entry in reversed(data['formats']):
            format_id = str(entry.get('format_id') or '')
            item = QTreeWidgetItem((str(entry.get('acodec') or entry.get('ext') or '—'),
                                    str(entry.get('abr') or '—'), str(entry.get('asr') or '—'), format_id))
            item.setData(0, DATA_ROLE, format_id)
            sources.addTopLevelItem(item)
            if self.quality_overrides.get(url) == 'format:' + format_id:
                sources.setCurrentItem(item)
        body.addWidget(sources)

        def apply():
            if current := sources.currentItem():
                if format_id := current.data(0, DATA_ROLE):
                    self.quality_overrides[url] = 'format:' + format_id
                    self.set_status(f'此链接将使用音源 {format_id}。')
                else:
                    self.quality_overrides.pop(url, None)
                    self.set_status('此链接跟随全局音源规格。')
                dialog.accept()

        body.addWidget(button('应用', apply, role='primary'), alignment=ALIGN.AlignRight)
        sources.itemActivated.connect(lambda *_: apply())
        dialog.show()

    def start(self, *, selected_only=False):
        if self.busy:
            return
        if self.online and not selected_only and self.link.toPlainText().strip():
            if not self.queue_links():
                return
        if selected_only:
            ids = self.selected_ids
        elif self.online:
            ids = [i for i, task in self.tasks.items() if task.state in ('等待', '已停止')]
        else:
            ids = [i for i, task in self.tasks.items() if task.state in UNFINISHED]
        if not ids:
            prompt = '没有待处理的任务。' if self.tasks else '请粘贴一个链接。' if self.online else '请添加文件。'
            self.set_status(prompt, problem=True)
            return
        if not self.output.text().strip():
            self.update_controls()
            self.set_status('请选择保存目录。', problem=True)
            self.output.setFocus()
            return

        rate = self.rate.currentText()
        export_args = (Path(self.output.text()).expanduser(), self.format.currentText(),
                       int(self.bitrate.currentText()), 0 if rate == '与源一致' else int(rate),
                       int(self.depth.currentText()))
        media_kind = 'video' if self.video else 'audio'
        quality = (self.video_quality if self.video else self.audio_quality).currentData() if self.online else 'best'
        jobs = [(i, self.tasks[i].source) for i in ids]
        self.busy = True
        self.cancel.clear()
        self.stop.setEnabled(True)
        self.progress.setRange(0, len(jobs))
        self.progress.setValue(0)
        self.progress.show()
        self.update_controls()
        self.set_status(f'正在处理 {len(jobs)} 项…')
        threading.Thread(
            target=process_jobs, args=(jobs, export_args),
            kwargs=dict(online=self.online, media_kind=media_kind, quality=quality,
                        overrides=dict(self.quality_overrides), events=self.events, cancel=self.cancel),
            daemon=True,
        ).start()

    def request_stop(self):
        self.cancel.set()
        self.stop.setEnabled(False)
        self.set_status('正在停止，已完成的文件会保留。')

    def update_task(self, task_id, state, message):
        task = self.tasks[task_id]
        task.state = state
        task.message = message
        item = self.items[task_id]
        item.setText(0, task.name)
        item.setToolTip(0, task.name)
        item.setText(1, state)
        item.setForeground(1, QColor(STATUS_COLORS.get(state, MUTED)))
        item.setText(2, message.split('\n', 1)[0])
        item.setToolTip(2, message)

    def drain_events(self):
        while True:
            try:
                kind, task_id, value = self.events.get_nowait()
            except Empty:
                return
            if kind == 'done':
                self.busy = False
                self.progress.hide()
                self.update_controls()
                suffix = ' · 已停止' if self.cancel.is_set() else ''
                if self.fallback and self.fallback_source():
                    suffix += ' · 可尝试备用网页'
                self.set_status(f'完成 {value[0]} 项 · 有错误 {value[1]} 项' + suffix, problem=bool(value[1]))
            elif kind in ('formats', 'formats_error'):
                self.inspecting = False
                self.update_controls()
                if kind == 'formats' and not self.busy:
                    self.set_status('已读取平台提供的规格。')
                    self.show_formats(task_id, value)
                elif kind == 'formats_error' and not self.busy:
                    self.set_status(value.splitlines()[0], problem=True)
            elif task_id not in self.tasks:
                continue
            elif kind in ('working', 'progress', 'stopped'):
                if kind == 'working':
                    self.tasks[task_id].result = None
                    self.tree.scrollToItem(self.items[task_id])
                    self.set_status(f'正在处理第 {self.progress.value() + 1} 项，共 {self.progress.maximum()} 项')
                state = '已停止' if kind == 'stopped' else '处理中'
                self.update_task(task_id, state, value or '正在准备…')
            elif kind == 'result':
                state, summary = apply_result(self.tasks[task_id], value, online=self.online)
                self.update_task(task_id, state, summary)
                self.progress.setValue(self.progress.value() + 1)
            elif kind == 'error':
                state, message, detail = value
                self.tasks[task_id].result = {'warnings': [detail]}
                self.update_task(task_id, state, message)
                self.progress.setValue(self.progress.value() + 1)

    def show_detail(self, item, _column):
        if task := self.tasks.get(item.data(0, DATA_ROLE)):
            show_text(self, '任务详情', task_details(task))


def show_text(parent, title, message):
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.resize(665, 420)
    box = QVBoxLayout(dialog)
    box.setContentsMargins(16, 16, 16, 16)
    text = QPlainTextEdit(message)
    text.setReadOnly(True)
    box.addWidget(text)
    box.addWidget(button('关闭', dialog.accept), alignment=ALIGN.AlignRight)
    dialog.show()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(core.APP_NAME)
        area = QApplication.primaryScreen().availableGeometry()
        self.setMinimumSize(min(720, area.width() - 24), min(520, area.height() - 44))
        self.resize(min(1016, area.width() - 52), min(690, area.height() - 60))
        outer = QWidget()
        layout = QVBoxLayout(outer)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        nav = QFrame()
        nav.setObjectName('navigation')
        middle = QGridLayout(nav)
        middle.setContentsMargins(28, 12, 28, 12)
        middle.setColumnStretch(0, 1)
        middle.setColumnStretch(2, 1)
        brand = QWidget()
        lockup = QHBoxLayout(brand)
        lockup.setContentsMargins(0, 0, 0, 0)
        brand_icon = QLabel()
        brand_icon.setPixmap(icon('brand', size=30).pixmap(QSize(30, 30), self.devicePixelRatioF()))
        lockup.addWidget(brand_icon)
        lockup.addWidget(label(core.APP_NAME, 'brand'))
        middle.addWidget(brand, 0, 0, ALIGN.AlignLeft)

        switch = QFrame()
        switch.setObjectName('switch')
        tabs = QHBoxLayout(switch)
        tabs.setContentsMargins(4, 4, 4, 4)
        tabs.setSpacing(4)
        group = QButtonGroup(self)
        self.tabs = {}
        for key, title in (('links', '链接提取'), ('local', '本地转换')):
            control = button(title, lambda _checked, k=key: self.open_page(k), role='tab')
            control.setObjectName(f'{key}Tab')
            control.setCheckable(True)
            group.addButton(control)
            tabs.addWidget(control)
            self.tabs[key] = control
        middle.addWidget(switch, 0, 1, ALIGN.AlignCenter)
        middle.addWidget(button('开源许可', self.show_licenses, role='quiet'), 0, 2, ALIGN.AlignRight)
        layout.addWidget(nav)

        self.stack = QStackedWidget()
        self.views = {'links': Workspace(self.stack, online=True), 'local': Workspace(self.stack, online=False)}
        for view in self.views.values():
            self.stack.addWidget(view)
        layout.addWidget(self.stack, 1)
        self.setCentralWidget(outer)
        self.open_page('links')
        QShortcut(QKeySequence('Ctrl+1'), self, activated=lambda: self.open_page('links'))
        QShortcut(QKeySequence('Ctrl+2'), self, activated=lambda: self.open_page('local'))
        QShortcut(QKeySequence.StandardKey.Open, self, activated=self.open_local_picker)

    def open_page(self, key):
        current = self.stack.currentWidget()
        target = self.views[key]
        if current is not None and current is not target:
            current.settings.hide()
        self.stack.setCurrentWidget(target)
        self.tabs[key].setChecked(True)
        if target.online and not target.busy:
            target.link.setFocus()

    def open_local_picker(self):
        self.open_page('local')
        view = self.views['local']
        if not view.busy:
            view.choose_files()

    def show_licenses(self):
        paths = (core.RESOURCE_DIR / 'THIRD_PARTY_NOTICES.txt', core.RESOURCE_DIR / 'LICENSE',
                 *sorted((core.RESOURCE_DIR / 'licenses').glob('*.txt')))
        message = '\n\n'.join(
            path.name + '\n\n' + path.read_text(encoding='utf-8', errors='replace')
            for path in paths if path.is_file()
        )
        show_text(self, '开源许可', message)

    def closeEvent(self, event):
        if any(view.busy for view in self.views.values()):
            QMessageBox.information(self, '任务进行中', '请先停止任务，等待当前处理结束。')
            event.ignore()
        else:
            event.accept()


def run():
    app = QApplication([])
    app.setApplicationName(core.APP_NAME)
    app.setApplicationDisplayName(core.APP_NAME)
    app.setApplicationVersion(core.APP_VERSION)
    configure(app)
    window = MainWindow()
    window.show()
    app.exec()
