import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from tv_converter import update_diagnostics as d, windows_update as w
from tv_converter.desktop import install_shortcut, escape_value


class UpdateDiagnosticsTests(unittest.TestCase):
    def test_platform_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            home=Path(temp);install=home/'TVConverter';install.mkdir()
            with patch.object(Path,'home',return_value=home):
                with patch.object(d.sys,'platform','darwin'):
                    self.assertEqual(next(d.log_candidates(install)),home/'Library/Logs/TVConverter/updates')
                with patch.object(d.sys,'platform','win32'):
                    self.assertEqual(next(d.log_candidates(install)),install/'logs/updates')
                    install.rmdir()
                    self.assertNotEqual(next(d.log_candidates(install)),install/'logs/updates')
                with patch.object(d.sys,'platform','linux'),patch.dict(os.environ,{'XDG_STATE_HOME':str(home/'state')}):
                    self.assertEqual(next(d.log_candidates()),home/'state/tv_converter/logs/updates')

    def test_failure_report_fallback_and_startup_output(self):
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp);blocked=base/'file';blocked.touch()
            startup=base/'startup.log';startup.write_text('DLL missing: Проба',encoding='utf-8')
            with patch.object(d,'log_candidates',return_value=iter([blocked,base/'logs'])):
                path=d.save_report(stage='starting app',error=PermissionError('access denied'),
                    plan={'version':'1.3.5','nonce':'secret','startup_log':str(startup)})
            report=json.loads(Path(path).read_text(encoding='utf-8'))
            self.assertEqual(report['error'],'access denied')
            self.assertIn('DLL missing',report['startup_output'])
            self.assertIn('PermissionError',report['traceback'])
            self.assertNotIn('nonce',report)

    def test_windows_permission_probe_and_cleanup(self):
        with tempfile.TemporaryDirectory() as temp:
            install=Path(temp)/'TVConverter';install.mkdir()
            with patch.object(w,'is_windows',return_value=True):
                self.assertFalse(w.elevation_required(install))
                self.assertEqual(list(install.iterdir()),[])
                self.assertEqual(list(Path(temp).iterdir()),[install])
                with patch.object(w.tempfile,'TemporaryDirectory',side_effect=PermissionError('denied')):
                    self.assertTrue(w.elevation_required(install))
                with patch.object(w.tempfile,'TemporaryDirectory',side_effect=OSError('disk problem')):
                    with self.assertRaisesRegex(OSError,'disk problem'):w.elevation_required(install)

    def test_linux_shortcut_uses_actual_portable_folder(self):
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp).resolve()
            # Reserved shell characters must remain literal in Exec.
            name='TV Converter Проба % $' if os.name=='nt' else 'TV Converter Проба % $"'
            root=base/name;root.mkdir()
            (root/'TVConverter').touch();(root/'tv_converter.png').touch()
            with patch.dict(os.environ,{'XDG_DATA_HOME':str(base/'data')}):
                path=install_shortcut(root)
            text=path.read_text(encoding='utf-8')
            self.assertIn('Name=TV Converter',text)
            self.assertIn('%%',text)
            self.assertIn('Icon='+escape_value(root/'tv_converter.png'),text)
            self.assertEqual(path.parent,base/'data/applications')
