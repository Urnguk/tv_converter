import sys

if '--apply-update' in sys.argv:
    from tv_converter.self_update import apply_update
    raise SystemExit(apply_update(sys.argv[sys.argv.index('--apply-update')+1]))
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
