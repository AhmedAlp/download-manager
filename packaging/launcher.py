"""Entry point for the packaged Windows app (Barq.exe)."""
import sys

if len(sys.argv) > 1 and sys.argv[1] in ("get", "resume", "fix"):
    from dlm.cli import main
else:
    from dlm.ui.app import main

sys.exit(main())
