#!/usr/bin/env python3
"""Windows desktop client for the local VoiceLab neural audio service.

All model and device work uses the same API as the native macOS application.
Run with the project virtual environment after scripts/setup-windows.ps1.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import urllib.error
import urllib.request

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPainter, QPen
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDoubleSpinBox, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMainWindow, QMessageBox, QProgressBar, QPushButton, QScrollArea,
    QSizePolicy, QSpinBox, QStackedWidget, QVBoxLayout, QWidget,
)

ROOT = Path(os.environ.get('VOICELAB_ROOT', Path(__file__).resolve().parents[1])).resolve()
AUDIO_FILTER = '音频文件 (*.wav *.flac *.mp3 *.m4a *.ogg *.aiff *.aif);;所有文件 (*)'
PARAMETERS = (
    ('steps', '扩散步数', 4, 30, 1, 6, 0, '步数越高，计算量越大'),
    ('cfg', '声线引导', 0, 1, .05, .7, 2, '控制模型的条件引导强度'),
    ('block_ms', '音频分块', 160, 1200, 20, 400, 0, '较大分块更稳定，也增加等待时间'),
    ('crossfade_ms', '衔接长度', 20, 100, 20, 40, 0, '平滑相邻语音片段'),
    ('context_ms', '语音上下文', 500, 4000, 20, 500, 0, '为转换保留前文信息'),
    ('gate_db', '静音门限', -80, -10, 1, -50, 0, '低于门限的持续输入将静音'),
    ('gain_db', '输出增益', -24, 12, 1, 0, 0, '调整转换后的音量'),
)

STYLE = '''
QWidget { color: #edecf4; font-family: "Microsoft YaHei UI", "PingFang SC", sans-serif;
          font-size: 13px; background: #121318; }
QMainWindow { background: #121318; }
QLabel { background: transparent; }
QLabel[role="muted"] { color: #9294a6; }
QLabel[role="heading"] { font-size: 29px; font-weight: 700; }
QLabel[role="section"] { font-size: 17px; font-weight: 600; }
QLabel[role="eyebrow"] { color: #a6a1cd; font-size: 10px; letter-spacing: 3px; }
QLabel[role="pill"] { background: #29233c; color: #c9b6fc; border-radius: 10px; padding: 5px 10px; }
QFrame[role="sidebar"] { background: #191a21; border-right: 1px solid #292a35; }
QFrame[role="card"] { background: #1c1d25; border: 1px solid #30313d; border-radius: 16px; }
QPushButton { background: #2c2d3a; border: 1px solid #3d3e4e; padding: 9px 14px;
              border-radius: 8px; font-weight: 500; }
QPushButton:hover { background: #383848; border-color: #6c608f; }
QPushButton:pressed { background: #24222f; }
QPushButton:disabled { color: #656575; background: #24252e; border-color: #30313a; }
QPushButton[role="primary"] { background: #b7f57c; color: #172214; border: 0; font-weight: 700; }
QPushButton[role="primary"]:hover { background: #c8ff92; }
QPushButton[role="primary"]:disabled { background: #3b4833; color: #7a8a6d; }
QPushButton[role="accent"] { background: #9d80dc; color: #15101e; border: 0; font-weight: 600; }
QPushButton[role="accent"]:disabled { background: #3e354e; color: #7c718e; }
QPushButton[role="danger"] { background: #5e2d37; color: #ffdbe0; border: 1px solid #894351; }
QPushButton[role="nav"] { text-align: left; padding: 12px 16px; border: 0; background: transparent; color: #9394a8; }
QPushButton[role="nav"]:checked { background: #302a42; color: #dbcafb; }
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox { min-height: 25px; background: #15161d;
    border: 1px solid #3b3b4a; border-radius: 7px; padding: 5px 9px; selection-background-color: #665086; }
QComboBox:hover, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color: #a688da; }
QComboBox QAbstractItemView { background: #252631; selection-background-color: #4b3a66; }
QComboBox::drop-down { border: 0; width: 23px; }
QProgressBar { border: 0; border-radius: 3px; background: #30313d; height: 6px; text-align: center; }
QProgressBar::chunk { background: #b7f57c; border-radius: 3px; }
QListWidget { background: transparent; border: 0; outline: 0; }
QListWidget::item { background: #24252f; border: 1px solid #363744; border-radius: 10px; padding: 18px; margin: 5px 0; }
QListWidget::item:selected { background: #342b46; border-color: #9e80d0; }
QScrollArea { border: 0; }
QScrollBar:vertical { width: 8px; background: transparent; }
QScrollBar::handle:vertical { background: #42424f; border-radius: 4px; min-height: 30px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QMessageBox { background: #1c1d25; }
'''


def label(text='', role=None, wrap=False):
    widget = QLabel(text)
    if role:
        widget.setProperty('role', role)
    widget.setWordWrap(wrap)
    return widget


def button(text, callback, role=None):
    widget = QPushButton(text)
    if role:
        widget.setProperty('role', role)
    widget.clicked.connect(callback)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    return widget


def card(title=None, subtitle=None):
    frame = QFrame()
    frame.setProperty('role', 'card')
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(23, 21, 23, 23)
    layout.setSpacing(14)
    if title:
        layout.addWidget(label(title, 'section'))
    if subtitle:
        layout.addWidget(label(subtitle, 'muted', True))
    return frame, layout


class Mark(QWidget):
    """A static brand mark; the actual audio levels appear in separate meters."""
    def __init__(self):
        super().__init__()
        self.setFixedSize(40, 42)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor('#b7f57c'), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        for x, height in zip((7, 15, 23, 31), (12, 28, 35, 20)):
            painter.drawLine(x, (42 - height) // 2, x, (42 + height) // 2)


class Bridge(QObject):
    finished = Signal(object, object)
    failed = Signal(object, str)

    @Slot(object, object)
    def deliver_success(self, callback, result):
        callback(result)

    @Slot(object, str)
    def deliver_failure(self, callback, error):
        callback(error)


class Client:
    def __init__(self, token, port):
        self.token, self.port = token, port
        self.executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix='VoiceLab-API')
        self.bridge = Bridge()
        self.bridge.finished.connect(self.bridge.deliver_success)
        self.bridge.failed.connect(self.bridge.deliver_failure)

    def request(self, method, path, payload=None, timeout=60):
        body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode()
        request = urllib.request.Request(f'http://127.0.0.1:{self.port}{path}', data=body, method=method,
                                         headers={'X-VoiceLab-Token': self.token, 'Content-Type': 'application/json'})
        try:
            # Ignore system HTTP proxies: local recordings only reach loopback.
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(request, timeout=timeout) as response:
                result = json.load(response)
        except urllib.error.HTTPError as error:
            try:
                message = json.load(error).get('error', str(error))
            except Exception:
                message = str(error)
            raise RuntimeError(message) from error
        except urllib.error.URLError as error:
            raise RuntimeError('本地服务尚未连接，请稍候；持续失败时请查看运行日志。') from error
        if result.get('ok') is False:
            raise RuntimeError(result.get('error', '操作失败'))
        return result

    def submit(self, method, path, payload, callback, failed, timeout=60):
        def work():
            try:
                self.bridge.finished.emit(callback, self.request(method, path, payload, timeout))
            except Exception as error:
                self.bridge.failed.emit(failed, str(error))
        self.executor.submit(work)


class VoiceLab(QMainWindow):
    def __init__(self, start_backend=True):
        super().__init__()
        self.setWindowTitle('声线工坊 · VoiceLab')
        self.resize(1180, 850)
        self.setMinimumSize(980, 740)
        self.state = {'runtime': {}, 'engine': {}, 'voices': [], 'presets': [], 'devices': []}
        self.selected_voice = self.selected_preset = ''
        self.input_device = self.output_device = self.monitor_device = self.audition_device = -1
        self.record_purpose = None
        self.starting_mode = None
        self.audio_start_pending = False
        self.audio_start_mode = None
        self.stopping_audio = False
        self.audio_action_sequence = 0
        self.session_block_ms = None
        self.dirty = True
        self.busy = self.polling = self.connected = self.closing = self.updating = False
        self.shutdown_done = False
        self.failed_polls = 0
        self.backend = self.backend_log = None
        self.last_preview = ''
        self.token = os.environ.get('VOICELAB_TOKEN') or secrets.token_urlsafe(32)
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            self.port = probe.getsockname()[1]
        self.client = Client(self.token, self.port)
        self.audio = QAudioOutput(self)
        self.audio.setVolume(.75)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio)
        self.player.playbackStateChanged.connect(self._playback_changed)
        self.player.errorOccurred.connect(lambda error, message: self._show_error('试听播放失败：' + message))
        self._build()
        if start_backend:
            self._launch_backend()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        if start_backend:
            self.timer.start(900)
            QTimer.singleShot(200, self._poll)
        self._render()

    def _launch_backend(self):
        try:
            logs = ROOT / '.runtime' / 'logs'
            logs.mkdir(parents=True, exist_ok=True)
            self.backend_log = (logs / 'windows-backend.log').open('a', encoding='utf-8')
            environment = os.environ.copy()
            environment.update(VOICELAB_ROOT=str(ROOT), PYTHONUNBUFFERED='1',
                               PYTHONPYCACHEPREFIX=str(ROOT / '.runtime' / 'pycache'), PYTHONUTF8='1')
            options = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {}
            self.backend = subprocess.Popen([sys.executable, str(ROOT / 'backend' / 'server.py'),
                                             '--port', str(self.port), '--token', self.token],
                                            cwd=str(ROOT), env=environment, stdout=self.backend_log,
                                            stderr=self.backend_log, **options)
        except Exception as error:
            self._show_error('无法启动本地服务：' + str(error))

    def _build(self):
        outer = QWidget()
        self.setCentralWidget(outer)
        row = QHBoxLayout(outer)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        sidebar = QFrame()
        sidebar.setProperty('role', 'sidebar')
        sidebar.setFixedWidth(208)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(20, 29, 20, 22)
        side.setSpacing(12)
        brand = QHBoxLayout()
        brand.addWidget(Mark())
        brand_text = QVBoxLayout()
        brand_text.setSpacing(3)
        brand_text.addWidget(label('声线工坊', 'section'))
        brand_text.addWidget(label('V O I C E L A B', 'eyebrow'))
        brand.addLayout(brand_text)
        side.addLayout(brand)
        side.addSpacing(30)
        self.nav = []
        for index, title in enumerate(('01   调试台', '02   声线库', '03   音频路由')):
            nav = button(title, lambda checked=False, i=index: self._page(i), 'nav')
            nav.setCheckable(True)
            side.addWidget(nav)
            self.nav.append(nav)
        side.addStretch()
        self.side_status = label('正在连接本地服务', 'muted', True)
        side.addWidget(label('ON YOUR DEVICE', 'eyebrow'))
        side.addWidget(self.side_status)
        side.addWidget(button('查看运行日志', self._open_logs))
        row.addWidget(sidebar)
        main = QVBoxLayout()
        main.setContentsMargins(30, 26, 30, 22)
        main.setSpacing(16)
        top = QHBoxLayout()
        self.page_title = label('调试台', 'heading')
        top.addWidget(self.page_title)
        top.addStretch()
        self.status_badge = label('连接中', 'pill')
        top.addWidget(self.status_badge)
        main.addLayout(top)
        self.notice = label('已内置男声、女孩童声和女声。选择预设并加载声线后，即可录音试听。', 'muted', True)
        main.addWidget(self.notice)
        self.stack = QStackedWidget()
        main.addWidget(self.stack, 1)
        self.stack.addWidget(self._console())
        self.stack.addWidget(self._library())
        self.stack.addWidget(self._routing())
        self._build_footer(main)
        row.addLayout(main, 1)
        self._page(0)

    def _scroll(self, widget):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(widget)
        return scroll

    def _console(self):
        page = QWidget()
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(16)
        reference, box = card('目标声线', '选择内置声线，或导入、录制自己的参考人声。模型以它的音色转换你说的话。')
        box.addWidget(label('REFERENCE VOICE', 'eyebrow'))
        self.voice_combo = QComboBox()
        self.voice_combo.currentIndexChanged.connect(self._voice_selected)
        box.addWidget(self.voice_combo)
        actions = QHBoxLayout()
        self.import_button = button('导入音频', self._import_reference)
        self.record_ref_button = button('录制参考声线', lambda: self._record('reference'))
        actions.addWidget(self.import_button)
        actions.addWidget(self.record_ref_button)
        box.addLayout(actions)
        box.addWidget(label('参考录音建议 3–10 秒，最多录制 30 秒；尽量避免音乐与多人说话。', 'muted', True))
        self.load_button = button('加载这条声线', self._load_voice, 'accent')
        box.addWidget(self.load_button)
        self.model_description = label('Seed-VC · 神经网络语音转换\n首次加载会下载模型权重。', 'muted', True)
        box.addWidget(self.model_description)
        audition, box = card('先听听效果', '在下方选择试听耳机并点“实时耳机试听”，即可边说边听。也可录一段自己的话，或导入原始语音试听。')
        box.addWidget(label('实际麦克风（连续试听与录音共用）', 'muted'))
        self.console_input = self._device_combo('input')
        box.addWidget(self.console_input)
        self.record_audition_button = button('录制我的声音', lambda: self._record('audition'))
        box.addWidget(self.record_audition_button)
        self.file_audition_button = button('导入语音并转换试听', self._file_audition)
        box.addWidget(self.file_audition_button)
        self.play_button = button('播放上一次试听', self._toggle_playback)
        box.addWidget(self.play_button)
        self.recording_label = label('尚未生成试听', 'muted', True)
        box.addWidget(self.recording_label)
        tuning, box = card('声线调试', '修改参数后保存预设，即可随时切换回来。')
        self.preset_combo = QComboBox()
        self.preset_combo.currentIndexChanged.connect(self._preset_selected)
        box.addWidget(self.preset_combo)
        self.preset_name = QLineEdit('我的声线')
        self.preset_name.setPlaceholderText('给这组参数起个名字')
        self.preset_name.textChanged.connect(self._mark_dirty)
        box.addWidget(self.preset_name)
        params = QGridLayout()
        params.setHorizontalSpacing(18)
        params.setVerticalSpacing(13)
        self.controls = {}
        for index, (key, title, minimum, maximum, step, default, decimals, hint) in enumerate(PARAMETERS):
            field = QDoubleSpinBox() if decimals else QSpinBox()
            field.setRange(minimum, maximum)
            field.setSingleStep(step)
            if decimals:
                field.setDecimals(decimals)
            field.setValue(default)
            if key.endswith('_ms'):
                field.setSuffix(' ms')
            elif key.endswith('_db'):
                field.setSuffix(' dB')
            field.setToolTip(hint)
            field.valueChanged.connect(self._mark_dirty)
            self.controls[key] = field
            params.addWidget(label(title, 'muted'), index, 0)
            params.addWidget(field, index, 1)
        box.addLayout(params)
        self.live_parameters_button = button('使用连续试听参数（30步 / CFG 1）', self._apply_live_parameters)
        self.live_parameters_button.setToolTip('填入 30 步、CFG 1、1000 ms 分块、1000 ms 上下文、100 ms 衔接与 −60 dB 门限；保留当前输出增益。')
        box.addWidget(self.live_parameters_button)
        save = QHBoxLayout()
        self.save_button = button('保存预设', self._save_clicked, 'accent')
        self.save_as_button = button('另存为', lambda: self._save_clicked(new=True))
        save.addWidget(self.save_button)
        save.addWidget(self.save_as_button)
        box.addLayout(save)
        self.delete_preset_button = button('删除所选预设', self._delete_preset)
        box.addWidget(self.delete_preset_button)
        box.addStretch()
        grid.addWidget(reference, 0, 0)
        grid.addWidget(audition, 1, 0)
        grid.addWidget(tuning, 0, 1, 2, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        return self._scroll(page)

    def _library(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        frame, box = card('你的声线库', '每条声线保留参考音频，预设保存对应的转换参数。所有录音保存在本机。')
        actions = QHBoxLayout()
        self.library_import_button = button('导入参考音频', self._import_reference)
        actions.addWidget(self.library_import_button)
        actions.addWidget(button('去录制参考声线', lambda: self._page(0)))
        actions.addStretch()
        box.addLayout(actions)
        self.voices_list = QListWidget()
        self.voices_list.itemClicked.connect(self._library_selected)
        self.voices_list.itemDoubleClicked.connect(lambda item: self._load_voice())
        box.addWidget(self.voices_list, 1)
        self.empty_library = label('声线库为空，可导入或录制目标声线。首次启动会加入随包提供的男声、女孩童声和女声。', 'muted', True)
        box.addWidget(self.empty_library)
        bottom = QHBoxLayout()
        self.library_load_button = button('载入所选声线', self._load_voice, 'accent')
        bottom.addWidget(self.library_load_button)
        self.delete_voice_button = button('删除所选声线', self._delete_voice)
        bottom.addWidget(self.delete_voice_button)
        bottom.addStretch()
        box.addLayout(bottom)
        layout.addWidget(frame)
        return page

    def _device_combo(self, kind):
        combo = QComboBox()
        combo.setMinimumWidth(160)
        combo.currentIndexChanged.connect(lambda index, c=combo, k=kind: self._device_selected(k, c.currentData()))
        combo.setProperty('device_kind', kind)
        return combo

    def _routing(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        frame, box = card('把声线送进聊天软件', '实际麦克风 → Seed-VC → CABLE Input → CABLE Output → 聊天软件麦克风')
        for title, kind in [('01   实际麦克风（你的实体设备）', 'input'), ('02   变声输出（发给聊天软件）', 'output'), ('03   耳机监听（可选）', 'monitor')]:
            box.addWidget(label(title, 'muted'))
            combo = self._device_combo(kind)
            setattr(self, 'route_' + kind, combo)
            box.addWidget(combo)
            if kind == 'output':
                box.addWidget(label('这里选 CABLE Input；在聊天软件的“麦克风 / 输入设备”中选 CABLE Output。', 'muted', True))
        box.addWidget(label('聊天软件的“扬声器 / 输出设备”选择耳机或正常音箱。监听建议使用耳机，避免声音再次进入实体麦克风。', 'muted', True))
        self.refresh_button = button('刷新音频设备', self._refresh_devices)
        box.addWidget(self.refresh_button)
        layout.addWidget(frame)
        frame, box = card('Windows 也需要虚拟麦克风')
        self.routing_help = label('', 'muted', True)
        box.addWidget(self.routing_help)
        self.driver_button = button('打开 VB-CABLE 官方下载页', lambda: QDesktopServices.openUrl(QUrl('https://vb-audio.com/Cable/')))
        box.addWidget(self.driver_button)
        box.addWidget(label('首次安装驱动需要管理员确认，完成后按提示重启，再刷新设备。如果聊天软件只能跟随系统默认输入，请在 Windows 声音设置中把输入设备设为 CABLE Output。', 'muted', True))
        layout.addWidget(frame)
        layout.addStretch()
        return self._scroll(page)

    def _build_footer(self, layout):
        frame, box = card()
        output_row = QHBoxLayout()
        output_title = label('变声输出（发给聊天软件）', 'muted')
        output_title.setMinimumWidth(185)
        output_row.addWidget(output_title)
        self.console_output = self._device_combo('output')
        output_row.addWidget(self.console_output, 1)
        self.start_button = button('开启通话变声', self._start_or_stop, 'primary')
        self.start_button.setMinimumSize(180, 40)
        output_row.addWidget(self.start_button)
        box.addLayout(output_row)
        audition_row = QHBoxLayout()
        audition_title = label('试听耳机（实体输出）', 'muted')
        audition_title.setMinimumWidth(185)
        audition_row.addWidget(audition_title)
        self.audition_output = self._device_combo('audition')
        audition_row.addWidget(self.audition_output, 1)
        self.console_refresh_button = button('刷新设备', self._refresh_devices)
        audition_row.addWidget(self.console_refresh_button)
        self.monitor_button = button('实时耳机试听', self._start_or_stop_monitor, 'accent')
        self.monitor_button.setMinimumSize(180, 40)
        audition_row.addWidget(self.monitor_button)
        box.addLayout(audition_row)
        box.addWidget(label('连续试听直接输出到实体耳机，无需虚拟驱动。请佩戴耳机，避免扬声器回声。\n通话：本程序输出选 CABLE Input → 聊天软件的麦克风选 CABLE Output。', 'muted', True))
        meters = QHBoxLayout()
        self.meters = {}
        for key, title in [('input_level', '麦克风'), ('output_level', '转换输出')]:
            column = QVBoxLayout()
            heading = QHBoxLayout()
            heading.addWidget(label(title, 'muted'))
            value = label('−∞ dB', 'muted')
            heading.addStretch()
            heading.addWidget(value)
            meter = QProgressBar()
            meter.setRange(0, 100)
            meter.setTextVisible(False)
            meter.setFixedHeight(6)
            column.addLayout(heading)
            column.addWidget(meter)
            self.meters[key] = (meter, value)
            meters.addLayout(column, 1)
        meters.setSpacing(25)
        box.addLayout(meters)
        bottom = QHBoxLayout()
        status = QVBoxLayout()
        self.engine_message = label('正在连接本地服务…', None, True)
        self.engine_message.setMaximumWidth(650)
        self.latency_label = label('等待真实推理测量', 'muted')
        self.latency_label.setWordWrap(True)
        self.performance_warning = label('', None, True)
        self.performance_warning.setStyleSheet('color: #edbb76;')
        status.addWidget(self.engine_message)
        status.addWidget(self.latency_label)
        status.addWidget(self.performance_warning)
        bottom.addLayout(status, 1)
        bottom.addWidget(button('音频路由设置', lambda: self._page(2)))
        box.addLayout(bottom)
        layout.addWidget(frame)

    def _page(self, index):
        self.stack.setCurrentIndex(index)
        self.page_title.setText(('调试台', '声线库', '音频路由')[index])
        for i, nav in enumerate(self.nav):
            nav.setChecked(i == index)

    def _poll(self):
        if self.polling or self.closing:
            return
        self.polling = True
        def success(result):
            self.polling = False
            self.connected = True
            self.failed_polls = 0
            self.state = result
            self._reconcile()
            self._render()
        def failure(error):
            self.polling = False
            self.failed_polls += 1
            if self.failed_polls >= 3:
                self.connected = False
                self.notice.setText(error)
            self._render()
        self.client.submit('GET', '/api/state', None, success, failure, timeout=5)

    def _action(self, path, payload=None, callback=None, timeout=60, method='POST', error_callback=None, quiet_error=False):
        if self.busy or self.closing:
            return
        self.busy = True
        self._render()
        def success(result):
            self.busy = False
            if callback:
                callback(result)
            self._poll()
            self._render()
        def failed(error):
            self.busy = False
            if error_callback:
                error_callback(error)
            if quiet_error:
                self.notice.setText(error)
            else:
                self._show_error(error)
            self._poll()
            self._render()
        self.client.submit(method, path, payload or {}, success, failed, timeout)

    @staticmethod
    def _fill_combo(combo, items, selected):
        current = [(combo.itemText(i), combo.itemData(i)) for i in range(combo.count())]
        if current != items:
            combo.blockSignals(True)
            combo.clear()
            for name, value in items:
                combo.addItem(name, value)
            combo.blockSignals(False)
        combo.blockSignals(True)
        combo.setCurrentIndex(max(0, combo.findData(selected)))
        combo.blockSignals(False)

    def _reconcile(self):
        self.updating = True
        voices, presets = self.state.get('voices', []), self.state.get('presets', [])
        if self.selected_voice not in {v['id'] for v in voices}:
            self.selected_voice = voices[0]['id'] if voices else ''
        if self.selected_preset not in {p['id'] for p in presets}:
            self.selected_preset = ''
        self._fill_combo(self.voice_combo, [(v['name'], v['id']) for v in voices] or [('先导入或录制目标声线', '')], self.selected_voice)
        self._fill_combo(self.preset_combo, [('新建预设', '')] + [(p['name'], p['id']) for p in presets], self.selected_preset)
        library_rows = [(self.voices_list.item(i).data(Qt.ItemDataRole.UserRole), self.voices_list.item(i).text())
                        for i in range(self.voices_list.count())]
        expected_rows = [(voice['id'], f"{voice['name']}\n参考声线  ·  {sum(p['voice_id'] == voice['id'] for p in presets)} 个预设")
                         for voice in voices]
        if library_rows != expected_rows:
            self.voices_list.clear()
            for voice_id, description in expected_rows:
                item = QListWidgetItem(description)
                item.setData(Qt.ItemDataRole.UserRole, voice_id)
                self.voices_list.addItem(item)
        for i in range(self.voices_list.count()):
            self.voices_list.item(i).setSelected(self.voices_list.item(i).data(Qt.ItemDataRole.UserRole) == self.selected_voice)
        self.empty_library.setVisible(not voices)
        groups = {
            'input': [d for d in self.state.get('devices', []) if d['input_channels'] > 0 and not d['is_virtual']],
            'output': [d for d in self.state.get('devices', []) if d['output_channels'] > 0 and d['is_virtual']],
            'monitor': [d for d in self.state.get('devices', []) if d['output_channels'] > 0 and not d['is_virtual']],
            'audition': [d for d in self.state.get('devices', []) if d['output_channels'] > 0 and not d['is_virtual']],
        }
        for kind, group in groups.items():
            selected = getattr(self, kind + '_device')
            if selected not in [d['id'] for d in group]:
                if group and kind == 'audition':
                    headphones = next((d for d in group if any(word in d['name'].lower() for word in ('headphone', 'headset', '耳机', 'airpods', 'earbud', 'beats'))), group[0])
                    selected = headphones['id']
                else:
                    selected = group[0]['id'] if group and kind != 'monitor' else -1
                setattr(self, kind + '_device', selected)
            items = [(d['name'], d['id']) for d in group]
            if kind == 'monitor':
                items.insert(0, ('不监听', -1))
            elif not items:
                missing = {'output': '未检测到虚拟输出，请先安装 VB-CABLE', 'input': '未检测到麦克风', 'audition': '未检测到耳机或实体输出'}
                items = [(missing[kind], -1)]
            for combo in self.findChildren(QComboBox):
                if combo.property('device_kind') == kind:
                    self._fill_combo(combo, items, selected)
        self.updating = False

    def _render(self):
        engine, runtime = self.state.get('engine', {}), self.state.get('runtime', {})
        phase = engine.get('phase', 'idle')
        recording = bool(engine.get('recording') or self.record_purpose)
        record_purpose = self.record_purpose or ('reference' if engine.get('recording') else None)
        running = phase == 'running'
        processing = phase in ('loading', 'previewing') or engine.get('previewing', False)
        available = self.connected and runtime.get('ready', False) and not self.busy
        stable = available and not running and not processing and not recording and not self.starting_mode and not self.audio_start_pending and not self.stopping_audio
        loaded = phase == 'ready' and engine.get('voice_id') == self.selected_voice and bool(self.selected_voice)
        phase_text = {'idle': '等待声线', 'loading': '加载模型', 'ready': '声线就绪', 'running': '实时变声中',
                      'previewing': '生成试听', 'error': '需要处理'}
        running_mode = engine.get('mode', 'chat')
        phase_text['running'] = '连续耳机试听中' if running_mode == 'monitor' else '实时通话变声中'
        self.status_badge.setText('正在停止' if self.stopping_audio else '正在开启试听' if self.starting_mode == 'monitor' else '正在开启变声' if self.starting_mode else '正在录音' if recording else phase_text.get(phase, '就绪') if self.connected else '连接中')
        self.side_status.setText(('本地环境已就绪' if runtime.get('ready') else '请先运行 Windows 安装脚本') +
                                 '\n' + str(engine.get('device', '模型尚未加载')))
        self.engine_message.setText('正在停止输出，等待当前推理结束…' if self.stopping_audio else engine.get('message', '正在连接本地服务…'))
        latency = float(engine.get('latency_ms') or 0)
        inference = engine.get('speech_inference_ms')
        queue_age = engine.get('input_buffer_ms')
        block_ms = float(engine.get('block_ms') or float(engine.get('block_time') or 0) * 1000 or self.session_block_ms or self.controls['block_ms'].value())
        overloads = int(engine.get('slow_blocks') or 0)
        input_drops = int(engine.get('dropped_input_blocks') or 0)
        output_drops = int(engine.get('dropped_output_blocks') or 0)
        measurements = []
        if latency:
            measurements.append(f'估算总延迟 {latency:.0f} ms')
        if inference:
            measurements.append(f'语音块处理 {float(inference):.0f} ms')
        if queue_age is not None:
            measurements.append(f'排队 {float(queue_age):.0f} ms')
        if running:
            measurements.append(f'分块 {block_ms:.0f} ms')
        self.latency_label.setText(('上次：' if measurements and not running else '') + ' · '.join(measurements) if measurements else '等待真实推理测量；总延迟为估算值')
        warning = ''
        if running and inference is not None and float(inference) > block_ms:
            warning = f'语音处理 {float(inference):.0f} ms 超过 {block_ms:.0f} ms 分块，缓冲正在吸收处理波动。'
        if running and overloads:
            warning += ('\n' if warning else '') + f'处理超时 {overloads} 次；输入丢弃 {input_drops} 块，输出丢弃 {output_drops} 块。'
        self.performance_warning.setText(warning)
        self.performance_warning.setVisible(bool(warning))
        for key, (meter, value) in self.meters.items():
            level = max(0., min(1., float(engine.get(key) or 0)))
            db = 20 * math.log10(max(level, .001))
            meter.setValue(round((db + 60) / 60 * 100))
            value.setText(f'{db:.0f} dB' if level > .001 else '−∞ dB')
        self.load_button.setEnabled(stable and bool(self.selected_voice))
        self.library_load_button.setEnabled(stable and bool(self.selected_voice))
        self.import_button.setEnabled(not self.busy and not running and not processing and not recording)
        self.library_import_button.setEnabled(self.import_button.isEnabled())
        self.voice_combo.setEnabled(stable or not runtime.get('ready'))
        self.preset_combo.setEnabled(stable)
        self.save_button.setEnabled(stable and bool(self.selected_voice))
        self.save_as_button.setEnabled(stable and bool(self.selected_voice))
        self.delete_preset_button.setEnabled(stable and bool(self.selected_preset))
        self.delete_voice_button.setEnabled(stable and bool(self.selected_voice))
        self.live_parameters_button.setEnabled(stable)
        for control in self.controls.values():
            control.setEnabled(stable)
        self.preset_name.setEnabled(stable)
        self.refresh_button.setEnabled(available and not recording and not processing)
        self.console_refresh_button.setEnabled(available and not recording and not processing and not self.starting_mode and not self.stopping_audio)
        self.record_ref_button.setEnabled((stable and self.input_device >= 0) or (record_purpose == 'reference' and not self.busy))
        self.record_audition_button.setEnabled((stable and loaded and self.input_device >= 0) or (record_purpose == 'audition' and not self.busy))
        self.record_ref_button.setText('停止并保存参考声线' if record_purpose == 'reference' else '录制参考声线')
        self.record_audition_button.setText('停止并转换试听' if record_purpose == 'audition' else '录制我的声音')
        self.file_audition_button.setEnabled(stable and loaded)
        self.play_button.setEnabled(bool(self.last_preview) and not recording)
        if recording:
            seconds = float(engine.get('recording_seconds') or 0)
            self.recording_label.setText(f'已录制 {seconds:.1f} 秒 / 30 秒。点击停止保存。')
        can_stop = (running or bool(self.starting_mode) or self.audio_start_pending) and not self.stopping_audio and not self.closing
        if self.stopping_audio:
            self.start_button.setText('正在停止…')
        elif self.starting_mode or self.audio_start_pending:
            self.start_button.setText('取消开启试听' if (self.starting_mode or self.audio_start_mode) == 'monitor' else '取消开启变声')
        elif running:
            self.start_button.setText('停止耳机试听' if running_mode == 'monitor' else '停止通话变声')
        else:
            self.start_button.setText('开启通话变声')
        self.start_button.setEnabled(can_stop or (stable and loaded and self.input_device >= 0 and self.output_device >= 0))
        monitor_running = running and running_mode == 'monitor'
        monitor_starting = self.starting_mode == 'monitor' or (self.audio_start_pending and self.audio_start_mode == 'monitor')
        self.monitor_button.setText('正在停止…' if self.stopping_audio and (monitor_running or monitor_starting) else '取消开启试听' if monitor_starting else '停止耳机试听' if monitor_running else '实时耳机试听')
        self.monitor_button.setEnabled((can_stop and (monitor_running or monitor_starting)) or (stable and loaded and self.input_device >= 0 and self.audition_device >= 0))
        for combo in self.findChildren(QComboBox):
            if combo.property('device_kind'):
                combo.setEnabled(stable)
        self.routing_help.setText('Windows 和 Mac 一样，需要把转换后的声音送到虚拟音频设备。\n\n'
                                  '声线工坊：实际麦克风选你的实体设备，变声输出选 CABLE Input。\n'
                                  '聊天软件：麦克风 / 输入设备选 CABLE Output，扬声器 / 输出设备选耳机或音箱。\n\n'
                                  'Input 和 Output 是 VB-CABLE 两端的名称：声音从 Input 送入，从 Output 提供给聊天软件。'
                                  '未检测到虚拟输出时，请从 VB-CABLE 官方页面安装驱动。')
        self.driver_button.setVisible(self.output_device < 0)

    def _mark_dirty(self, *args):
        if not self.updating:
            self.dirty = True

    def _voice_selected(self, index):
        if self.updating:
            return
        self.selected_voice = self.voice_combo.currentData() or ''
        self.selected_preset = ''
        self.dirty = True
        self._reconcile()
        self._render()

    def _preset_selected(self, index):
        if self.updating:
            return
        selected = self.preset_combo.currentData() or ''
        self.selected_preset = selected
        preset = next((p for p in self.state.get('presets', []) if p['id'] == selected), None)
        if preset:
            self.updating = True
            self.selected_voice = preset['voice_id']
            self.preset_name.setText(preset['name'])
            for key, control in self.controls.items():
                control.setValue(preset[key])
            self.updating = False
            self.dirty = False
            self._reconcile()
        else:
            self.dirty = True
        self._render()

    def _library_selected(self, item):
        self.selected_voice = item.data(Qt.ItemDataRole.UserRole)
        self.selected_preset = ''
        self.dirty = True
        self._reconcile()
        self._render()

    def _device_selected(self, kind, value):
        if self.updating:
            return
        setattr(self, kind + '_device', value if value is not None else -1)
        self._reconcile()
        self._render()

    def _import_reference(self):
        path, _ = QFileDialog.getOpenFileName(self, '选择目标声线参考音频', '', AUDIO_FILTER)
        if path:
            self._import_path(path)

    def _import_path(self, path, name=None):
        name = name or Path(path).stem
        self._action('/api/voices/import', dict(path=path, name=name), self._reference_imported)

    def _reference_imported(self, result):
        voice = result.get('voice', {})
        if voice:
            self.state.setdefault('voices', []).append(voice)
            self.selected_voice = voice['id']
            self.selected_preset = ''
            self.preset_name.setText(voice['name'] + ' · 通话')
            self.dirty = True
            self._reconcile()
            self.notice.setText('参考声线已保存。点击「加载这条声线」后可以进行转换。')

    def _load_voice(self):
        if self.selected_voice:
            self._action('/api/engine/load', {'voice_id': self.selected_voice},
                         lambda result: self.notice.setText('正在加载模型。首次使用需要下载声学编码器与模型权重。'))

    def _preset_payload(self, new=False):
        payload = dict(name=self.preset_name.text().strip(), voice_id=self.selected_voice,
                       **{key: control.value() for key, control in self.controls.items()})
        if self.selected_preset and not new:
            payload['id'] = self.selected_preset
        return payload

    def _save_clicked(self, checked=False, new=False):
        self._save_preset(new=new)

    def _save_preset(self, callback=None, new=False, error_callback=None):
        payload = self._preset_payload(new)
        if not payload['name']:
            message = '请先为这组声线参数填写名称。'
            if error_callback:
                error_callback(message)
                self.notice.setText(message)
            else:
                self._show_error(message)
            return
        def saved(result):
            preset = result['preset']
            self.state['presets'] = [p for p in self.state.get('presets', []) if p['id'] != preset['id']] + [preset]
            self.selected_preset = preset['id']
            self.dirty = False
            self._reconcile()
            self.notice.setText('声线预设已保存。')
            if callback:
                callback(preset['id'])
        self._action('/api/presets/save', payload, saved, error_callback=error_callback, quiet_error=error_callback is not None)

    def _ensure_preset(self, callback):
        if self.selected_preset and not self.dirty:
            callback(self.selected_preset)
        else:
            self._save_preset(callback)

    def _delete_preset(self):
        if not self.selected_preset:
            return
        if QMessageBox.question(self, '删除预设', '确定删除这个预设？参考声线会保留。') == QMessageBox.StandardButton.Yes:
            self._action('/api/presets/' + self.selected_preset, callback=lambda result: self._preset_deleted(), method='DELETE')

    def _preset_deleted(self):
        self.state['presets'] = [p for p in self.state['presets'] if p['id'] != self.selected_preset]
        self.selected_preset = ''
        self.dirty = True
        self._reconcile()

    def _delete_voice(self):
        if not self.selected_voice:
            return
        if QMessageBox.question(self, '删除声线', '确定删除所选声线和使用它的全部预设？') == QMessageBox.StandardButton.Yes:
            self._action('/api/voices/' + self.selected_voice, callback=lambda result: self._voice_deleted(), method='DELETE')

    def _voice_deleted(self):
        deleted = self.selected_voice
        self.state['voices'] = [v for v in self.state['voices'] if v['id'] != deleted]
        self.state['presets'] = [p for p in self.state['presets'] if p['voice_id'] != deleted]
        self.selected_voice = self.selected_preset = ''
        self._reconcile()

    def _refresh_devices(self):
        def refreshed(result):
            self.state['devices'] = result.get('devices', [])
            self._reconcile()
        self._action('/api/devices/refresh', callback=refreshed, timeout=90)

    def _record(self, purpose):
        if self.record_purpose or self.state.get('engine', {}).get('recording'):
            current = self.record_purpose or 'reference'
            def stopped(result):
                self.record_purpose = None
                self.state['engine']['recording'] = False
                path = result.get('output_path')
                duration = float(result.get('duration_seconds') or 0)
                self.recording_label.setText(f'录音已保存 · {duration:.1f} 秒')
                if not path:
                    self._show_error('没有收到可用的录音文件。')
                    return
                if current == 'reference':
                    name, accepted = QInputDialog.getText(self, '保存参考声线', '声线名称：', text='我的录制声线')
                    if accepted and name.strip():
                        self._import_path(path, name.strip())
                else:
                    self._ensure_preset(lambda preset_id: self._convert_file(path, preset_id))
            def stop_failed(error):
                # A too-short recording can fail after capture has already
                # closed. Release the local purpose so recording can restart.
                # The next state poll restores the stop control if the backend
                # reports that capture is, in fact, still active.
                self.record_purpose = None
                self.state['engine']['recording'] = False
                self.recording_label.setText('录音未保存，可以重新录制。')
            self._action('/api/recording/stop', callback=stopped, error_callback=stop_failed)
        else:
            def started(result):
                self.record_purpose = purpose
                self.state['engine']['recording'] = True
                self.recording_label.setText('正在使用实际麦克风录音…')
            self._action('/api/recording/start', {'input_device': self.input_device}, started)

    def _file_audition(self):
        path, _ = QFileDialog.getOpenFileName(self, '选择你说话的原始语音', '', AUDIO_FILTER)
        if path:
            self._ensure_preset(lambda preset_id: self._convert_file(path, preset_id))

    def _convert_file(self, path, preset_id):
        self.player.stop()
        self.recording_label.setText('正在生成真实转换试听，请稍候…')
        def generated(result):
            self.last_preview = result['output_path']
            self.recording_label.setText(f"试听已生成 · {float(result.get('duration_seconds') or 0):.1f} 秒")
            self._play(self.last_preview)
        self._action('/api/preview', dict(preset_id=preset_id, source_path=path), generated, timeout=600)

    def _play(self, path):
        self.player.setSource(QUrl.fromLocalFile(str(Path(path).resolve())))
        self.player.play()

    def _toggle_playback(self):
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.stop()
        elif self.last_preview:
            self._play(self.last_preview)

    def _playback_changed(self, state):
        self.play_button.setText('停止试听播放' if state == QMediaPlayer.PlaybackState.PlayingState else '播放上一次试听')

    def _apply_live_parameters(self):
        values = dict(steps=30, cfg=1.0, block_ms=1000, context_ms=1000, crossfade_ms=100, gate_db=-60)
        for key, value in values.items():
            self.controls[key].setValue(value)
        self.notice.setText('已填入连续试听参数：30 步、CFG 1、1000 ms 分块、1000 ms 上下文、100 ms 衔接、−60 dB 门限。佩戴耳机后点“实时耳机试听”。')

    def _start_or_stop(self):
        self.player.stop()
        if self.state.get('engine', {}).get('phase') == 'running' or self.starting_mode or self.audio_start_pending:
            self._stop_audio()
        else:
            self._start_session('chat')

    def _start_or_stop_monitor(self):
        self.player.stop()
        engine = self.state.get('engine', {})
        if self.starting_mode == 'monitor' or (self.audio_start_pending and self.audio_start_mode == 'monitor') or (engine.get('phase') == 'running' and engine.get('mode', 'chat') == 'monitor'):
            self._stop_audio()
        else:
            self._start_session('monitor')

    def _start_session(self, mode):
        engine = self.state.get('engine', {})
        if self.busy or self.closing or self.starting_mode or self.audio_start_pending or self.stopping_audio or engine.get('recording') or self.record_purpose:
            return
        if engine.get('phase') != 'ready' or engine.get('voice_id') != self.selected_voice or not self.selected_voice:
            self.notice.setText('请先选择并加载目标声线。')
            return
        output = self.audition_device if mode == 'monitor' else self.output_device
        if self.input_device < 0 or output < 0:
            self.notice.setText('请选择实体麦克风和试听耳机。' if mode == 'monitor' else '请选择实体麦克风和虚拟音频输出。')
            return
        self.audio_action_sequence += 1
        sequence = self.audio_action_sequence
        self.starting_mode = mode
        self.session_block_ms = int(self.controls['block_ms'].value())
        self._render()

        def failed(error):
            self.audio_start_pending = False
            self.audio_start_mode = None
            if sequence == self.audio_action_sequence:
                self.starting_mode = None

        def saved(preset_id):
            if sequence != self.audio_action_sequence or self.closing:
                return
            payload = dict(mode=mode, preset_id=preset_id, input_device=self.input_device, output_device=output)
            if mode == 'chat' and self.monitor_device >= 0:
                payload['monitor_device'] = self.monitor_device

            def started(result):
                self.audio_start_pending = False
                self.audio_start_mode = None
                if self.closing:
                    return
                if sequence != self.audio_action_sequence:
                    # An earlier stop can arrive before the asynchronous
                    # start. Stop again once that late start acknowledges.
                    self._stop_audio()
                    return
                self.starting_mode = None
                self.state.setdefault('engine', {}).update(phase='running', mode=mode)
                self.notice.setText('连续试听已开启：对麦克风说话，耳机中会听到转换结果。' if mode == 'monitor' else '通话变声已开启：聊天软件的麦克风请选择对应的虚拟设备。')
            self.audio_start_pending = True
            self.audio_start_mode = mode
            self._action('/api/audio/start', payload, started, timeout=120, error_callback=failed, quiet_error=True)

        # Persist the visible controls before every start, including 30-step
        # experiments. Starting or stopping never replaces the chosen values.
        self._save_preset(callback=lambda preset_id: saved(preset_id), error_callback=failed)

    def _stop_audio(self):
        if self.stopping_audio or self.closing:
            return
        # Bypass the normal busy guard: stopping must work while a start
        # request is still warming up. Cancel any pending save/start callback.
        self.audio_action_sequence += 1
        self.starting_mode = None
        self.stopping_audio = True
        self.notice.setText('正在停止音频输出，等待当前推理结束…')
        self._render()

        def stopped(result):
            self.stopping_audio = False
            self.busy = self.audio_start_pending
            engine = self.state.setdefault('engine', {})
            engine.update(phase='ready' if engine.get('voice_id') else 'idle', input_level=0, output_level=0)
            self.notice.setText('音频输出已停止。当前声线与调试参数已保留。')
            self._poll()
            self._render()

        def failed(error):
            self.stopping_audio = False
            self.notice.setText('停止请求未完成，可再次点击停止：' + error)
            self._poll()
            self._render()
        self.client.submit('POST', '/api/audio/stop', {}, stopped, failed, timeout=60)

    def _show_error(self, message):
        self.notice.setText(message)
        QMessageBox.warning(self, '声线工坊', message)

    def _open_logs(self):
        logs = ROOT / '.runtime' / 'logs'
        logs.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(logs)))

    def closeEvent(self, event):
        if self.shutdown_done:
            event.accept()
            return
        event.ignore()
        if self.closing:
            return
        self.closing = True
        self.timer.stop()
        self.player.stop()
        self.setEnabled(False)
        self.notice.setText('正在停止麦克风并关闭本地服务…')
        backend = self.backend
        if not backend or backend.poll() is not None:
            self._finish_close({})
            return

        def cleanup():
            try:
                paths = []
                if self.state.get('engine', {}).get('phase') == 'running':
                    paths.append('/api/audio/stop')
                if self.state.get('engine', {}).get('recording') or self.record_purpose:
                    paths.append('/api/recording/stop')
                paths.append('/api/shutdown')
                for path in paths:
                    try:
                        self.client.request('POST', path, {}, timeout=3)
                    except Exception:
                        pass
                try:
                    backend.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    if os.name == 'nt':
                        # Windows terminate() does not run Python cleanup.
                        # Kill the whole service tree if graceful stop failed.
                        subprocess.run(['taskkill', '/PID', str(backend.pid), '/T', '/F'],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       timeout=8, creationflags=subprocess.CREATE_NO_WINDOW)
                    else:
                        backend.terminate()
                        try:
                            backend.wait(timeout=4)
                        except subprocess.TimeoutExpired:
                            backend.kill()
            finally:
                self.client.bridge.finished.emit(self._finish_close, {})
        self.client.executor.submit(cleanup)

    def _finish_close(self, result):
        self.client.executor.shutdown(wait=False, cancel_futures=True)
        if self.backend_log:
            self.backend_log.close()
        self.shutdown_done = True
        self.close()


def main():
    application = QApplication(sys.argv)
    application.setApplicationName('声线工坊')
    application.setOrganizationName('VoiceLab')
    application.setStyle('Fusion')
    application.setStyleSheet(STYLE)
    application.setFont(QFont('Microsoft YaHei UI', 10))
    window = VoiceLab()
    window.show()
    return application.exec()


if __name__ == '__main__':
    raise SystemExit(main())
