"""Where NetWatch keeps its files, and who is allowed to read them.

Everything lives in C:\\ProgramData\\NetWatch so that the collector (running as
Administrator) and the dashboard (running as you) find the same database.
Set the NETWATCH_DATA_DIR environment variable to use another folder.
"""
import logging
import os
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)


def data_dir() -> Path:
    override = os.environ.get("NETWATCH_DATA_DIR")
    if override:
        return Path(override)
    return Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "NetWatch"


def db_path() -> Path:
    return data_dir() / "netwatch.db"


def ensure_data_dir() -> Path:
    """Create the data folder (first run only) and set its permissions."""
    folder = data_dir()
    if not folder.exists():
        folder.mkdir(parents=True)
        # A custom folder keeps whatever permissions you gave it.
        if not os.environ.get("NETWATCH_DATA_DIR"):
            _restrict_permissions(folder)
    (folder / "geoip").mkdir(exist_ok=True)
    return folder


def _restrict_permissions(folder: Path) -> None:
    """Allow only SYSTEM, Administrators and the signed-in user.

    Files an Administrator creates in ProgramData are read-only for everyone
    else, so without this the dashboard could not save settings. It also stops
    other accounts on the PC from reading your browsing destinations.
    """
    try:
        import win32security

        account = _signed_in_user()
        sid = win32security.LookupAccountName(None, account)[0]
        user_sid = win32security.ConvertSidToStringSid(sid)
        subprocess.run(
            ["icacls", str(folder), "/inheritance:r", "/grant:r",
             "*S-1-5-18:(OI)(CI)F",       # SYSTEM
             "*S-1-5-32-544:(OI)(CI)F",   # Administrators
             f"*{user_sid}:(OI)(CI)M"],   # you
            check=True, capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except Exception as exc:
        log.warning("Could not set permissions on %s: %s", folder, exc)


def _signed_in_user() -> str:
    """The user at the keyboard, even when we run as SYSTEM or another admin."""
    import win32api
    import win32con
    import win32ts

    try:
        session = win32ts.WTSGetActiveConsoleSessionId()
        server = win32ts.WTS_CURRENT_SERVER_HANDLE
        name = win32ts.WTSQuerySessionInformation(server, session, win32ts.WTSUserName)
        domain = win32ts.WTSQuerySessionInformation(server, session, win32ts.WTSDomainName)
        if name:
            return f"{domain}\\{name}"
    except Exception:
        pass
    return win32api.GetUserNameEx(win32con.NameSamCompatible)
