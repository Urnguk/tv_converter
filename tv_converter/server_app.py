"""Normal server application: settings, status and queue, with optional tray use."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from PySide6.QtCore import QLockFile, QTimer, Qt, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QIcon, QKeySequence
from PySide6.QtNetwork import QAbstractSocket, QLocalServer, QLocalSocket, QNetworkInterface
from PySide6.QtWidgets import (QApplication,QCheckBox,QFormLayout,QGroupBox,QHBoxLayout,
    QLabel,QLineEdit,QMainWindow,QMenu,QMessageBox,QPlainTextEdit,QPushButton,QSpinBox,
    QSystemTrayIcon,QTreeWidget,QTreeWidgetItem,QVBoxLayout,QWidget)
from . import __version__
from .server import state_directory
from .server_runtime import Settings,Runtime,password_for,confirm_startup,private_write


def login_startup(enabled,state):
    """Change only this application's per-user login entry."""
    if not getattr(sys,'frozen',False):
        if enabled:raise ValueError('Start at login is available in packaged builds.')
        return
    arguments=[str(Path(sys.executable).resolve()),'--state',str(Path(state).resolve())]
    if os.name=='nt':
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Run') as key:
            if enabled:winreg.SetValueEx(key,'TVConverterServer',0,winreg.REG_SZ,subprocess.list2cmdline(arguments))
            else:
                try:winreg.DeleteValue(key,'TVConverterServer')
                except FileNotFoundError:pass
    elif sys.platform=='darwin':
        import plistlib
        path=Path.home()/'Library/LaunchAgents/local.tvconverter.server.plist'
        if enabled:
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(plistlib.dumps({'Label':'local.tvconverter.server','ProgramArguments':arguments,'RunAtLoad':True}))
        else:path.unlink(missing_ok=True)
    else:
        from .desktop import quote_exec
        folder=Path(os.environ.get('XDG_CONFIG_HOME',Path.home()/'.config'))/'autostart'
        path=folder/'local.tvconverter.server.desktop'
        if enabled:
            folder.mkdir(parents=True,exist_ok=True)
            path.write_text('[Desktop Entry]\nType=Application\nName=TV Converter Server\nTerminal=false\nExec='+' '.join(quote_exec(a) for a in arguments)+'\n')
        else:path.unlink(missing_ok=True)


def network_addresses(port):
    values=[]
    flags=QNetworkInterface.InterfaceFlag
    for interface in QNetworkInterface.allInterfaces():
        status=interface.flags()
        if not (status & flags.IsUp and status & flags.IsRunning) or status & flags.IsLoopBack:continue
        priority=0 if interface.type().name in ('Ethernet','Wifi') else 1
        for entry in interface.addressEntries():
            address=entry.ip()
            if address.protocol()!=QAbstractSocket.NetworkLayerProtocol.IPv4Protocol or address.isLoopback():continue
            value=address.toString()
            if value and value!='0.0.0.0':values.append((2 if value.startswith('169.254.') else priority,f'http://{value}:{port}'))
    return list(dict.fromkeys(url for _,url in sorted(values)))


class Window(QMainWindow):
    def __init__(self,state=None,*,tools=None,auto_start=True,updated_from=None,update_failed=None):
        super().__init__()
        self.state=Path(state or state_directory()).expanduser().resolve();self.state.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.runtime=None;self.tools=tools;self.pending_install=None;self.quitting=False;self.stopping=False
        self.updated_from=updated_from;self.update_failed=update_failed;self.last_jobs=None;self.login_configured=False
        self.setWindowTitle(f'TV Converter Server {__version__}');self.resize(820,680)
        outer=QWidget();layout=QVBoxLayout(outer);layout.setContentsMargins(22,18,22,18);layout.setSpacing(12);self.setCentralWidget(outer)
        title=QLabel('TV Converter Server');font=title.font();font.setPointSize(22);font.setBold(True);title.setFont(font);layout.addWidget(title)
        layout.addWidget(QLabel('Choose folders and conversion settings in the web interface for each job.'))
        self.settings_box=QGroupBox('Server settings');form=QFormLayout(self.settings_box)
        self.port=QSpinBox();self.port.setRange(1,65535);self.port.setValue(8686);form.addRow('Port',self.port)
        self.password=QLineEdit();self.password.setEchoMode(QLineEdit.EchoMode.Password);self.password.setPlaceholderText('At least 12 characters')
        password_row=QHBoxLayout();password_row.addWidget(self.password)
        self.show_password=QCheckBox('Show');self.show_password.toggled.connect(lambda yes:self.password.setEchoMode(QLineEdit.EchoMode.Normal if yes else QLineEdit.EchoMode.Password));password_row.addWidget(self.show_password)
        self.copy_password=QPushButton('Copy');self.copy_password.clicked.connect(lambda:QApplication.clipboard().setText(self.password.text()));password_row.addWidget(self.copy_password)
        form.addRow('Web password',password_row)
        self.lan=QCheckBox('Allow other devices on this network');form.addRow(self.lan)
        self.hosts=QLineEdit();self.hosts.setPlaceholderText('Optional, for example mediaserver');form.addRow('Additional host names',self.hosts)
        self.start_on_launch=QCheckBox('Start the server when this app opens');form.addRow(self.start_on_launch)
        self.start_on_login=QCheckBox('Open this app at login');self.start_on_login.setEnabled(bool(getattr(sys,'frozen',False)));form.addRow(self.start_on_login)
        self.save=QPushButton('Save settings');self.save.clicked.connect(self.save_settings);form.addRow(self.save)
        layout.addWidget(self.settings_box)
        actions=QHBoxLayout();self.start=QPushButton('Start server');self.start.clicked.connect(self.start_server);actions.addWidget(self.start)
        self.stop=QPushButton('Stop server');self.stop.clicked.connect(self.stop_server);actions.addWidget(self.stop)
        self.open_web=QPushButton('Open web interface');self.open_web.clicked.connect(self.open_browser);actions.addWidget(self.open_web)
        self.copy_address=QPushButton('Copy network address');self.copy_address.clicked.connect(self.copy_url);actions.addWidget(self.copy_address)
        layout.addLayout(actions)
        self.status=QLabel('Stopped');self.status.setTextFormat(Qt.TextFormat.PlainText);self.status.setWordWrap(True);layout.addWidget(self.status)
        self.addresses=QPlainTextEdit();self.addresses.setReadOnly(True);self.addresses.setMaximumHeight(76);layout.addWidget(self.addresses)
        self.queue=QTreeWidget();self.queue.setHeaderLabels(['Job','Status','Progress']);self.queue.setRootIsDecorated(False);self.queue.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection);layout.addWidget(self.queue,1)
        controls=QHBoxLayout()
        for label,action in [('Resume queue','resume'),('Pause queue','pause'),('Move up','up'),('Move down','down'),('Run next','next'),('Switch now','switch'),('Cancel','cancel')]:
            button=QPushButton(label);button.clicked.connect(lambda checked=False,a=action:self.control(a));controls.addWidget(button)
        layout.addLayout(controls)
        self.notice=QLabel('');self.notice.setTextFormat(Qt.TextFormat.PlainText);self.notice.setWordWrap(True);layout.addWidget(self.notice)
        logs=QPushButton('Open logs / settings folder');logs.clicked.connect(lambda:QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.state))));layout.addWidget(logs)
        self.tray=QSystemTrayIcon(QApplication.windowIcon(),self);self.tray.setToolTip('TV Converter Server')
        menu=QMenu(self);show=menu.addAction('Show server');show.triggered.connect(self.show_window)
        web=menu.addAction('Open web interface');web.triggered.connect(self.open_browser);menu.addSeparator();tray_quit=menu.addAction('Quit');tray_quit.setMenuRole(QAction.MenuRole.NoRole);tray_quit.triggered.connect(self.request_quit)
        self.tray.setContextMenu(menu);self.tray.activated.connect(lambda reason:self.show_window() if reason==QSystemTrayIcon.ActivationReason.Trigger else None)
        app_menu=self.menuBar().addMenu('Server');quit_action=app_menu.addAction('Quit');quit_action.setMenuRole(QAction.MenuRole.QuitRole);quit_action.setShortcut(QKeySequence.StandardKey.Quit);quit_action.triggered.connect(self.request_quit)
        if sys.platform.startswith('linux') and getattr(sys,'frozen',False):
            shortcut=app_menu.addAction('Add to application menu')
            def install_shortcut():
                try:
                    from .desktop import install_shortcut
                    install_shortcut(server=True);self.notice.setText('Application-menu shortcut added.')
                except Exception as exc:self.notice.setText(str(exc))
            shortcut.triggered.connect(install_shortcut)
        if QSystemTrayIcon.isSystemTrayAvailable():self.tray.show()
        configured=(self.state/'app.json').exists()
        try:
            settings=Settings.load(self.state);self.port.setValue(settings.port);self.lan.setChecked(settings.lan)
            self.hosts.setText(', '.join(settings.hosts));self.start_on_launch.setChecked(settings.start_on_launch);self.start_on_login.setChecked(settings.start_on_login)
            self.login_configured=settings.start_on_login
            self.password.setText(password_for(self.state))
        except Exception as exc:self.notice.setText('Could not load saved settings: '+str(exc));configured=False
        self.timer=QTimer(self);self.timer.timeout.connect(self.refresh);self.timer.start(250);self.refresh()
        if auto_start and configured and self.start_on_launch.isChecked():QTimer.singleShot(0,self.start_server)
        elif updated_from:
            QTimer.singleShot(0,lambda:confirm_startup_dummy(updated_from))

    def settings(self):
        value=Settings(self.port.value(),self.lan.isChecked(),self.start_on_launch.isChecked(),self.start_on_login.isChecked(),[h.strip().lower() for h in self.hosts.text().split(',') if h.strip()])
        value.validate();return value

    def save_settings(self):
        try:
            settings=self.settings()
            if len(self.password.text())<12:raise ValueError('Use a password of at least 12 characters.')
            self.apply_login_setting(settings);private_write(self.state/'password.txt',self.password.text()+'\n');settings.save(self.state);self.notice.setText('Settings saved.')
        except Exception as exc:self.notice.setText(str(exc))

    def apply_login_setting(self,settings):
        if settings.start_on_login or self.login_configured:login_startup(settings.start_on_login,self.state)
        self.login_configured=settings.start_on_login

    def start_server(self):
        if self.runtime:return
        runtime=None
        try:
            settings=self.settings()
            runtime=Runtime(self.state,host='0.0.0.0' if settings.lan else '127.0.0.1',port=settings.port,password=self.password.text(),hosts=[socket.gethostname(),*settings.hosts],tools=self.tools)
            self.apply_login_setting(settings);settings.save(self.state)
            runtime.start();self.runtime=runtime;self.last_jobs=None
            confirm_startup(runtime,self.updated_from,self.update_failed);self.updated_from=None;self.update_failed=None
            self.notice.setText('');self.refresh()
        except Exception as exc:
            if runtime:runtime.stop()
            self.notice.setText('Could not start server: '+str(exc));self.refresh()

    def stop_server(self):
        if not self.runtime:return
        if self.runtime.queue.active and QMessageBox.question(self,'Stop server?','The current conversion will be cancelled. Queued jobs will remain.',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
        self.stopping=True;self.runtime.request_stop();self.refresh()

    def refresh(self):
        runtime=self.runtime
        if runtime and runtime.done.is_set():
            runtime.thread.join()
            self.pending_install=runtime.http.pending_install
            error=runtime.error;self.runtime=None;self.stopping=False
            if error:self.notice.setText(error)
            if self.pending_install:self.quitting=True;QApplication.instance().quit();return
            if self.quitting:QApplication.instance().quit();return
        running=self.runtime is not None
        self.start.setEnabled(not running);self.stop.setEnabled(running and not self.stopping)
        for control in (self.port,self.lan,self.hosts,self.start_on_launch,self.save):control.setEnabled(not running)
        self.start_on_login.setEnabled(not running and bool(getattr(sys,'frozen',False)))
        self.password.setReadOnly(running);self.open_web.setEnabled(running and not self.stopping);self.copy_address.setEnabled(running and self.lan.isChecked())
        if not running:
            self.status.setText('Stopped');self.addresses.clear();return
        self.status.setText('Stopping…' if self.stopping else ('Running · queue paused' if runtime.queue.paused else 'Running'))
        urls=[runtime.url]+(network_addresses(runtime.http.server_port) if self.lan.isChecked() else [])
        address_text='This computer: '+urls[0]+ ('\nOther devices: '+', '.join(urls[1:]) if len(urls)>1 else '')
        if self.addresses.toPlainText()!=address_text:self.addresses.setPlainText(address_text)
        if not runtime.done.is_set():
            try:jobs=runtime.queue.jobs()
            except Exception:return
            if jobs!=self.last_jobs:
                selected={i.data(0,Qt.ItemDataRole.UserRole) for i in self.queue.selectedItems()};self.queue.clear()
                for job in jobs:
                    item=QTreeWidgetItem([job['name'],job['state'],f"{round(job['progress']*100)}%"]);item.setData(0,Qt.ItemDataRole.UserRole,job['id']);self.queue.addTopLevelItem(item);item.setSelected(job['id'] in selected)
                self.last_jobs=jobs
        if runtime.http.update_error:self.notice.setText(runtime.http.update_error)

    def control(self,action):
        if not self.runtime or self.stopping:return
        if action=='switch' and self.runtime.queue.active:
            if QMessageBox.question(self,'Switch jobs?','The current conversion will restart from the beginning when its turn returns. Switch now?',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
        try:self.runtime.queue.control(action,[i.data(0,Qt.ItemDataRole.UserRole) for i in self.queue.selectedItems()]);self.refresh()
        except Exception as exc:self.notice.setText(str(exc))

    def open_browser(self):
        if self.runtime and not self.stopping:QDesktopServices.openUrl(QUrl(self.runtime.url))

    def copy_url(self):
        if self.runtime:
            addresses=network_addresses(self.runtime.http.server_port)
            QApplication.clipboard().setText(addresses[0] if addresses else self.runtime.url)

    def show_window(self):self.showNormal();self.raise_();self.activateWindow()

    def request_quit(self):
        if self.runtime and self.runtime.queue.active:
            if QMessageBox.question(self,'Quit server?','The current conversion will be cancelled. Quit?',QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
        self.quitting=True
        if self.runtime:self.stopping=True;self.runtime.request_stop()
        else:QApplication.instance().quit()

    def closeEvent(self,event):
        if not self.quitting and self.runtime and self.tray.isVisible():self.hide();event.ignore();return
        if self.runtime:self.request_quit();event.ignore()
        else:event.accept()

    def dispose(self):
        self.timer.stop();self.timer.timeout.disconnect();self.tray.hide()
        if self.runtime:self.runtime.stop();self.runtime=None
        self.quitting=True;self.close()


def confirm_startup_dummy(path):
    from .self_update import report_ready,cleanup_update
    report_ready(path);QTimer.singleShot(10000,lambda:cleanup_update(path))


def main(argv=None):
    parser=argparse.ArgumentParser();parser.add_argument('--state',type=Path,default=state_directory())
    parser.add_argument('--updated-from');parser.add_argument('--update-failed');parser.add_argument('--self-test-server-gui',type=Path)
    a=parser.parse_args(argv);app=QApplication.instance() or QApplication(sys.argv[:1]);app.setApplicationName('TV Converter Server')
    icon=Path(getattr(sys,'_MEIPASS',Path(__file__).resolve().parents[1]))/'assets/tv_converter.png'
    if not icon.exists():icon=Path(__file__).resolve().parents[1]/'packaging/tv_converter.png'
    app.setWindowIcon(QIcon(str(icon)))
    temporary=tempfile.TemporaryDirectory() if a.self_test_server_gui else None
    state=Path(temporary.name) if temporary else a.state.expanduser().resolve();state.mkdir(parents=True,exist_ok=True,mode=0o700)
    lock=QLockFile(str(state/'app.lock'));lock.setStaleLockTime(0)
    name='TVConverterServer-'+hashlib.sha256(str(state).encode()).hexdigest()[:20]
    if not lock.tryLock(0):
        client=QLocalSocket();client.connectToServer(name)
        if client.waitForConnected(1000):client.write(b'show');client.waitForBytesWritten(1000);client.disconnectFromServer()
        else:QMessageBox.information(None,'TV Converter Server','The server application is already running. Check the system tray or menu bar.')
        return 0
    receiver=QLocalServer();QLocalServer.removeServer(name);receiver.listen(name)
    window=Window(state,auto_start=not temporary,updated_from=a.updated_from,update_failed=a.update_failed)
    def show_existing():
        client=receiver.nextPendingConnection()
        if client:client.close();client.deleteLater()
        window.show_window()
    receiver.newConnection.connect(show_existing);window.show()
    if temporary:
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        window.port.setValue(port);window.lan.setChecked(False)
        def verify():
            window.start_server()
            if not window.runtime:
                a.self_test_server_gui.write_text(json.dumps({'error':window.notice.text()}));app.exit(1);return
            a.self_test_server_gui.write_text(json.dumps({'port':window.runtime.http.server_port,'gui':True,'roots':window.runtime.queue.roots,'url':window.runtime.url}))
            QTimer.singleShot(250,window.request_quit)
        QTimer.singleShot(0,verify)
    result=app.exec()
    window.dispose()
    receiver.close();lock.unlock()
    if temporary:temporary.cleanup()
    if window.pending_install:
        from .self_update import spawn_helper
        spawn_helper(window.pending_install)
    return result
