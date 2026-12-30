"""Qt desktop interface shared by macOS and Windows."""
from __future__ import annotations
from datetime import datetime
from pathlib import Path
import json
import os
import sys
import threading
from PySide6.QtCore import QObject, QThread, Signal, Slot, Qt, QTimer, QUrl, QSize
from PySide6.QtGui import QDesktopServices, QFont, QIcon
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QLineEdit, QFileDialog, QListWidget, QListWidgetItem, QCheckBox,
    QComboBox, QTreeWidget, QTreeWidgetItem, QHeaderView, QProgressBar, QMessageBox,
    QPlainTextEdit, QDialog, QDialogButtonBox, QGroupBox, QSplitter)
from .core import (Tools, Runner, Cancelled, ConversionError, probe, default_output,
    simple_selection, advanced_selection, make_plans, convert, Selection, LANGUAGES, AudioOptions, AUDIO_BITRATES, SUPPORTED_INPUTS)
from . import __version__
from .updates import LATEST_RELEASE_URL, check_for_update
from .self_update import prepare_update, spawn_helper, report_ready, cleanup_update, app_root
from .windows_update import elevation_required, is_admin, is_windows, run_elevated
from .update_diagnostics import save_report, error_text

class Worker(QObject):
    progress = Signal(int, str)
    result = Signal(object)
    error = Signal(str)
    finished = Signal()

    def __init__(self, fn, cancel):
        super().__init__()
        self.fn, self.cancel = fn, cancel

    @Slot()
    def run(self):
        try:
            self.result.emit(self.fn(self.cancel, self.progress.emit))
        except Exception as exc:
            self.error.emit(str(exc))
        finally:
            self.finished.emit()

class MainWindow(QMainWindow):
    def __init__(self, tools):
        super().__init__()
        self.tools = tools
        self.media = []
        self.reference = None
        self.overrides = {}
        self.thread = None
        self.worker = None
        self.cancel_event = None
        self.update_thread = None
        self.update_worker = None
        self.available_update = None
        self.pending_install = None
        self.resume_update_version = None
        self.update_job = False
        self.loading = False
        self.closing = False
        self.logs = []
        self.setWindowTitle(f'tv_converter_{__version__}')
        self.resize(960, 780)
        outer = QWidget()
        self.setCentralWidget(outer)
        layout = QVBoxLayout(outer)
        layout.setContentsMargins(24,20,24,20)
        layout.setSpacing(12)
        heading = QLabel('TV Converter')
        font = heading.font(); font.setPointSize(23); font.setBold(True); heading.setFont(font)
        layout.addWidget(heading)
        layout.addWidget(QLabel('Original video quality. TV-compatible audio. Faster seeking.'))
        self.controls = QWidget()
        form = QVBoxLayout(self.controls); form.setContentsMargins(0,0,0,0)
        form.setSpacing(12)
        self.input = QLineEdit(); self.input.setPlaceholderText('Choose a folder containing MKV or AVI files')
        self.output = QLineEdit(); self.output.setPlaceholderText('Defaults to a sibling “_converted” folder')
        form.addLayout(self.path_row('Input folder',self.input,self.pick_input))
        form.addLayout(self.path_row('Save to',self.output,self.pick_output))
        scan_row = QHBoxLayout()
        self.scan = QPushButton('Scan folder'); self.scan.clicked.connect(self.scan_folder)
        scan_row.addWidget(self.scan)
        self.summary = QLabel('Choose a folder to get started.'); self.summary.setWordWrap(True)
        scan_row.addWidget(self.summary,1); form.addLayout(scan_row)
        self.input.textEdited.connect(self.invalidate)
        self.advanced = QCheckBox('Advanced Track Selection')
        self.advanced.setToolTip('Choose individual audio and subtitle tracks, including defaults.')
        self.advanced.toggled.connect(self.toggle_mode)
        form.addWidget(self.advanced)
        self.simple = QWidget(); simple_layout = QHBoxLayout(self.simple)
        simple_layout.setContentsMargins(0,0,0,0)
        self.audio_languages = QListWidget(); self.subtitle_languages = QListWidget()
        for title, view in [('Audio languages',self.audio_languages),('Subtitle languages',self.subtitle_languages)]:
            box = QGroupBox(title); box_layout = QVBoxLayout(box); box_layout.addWidget(view)
            simple_layout.addWidget(box)
            view.setMinimumHeight(100); view.setMaximumHeight(165)
        self.audio_languages.itemChanged.connect(self.languages_changed)
        self.subtitle_languages.itemChanged.connect(self.languages_changed)
        form.addWidget(self.simple)
        self.advanced_panel = QWidget(); adv = QVBoxLayout(self.advanced_panel)
        adv.setContentsMargins(0,0,0,0)
        episode_row = QHBoxLayout()
        episode_row.addWidget(QLabel('Episode'))
        self.episode = QComboBox(); self.episode.currentIndexChanged.connect(self.show_tracks)
        episode_row.addWidget(self.episode,1)
        self.reset_episode = QPushButton('Use reference selection')
        self.reset_episode.clicked.connect(self.reset_override)
        episode_row.addWidget(self.reset_episode); adv.addLayout(episode_row)
        self.track_hint = QLabel(); self.track_hint.setWordWrap(True); adv.addWidget(self.track_hint)
        self.tracks = QTreeWidget(); self.tracks.setColumnCount(3)
        self.tracks.setHeaderLabels(['Keep','Audio / subtitles','Default'])
        self.tracks.setRootIsDecorated(False); self.tracks.setAlternatingRowColors(True)
        self.tracks.header().setStretchLastSection(False)
        self.tracks.header().setSectionResizeMode(0,QHeaderView.ResizeMode.ResizeToContents)
        self.tracks.header().setSectionResizeMode(1,QHeaderView.ResizeMode.Stretch)
        self.tracks.header().setSectionResizeMode(2,QHeaderView.ResizeMode.ResizeToContents)
        self.tracks.setMinimumHeight(180)
        self.tracks.itemChanged.connect(self.track_changed); adv.addWidget(self.tracks)
        self.tracks.itemClicked.connect(self.track_clicked)
        form.addWidget(self.advanced_panel); self.advanced_panel.hide()
        audio_row = QHBoxLayout()
        audio_row.addWidget(QLabel('Output audio'))
        self.audio_format = QComboBox()
        for name, codec in [('AC-3', 'ac3'), ('AAC', 'aac'), ('E-AC-3', 'eac3'),
                            ('Copy original audio', 'copy')]:
            self.audio_format.addItem(name, codec)
        audio_row.addWidget(self.audio_format)
        self.audio_bitrate = QComboBox(); audio_row.addWidget(self.audio_bitrate)
        self.audio_channels = QComboBox()
        for name, value in [('Preserve channels where supported', 'auto'),
                            ('Stereo', 'stereo'), ('Up to 5.1', '5.1')]:
            self.audio_channels.addItem(name, value)
        audio_row.addWidget(self.audio_channels, 1)
        form.addLayout(audio_row)
        self.audio_format.currentIndexChanged.connect(self.update_audio_controls)
        self.notes = QLabel('Video is copied without re-encoding; output is MKV.\n'
                            'Selected subtitles, chapters and attachments stay with your video.\n'
                            'Copy original audio requires your TV to support its codec.\n'
                            'A subtitle in your selected languages is marked default; SDH is preferred.')
        self.update_audio_controls()
        self.notes.setWordWrap(True); form.addWidget(self.notes)
        layout.addWidget(self.controls)
        episode_actions = QHBoxLayout()
        self.selection_count = QLabel('0 episodes selected')
        episode_actions.addWidget(self.selection_count,1)
        self.select_all = QPushButton('Select all')
        self.clear_all = QPushButton('Clear all')
        self.select_all.clicked.connect(lambda:self.set_all_episodes(True))
        self.clear_all.clicked.connect(lambda:self.set_all_episodes(False))
        episode_actions.addWidget(self.select_all); episode_actions.addWidget(self.clear_all)
        layout.addLayout(episode_actions)
        self.queue = QTreeWidget(); self.queue.setHeaderLabels(['Episode','Status'])
        self.queue.setRootIsDecorated(False)
        self.queue.header().setSectionResizeMode(0,QHeaderView.ResizeMode.Stretch)
        self.queue.header().setSectionResizeMode(1,QHeaderView.ResizeMode.ResizeToContents)
        self.queue.setMinimumHeight(90); layout.addWidget(self.queue,1)
        self.queue.itemChanged.connect(self.episode_check_changed)
        self.status = QLabel('Ready'); self.status.setWordWrap(True); layout.addWidget(self.status)
        self.progress = QProgressBar(); self.progress.setRange(0,1000); self.progress.setValue(0)
        self.progress.setFormat('%p%'); layout.addWidget(self.progress)
        actions = QHBoxLayout()
        details = QPushButton('Details'); details.clicked.connect(self.show_details); actions.addWidget(details)
        self.update_button = QPushButton('Check for updates')
        self.update_button.clicked.connect(lambda:self.check_updates())
        actions.addWidget(self.update_button)
        self.open_output = QPushButton('Open output folder')
        self.open_output.clicked.connect(lambda:QDesktopServices.openUrl(QUrl.fromLocalFile(self.output.text())))
        actions.addWidget(self.open_output); actions.addStretch()
        self.cancel = QPushButton('Cancel'); self.cancel.setEnabled(False); self.cancel.clicked.connect(self.request_cancel)
        actions.addWidget(self.cancel)
        self.start = QPushButton('Convert'); self.start.setDefault(True); self.start.setEnabled(False)
        self.start.clicked.connect(self.start_conversion); actions.addWidget(self.start)
        layout.addLayout(actions)

    def check_updates(self, silent=False):
        if self.update_thread is not None or self.closing:
            return
        if self.available_update and not silent:
            self.show_update(self.available_update)
            return
        self.update_silent = silent
        self.update_button.setEnabled(False)
        self.update_worker = Worker(lambda cancel, emit:check_for_update(__version__), threading.Event())
        self.update_thread = threading.Thread(target=self.update_worker.run, daemon=True)
        self.update_worker.result.connect(self.update_result, Qt.ConnectionType.QueuedConnection)
        self.update_worker.error.connect(self.update_error, Qt.ConnectionType.QueuedConnection)
        self.update_worker.finished.connect(self.update_finished, Qt.ConnectionType.QueuedConnection)
        self.update_thread.start()

    @Slot(object)
    def update_result(self, update):
        self.update_checked(update, self.update_silent)

    @Slot(str)
    def update_error(self, text):
        self.update_failed(text, self.update_silent)

    def update_checked(self, update, silent):
        if self.closing:
            return
        self.available_update = update
        resume = self.resume_update_version
        self.resume_update_version = None
        if update:
            self.update_button.setText(f'Update {update.version} available')
            if resume == update.version:
                self.begin_update(update)
            elif not silent:
                self.show_update(update)
        elif not silent:
            QMessageBox.information(self, 'Updates',
                f'You are running {__version__}. No newer published release was found.')

    def show_update(self, update):
        if self.thread is not None:
            QMessageBox.information(self, 'Update available',
                                    'Finish or cancel the current task before installing the update.')
            return
        if not getattr(sys, 'frozen', False):
            QMessageBox.information(self, 'Source checkout',
                                    'Update this source checkout with Git. Packaged apps update themselves.')
            return
        dialog = QMessageBox(self)
        dialog.setWindowTitle('TV Converter update')
        dialog.setText(f'Version {update.version} is available. You have {__version__}.')
        text = 'The app will download the update, install it, and restart.'
        if is_windows():
            text += ' Windows may ask for administrator permission if the install folder is protected.'
        dialog.setInformativeText(text)
        install = dialog.addButton('Install and restart', QMessageBox.ButtonRole.AcceptRole)
        dialog.addButton(QMessageBox.StandardButton.Cancel)
        dialog.setDefaultButton(QMessageBox.StandardButton.Cancel)
        dialog.exec()
        if dialog.clickedButton() == install:
            self.begin_update(update)

    def begin_update(self, update):
        try:
            if elevation_required(app_root()):
                if is_admin():
                    raise ConversionError('Windows still denies write access to the install folder, even with administrator rights.')
                run_elevated(sys.executable, ['--resume-update', update.version], owner=int(self.winId()))
                self.closing = True
                self.close()
                return
        except Exception as exc:
            self.show_update_error(str(exc))
            return
        self.update_job = True
        self.launch(lambda cancel, emit:prepare_update(update, cancel,
            lambda f,t:emit(int(f*1000),t)), self.update_prepared, update_job=True)

    def show_update_error(self, text, report=None):
        if '\n\nUpdate log: ' in text:
            text, saved = text.rsplit('\n\nUpdate log: ', 1)
            report = report or saved
        if report is None:
            try:
                root = app_root()
            except Exception:
                root = None
            report = save_report(root, stage='update error', error=text,
                plan={'version': self.available_update.version if self.available_update else None})
        message = QMessageBox(self)
        message.setWindowTitle('Update not installed')
        message.setIcon(QMessageBox.Icon.Warning)
        message.setText(text)
        message.setStandardButtons(QMessageBox.StandardButton.Ok)
        def copy_details():
            details = text
            if report:
                try:
                    details = Path(report).read_text(encoding='utf-8')
                except OSError:
                    pass
            QApplication.clipboard().setText(details)
        copy = message.addButton('Copy details', QMessageBox.ButtonRole.ActionRole)
        copy.clicked.connect(copy_details)
        if report:
            message.setDetailedText('Update log: '+str(report))
            folder = message.addButton('Open log folder', QMessageBox.ButtonRole.ActionRole)
            folder.clicked.connect(lambda:QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(report).parent))))
        message.exec()

    def show_saved_update_error(self, plan_path):
        try:
            plan = json.loads(Path(plan_path).read_text(encoding='utf-8'))
            text = plan.get('error') or 'The update failed before confirming startup.'
            if plan.get('old_version_kept'):
                text += '\n\nYour previous version was kept.'
            self.show_update_error(text, plan.get('report'))
        except (OSError, ValueError) as exc:
            self.show_update_error('Could not read the update report: '+str(exc))

    @Slot(object)
    def update_prepared(self, plan_path):
        self.pending_install = plan_path
        self.status.setText('Installing update and restarting…')

    def install_when_idle(self):
        if self.thread is not None or self.update_thread is not None:
            QTimer.singleShot(50, self.install_when_idle)
            return
        try:
            spawn_helper(self.pending_install)
        except Exception as exc:
            self.pending_install = None
            self.show_update_error(str(exc))
            return
        QApplication.instance().quit()

    def update_failed(self, text, silent):
        try:
            root = app_root()
        except Exception:
            root = None
        report = save_report(root, stage='checking GitHub for updates', error=text)
        self.logs.append(error_text(text, report))
        if not silent and not self.closing:
            self.show_update_error('Could not check GitHub for updates.\n\n'+text, report)

    @Slot()
    def update_finished(self):
        # A queued finished signal can arrive before emit() returns on the producer.
        # Join the already-finishing Python thread before deleting its signal object.
        if self.update_thread is not None:self.update_thread.join()
        self.update_thread = None
        self.update_worker.deleteLater()
        self.update_worker = None
        self.update_button.setEnabled(True)
        if self.closing:
            self.close()

    def open_releases(self):
        if not QDesktopServices.openUrl(QUrl(LATEST_RELEASE_URL)):
            QMessageBox.information(self, 'GitHub releases',
                                    'Open this address in your browser:\n' + LATEST_RELEASE_URL)

    def update_audio_controls(self):
        codec = self.audio_format.currentData()
        previous = self.audio_bitrate.currentData()
        self.audio_bitrate.clear()
        for bitrate in AUDIO_BITRATES.get(codec, ()):
            self.audio_bitrate.addItem(f'{bitrate // 1000} kb/s', bitrate)
        if codec != 'copy':
            default = previous if previous in AUDIO_BITRATES[codec] else (384000 if codec == 'aac' else 640000)
            self.audio_bitrate.setCurrentIndex(self.audio_bitrate.findData(default))
        else:
            self.audio_channels.setCurrentIndex(0)
        self.audio_bitrate.setEnabled(codec != 'copy')
        self.audio_channels.setEnabled(codec != 'copy')

    def audio_options(self):
        return AudioOptions(self.audio_format.currentData(), self.audio_bitrate.currentData(),
                            self.audio_channels.currentData())

    def selected_episode_indices(self):
        return [i for i in range(self.queue.topLevelItemCount())
                if self.track_check(self.queue.topLevelItem(i), 0)]

    def refresh_episode_selection(self):
        count=len(self.selected_episode_indices())
        self.selection_count.setText(f'{count} of {len(self.media)} episodes selected')
        self.start.setEnabled(bool(count) and self.thread is None)

    def episode_check_changed(self,item,column):
        if column==0:
            check = self.queue.itemWidget(item, 0)
            if check is not None:
                check.setChecked(self.track_check(item, 0))
            self.refresh_episode_selection()

    def set_all_episodes(self,checked):
        if self.thread is not None:
            return
        self.queue.blockSignals(True)
        for i in range(self.queue.topLevelItemCount()):
            row = self.queue.topLevelItem(i)
            self.set_track_check(row, 0, checked)
            self.queue.itemWidget(row, 0).setChecked(checked)
        self.queue.blockSignals(False)
        self.refresh_episode_selection()

    def path_row(self, label, field, callback):
        row = QHBoxLayout(); text = QLabel(label); text.setMinimumWidth(82)
        row.addWidget(text); row.addWidget(field,1)
        button = QPushButton('Choose…'); button.clicked.connect(callback); row.addWidget(button)
        return row

    def pick_input(self):
        folder = QFileDialog.getExistingDirectory(self,'Choose input folder',self.input.text())
        if folder:
            self.input.setText(folder); self.output.setText(str(default_output(folder)))
            self.invalidate(); self.scan_folder()

    def pick_output(self):
        folder = QFileDialog.getExistingDirectory(self,'Choose output folder',self.output.text())
        if folder:
            self.output.setText(folder)

    def invalidate(self):
        self.media = []; self.reference = None; self.overrides = {}
        self.start.setEnabled(False); self.summary.setText('Scan this folder to choose tracks.')
        self.queue.clear(); self.tracks.clear(); self.episode.clear()
        self.refresh_episode_selection()

    def selected_languages(self, view):
        return {view.item(i).data(Qt.ItemDataRole.UserRole) for i in range(view.count())
                if view.item(i).data(Qt.ItemDataRole.UserRole + 1)}

    def populate_languages(self):
        self.loading = True
        for kind, view in [('audio',self.audio_languages),('subtitle',self.subtitle_languages)]:
            view.clear()
            for lang in sorted({t.lang for m in self.media for t in m.of_kind(kind)},
                               key=lambda x:(x!='eng',LANGUAGES.get(x,x))):
                item = QListWidgetItem()
                item.setData(Qt.ItemDataRole.UserRole,lang)
                item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                item.setData(Qt.ItemDataRole.UserRole + 1, lang == 'eng')
                view.addItem(item)
                check = QCheckBox(LANGUAGES.get(lang, lang))
                check.setAutoFillBackground(True)
                check.setChecked(lang == 'eng')
                item.setSizeHint(check.sizeHint() + QSize(12, 6))
                view.setItemWidget(item, check)
                check.toggled.connect(lambda checked, row=item:
                    row.setData(Qt.ItemDataRole.UserRole + 1, checked))
        self.loading = False
        self.seed_reference()

    def seed_reference(self):
        if not self.media:
            return
        try:
            self.reference, _ = simple_selection(self.media[0],self.selected_languages(self.audio_languages),
                                                  self.selected_languages(self.subtitle_languages))
        except ConversionError:
            self.reference = Selection((),(),None,None)
        self.overrides = {}
        self.show_tracks()

    def languages_changed(self,*_):
        if not self.loading:
            self.seed_reference()

    def toggle_mode(self,enabled):
        self.simple.setVisible(not enabled); self.advanced_panel.setVisible(enabled)
        if enabled:
            self.show_tracks()

    def show_tracks(self,*_):
        if self.loading:
            return
        self.loading = True; self.tracks.clear()
        n = self.episode.currentIndex()
        if not self.media or n<0:
            self.loading=False; return
        current = self.media[n]
        self.reset_episode.setEnabled(n>0 and str(current.path) in self.overrides)
        hint = ('First episode: selections are matched by language, title and track role across the batch.'
                if n==0 else 'Matched from the first episode. Edits here apply only to this episode.')
        try:
            selection = self.overrides.get(str(current.path))
            if selection is None:
                selection = advanced_selection(self.media[0],self.reference,current)
            else:
                hint = 'Custom selection for this episode.'
        except ConversionError as exc:
            selection=Selection((),(),None,None); hint=str(exc)
        self.track_hint.setText(hint)
        numbers = {'audio': 0, 'subtitle': 0}
        for track in current.tracks:
            if track.kind not in ('audio','subtitle'):
                continue
            numbers[track.kind] += 1
            kind = 'Audio' if track.kind == 'audio' else 'Subtitle'
            item = QTreeWidgetItem(['',f'{kind} {numbers[track.kind]}: {track.label}',''])
            item.setToolTip(1, f'Source stream #{track.index}. Numbers follow the source track order.')
            item.setData(0,Qt.ItemDataRole.UserRole,track)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            self.set_track_check(item, 0, track.index in (*selection.audio, *selection.subtitles))
            self.set_track_check(item, 2, track.index in (selection.default_audio, selection.default_subtitle))
            self.tracks.addTopLevelItem(item)
            # Native macOS tree indicators can be almost invisible. Use actual
            # checkbox widgets, with a full labelled click target in every row.
            for column, title in ((0, 'Keep'), (2, 'Default')):
                check = QCheckBox(title)
                check.setAutoFillBackground(True)
                check.setChecked(self.track_check(item, column))
                item.setSizeHint(column, check.sizeHint() + QSize(12, 6))
                self.tracks.setItemWidget(item, column, check)
                check.toggled.connect(lambda checked, row=item, col=column:
                    self.set_track_check(row, col, checked))
        self.loading=False

    @staticmethod
    def track_check(item, column):
        return bool(item.data(column, Qt.ItemDataRole.UserRole + 1))

    @staticmethod
    def set_track_check(item, column, checked):
        item.setData(column, Qt.ItemDataRole.UserRole + 1, bool(checked))

    def track_clicked(self, item, column):
        if column == 1:
            self.set_track_check(item, 0, not self.track_check(item, 0))

    def track_changed(self,item,column):
        if self.loading:
            return
        self.loading=True
        track=item.data(0,Qt.ItemDataRole.UserRole)
        if column==2 and self.track_check(item, 2):
            self.set_track_check(item, 0, True)
            for i in range(self.tracks.topLevelItemCount()):
                other=self.tracks.topLevelItem(i)
                if other is not item and other.data(0,Qt.ItemDataRole.UserRole).kind==track.kind:
                    self.set_track_check(other, 2, False)
        if column==0 and not self.track_check(item, 0):
            self.set_track_check(item, 2, False)
        audio,subs=[],[]; da=ds=None
        for i in range(self.tracks.topLevelItemCount()):
            row=self.tracks.topLevelItem(i); t=row.data(0,Qt.ItemDataRole.UserRole)
            if self.track_check(row, 0):
                (audio if t.kind=='audio' else subs).append(t.index)
                if self.track_check(row, 2):
                    if t.kind=='audio': da=t.index
                    else: ds=t.index
        selection=Selection(tuple(audio),tuple(subs),da,ds)
        for i in range(self.tracks.topLevelItemCount()):
            row = self.tracks.topLevelItem(i)
            for col in (0, 2):
                check = self.tracks.itemWidget(row, col)
                if check is not None:
                    check.setChecked(self.track_check(row, col))
        n=self.episode.currentIndex()
        if n==0:
            self.reference=selection
            self.track_hint.setText('Select tracks to keep; numbers follow the source order.' if audio
                                    else 'Select at least one audio track.')
        else:
            self.overrides[str(self.media[n].path)]=selection
            self.track_hint.setText('Custom selection for this episode.')
            self.reset_episode.setEnabled(True)
        self.loading=False

    def reset_override(self):
        n=self.episode.currentIndex()
        if n>0:
            self.overrides.pop(str(self.media[n].path),None); self.show_tracks()

    def launch(self,fn,done,update_job=False):
        self.job_done = done
        self.update_job = update_job
        self.cancel_event=threading.Event()
        self.controls.setEnabled(False); self.start.setEnabled(False); self.cancel.setEnabled(True)
        self.queue.setEnabled(False); self.select_all.setEnabled(False); self.clear_all.setEnabled(False)
        self.progress.setValue(0)
        self.worker=Worker(fn,self.cancel_event)
        self.thread=threading.Thread(target=self.worker.run, daemon=True)
        self.worker.progress.connect(self.on_progress, Qt.ConnectionType.QueuedConnection)
        self.worker.result.connect(self.job_result, Qt.ConnectionType.QueuedConnection)
        self.worker.error.connect(self.on_error, Qt.ConnectionType.QueuedConnection)
        self.worker.finished.connect(self.job_finished, Qt.ConnectionType.QueuedConnection)
        self.thread.start()

    @Slot(object)
    def job_result(self, result):
        self.job_done(result)

    @Slot(str)
    def on_error(self,text):
        self.status.setText(text.split('\n')[0]); self.logs.append(text)
        for i in range(self.queue.topLevelItemCount()):
            row=self.queue.topLevelItem(i)
            if row.text(1)=='Converting':row.setText(1,'Cancelled' if 'Cancelled' in text else 'Failed')
        if not self.closing and not self.cancel_event.is_set():
            if self.update_job:
                self.show_update_error(text)
            else:
                QMessageBox.warning(self,'Unable to complete',text)

    @Slot()
    def job_finished(self):
        if self.thread is not None:self.thread.join()
        self.worker.deleteLater()
        self.thread=None; self.worker=None
        self.job_done=None
        self.controls.setEnabled(True); self.cancel.setEnabled(False)
        self.queue.setEnabled(True); self.select_all.setEnabled(True); self.clear_all.setEnabled(True)
        self.refresh_episode_selection()
        if self.pending_install:
            self.install_when_idle()
            return
        if self.closing:
            self.close()

    def request_cancel(self):
        if self.cancel_event:
            self.cancel_event.set(); self.cancel.setEnabled(False)
            self.status.setText('Cancelling and removing incomplete output…')

    def scan_folder(self):
        folder=Path(self.input.text()).expanduser()
        if not folder.is_dir():
            QMessageBox.warning(self,'Choose a folder','Please choose an existing input folder.'); return
        files=sorted((p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_INPUTS),
                     key=lambda p:p.name.casefold())
        if not files:
            QMessageBox.information(self,'No videos found','This folder contains no MKV or AVI files. Subfolders are not scanned.'); return
        if not self.output.text().strip():self.output.setText(str(default_output(folder)))
        self.invalidate()
        def scan(cancel,emit):
            runner=Runner(cancel,self.logs.append); result=[]
            for n,path in enumerate(files):
                emit(int(n/len(files)*1000),f'Scanning {n+1}/{len(files)}: {path.name}')
                result.append(probe(path,self.tools,runner))
            return result
        def done(result):
            self.media=result; self.loading=True; self.episode.clear(); self.queue.clear()
            for m in result:
                self.episode.addItem(m.path.name)
                row=QTreeWidgetItem(['','Ready'])
                row.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                self.set_track_check(row, 0, True)
                self.queue.addTopLevelItem(row)
                check = QCheckBox(m.path.name)
                check.setToolTip(m.path.name)
                check.setAutoFillBackground(True)
                check.setChecked(True)
                row.setSizeHint(0, check.sizeHint() + QSize(12, 6))
                self.queue.setItemWidget(row, 0, check)
                check.toggled.connect(lambda checked, item=row:
                    self.set_track_check(item, 0, checked))
            self.loading=False; self.populate_languages()
            self.refresh_episode_selection()
            self.summary.setText(f'{len(result)} episode(s) · {sum(m.duration for m in result)/60:.0f} minutes total')
            self.status.setText('Choose languages or enable Advanced Track Selection.')
            self.progress.setValue(0)
        self.launch(scan,done)

    def start_conversion(self):
        selected_indices=self.selected_episode_indices()
        if not selected_indices:
            self.status.setText('Select at least one episode to convert.'); return
        if not self.output.text().strip():
            self.output.setText(str(default_output(Path(self.input.text()))))
        try:
            plans=make_plans([self.media[i] for i in selected_indices],self.output.text(),self.selected_languages(self.audio_languages),
                             self.selected_languages(self.subtitle_languages),
                             self.reference if self.advanced.isChecked() else None,self.overrides,
                             reference_media=self.media[0],audio_options=self.audio_options())
        except Exception as exc:
            QMessageBox.warning(self,'Review track selection',str(exc));return
        warnings=[w for p in plans for w in p.warnings]
        if warnings:
            answer=QMessageBox.warning(self,'Review before converting','\n'.join(warnings)+'\n\nContinue?',
                                       QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,
                                       QMessageBox.StandardButton.No)
            if answer!=QMessageBox.StandardButton.Yes:return
        self.logs=[]
        for i in range(self.queue.topLevelItemCount()):
            self.queue.topLevelItem(i).setText(1,'Queued' if i in selected_indices else 'Skipped')
        # The worker reports row states through its existing UI-thread signal.
        def run(cancel,emit):
            reports=[]
            log_dir=plans[0].output.parent/'.tv_converter_logs'; log_dir.mkdir(parents=True,exist_ok=True)
            log_path=log_dir/(datetime.now().strftime('%Y%m%d-%H%M%S')+'.log')
            with log_path.open('x',encoding='utf-8') as logfile:
                def log(line):
                    self.logs.append(line);logfile.write(line+'\n');logfile.flush()
                runner=Runner(cancel,log)
                for n,plan in enumerate(plans):
                    emit(int(n/len(plans)*1000),f'@row:{selected_indices[n]}:Converting')
                    def progress(fraction,text):
                        emit(int((n+fraction)/len(plans)*1000),f'{n+1}/{len(plans)} · {plan.media.path.name}\n{text}')
                    report=convert(plan,self.tools,runner,progress)
                    reports.append(report);log(json.dumps(report))
                    emit(int((n+1)/len(plans)*1000),f'@row:{selected_indices[n]}:Complete')
            return reports
        def done(reports):
            self.progress.setValue(1000)
            self.status.setText(f'Finished {len(reports)} episode(s). Ready to copy to your TV drive.')
        self.launch(run,done)

    @Slot(int, str)
    def on_progress(self,value,text):
        self.progress.setValue(value)
        if text.startswith('@row:'):
            _,n,status=text.split(':',2);self.queue.topLevelItem(int(n)).setText(1,status)
        else:self.status.setText(text)

    def show_details(self):
        dialog=QDialog(self);dialog.setWindowTitle('Conversion details');dialog.resize(800,480)
        layout=QVBoxLayout(dialog);view=QPlainTextEdit();view.setReadOnly(True)
        view.setPlainText('\n'.join(self.logs) or 'No conversion details yet.');layout.addWidget(view)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Close);buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons);dialog.exec()

    def closeEvent(self,event):
        if self.thread is not None:
            self.closing=True;self.request_cancel();event.ignore()
        elif self.update_thread is not None:
            self.closing=True;event.ignore()
        else:event.accept()


def main():
    app=QApplication(sys.argv)
    app.setApplicationName('TV Converter');app.setApplicationVersion(__version__)
    app.setOrganizationName('TV Converter')
    assets = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1]))/'assets'
    icon = assets/'tv_converter.png'
    if not icon.is_file():
        icon = Path(__file__).resolve().parents[1]/'packaging/tv_converter.png'
    if icon.is_file():
        app.setWindowIcon(QIcon(str(icon)))
    if sys.platform.startswith('linux'):
        from .desktop import DESKTOP_ID
        app.setDesktopFileName(DESKTOP_ID)
    try:
        tools=Tools.discover()
    except Exception as exc:
        QMessageBox.critical(None,'TV Converter',str(exc));return 1
    if '--self-test-tools' in sys.argv:
        runner=Runner()
        for name in ('ffmpeg','ffprobe','mkvmerge'):
            value=getattr(tools,name)
            runner.run([value,'--version' if name=='mkvmerge' else '-version'])
        return 0
    window=MainWindow(tools)
    if '--self-test-gui' in sys.argv or '--self-test-update-health' in sys.argv:
        assert not app.windowIcon().isNull(), 'Packaged app icon is missing'
        assert window.audio_format.count() == 4
        assert window.audio_options().codec == 'ac3'
        window.audio_format.setCurrentIndex(3)
        assert not window.audio_bitrate.isEnabled()
        assert not window.audio_channels.isEnabled()
        window.close()
        if '--self-test-update-health' in sys.argv:
            report_ready(sys.argv[sys.argv.index('--self-test-update-health')+1])
        return 0
    window.show()
    if '--update-failed' in sys.argv:
        failed_plan = sys.argv[sys.argv.index('--update-failed')+1]
        QTimer.singleShot(500, lambda:window.show_saved_update_error(failed_plan))
    if '--updated-from' in sys.argv:
        plan_path = sys.argv[sys.argv.index('--updated-from')+1]
        def confirm_startup():
            if window.update_thread is not None:
                QTimer.singleShot(100, confirm_startup)
                return
            report_ready(plan_path)
            QTimer.singleShot(10000, lambda:cleanup_update(plan_path))
        QTimer.singleShot(2500, confirm_startup)
    if '--resume-update' in sys.argv:
        if not is_windows() or not is_admin():
            window.show_update_error('Administrator permission was not granted. The update was not installed.')
        else:
            window.resume_update_version = sys.argv[sys.argv.index('--resume-update')+1]
            QTimer.singleShot(100, lambda:window.check_updates(silent=False))
    else:
        QTimer.singleShot(2000, lambda:window.check_updates(silent=True))
    return app.exec()
