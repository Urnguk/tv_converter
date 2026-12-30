"""Verified downloads and a separate process for replacing a running app.

The helper runs from its own copy, waits for the old process to exit and rolls
back if the new app fails its startup handshake.
"""
from __future__ import annotations
import ctypes
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import secrets
import shutil
import ssl
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from urllib.request import urlopen
import zipfile
import certifi
from . import __version__
from .updates import version_number
from .core import Cancelled, ConversionError
from .update_diagnostics import save_report, new_log_path, error_text
from .windows_update import is_windows, restore_install_access

APP_NAME = 'TVConverterServer' if getattr(sys, '_tv_server', False) else 'TVConverter'
MAX_ARCHIVE = 2 * 1024**3
MAX_UNPACKED = 4 * 1024**3


def write_json(path,value):
    path=Path(path)
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,delete=False) as out:
        temporary=Path(out.name)
        try:out.write(json.dumps(value));out.flush();temporary.chmod(0o600)
        except BaseException:temporary.unlink(missing_ok=True);raise
    try:_retry_replace(temporary,path)
    finally:temporary.unlink(missing_ok=True)


def app_root(executable=None):
    p = Path(executable or sys.executable).resolve()
    if sys.platform == 'darwin':
        root = p.parents[2]
        if root.name == APP_NAME+'.app':
            if APP_NAME=='TVConverterServer' and root.parent.name==APP_NAME:root=root.parent
        elif APP_NAME=='TVConverterServer' and p.parent.name==APP_NAME:root=p.parent
        else:raise ConversionError('Automatic updates require the complete application bundle.')
    else:
        root = p.parent
        if root.name != APP_NAME:
            raise ConversionError('Automatic updates require the complete TVConverter folder.')
    return root


def executable_in(root):
    root = Path(root)
    if sys.platform == 'darwin':
        if root.name==APP_NAME+'.app':return root/'Contents/MacOS'/APP_NAME
        embedded=root/(APP_NAME+'.app')/'Contents/MacOS'/APP_NAME
        if APP_NAME=='TVConverterServer' and embedded.is_file():return embedded
        if APP_NAME=='TVConverterServer':return root/APP_NAME
        if APP_NAME!='TVConverterServer':return root/'Contents/MacOS'/APP_NAME
    return root/(APP_NAME + ('.exe' if os.name == 'nt' else ''))


def _inside(folder, name):
    if '\\' in name or ':' in name or '\0' in name:
        raise ConversionError('Unsafe path in update archive.')
    p = PurePosixPath(name)
    if p.is_absolute() or '..' in p.parts:
        raise ConversionError('Unsafe path in update archive.')
    target = folder.joinpath(*p.parts)
    if not target.resolve().is_relative_to(folder.resolve()):
        raise ConversionError('An update archive path escapes its folder.')
    return target


def extract_archive(archive, destination):
    """Preserve executable modes and internal framework symlinks, never external links."""
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    total = 0
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as z:
            for item in z.infolist():
                if PurePosixPath(item.filename).parts[:1] == ('__MACOSX',):
                    continue
                target = _inside(destination, item.filename)
                total += item.file_size
                if total > MAX_UNPACKED:
                    raise ConversionError('Unpacked update exceeded its size limit.')
                mode = item.external_attr >> 16
                if item.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                elif stat.S_ISLNK(mode):
                    if item.file_size > 4096:
                        raise ConversionError('Invalid update symlink.')
                    link = z.read(item).decode('utf-8')
                    _safe_link(destination, target, link)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(item) as source, target.open('xb') as out:
                        shutil.copyfileobj(source, out, length=1024**2)
                    if mode & 0o777:
                        target.chmod(mode & 0o777)
    else:
        with tarfile.open(archive, 'r:*') as tar:
            for item in tar:
                target = _inside(destination, item.name)
                total += item.size
                if total > MAX_UNPACKED:
                    raise ConversionError('Unpacked update exceeded its size limit.')
                if item.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                elif item.issym():
                    _safe_link(destination, target, item.linkname)
                elif item.islnk():
                    source = _inside(destination, item.linkname)
                    if not source.is_file():
                        raise ConversionError('Invalid hard link in update.')
                    target.parent.mkdir(parents=True, exist_ok=True)
                    os.link(source, target)
                elif item.isfile():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with tar.extractfile(item) as source, target.open('xb') as out:
                        shutil.copyfileobj(source, out, length=1024**2)
                    target.chmod(item.mode & 0o777)
                else:
                    raise ConversionError('Unsupported file type in update archive.')


def _safe_link(destination, target, link):
    if ('\\' in link or ':' in link or '\0' in link or Path(link).is_absolute()
            or not (target.parent/link).resolve().is_relative_to(destination.resolve())):
        raise ConversionError('An update symlink escapes its folder.')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.symlink_to(link)


def restart_arguments():
    if APP_NAME!='TVConverterServer' and not any(a == '--root' or a.startswith('--root=') for a in sys.argv[1:]):return []
    values=iter(sys.argv[1:]);result=[]
    paths={'--root','--state','--password-file'}
    for value in values:
        if value in ('--updated-from','--update-failed'):
            next(values,None)
        elif value in paths:
            result.extend([value,str(Path(next(values)).expanduser().resolve())])
        elif value.split('=',1)[0] in paths and '=' in value:
            key,path=value.split('=',1);result.append(key+'='+str(Path(path).expanduser().resolve()))
        else:result.append(value)
    return result


def make_plan(install, new_root, workspace, *, self_test=False):
    install, new_root, workspace = map(lambda p:Path(p).resolve(), (install,new_root,workspace))
    if not new_root.is_relative_to(workspace) or workspace.parent != install.parent:
        raise ConversionError('Update staging must be beside the installed application.')
    helper_root = workspace/'helper'/install.name
    shutil.copytree(install, helper_root, symlinks=True)
    plan = {'install':str(install), 'new_root':str(new_root), 'workspace':str(workspace),
            'parent_pid':os.getpid(), 'version':__version__ if self_test else None,
            'from_version':__version__, 'steps':['package prepared'],
            'restart_args': restart_arguments(),
            'nonce':secrets.token_hex(24), 'self_test':self_test, 'state':'prepared'}
    path = workspace/'plan.json'
    write_json(path,plan)
    path.chmod(0o600)
    return path


def prepare_update(update, cancel, progress=lambda f,t:None):
    try:
        return _prepare_update(update, cancel, progress)
    except Exception as exc:
        try:
            install = app_root()
        except Exception:
            install = None
        report = save_report(install, stage='cancelled' if isinstance(exc, Cancelled) else 'preparing update',
                             error=exc, plan={'version':update.version})
        if isinstance(exc, Cancelled):
            raise
        raise ConversionError(error_text(exc, report)) from exc


def _prepare_update(update, cancel, progress):
    if not getattr(sys, 'frozen', False):
        raise ConversionError('Run the packaged app for automatic updates. Source checkouts update with Git.')
    if not update.asset_name or not update.sha256:
        raise ConversionError('GitHub has no verified package for this computer yet.')
    if version_number(update.version) <= version_number(__version__):
        raise ConversionError('This version is already installed.')
    progress(.01, 'Preparing update download')
    size, expected_hash = update.size, update.sha256
    if (not isinstance(size, int) or not 0 < size <= MAX_ARCHIVE or
        not isinstance(expected_hash,str) or len(expected_hash) != 64):
        raise ConversionError('Invalid package information from GitHub.')
    install = app_root()
    if shutil.disk_usage(install.parent).free < size * 12 + 256 * 1024**2:
        raise ConversionError('Not enough free space to safely install and back up this update.')
    workspace = Path(tempfile.mkdtemp(prefix='.TVConverter-update-', dir=install.parent))
    try:
        archive = workspace/'package'
        digest = hashlib.sha256(); received = 0
        context = ssl.create_default_context(cafile=certifi.where())
        with urlopen(update.url, timeout=30, context=context) as response, archive.open('xb') as out:
            while True:
                if cancel.is_set():
                    raise Cancelled('Update cancelled. The installed app was not changed.')
                chunk = response.read(1024**2)
                if not chunk:
                    break
                received += len(chunk)
                if received > size:
                    raise ConversionError('Update download exceeded its expected size.')
                out.write(chunk);digest.update(chunk)
                progress(.05 + .75 * received/size, 'Downloading update')
        if received != size or digest.hexdigest() != expected_hash:
            raise ConversionError('The update package failed verification. Nothing was installed.')
        if cancel.is_set():
            raise Cancelled('Update cancelled. The installed app was not changed.')
        progress(.85, 'Preparing verified update')
        extract_archive(archive, workspace/'new')
        new_root = workspace/'new'/install.name
        if sys.platform=='darwin' and APP_NAME=='TVConverterServer' and install.name.endswith('.app'):
            embedded=workspace/'new'/APP_NAME/(APP_NAME+'.app')
            if embedded.is_dir():new_root=embedded
        if not executable_in(new_root).is_file():
            raise ConversionError('The update does not contain the expected application.')
        plan_path = make_plan(install, new_root, workspace)
        plan = json.loads(plan_path.read_text());plan['version'] = update.version
        write_json(plan_path,plan)
        if cancel.is_set():
            raise Cancelled('Update cancelled. The installed app was not changed.')
        progress(1, 'Ready to install and restart')
        return str(plan_path)
    except BaseException:
        shutil.rmtree(workspace, ignore_errors=True)
        raise


def fresh_environment():
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT='1')
    # Do not let the old bundle's library paths leak into a new executable.
    if 'LD_LIBRARY_PATH_ORIG' in env:
        env['LD_LIBRARY_PATH'] = env.pop('LD_LIBRARY_PATH_ORIG')
    else:
        env.pop('LD_LIBRARY_PATH', None)
    if os.name == 'nt':
        ctypes.WinDLL('kernel32').SetDllDirectoryW(None)
    return env


def spawn_helper(plan_path):
    plan_path = Path(plan_path).resolve()
    plan = json.loads(plan_path.read_text())
    helper = executable_in(plan_path.parent/'helper'/Path(plan['install']).name)
    env = fresh_environment()
    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    subprocess.Popen([str(helper), '--apply-update', str(plan_path)], env=env,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, creationflags=flags,
                     start_new_session=os.name != 'nt', cwd=str(plan_path.parent))


def _alive(pid):
    if pid <= 0:
        return False
    if os.name == 'nt':
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p,ctypes.c_ulong]
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel.OpenProcess(0x00100000, False, pid)
        if not handle:
            return False
        try:
            return kernel.WaitForSingleObject(handle, 0) == 258
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def _retry_replace(source, target):
    for attempt in range(50):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == 49:
                raise
            time.sleep(.2)


def apply_update(plan_path):
    plan_path = Path(plan_path).resolve()
    previous = Path.cwd()
    try:
        # Also safe when invoked directly from the installed application's folder.
        os.chdir(Path(plan_path).resolve().parent)
        return _apply_update(plan_path)
    finally:
        try:
            os.chdir(previous)
        except OSError:
            os.chdir(Path(plan_path).resolve().parent.parent)


def _checkpoint(path, plan, step):
    plan.setdefault('steps', []).append(step)
    write_json(path,plan)


def _start_app(install, args, plan=None):
    log = new_log_path(install, '.log')
    if plan is not None and log:
        plan['startup_log'] = str(log)
    stream = log.open('wb') if log else None
    try:
        return subprocess.Popen([str(executable_in(install)), *map(str, args)], env=fresh_environment(),
            cwd=str(install.parent), stdout=stream or subprocess.DEVNULL, stderr=subprocess.STDOUT)
    finally:
        if stream:
            stream.close()


def _apply_update(plan_path):
    """Runs in the copied helper, never from the application being replaced."""
    path = Path(plan_path).resolve();workspace = path.parent
    plan = json.loads(path.read_text());install = Path(plan['install'])
    new_root = Path(plan['new_root']);backup = workspace/'backup'
    if (Path(plan['workspace']).resolve() != workspace or workspace.parent != install.parent
            or not workspace.name.startswith('.TVConverter-update-')
            or not new_root.resolve().is_relative_to(workspace/'new')
            or install.name not in (APP_NAME,APP_NAME+'.app')):
        raise ConversionError('Invalid update plan.')
    process = None
    try:
        _checkpoint(path, plan, 'waiting for the old app to exit')
        deadline = time.monotonic() + 60
        while _alive(plan['parent_pid']):
            if time.monotonic() > deadline:
                raise ConversionError('The old application did not exit; update was not installed.')
            time.sleep(.1)
        _checkpoint(path, plan, 'moving the old app to backup')
        _retry_replace(install, backup)
        _checkpoint(path, plan, 'installing the new app')
        _retry_replace(new_root, install)
        restore_install_access(install, backup)
        if is_windows() and (backup/'logs/updates').is_dir():
            try:
                shutil.copytree(backup/'logs/updates', install/'logs/updates', dirs_exist_ok=True)
            except OSError as exc:
                plan['steps'].append('Could not preserve previous update logs: '+str(exc))
        flag = '--self-test-update-health' if plan.get('self_test') else '--updated-from'
        _checkpoint(path, plan, 'starting the updated app')
        process = _start_app(install, [*plan.get('restart_args', []), flag, path], plan)
        _checkpoint(path, plan, 'waiting for startup confirmation')
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            ack = workspace/'ready.json'
            if ack.is_file():
                try:data=json.loads(ack.read_text())
                except (OSError,ValueError):data=None  # An older app may still be writing its acknowledgment.
                if data == {'nonce':plan['nonce'], 'version':plan['version']}:
                    if plan.get('self_test') or process.poll() is None:
                        shutil.rmtree(backup, ignore_errors=True)
                        plan['state'] = 'complete'
                        plan['report'] = save_report(install, stage='complete', plan=plan)
                        _checkpoint(path, plan, 'update complete')
                        return 0
            if process.poll() is not None:
                raise ConversionError(f'The updated app exited before confirming startup (code {process.poll()}).')
            time.sleep(.1)
        raise ConversionError('The updated app did not confirm startup.')
    except Exception as exc:
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill();process.wait()
        plan['old_version_kept'] = install.exists() and 'installing the new app' not in plan['steps']
        try:
            if backup.exists():
                if install.exists():
                    _retry_replace(install, workspace/'failed')
                    startup = plan.get('startup_log')
                    if startup and Path(startup).is_relative_to(install):
                        plan['startup_log'] = str(workspace/'failed'/Path(startup).relative_to(install))
                _retry_replace(backup, install)
                plan['steps'].append('previous version restored')
                plan['old_version_kept'] = True
        except Exception as restore_error:
            exc = ConversionError(f'{exc}\nRestoring the previous version also failed: {restore_error}')
        plan['state'] = 'failed';plan['error'] = str(exc)
        plan['report'] = save_report(install, stage=plan['steps'][-1], error=exc, plan=plan)
        _checkpoint(path, plan, 'update failed')
        if (not plan.get('self_test') and install.exists()
                and not _alive(plan['parent_pid'])):
            _start_app(install, [*plan.get('restart_args', []), '--update-failed', path])
        return 1


def report_ready(plan_path):
    path = Path(plan_path).resolve();plan = json.loads(path.read_text())
    if plan['version'] != __version__ or Path(plan['install']).resolve() != app_root():
        raise ConversionError('The installed app does not match the expected update.')
    if path.parent.parent != app_root().parent or not path.parent.name.startswith('.TVConverter-update-'):
        raise ConversionError('Invalid update confirmation location.')
    # Older updaters copy their own helper. Repair access here as well so upgrades
    # from 1.3.5 receive the fix before their helper deletes the backup.
    if is_windows() and (path.parent/'backup').exists():
        restore_install_access(app_root(), path.parent/'backup')
    write_json(path.parent/'ready.json',{'nonce':plan['nonce'],'version':__version__})


def cleanup_update(plan_path):
    """The new app cleans up the now-exited helper, with strict directory bounds."""
    path = Path(plan_path).resolve()
    try:
        plan = json.loads(path.read_text());root = app_root()
        if (plan.get('state') == 'complete' and Path(plan['install']).resolve() == root
                and path.parent.parent == root.parent
                and path.parent.name.startswith('.TVConverter-update-')):
            shutil.rmtree(path.parent, ignore_errors=True)
    except (OSError,ValueError):
        pass
