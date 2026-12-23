"""Tests for starting with Windows. Nothing is registered on this PC."""
import xml.etree.ElementTree as ET
from pathlib import Path

from netwatch import autostart, programs, setup

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


def test_task_settings_keep_it_running():
    xml = autostart.task_xml("A & B", programs.command("collector"), True, r"PC\me")
    root = ET.fromstring(xml.split("?>", 1)[1])

    def text(path):
        return root.find(path, NS).text
    assert text(".//t:RunLevel") == "HighestAvailable"
    assert text(".//t:ExecutionTimeLimit") == "PT0S"
    assert text(".//t:StopIfGoingOnBatteries") == "false"
    assert text(".//t:DisallowStartIfOnBatteries") == "false"
    assert text(".//t:Command").endswith("pythonw.exe")
    assert text(".//t:Arguments") == "-m netwatch.collector.service"
    assert (programs.home() / "netwatch" / "main.py").exists()


def test_dashboard_task_is_not_administrator():
    xml = autostart.task_xml("x", programs.command("dashboard", "--hidden"), False, r"PC\me")
    assert "LeastPrivilege" in xml

def test_installed_copy_is_started_from_its_own_folder():
    program, arguments, folder = programs.command("dashboard", "--hidden", folder=Path(r"C:\P\NetWatch"))
    assert (program, arguments, folder) == (r"C:\P\NetWatch\NetWatch.exe", "--hidden", r"C:\P\NetWatch")


def test_update_replaces_all_files(tmp_path):
    source, target = tmp_path / "source", tmp_path / "Programs" / "NetWatch"
    source.mkdir()
    (source / "new.txt").write_text("2")
    target.mkdir(parents=True)
    (target / "old.txt").write_text("1")
    setup.copy_program(source, target)
    assert [p.name for p in target.iterdir()] == ["new.txt"]
    assert [p.name for p in target.parent.iterdir()] == ["NetWatch"]


def test_setup_closes_only_netwatch():
    folder = Path(r"C:\Program Files\NetWatch")
    assert setup.is_netwatch(r"C:\Program Files\NetWatch\NetWatch.exe", [], folder)
    assert setup.is_netwatch(r"D:\x\pythonw.exe", ["pythonw", "-m", "netwatch.main"], folder)
    assert not setup.is_netwatch(r"D:\x\python.exe", ["python", "other.py"], folder)
    assert not setup.is_netwatch(r"C:\tools\notes.exe", ["-m netwatch.main"], folder)
    assert not setup.is_netwatch("", [], folder)
