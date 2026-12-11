"""Exercise update worker results on the Qt UI thread without network calls."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import time
import unittest
from unittest.mock import patch
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication
from tv_converter.core import Tools
from tv_converter.gui import MainWindow
from tv_converter.updates import Update


class GuiUpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.window=MainWindow(Tools('ffmpeg','ffprobe','mkvmerge'))

    def wait_for_worker(self):
        deadline=time.monotonic()+5
        while self.window.update_thread is not None and time.monotonic()<deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.app.processEvents()
        self.assertIsNone(self.window.update_thread)

    def tearDown(self):
        self.wait_for_worker()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def test_silent_update_sets_offer_without_interrupting_conversion(self):
        update=Update('1.4','https://github.com/Urnguk/tv_converter/releases/tag/v1.4')
        with patch('tv_converter.gui.check_for_update',return_value=update), \
             patch('tv_converter.gui.QMessageBox.question') as popup:
            self.window.check_updates(silent=True)
            self.wait_for_worker()
            self.assertEqual(self.window.available_update,update)
            self.assertEqual(self.window.update_button.text(),'Update 1.4 available')
            self.assertTrue(self.window.update_button.isEnabled())
            popup.assert_not_called()

    def test_manual_result_is_handled_on_ui_thread(self):
        def show(*args):
            self.assertEqual(QThread.currentThread(),self.app.thread())
        with patch('tv_converter.gui.check_for_update',return_value=None), \
             patch('tv_converter.gui.QMessageBox.information',side_effect=show) as popup:
            self.window.check_updates()
            self.wait_for_worker()
            popup.assert_called_once()

    def test_offline_background_check_is_silent(self):
        with patch('tv_converter.gui.check_for_update',side_effect=OSError('offline')), \
             patch('tv_converter.gui.QMessageBox.information') as popup:
            self.window.check_updates(silent=True)
            self.wait_for_worker()
            popup.assert_not_called()
            self.assertTrue(self.window.update_button.isEnabled())

    def test_close_waits_for_network_worker_to_finish(self):
        def slow_check(version):
            time.sleep(.05)
            return None
        with patch('tv_converter.gui.check_for_update',side_effect=slow_check):
            self.window.check_updates(silent=True)
            self.window.close()
            self.assertTrue(self.window.closing)
            self.wait_for_worker()
