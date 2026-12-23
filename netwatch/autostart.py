"""Starts NetWatch with Windows, using two Task Scheduler tasks.

    python -m netwatch.autostart install     (Administrator)
    python -m netwatch.autostart remove      (Administrator)
    python -m netwatch.autostart shortcut    desktop shortcut, no Administrator

"NetWatch Collector" runs with the highest privileges, so it can capture traffic
without asking for permission each time. "NetWatch Dashboard" runs normally and
starts in the tray.
"""
import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import escape

from netwatch import paths, programs

ICON = Path(__file__).parent / "ui" / "assets" / "netwatch.ico"
COLLECTOR_TASK = "NetWatch Collector"
DASHBOARD_TASK = "NetWatch Dashboard"

# Windows' defaults would end a task on battery power or after three days.
_XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.3" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>{description}</Description></RegistrationInfo>
  <Triggers><LogonTrigger><Enabled>true</Enabled><UserId>{user}</UserId></LogonTrigger></Triggers>
  <Principals><Principal id="Author">
    <UserId>{user}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>{level}</RunLevel>
  </Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <RestartOnFailure><Interval>PT1M</Interval><Count>10</Count></RestartOnFailure>
    <IdleSettings><StopOnIdleEnd>false</StopOnIdleEnd></IdleSettings>
    <Priority>{priority}</Priority>
  </Settings>
  <Actions Context="Author"><Exec>
    <Command>{command}</Command><Arguments>{arguments}</Arguments>
    <WorkingDirectory>{folder}</WorkingDirectory>
  </Exec></Actions>
</Task>"""


def task_xml(description: str, command: tuple[str, str, str], admin: bool, user: str) -> str:
    program, arguments, folder = command
    return _XML.format(
        description=escape(description), user=escape(user),
        level="HighestAvailable" if admin else "LeastPrivilege",
        priority=5, command=escape(program), arguments=escape(arguments), folder=escape(folder))


def _task_folder():
    import win32com.client
    service = win32com.client.Dispatch("Schedule.Service")
    service.Connect()
    return service.GetFolder("\\")


def install(installed_in: Path | None = None) -> None:
    user = paths._signed_in_user()
    folder = _task_folder()
    for name, description, command, admin in (
            (COLLECTOR_TASK, "Records internet usage per app.",
             programs.command("collector", folder=installed_in), True),
            (DASHBOARD_TASK, "Shows the NetWatch tray icon.",
             programs.command("dashboard", "--hidden", folder=installed_in), False)):
        # 6 = create or replace; 3 = run as the signed-in user, no password kept
        folder.RegisterTask(name, task_xml(description, command, admin, user), 6, None, None, 3)


def remove() -> None:
    folder = _task_folder()
    for name in (COLLECTOR_TASK, DASHBOARD_TASK):
        if is_installed(name):
            folder.DeleteTask(name, 0)


def is_installed(name: str = COLLECTOR_TASK) -> bool:
    try:
        _task_folder().GetTask(name)
        return True
    except Exception:       # "not found" arrives as a COM error
        return False


def run_collector_task() -> bool:
    """Start the collector through its task, which needs no permission prompt."""
    result = subprocess.run(["schtasks", "/run", "/tn", COLLECTOR_TASK], capture_output=True,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    return result.returncode == 0


def desktop() -> Path:
    """Asking Windows for the folder also works when OneDrive has moved it."""
    import win32com.client
    return Path(win32com.client.Dispatch("WScript.Shell").SpecialFolders("Desktop"))


def create_shortcut(path: Path | None = None, installed_in: Path | None = None) -> None:
    import win32com.client
    program, arguments, folder = programs.command("dashboard", folder=installed_in)
    path = path or desktop() / "NetWatch.lnk"
    link = win32com.client.Dispatch("WScript.Shell").CreateShortcut(str(path))
    link.TargetPath = program
    link.Arguments = arguments
    link.WorkingDirectory = folder
    link.IconLocation = program if installed_in else str(ICON)
    link.Description = "Internet usage per app"
    link.Save()


def main() -> int:
    actions = {"install": install, "remove": remove, "shortcut": create_shortcut}
    if len(sys.argv) != 2 or sys.argv[1] not in actions:
        print(__doc__)
        return 2
    try:
        actions[sys.argv[1]]()
    except Exception as exc:
        # Runs without a window when started by the dashboard, so also log it.
        message = f"Autostart '{sys.argv[1]}' failed: {exc}"
        (paths.ensure_data_dir() / "autostart.log").write_text(message, encoding="utf-8")
        print(message + "\nAn Administrator terminal is needed to install or remove.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
