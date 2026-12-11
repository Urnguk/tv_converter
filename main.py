import sys

if '--apply-update' in sys.argv:
    import json
    from pathlib import Path
    path=Path(sys.argv[sys.argv.index('--apply-update')+1])
    try:
        from tv_converter.self_update import apply_update
        result=apply_update(path)
    except Exception as exc:
        plan=json.loads(path.read_text());plan.update(state='failed',error=repr(exc))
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
