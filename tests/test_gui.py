"""Exercise update worker results on the Qt UI thread without network calls."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import time
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtCore import QThread, Qt, QPoint, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox
from tv_converter.core import Tools, Media, Track, Selection, make_plans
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

    def test_protected_update_requests_admin_before_download(self):
        update=Update('1.3.5','https://github.com/release')
        with patch('tv_converter.gui.app_root',return_value=Path('/app')), \
             patch('tv_converter.gui.elevation_required',return_value=True), \
             patch('tv_converter.gui.is_admin',return_value=False), \
             patch('tv_converter.gui.run_elevated') as elevated, \
             patch('tv_converter.gui.prepare_update') as prepare:
            self.window.begin_update(update)
            self.assertEqual(elevated.call_args.args[1],['--resume-update','1.3.5'])
            prepare.assert_not_called()
            self.assertTrue(self.window.closing)

    def test_cancelled_admin_request_keeps_current_app(self):
        from tv_converter.core import Cancelled
        update=Update('1.3.5','https://github.com/release')
        with patch('tv_converter.gui.app_root',return_value=Path('/app')), \
             patch('tv_converter.gui.elevation_required',return_value=True), \
             patch('tv_converter.gui.is_admin',return_value=False), \
             patch('tv_converter.gui.run_elevated',side_effect=Cancelled('Permission cancelled')), \
             patch.object(self.window,'show_update_error') as error, \
             patch('tv_converter.gui.prepare_update') as prepare:
            self.window.begin_update(update)
            self.assertFalse(self.window.closing)
            error.assert_called_once_with('Permission cancelled')
            prepare.assert_not_called()

    def test_error_dialog_copies_the_actual_report(self):
        with tempfile.TemporaryDirectory() as temp:
            report=Path(temp)/'failure.json';report.write_text('Actual Windows error 32',encoding='utf-8')
            def copy():
                for dialog in self.window.findChildren(QMessageBox):
                    for button in dialog.buttons():
                        if button.text()=='Copy details':
                            button.click()
                            dialog.accept()
                            return
            QTimer.singleShot(0,copy)
            self.window.show_update_error('Update failed',str(report))
            self.assertEqual(self.app.clipboard().text(),'Actual Windows error 32')

    def test_repeated_update_and_job_cleanup(self):
        with patch('tv_converter.gui.check_for_update',return_value=None):
            for _ in range(150):
                self.window.check_updates(silent=True)
                self.wait_for_worker()
                self.window.launch(lambda cancel,emit: None,lambda result:None)
                self.wait_for_job()
        self.assertIsNone(self.window.worker)
        self.assertIsNone(self.window.update_worker)

    def show_unlabelled_avi(self):
        self.window.media = [Media(Path('/input/two-audio.avi'), (
            Track(0, 'video', 'mpeg4'), Track(1, 'audio', 'ac3'),
            Track(2, 'audio', 'ac3')), 6, (), {}, 0, 0)]
        self.window.reference = Selection((), (), None, None)
        self.window.episode.addItem('two-audio.avi')
        self.window.advanced.setChecked(True)
        self.window.show()
        self.app.processEvents()

    def test_select_only_second_unlabelled_avi_audio_with_mouse(self):
        self.show_unlabelled_avi()
        second = self.window.tracks.topLevelItem(1)
        self.assertIn('Audio 2:', second.text(1))
        check = self.window.tracks.itemWidget(second, 0)
        self.assertTrue(check.isVisible())
        QTest.mouseClick(check, Qt.MouseButton.LeftButton)
        self.assertEqual(self.window.reference.audio, (2,))
        with tempfile.TemporaryDirectory() as output:
            plans = make_plans(self.window.media, output,
                               reference_selection=self.window.reference)
        self.assertEqual(plans[0].selection.audio, (2,))
        self.assertNotIn('select at least', self.window.track_hint.text().lower())

    def test_default_and_row_click_keep_checkboxes_in_sync(self):
        self.show_unlabelled_avi()
        first, second = [self.window.tracks.topLevelItem(i) for i in range(2)]
        for row in (first, second):
            QTest.mouseClick(self.window.tracks.itemWidget(row, 2), Qt.MouseButton.LeftButton)
        self.assertFalse(self.window.tracks.itemWidget(first, 2).isChecked())
        self.assertEqual(self.window.reference.default_audio, 2)
        self.window.track_clicked(second, 1)
        self.assertFalse(self.window.tracks.itemWidget(second, 0).isChecked())
        self.assertFalse(self.window.tracks.itemWidget(second, 2).isChecked())
        self.assertEqual(self.window.reference.audio, (1,))

    def wait_for_job(self):
        deadline = time.monotonic() + 5
        while self.window.thread is not None and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertIsNone(self.window.thread)

    def test_completion_callback_runs_on_ui_thread(self):
        seen = []
        self.window.launch(lambda cancel, emit: 'result',
                           lambda result: seen.append((result, QThread.currentThread())))
        self.wait_for_job()
        self.assertEqual(seen, [('result', self.app.thread())])

    def test_scan_creates_track_controls_on_ui_thread(self):
        self.show_unlabelled_avi()
        media = self.window.media[0]
        threads = []
        original = self.window.populate_languages
        def populate():
            threads.append(QThread.currentThread())
            original()
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder)/'two-audio.avi').touch()
            self.window.input.setText(folder)
            with patch('tv_converter.gui.probe', return_value=media), \
                 patch.object(self.window, 'populate_languages', side_effect=populate):
                self.window.scan_folder()
                self.wait_for_job()
        self.assertEqual(threads, [self.app.thread()])
        self.assertEqual(self.window.tracks.topLevelItemCount(), 2)
        self.assertTrue(self.window.tracks.itemWidget(self.window.tracks.topLevelItem(1), 0).isVisible())

    def test_non_english_languages_can_be_checked_with_mouse(self):
        self.window.media = [Media(Path('/input/episode.mkv'), (
            Track(0, 'video', 'h264'), Track(1, 'audio', 'aac', lang='eng'),
            Track(2, 'audio', 'aac', lang='rus'), Track(3, 'subtitle', 'subrip', lang='rus')),
            6, (), {}, 0, 0)]
        self.window.reference = Selection((), (), None, None)
        self.window.episode.addItem('episode.mkv')
        self.window.populate_languages()
        self.window.show(); self.app.processEvents()
        for view in (self.window.audio_languages, self.window.subtitle_languages):
            item = next(view.item(i) for i in range(view.count())
                        if view.item(i).data(Qt.ItemDataRole.UserRole) == 'rus')
            check = view.itemWidget(item)
            self.assertTrue(check.isVisible())
            QTest.mouseClick(check, Qt.MouseButton.LeftButton, pos=QPoint(10, check.height()//2))
            self.assertIn('rus', self.window.selected_languages(view))
        english = next(self.window.audio_languages.item(i)
                       for i in range(self.window.audio_languages.count())
                       if self.window.audio_languages.item(i).data(Qt.ItemDataRole.UserRole) == 'eng')
        check = self.window.audio_languages.itemWidget(english)
        QTest.mouseClick(check, Qt.MouseButton.LeftButton, pos=QPoint(10, check.height()//2))
        self.assertEqual(self.window.reference.audio, (2,))
        self.assertEqual(self.window.reference.subtitles, (3,))

    def test_individual_episode_checkboxes_and_bulk_buttons_stay_in_sync(self):
        media = Media(Path('/input/episode.mkv'), (Track(0, 'video', 'h264'),
            Track(1, 'audio', 'aac', lang='eng')), 6, (), {}, 0, 0)
        with tempfile.TemporaryDirectory() as folder:
            for name in ('one.mkv', 'two.mkv'):
                (Path(folder)/name).touch()
            self.window.input.setText(folder)
            with patch('tv_converter.gui.probe', return_value=media):
                self.window.scan_folder(); self.wait_for_job()
        self.window.show(); self.app.processEvents()
        row = self.window.queue.topLevelItem(1)
        check = self.window.queue.itemWidget(row, 0)
        def click():
            QTest.mouseClick(check, Qt.MouseButton.LeftButton, pos=QPoint(10, check.height()//2))
        click()
        self.assertEqual(self.window.selected_episode_indices(), [0])
        self.assertEqual(self.window.selection_count.text(), '1 of 2 episodes selected')
        self.window.set_all_episodes(False)
        self.assertFalse(check.isChecked())
        click()
        self.assertEqual(self.window.selected_episode_indices(), [1])
        self.window.set_all_episodes(True)
        self.assertTrue(check.isChecked())
        click()
        self.assertEqual(self.window.selected_episode_indices(), [0])
