import io
import json
from pathlib import Path
import os
import shutil
import stat
import tempfile
import threading
import unittest
from unittest.mock import patch, MagicMock
import zipfile
from tv_converter import self_update as u, update_diagnostics as d
from tv_converter.updates import Update
from tv_converter.core import ConversionError


class SelfUpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name).resolve()
        logs=patch.object(d,'log_candidates',side_effect=lambda install=None:iter([self.root/'logs']))
        logs.start();self.addCleanup(logs.stop)
        access=patch.object(u,'restore_install_access');access.start();self.addCleanup(access.stop)

    def tearDown(self):
        self.temp.cleanup()

    def test_server_restart_keeps_absolute_paths_and_drops_stale_update_flags(self):
        with patch.object(u.sys,'argv',['server','--root=movies','--state','state','--port','8686','--updated-from','old-plan']):
            args=u.restart_arguments()
        self.assertEqual(args,['--root='+str(Path('movies').resolve()),'--state',str(Path('state').resolve()),'--port','8686'])

    def install_tree(self):
        name='TVConverter.app' if u.sys.platform=='darwin' else 'TVConverter'
        install=self.root/name;exe=u.executable_in(install)
        exe.parent.mkdir(parents=True);exe.write_bytes(b'old app')
        return install

    def test_archive_preserves_executable_mode_and_rejects_traversal(self):
        archive=self.root/'safe.zip';info=zipfile.ZipInfo('TVConverter/TVConverter')
        info.external_attr=(stat.S_IFREG|0o755)<<16
        with zipfile.ZipFile(archive,'w') as z:z.writestr(info,b'app')
        u.extract_archive(archive,self.root/'extracted')
        self.assertEqual((self.root/'extracted/TVConverter/TVConverter').read_bytes(),b'app')
        if os.name!='nt':
            self.assertTrue((self.root/'extracted/TVConverter/TVConverter').stat().st_mode & 0o111)
        for i,name in enumerate(('../escape','/absolute','C:/drive','TVConverter/../../escape')):
            with self.subTest(name=name):
                archive=self.root/f'bad{i}.zip'
                with zipfile.ZipFile(archive,'w') as z:z.writestr(name,b'bad')
                with self.assertRaises(ConversionError):u.extract_archive(archive,self.root/f'out{i}')
        self.assertFalse((self.root/'escape').exists())

    @unittest.skipIf(os.name=='nt','Windows symlink creation requires privileges')
    def test_only_internal_symlinks_are_extracted(self):
        archive=self.root/'links.zip';info=zipfile.ZipInfo('TVConverter/link')
        info.external_attr=(stat.S_IFLNK|0o777)<<16
        with zipfile.ZipFile(archive,'w') as z:
            z.writestr('TVConverter/data',b'ok');z.writestr(info,'data')
        u.extract_archive(archive,self.root/'links')
        self.assertEqual((self.root/'links/TVConverter/link').read_bytes(),b'ok')
        with zipfile.ZipFile(self.root/'badlink.zip','w') as z:z.writestr(info,'../../escape')
        with self.assertRaises(ConversionError):u.extract_archive(self.root/'badlink.zip',self.root/'badlink')

    def test_transaction_replaces_app_only_after_parent_exits(self):
        install=self.install_tree()
        workspace=Path(tempfile.mkdtemp(prefix='.TVConverter-update-',dir=self.root))
        new=workspace/'new'/install.name;shutil.copytree(install,new)
        u.executable_in(new).write_bytes(b'new app')
        path=u.make_plan(install,new,workspace,self_test=True)
        plan=json.loads(path.read_text());plan['parent_pid']=0;path.write_text(json.dumps(plan))
        def healthy(*args,**kwargs):
            (workspace/'ready.json').write_text(json.dumps({'nonce':plan['nonce'],'version':plan['version']}))
            process=MagicMock();process.poll.return_value=None;return process
        previous=Path.cwd()
        try:
            os.chdir(install)
            with patch.object(u.subprocess,'Popen',side_effect=healthy) as start:
                self.assertEqual(u.apply_update(path),0)
                self.assertEqual(start.call_args.kwargs['cwd'],str(install.parent))
        finally:
            os.chdir(previous)
        self.assertEqual(u.executable_in(install).read_bytes(),b'new app')
        self.assertFalse((workspace/'backup').exists())
        self.assertEqual(json.loads(path.read_text())['state'],'complete')

    def test_helper_starts_outside_the_installed_app(self):
        install=self.install_tree()
        workspace=Path(tempfile.mkdtemp(prefix='.TVConverter-update-',dir=self.root))
        new=workspace/'new'/install.name;shutil.copytree(install,new)
        path=u.make_plan(install,new,workspace,self_test=True)
        with patch.object(u.subprocess,'Popen') as launch:
            u.spawn_helper(path)
        self.assertEqual(Path(launch.call_args.kwargs['cwd']),workspace)
        self.assertFalse(workspace.is_relative_to(install))

    def test_incomplete_legacy_startup_acknowledgment_is_retried(self):
        install=self.install_tree();workspace=Path(tempfile.mkdtemp(prefix='.TVConverter-update-',dir=self.root))
        new=workspace/'new'/install.name;shutil.copytree(install,new)
        path=u.make_plan(install,new,workspace,self_test=True)
        plan=json.loads(path.read_text());plan['parent_pid']=0;u.write_json(path,plan)
        timer=None
        def healthy(*args,**kwargs):
            nonlocal timer
            ack=workspace/'ready.json';ack.write_text('')
            timer=threading.Timer(.05,lambda:u.write_json(ack,{'nonce':plan['nonce'],'version':plan['version']}));timer.start()
            process=MagicMock();process.poll.return_value=None;return process
        try:
            with patch.object(u.subprocess,'Popen',side_effect=healthy):self.assertEqual(u.apply_update(path),0)
        finally:
            if timer:timer.join()
        self.assertEqual(json.loads(path.read_text())['state'],'complete')

    def test_windows_update_preserves_local_logs(self):
        install=self.install_tree()
        logs=install/'logs/updates';logs.mkdir(parents=True)
        (logs/'previous.json').write_text('previous error')
        workspace=Path(tempfile.mkdtemp(prefix='.TVConverter-update-',dir=self.root))
        new=workspace/'new'/install.name;new.mkdir(parents=True)
        exe=u.executable_in(new);exe.parent.mkdir(parents=True,exist_ok=True);exe.write_bytes(b'new')
        path=u.make_plan(install,new,workspace,self_test=True)
        plan=json.loads(path.read_text());plan['parent_pid']=0;path.write_text(json.dumps(plan))
        def healthy(*args,**kwargs):
            (workspace/'ready.json').write_text(json.dumps({'nonce':plan['nonce'],'version':plan['version']}))
            process=MagicMock();process.poll.return_value=None;return process
        with patch.object(u,'is_windows',return_value=True),patch.object(u.subprocess,'Popen',side_effect=healthy):
            self.assertEqual(u.apply_update(path),0)
        self.assertEqual((logs/'previous.json').read_text(),'previous error')

    def test_failed_start_restores_original_app(self):
        install=self.install_tree()
        workspace=Path(tempfile.mkdtemp(prefix='.TVConverter-update-',dir=self.root))
        new=workspace/'new'/install.name;shutil.copytree(install,new)
        u.executable_in(new).write_bytes(b'broken app')
        path=u.make_plan(install,new,workspace,self_test=True)
        plan=json.loads(path.read_text());plan['parent_pid']=0;path.write_text(json.dumps(plan))
        process=MagicMock();process.poll.return_value=1
        with patch.object(u.subprocess,'Popen',return_value=process):
            self.assertEqual(u.apply_update(path),1)
        self.assertEqual(u.executable_in(install).read_bytes(),b'old app')
        failed=json.loads(path.read_text())
        self.assertEqual(failed['state'],'failed')
        self.assertTrue(failed['old_version_kept'])
        report=json.loads(Path(failed['report']).read_text())
        self.assertIn('exited before confirming startup',report['error'])
        self.assertIn('previous version restored',report['steps'])

    def test_valid_download_stages_package_without_replacing_app(self):
        install=self.install_tree()
        buffer=io.BytesIO()
        relative=u.executable_in(Path(install.name)).as_posix()
        info=zipfile.ZipInfo(relative);info.external_attr=(stat.S_IFREG|0o755)<<16
        with zipfile.ZipFile(buffer,'w') as z:z.writestr(info,b'new app')
        artifact=buffer.getvalue()
        update=Update('1.4','https://github.com/download','package.zip',
                      len(artifact),u.hashlib.sha256(artifact).hexdigest())
        with patch.object(u.sys,'frozen',True,create=True),patch.object(u,'app_root',return_value=install), \
             patch.object(u,'urlopen',return_value=io.BytesIO(artifact)):
            path=Path(u.prepare_update(update,threading.Event()))
        plan=json.loads(path.read_text())
        self.assertEqual(plan['version'],'1.4')
        self.assertEqual(u.executable_in(Path(plan['new_root'])).read_bytes(),b'new app')
        self.assertEqual(u.executable_in(install).read_bytes(),b'old app')

    def test_corrupt_download_does_not_touch_installed_app(self):
        install=self.install_tree()
        artifact=b'not the expected archive'
        update=Update('1.4','https://github.com/download','package.zip',len(artifact),'0'*64)
        with patch.object(u.sys,'frozen',True,create=True),patch.object(u,'app_root',return_value=install), \
             patch.object(u,'urlopen',return_value=io.BytesIO(artifact)):
            with self.assertRaisesRegex(ConversionError,'failed verification'):
                u.prepare_update(update,threading.Event())
        self.assertEqual(u.executable_in(install).read_bytes(),b'old app')
        self.assertEqual(list(self.root.glob('.TVConverter-update-*')),[])

class MacServerLayoutTests(unittest.TestCase):
    def test_server_app_and_legacy_folder_resolve_to_correct_install(self):
        from unittest.mock import patch
        from tv_converter import self_update as u
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp).resolve()
            with patch.object(u,'APP_NAME','TVConverterServer'),patch.object(u.sys,'platform','darwin'):
                standalone=base/'TVConverterServer.app';exe=standalone/'Contents/MacOS/TVConverterServer';exe.parent.mkdir(parents=True);exe.touch()
                self.assertEqual(u.app_root(exe),standalone)
                wrapper=base/'TVConverterServer';embedded=wrapper/'TVConverterServer.app/Contents/MacOS/TVConverterServer';embedded.parent.mkdir(parents=True);embedded.touch()
                self.assertEqual(u.app_root(embedded),wrapper)
                self.assertEqual(u.executable_in(wrapper),embedded)
                legacy=base/'old/TVConverterServer';legacy.mkdir(parents=True);old=legacy/'TVConverterServer';old.touch()
                self.assertEqual(u.app_root(old),legacy);self.assertEqual(u.executable_in(legacy),old)
