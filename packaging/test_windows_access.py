"""Ensure staged files regain the old installation's normal-user read/execute ACL."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tv_converter.windows_update import restore_install_access
if os.name!='nt':raise SystemExit(0)
with tempfile.TemporaryDirectory() as temp:
    root=Path(temp);old=root/'backup';new=root/'TVConverter';old.mkdir();new.mkdir(mode=0o700)
    (new/'_internal').mkdir();child=new/'_internal/library.dll';child.write_bytes(b'test')
    subprocess.run(['icacls',str(old),'/grant','*S-1-5-32-545:(OI)(CI)(RX)'],check=True,capture_output=True)
    restore_install_access(new,old)
    # Check the well-known Users SID instead of localized group names.
    script="$a=Get-Acl -LiteralPath $env:TV_ACL_TEST_PATH; $a.Access | ForEach-Object { $_.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value + ' ' + $_.FileSystemRights + ' ' + $_.AccessControlType }"
    for path in [new,child]:
        result=subprocess.run(['powershell','-NoProfile','-Command',script],env=dict(os.environ,TV_ACL_TEST_PATH=str(path)),check=True,capture_output=True,text=True)
        assert any('S-1-5-32-545' in line and 'ReadAndExecute' in line and 'Allow' in line for line in result.stdout.splitlines()),result.stdout
    print('Installation folder and child files retain normal Users read/execute permissions.')
