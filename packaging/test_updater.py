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
from tv_converter.self_update import APP_NAME, executable_in, make_plan

p=argparse.ArgumentParser();p.add_argument('--dist',type=Path,required=True);a=p.parse_args()
source=a.dist/(APP_NAME+'.app' if sys.platform=='darwin' else APP_NAME)
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
    base=Path(temp).resolve()
    install=base/source.name
    shutil.copytree(source,install,symlinks=True)
    workspace=Path(tempfile.mkdtemp(prefix='.TVConverter-update-',dir=base))
    new_root=workspace/'new'/install.name
    shutil.copytree(source,new_root,symlinks=True)
    (new_root/'update-test-marker.txt').write_text('new package')
    plan_path=make_plan(install,new_root,workspace,self_test=True)
    env=dict(os.environ,PYINSTALLER_RESET_ENVIRONMENT='1',QT_QPA_PLATFORM='offscreen')
    parent=subprocess.Popen([str(executable_in(install)),'--self-test-update-parent',str(plan_path)],env=env)
    if parent.wait(timeout=30)!=0:
        raise SystemExit('Update parent failed to launch helper.')
    deadline=time.monotonic()+90
    while time.monotonic()<deadline:
        try:plan=json.loads(plan_path.read_text())
        except (OSError,ValueError):plan={}
        if plan.get('state') in ('complete','failed'):
            break
        time.sleep(.1)
    if plan.get('state')!='complete':
        raise SystemExit('Packaged automatic update failed: '+str(plan.get('error',plan)))
    if not (install/'update-test-marker.txt').is_file():
        raise SystemExit('Updated app was not installed.')
    if (workspace/'backup').exists():
        raise SystemExit('Old app backup was not removed after healthy startup.')
    time.sleep(.5)  # let the copied helper close its executable on Windows
    print('Packaged app replacement and startup handshake passed.')
