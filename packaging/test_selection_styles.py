"""Click selection controls using every Qt style available on the build OS."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT/'tests'))
from test_gui import GuiUpdateTests
from PySide6.QtWidgets import QApplication, QStyleFactory

app = QApplication.instance() or QApplication([])
checks = (
    'test_non_english_languages_can_be_checked_with_mouse',
    'test_individual_episode_checkboxes_and_bulk_buttons_stay_in_sync',
    'test_select_only_second_unlabelled_avi_audio_with_mouse',
    'test_default_and_row_click_keep_checkboxes_in_sync',
)
for style in QStyleFactory.keys():
    print(f'Testing selection controls: {sys.platform}, {style}', flush=True)
    app.setStyle(style)
    suite = unittest.TestSuite(GuiUpdateTests(name) for name in checks)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise SystemExit(1)
print('All available platform styles passed.', flush=True)
