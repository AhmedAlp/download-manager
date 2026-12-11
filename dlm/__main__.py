import sys

if len(sys.argv) > 1 and sys.argv[1] in ("get", "resume", "fix", "-h", "--help"):
    from .cli import main
else:
    from .ui.app import main

raise SystemExit(main())
