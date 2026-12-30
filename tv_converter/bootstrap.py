"""Shared desktop/server bootstrap, including the independent update helper."""

def main(server=False):
    import sys
    if server:sys._tv_server=True

    if server and '--self-test-tools' in sys.argv:
        from tv_converter.core import Tools
        Tools.discover()
        return 0
    
    if '--install-desktop' in sys.argv:
        if not sys.platform.startswith('linux') or not getattr(sys, 'frozen', False):
            raise SystemExit('Run install-desktop.sh from the packaged Linux download.')
        from tv_converter.desktop import install_shortcut
        print('Installed app-menu shortcut:', install_shortcut(server=server))
        raise SystemExit(0)
    
    if '--self-test-elevated-launch' in sys.argv:
        import json, os
        from pathlib import Path
        from tv_converter.windows_update import is_admin
        target = Path(sys.argv[sys.argv.index('--self-test-elevated-launch')+1])
        target.write_text(json.dumps({'admin':is_admin(), 'cwd':os.getcwd(), 'executable':sys.executable}), encoding='utf-8')
        raise SystemExit(0)
    
    if '--apply-update' in sys.argv:
        import json
        from pathlib import Path
        path=Path(sys.argv[sys.argv.index('--apply-update')+1])
        try:
            from tv_converter.self_update import apply_update
            result=apply_update(path)
        except Exception as exc:
            from tv_converter.update_diagnostics import save_report
            plan=json.loads(path.read_text());plan.update(state='failed',error=repr(exc))
            plan['report'] = save_report(plan.get('install'), stage='starting update helper', error=exc, plan=plan)
            path.write_text(json.dumps(plan));result=1
        raise SystemExit(result)
    if '--self-test-update-parent' in sys.argv:
        import json, os
        from pathlib import Path
        from tv_converter.self_update import spawn_helper
        path=Path(sys.argv[sys.argv.index('--self-test-update-parent')+1])
        plan=json.loads(path.read_text());plan['parent_pid']=os.getpid()
        path.write_text(json.dumps(plan))
        spawn_helper(path)
        raise SystemExit(0)
    
    if server or '--server' in sys.argv:
        if '--self-test-update-health' in sys.argv:
            from tv_converter.core import Tools
            from tv_converter.self_update import report_ready
            Tools.discover()
            report_ready(sys.argv[sys.argv.index('--self-test-update-health')+1])
            return 0
        arguments=[arg for arg in sys.argv[1:] if arg not in ('--server','--headless')]
        headless='--headless' in sys.argv or any(arg=='--root' or arg.startswith('--root=') or arg in ('--host','--port','--password-file','--allow-host','--version','--help') for arg in arguments)
        if headless:
            from tv_converter.server import main as launch
        else:
            from tv_converter.server_app import main as launch
        try:return launch(arguments)
        except Exception:
            import traceback
            from pathlib import Path
            from tv_converter.server import state_directory,installation_directory
            from tv_converter.server_runtime import private_write
            state=state_directory()
            for n,arg in enumerate(arguments):
                if arg=='--state' and n+1<len(arguments):state=Path(arguments[n+1]).expanduser().resolve()
                elif arg.startswith('--state='):state=Path(arg.split('=',1)[1]).expanduser().resolve()
            install=installation_directory()
            if install and (state==install or state.is_relative_to(install)):state=state_directory()
            text=traceback.format_exc()
            try:private_write(state/'startup-error.log',text)
            except OSError:pass
            if sys.stderr:sys.stderr.write(text)
            return 1
    from tv_converter.gui import main as launch
    return launch()


def server_entrypoint():return main(server=True)
