import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import http.client
import json
from pathlib import Path
import socket
import tempfile
import time
import unittest
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QCoreApplication,QEvent
from tv_converter.core import Tools
from tv_converter.server_app import Window
from tv_converter.server_runtime import Settings,Runtime


def available_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));return sock.getsockname()[1]


class ServerApplicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.state=Path(self.temp.name)/'state'
        self.tools=Tools('ffmpeg','ffprobe','mkvmerge')
        self.window=Window(self.state,tools=self.tools,auto_start=False)
        self.window.lan.setChecked(False);self.window.port.setValue(available_port())
    def tearDown(self):
        self.window.dispose();self.window.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete);self.app.processEvents();self.temp.cleanup()
    def test_first_run_needs_no_folders_and_uses_gui_port(self):
        port=self.window.port.value();self.window.start_server()
        self.assertIsNotNone(self.window.runtime,self.window.notice.text())
        self.assertIsNone(self.window.runtime.queue.roots)
        c=http.client.HTTPConnection('127.0.0.1',port,timeout=3);c.request('GET','/');r=c.getresponse();self.assertEqual(r.status,200);self.assertIn(b'TV Converter',r.read());c.close()
        self.assertEqual(Settings.load(self.state).port,port)
        self.assertGreaterEqual(len(self.window.password.text()),12)
        self.assertTrue(self.window.password.isReadOnly());self.assertTrue(self.window.copy_password.isEnabled())
        self.assertFalse(self.window.port.isEnabled())
        self.window.copy_password.click();self.assertEqual(self.app.clipboard().text(),self.window.password.text())
    def test_port_conflict_is_visible_and_can_be_fixed_in_gui(self):
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0));sock.listen();self.window.port.setValue(sock.getsockname()[1]);self.window.start_server()
            self.assertIsNone(self.window.runtime);self.assertIn('Could not start',self.window.notice.text())
        self.window.port.setValue(available_port());self.window.start_server();self.assertIsNotNone(self.window.runtime,self.window.notice.text())
    def test_saved_settings_restart_without_command_line(self):
        self.window.start_server();port=self.window.port.value();self.window.runtime.stop();self.window.runtime=None
        other=Window(self.state,tools=self.tools)
        try:
            self.app.processEvents();self.assertIsNotNone(other.runtime,other.notice.text());self.assertEqual(other.runtime.http.server_port,port)
        finally:
            other.dispose();other.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete);self.app.processEvents()
    def test_stop_releases_port_without_blocking_qt(self):
        self.window.start_server();port=self.window.port.value();self.window.stop_server()
        deadline=time.monotonic()+3
        while self.window.runtime and time.monotonic()<deadline:self.window.refresh();self.app.processEvents();time.sleep(.01)
        self.assertIsNone(self.window.runtime)
        with socket.socket() as sock:sock.bind(('127.0.0.1',port))
    def test_invalid_password_stays_in_settings_window(self):
        self.window.password.setText('short');self.window.start_server()
        self.assertIsNone(self.window.runtime);self.assertIn('12 characters',self.window.notice.text());self.assertTrue(self.window.start.isEnabled())
    def test_save_keeps_password_without_starting_server(self):
        self.window.password.setText('saved-test-password');self.window.save_settings()
        self.assertIsNone(self.window.runtime)
        self.assertEqual((self.state/'password.txt').read_text().strip(),'saved-test-password')
    def test_normal_filesystem_browsing_without_preselected_roots(self):
        self.window.start_server();queue=self.window.runtime.queue
        self.assertTrue(queue.browse()['roots']);media=Path(self.temp.name)/'different-job-folder';media.mkdir()
        self.assertEqual(queue.browse(str(media))['path'],str(media.resolve()))
        with self.assertRaises(PermissionError):queue.path(self.state)
    def test_password_is_not_written_into_preferences(self):
        self.window.start_server();raw=(self.state/'app.json').read_text()
        self.assertNotIn(self.window.password.text(),raw)
        self.assertEqual((self.state/'password.txt').read_text().strip(),self.window.password.text())
        if os.name!='nt':self.assertEqual((self.state/'password.txt').stat().st_mode & 0o777,0o600)
    def test_repeated_window_start_stop_and_cleanup(self):
        for n in range(20):
            other=Window(Path(self.temp.name)/str(n),tools=self.tools,auto_start=False)
            try:
                other.lan.setChecked(False);other.port.setValue(available_port());other.start_server()
                self.assertIsNotNone(other.runtime,other.notice.text())
                other.stop_server()
                deadline=time.monotonic()+3
                while other.runtime and time.monotonic()<deadline:other.refresh();self.app.processEvents();time.sleep(.005)
                self.assertIsNone(other.runtime)
            finally:
                other.dispose();other.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete);self.app.processEvents()


class ServerSettingsTests(unittest.TestCase):
    def test_invalid_values_rejected(self):
        for value in [Settings(port=0),Settings(port=65536),Settings(port=True),Settings(hosts=['bad/name']),Settings(lan='yes')]:
            with self.assertRaises(ValueError):value.validate()
