"""Local update reports; no diagnostics are sent anywhere automatically."""
from datetime import datetime
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
import traceback
from . import __version__


def log_candidates(install=None):
    home = Path.home()
    if sys.platform == 'darwin':
        yield home/'Library/Logs/TVConverter/updates'
    elif sys.platform == 'win32':
        # Never recreate an install directory while the updater is swapping it.
        if install is not None and Path(install).is_dir():
            yield Path(install)/'logs/updates'
        yield Path(os.environ.get('LOCALAPPDATA', str(home/'AppData/Local')))/'TVConverter/logs/updates'
    else:
        state = Path(os.environ.get('XDG_STATE_HOME') or home/'.local/state')
        if not state.is_absolute():
            state = home/'.local/state'
        yield state/'tv_converter/logs/updates'
    yield Path(tempfile.gettempdir())/'TVConverter-update-logs'


def new_log_path(install=None, suffix='.json'):
    name = datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+secrets.token_hex(4)+suffix
    for folder in log_candidates(install):
        try:
            folder.mkdir(parents=True, exist_ok=True)
            path = folder/name
            with path.open('x', encoding='utf-8'):
                pass
            return path
        except OSError:
            continue
    return None


def save_report(install=None, *, stage, error=None, plan=None):
    plan = plan or {}
    report = {
        'time': datetime.now().astimezone().isoformat(), 'platform': sys.platform,
        'from_version': plan.get('from_version', __version__),
        'target_version': plan.get('version'), 'install': str(install) if install else None,
        'stage': stage, 'error': str(error) if error is not None else None,
        'steps': plan.get('steps', []),
    }
    if isinstance(error, BaseException):
        report['traceback'] = ''.join(traceback.format_exception(type(error), error, error.__traceback__))
    startup = plan.get('startup_log')
    if startup:
        try:
            with Path(startup).open('rb') as f:
                f.seek(0, 2); f.seek(max(0, f.tell()-16384))
                report['startup_output'] = f.read().decode('utf-8', errors='replace')
        except OSError:
            pass
    path = new_log_path(install)
    if path is not None:
        try:
            path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
            return str(path)
        except OSError:
            pass
    return None


def error_text(error, report):
    return str(error) + ('\n\nUpdate log: '+str(report) if report else '')
