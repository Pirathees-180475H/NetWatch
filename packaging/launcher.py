"""Entry point of all three packaged programs; the file name decides which one."""
import sys
from pathlib import Path

name = Path(sys.executable).name
if name == "NetWatch Collector.exe":
    from netwatch.collector.service import main
elif name == "NetWatch Setup.exe":
    from netwatch.admin import main
else:
    from netwatch.main import main

sys.exit(main())
