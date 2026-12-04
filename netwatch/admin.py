"""The few jobs that need Administrator rights, each started after Windows asked you.

    python -m netwatch.admin block "C:\\path\\app.exe"
    python -m netwatch.admin unblock "C:\\path\\app.exe"
    python -m netwatch.admin import-history
    python -m netwatch.admin autostart-on / autostart-off

As "NetWatch Setup.exe" it also installs (opened without a job) and uninstalls.

The outcome is left in the "status.admin_result" setting for the dashboard.
"""
import sys

from netwatch import autostart, firewall, programs, setup, srum
from netwatch.db import models


def run(conn, job: str, path: str | None) -> str:
    if job == "block":
        firewall.block(path)
        return "Blocked."
    if job == "unblock":
        firewall.unblock(path)
        return "Unblocked."
    if job == "import-history":
        return srum.import_history(conn)
    if job == "autostart-on":
        autostart.install()
        return "NetWatch starts with Windows."
    if job == "autostart-off":
        autostart.remove()
        return "NetWatch no longer starts with Windows."
    raise ValueError(f"Unknown job: {job}")


def install_or_remove(job: str) -> int:
    """These two talk to you directly, because the dashboard is closed meanwhile."""
    conn = None
    try:
        if job == "install":
            if not setup.ask("Install NetWatch on this PC?\n\nIt starts with Windows and records "
                             "internet usage per app. An older version is replaced; your history "
                             "and settings stay."):
                return 1
            conn = models.connect()
            setup.tell(setup.install(conn))
        else:
            if not setup.ask("Remove NetWatch from this PC?\n\nApps you blocked get their "
                             "internet back.", default_no=True):
                return 1
            delete = setup.ask("Also delete your usage history and settings for good?\n\nChoose "
                               "No to keep them for a later installation.", default_no=True)
            conn = models.connect()
            setup.tell(setup.uninstall(conn, delete))
        return 0
    except Exception as exc:
        setup.tell(f"This did not work: {exc}", problem=True)
        return 1
    finally:
        if conn:
            conn.close()


def main() -> int:
    if len(sys.argv) < 2 and not programs.PACKAGED:
        print(__doc__)
        return 2
    if len(sys.argv) < 2 or sys.argv[1] in ("install", "uninstall"):
        return install_or_remove(sys.argv[1] if len(sys.argv) > 1 else "install")
    conn = models.connect()
    try:
        message, code = run(conn, sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None), 0
    except Exception as exc:
        message, code = str(exc) or type(exc).__name__, 1
    with conn:
        models.set_settings(conn, {"status.admin_result": message})
    conn.close()
    print(message)
    return code


if __name__ == "__main__":
    sys.exit(main())
