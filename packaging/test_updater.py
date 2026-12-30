"""Exercise the frozen updater on each native OS, including Windows file locks."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
if '--server' in sys.argv:sys._tv_server=True
from tv_converter.self_update import APP_NAME, executable_in, make_plan,extract_archive
from tv_converter.windows_update import is_admin, run_elevated

def fail(message):
    annotation=str(message).replace('%','%25').replace('\r','%0D').replace('\n','%0A')
    print('::error::'+annotation,flush=True)
    raise SystemExit(message)

p=argparse.ArgumentParser();p.add_argument('--server',action='store_true');p.add_argument('--dist',type=Path,required=True);p.add_argument('--from-dist',type=Path);p.add_argument('--archive',type=Path);a=p.parse_args()
source=a.dist/(APP_NAME+'.app' if sys.platform=='darwin' else APP_NAME)
old_source=source
if a.from_dist:
    old_source=a.from_dist/source.name
    if not old_source.exists():old_source=a.from_dist/APP_NAME
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
    base=Path(temp).resolve()
    install=base/old_source.name
    shutil.copytree(old_source,install,symlinks=True)
    workspace=Path(tempfile.mkdtemp(prefix='.TVConverter-update-',dir=base))
    new_root=workspace/'new'/install.name
    if a.archive:
        extract_archive(a.archive,workspace/'new')
        if not new_root.exists():new_root=workspace/'new'/APP_NAME/(APP_NAME+'.app')
    else:shutil.copytree(source,new_root,symlinks=True)
    (new_root/'update-test-marker.txt').write_text('new package')
    plan_path=make_plan(install,new_root,workspace,self_test=True)
    env=dict(os.environ,PYINSTALLER_RESET_ENVIRONMENT='1',QT_QPA_PLATFORM='offscreen')
    parent=subprocess.Popen([str(executable_in(install)),'--self-test-update-parent',str(plan_path)],env=env,
                            cwd=str(install))
    try:
        result=parent.wait(timeout=30)
    except subprocess.TimeoutExpired:
        parent.kill();parent.wait();fail('Update parent did not exit after starting its helper.')
    if result!=0:
        fail(f'Update parent failed to launch helper (exit {result}).')
    deadline=time.monotonic()+90
    while time.monotonic()<deadline:
        try:plan=json.loads(plan_path.read_text())
        except (OSError,ValueError):plan={}
        if plan.get('state') in ('complete','failed'):
            break
        time.sleep(.1)
    if plan.get('state')!='complete':
        fail('Packaged automatic update failed: '+str(plan.get('error',plan)))
    if not (install/'update-test-marker.txt').is_file():
        fail('Updated app was not installed.')
    if (workspace/'backup').exists():
        fail('Old app backup was not removed after healthy startup.')
    time.sleep(.5)  # let the copied helper close its executable on Windows
    print('Packaged app replacement and startup handshake passed.')
    report = plan.get('report')
    if not report or not Path(report).is_file():
        fail('Update diagnostics were not saved.')
    if os.name == 'nt' and is_admin():
        elevated = base/'elevated launch Проба.json'
        run_elevated(executable_in(install), ['--self-test-elevated-launch', str(elevated)], wait=True)
        result = json.loads(elevated.read_text(encoding='utf-8'))
        if not result['admin'] or Path(result['cwd']).resolve().is_relative_to(install):
            fail('Elevated launch did not use admin rights and an independent working directory.')
        print('Native Windows elevated launch and Unicode arguments passed.')
