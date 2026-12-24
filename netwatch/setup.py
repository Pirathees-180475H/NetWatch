"""Installs NetWatch as a normal Windows program, and removes it again.

Runs inside "NetWatch Setup.exe", which Windows starts as Administrator.
"""
import logging
import os
import shutil
import subprocess
import time
import winreg
from pathlib import Path

import psutil
import win32api
import win32con

from netwatch import autostart, firewall, paths, programs
from netwatch.alerts.notifier import APP_ID
from netwatch.db import models

log = logging.getLogger(__name__)

UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\NetWatch"
TITLE = "NetWatch Setup"


def ask(question: str, default_no=False) -> bool:
    flags = win32con.MB_YESNO | win32con.MB_ICONQUESTION | win32con.MB_SETFOREGROUND
    if default_no:
        flags |= win32con.MB_DEFBUTTON2
    return win32api.MessageBox(0, question, TITLE, flags) == win32con.IDYES


def tell(message: str, problem=False) -> None:
    icon = win32con.MB_ICONERROR if problem else win32con.MB_ICONINFORMATION
    win32api.MessageBox(0, message, TITLE, icon | win32con.MB_SETFOREGROUND)


# --- stopping what runs now -------------------------------------------------

def is_netwatch(exe: str, command_line: list[str], folder: Path) -> bool:
    """Is this process part of NetWatch, installed in folder or run from its source?"""
    if exe and Path(exe).parent == folder:
        return True
    text = " ".join(command_line)
    return Path(exe).name.lower() in ("python.exe", "pythonw.exe") and any(
        f"-m {module}" in text for _, module in programs.PARTS.values())


def stop_running(conn) -> None:
    """Let the collector save its last second, then close whatever is left."""
    with conn:
        models.set_settings(conn, {"collector_stop": 1})
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        heartbeat = int(models.get_settings(conn).get("status.heartbeat") or 0)
        if time.time() - heartbeat > 6:     # 0 after a clean stop
            break
        time.sleep(0.5)
    mine = {os.getpid(), *(p.pid for p in psutil.Process().parents())}
    found = []
    for p in psutil.process_iter():
        try:
            if p.pid not in mine and is_netwatch(p.exe(), p.cmdline(), programs.INSTALL_DIR):
                p.terminate()
                found.append(p)
        except psutil.Error:
            continue
    psutil.wait_procs(found, timeout=10)


# --- files ------------------------------------------------------------------

def _retry(action, *arguments) -> None:
    """Virus scanners keep new files open for a moment, so try a few times."""
    for attempt in range(10):
        try:
            return action(*arguments)
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(1)


def copy_program(source: Path, target: Path) -> None:
    """Put the new version in place. If that fails, the old one comes back."""
    new, old = target.with_name(target.name + ".new"), target.with_name(target.name + ".old")
    for leftover in (new, old):
        if leftover.exists():
            shutil.rmtree(leftover)
    shutil.copytree(source, new)
    if target.exists():
        _retry(os.rename, target, old)
    try:
        _retry(os.rename, new, target)
    except OSError:
        if old.exists():
            os.rename(old, target)
        raise
    shutil.rmtree(old, ignore_errors=True)


def start_menu() -> Path:
    return Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) \
        / r"Microsoft\Windows\Start Menu\Programs"


def shortcuts() -> list[Path]:
    return [autostart.desktop() / "NetWatch.lnk", start_menu() / "NetWatch.lnk"]


def _register(folder: Path) -> None:
    """Shows NetWatch in Windows' list of installed apps."""
    size = sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())
    setup = folder / programs.PARTS["admin"][0]
    with winreg.CreateKey(winreg.HKEY_LOCAL_MACHINE, UNINSTALL_KEY) as key:
        for name, value in (("DisplayName", "NetWatch"), ("DisplayVersion", programs.VERSION),
                            ("DisplayIcon", str(folder / programs.PARTS["dashboard"][0])),
                            ("InstallLocation", str(folder)), ("Publisher", "NetWatch"),
                            ("UninstallString", f'"{setup}" uninstall')):
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
        for name, number in (("NoModify", 1), ("NoRepair", 1), ("EstimatedSize", size // 1024)):
            winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, number)


# --- the two jobs -----------------------------------------------------------

def install(conn) -> str:
    if not programs.PACKAGED:
        raise RuntimeError("Build the package first, see README.md.")
    source, target = programs.home(), programs.INSTALL_DIR
    if source == target:
        return "NetWatch is already installed."
    # An update respects that you switched "Start with Windows" off.
    start_with_windows = not target.exists() or autostart.is_installed()
    stop_running(conn)
    copy_program(source, target)
    if start_with_windows:
        autostart.install(target)
    for link in shortcuts():
        autostart.create_shortcut(link, target)
    _register(target)
    if start_with_windows:
        autostart.run_collector_task()
    # Explorer starts the dashboard with your normal rights, not as Administrator.
    subprocess.Popen(["explorer.exe", str(target / programs.PARTS["dashboard"][0])])
    return f"NetWatch is installed in {target}."


def uninstall(conn, delete_data: bool) -> str:
    stop_running(conn)
    autostart.remove()
    for path in firewall.blocked_paths():       # no app stays blocked without NetWatch
        firewall.unblock(path)
    for link in shortcuts():
        link.unlink(missing_ok=True)
    for root, key in ((winreg.HKEY_LOCAL_MACHINE, UNINSTALL_KEY),
                      (winreg.HKEY_CURRENT_USER, rf"Software\Classes\AppUserModelId\{APP_ID}")):
        try:
            winreg.DeleteKey(root, key)
        except FileNotFoundError:
            pass
    conn.close()
    if delete_data:
        shutil.rmtree(paths.data_dir(), ignore_errors=True)
    if programs.PACKAGED and programs.home() == programs.INSTALL_DIR:
        # This program cannot delete itself while it runs, so Windows does it
        # a few seconds after we have closed.
        subprocess.Popen(f'cmd /c ping -n 5 127.0.0.1 >nul & rmdir /s /q "{programs.INSTALL_DIR}"',
                         cwd=os.environ.get("SystemDrive", "C:") + "\\",
                         creationflags=subprocess.CREATE_NO_WINDOW)
    return "NetWatch was removed." + ("" if delete_data else
                                      f" Your history is still in {paths.data_dir()}.")
