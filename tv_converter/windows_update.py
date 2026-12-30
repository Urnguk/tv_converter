"""Windows permission checks and the system's administrator consent prompt."""
import ctypes
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from .core import Cancelled, ConversionError


def is_windows():
    return sys.platform == 'win32'


def is_admin():
    if not is_windows():
        return False
    return bool(ctypes.WinDLL('shell32', use_last_error=True).IsUserAnAdmin())


def elevation_required(install):
    if not is_windows():
        return False
    # os.access does not reliably check Windows ACLs. Try a real, disposable write.
    try:
        for folder in (Path(install).parent, Path(install)):
            with tempfile.TemporaryDirectory(prefix='.TVConverter-write-test-', dir=folder):
                pass
        return False
    except PermissionError:
        return True


def run_elevated(executable, arguments, *, wait=False, owner=None):
    """Use ShellExecuteEx to request Windows administrator consent."""
    if not is_windows():
        raise ConversionError('Administrator prompts are only supported on Windows.')
    from ctypes import wintypes as w

    class ExecuteInfo(ctypes.Structure):
        _fields_ = [('cbSize', w.DWORD), ('fMask', w.ULONG), ('hwnd', w.HWND),
                    ('lpVerb', w.LPCWSTR), ('lpFile', w.LPCWSTR), ('lpParameters', w.LPCWSTR),
                    ('lpDirectory', w.LPCWSTR), ('nShow', ctypes.c_int),
                    ('hInstApp', w.HINSTANCE), ('lpIDList', ctypes.c_void_p),
                    ('lpClass', w.LPCWSTR), ('hkeyClass', w.HKEY), ('dwHotKey', w.DWORD),
                    ('hIcon', w.HANDLE), ('hProcess', w.HANDLE)]

    shell = ctypes.WinDLL('shell32', use_last_error=True)
    shell.ShellExecuteExW.argtypes = [ctypes.POINTER(ExecuteInfo)]
    shell.ShellExecuteExW.restype = w.BOOL
    info = ExecuteInfo()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x40 | 0x100 | 0x400  # process handle, synchronous launch, caller handles errors
    info.hwnd = owner
    info.lpVerb = 'runas'
    info.lpFile = str(Path(executable).resolve())
    info.lpParameters = subprocess.list2cmdline(list(map(str, arguments)))
    info.lpDirectory = os.environ.get('SystemRoot', 'C:\\Windows')
    info.nShow = 1
    previous = os.environ.get('PYINSTALLER_RESET_ENVIRONMENT')
    try:
        os.environ['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
        launched = shell.ShellExecuteExW(ctypes.byref(info))
        error = ctypes.get_last_error()
    finally:
        if previous is None:
            os.environ.pop('PYINSTALLER_RESET_ENVIRONMENT', None)
        else:
            os.environ['PYINSTALLER_RESET_ENVIRONMENT'] = previous
    if not launched:
        if error == 1223:
            raise Cancelled('Administrator permission was cancelled. Nothing was installed.')
        raise ctypes.WinError(error)
    if info.hProcess:
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CloseHandle.argtypes = [w.HANDLE]
        try:
            if wait:
                kernel.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
                if kernel.WaitForSingleObject(info.hProcess, 30000) != 0:
                    raise ConversionError('The administrator launch test did not finish.')
                code = w.DWORD()
                kernel.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
                if not kernel.GetExitCodeProcess(info.hProcess, ctypes.byref(code)):
                    raise ctypes.WinError(ctypes.get_last_error())
                if code.value:
                    raise ConversionError(f'The administrator process exited with code {code.value}.')
        finally:
            kernel.CloseHandle(info.hProcess)


def restore_install_access(install, backup):
    if not is_windows():
        return
    from ctypes import wintypes as w
    api = ctypes.WinDLL('advapi32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    api.GetNamedSecurityInfoW.argtypes = [w.LPWSTR, w.DWORD, w.DWORD, ctypes.c_void_p,
        ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    api.SetNamedSecurityInfoW.argtypes = [w.LPWSTR, w.DWORD, w.DWORD, ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p()
    code = api.GetNamedSecurityInfoW(str(backup), 1, 4, None, None, ctypes.byref(dacl), None, ctypes.byref(descriptor))
    if code: raise ctypes.WinError(code)
    try:
        code = api.SetNamedSecurityInfoW(str(install), 1, 4 | 0x80000000, None, None, dacl, None)
        if code: raise ctypes.WinError(code)
    finally:
        kernel.LocalFree(descriptor)
    children = list(Path(install).iterdir())
    for child in children:
        result = subprocess.run(['icacls.exe', str(child), '/reset', '/T', '/C', '/Q'],
            capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            raise ConversionError('Could not restore access to the updated files: '+result.stdout.decode(errors='replace'))
