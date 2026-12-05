"""How to start each part of NetWatch, installed or from the source code.

Installed, NetWatch is three small programs that share one folder. From the
source code, the same parts run with Python.
"""
import os
import subprocess
import sys
from pathlib import Path

PACKAGED = bool(getattr(sys, "frozen", False))      # set by PyInstaller
VERSION = "1.0.0"

#        part         program file              Python module
PARTS = {"dashboard": ("NetWatch.exe", "netwatch.main"),
         "collector": ("NetWatch Collector.exe", "netwatch.collector.service"),
         "admin": ("NetWatch Setup.exe", "netwatch.admin")}

# Only Administrators can change files here. That matters because the collector
# runs as Administrator: nobody may be able to swap its program file.
INSTALL_DIR = Path(os.environ.get("ProgramW6432", r"C:\Program Files")) / "NetWatch"


def home() -> Path:
    """The folder NetWatch runs from."""
    if PACKAGED:
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def command(part: str, *arguments: str, folder: Path | None = None) -> tuple[str, str, str]:
    """(program, arguments, folder to start in). "folder" means an installed copy there."""
    program, module = PARTS[part]
    if folder or PACKAGED:
        folder = folder or home()
        return str(folder / program), subprocess.list2cmdline(arguments), str(folder)
    # pythonw.exe is Python without a console window.
    python = Path(sys.executable).with_name("pythonw.exe")
    return str(python), subprocess.list2cmdline(["-m", module, *arguments]), str(home())
