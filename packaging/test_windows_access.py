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
    # Read the rules directly, without PowerShell's extended Access property
    # or localized names. Terminate on errors so an empty result cannot hide one.
    script="""
$ErrorActionPreference = 'Stop'
$acl = Get-Acl -LiteralPath $env:TV_ACL_TEST_PATH
$acl.GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier]) |
    ForEach-Object { '{0}|{1}|{2}' -f $_.IdentityReference.Value, [int]$_.FileSystemRights, [int]$_.AccessControlType }
"""
    for path in [new,child]:
        # CI itself runs in PowerShell 7. Launch that same version; legacy
        # Windows PowerShell inherits incompatible module paths from it.
        result=subprocess.run(['pwsh','-NoProfile','-NonInteractive','-Command',script],env=dict(os.environ,TV_ACL_TEST_PATH=str(path)),capture_output=True,text=True)
        assert result.returncode == 0, f'{path}: {result.stdout}\n{result.stderr}'
        rules=[line.strip().split('|') for line in result.stdout.splitlines() if line.strip()]
        read_execute=0x200A9
        assert any(len(rule)==3 and rule[0]=='S-1-5-32-545' and int(rule[1]) & read_execute == read_execute and rule[2]=='0' for rule in rules),f'{path}: {result.stdout}\n{result.stderr}'
    print('Installation folder and child files retain normal Users read/execute permissions.')
