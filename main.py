import sys

if '--install-desktop' in sys.argv:
    if not sys.platform.startswith('linux') or not getattr(sys, 'frozen', False):
        raise SystemExit('Run install-desktop.sh from the packaged Linux download.')
    from tv_converter.desktop import install_shortcut
    print('Installed app-menu shortcut:', install_shortcut())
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

from tv_converter.gui import main
raise SystemExit(main())
