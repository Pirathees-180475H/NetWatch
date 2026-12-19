"""Imports the per-app history Windows keeps itself (SRUM, about 30-60 days).

Windows notes once an hour how much each app sent and received, without saying
where to. It also counts traffic inside your home network.
"""
import os
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

import win32api
import win32file
import win32service

from netwatch import paths
from netwatch.collector.process_info import SYSTEM, UNKNOWN, app_identity, file_description
from netwatch.db import models

SOURCE = Path(os.environ.get("WINDIR", r"C:\Windows")) / r"System32\sru\SRUDB.dat"
NETWORK = "Imported Windows history"
UNKNOWN_IP = "0.0.0.0"


def copy_database(folder: Path) -> Path:
    """Windows has the file open, so copy it out of a shadow copy (a snapshot)."""
    target = folder / "SRUDB.dat"
    tool = SOURCE.parent.parent / "esentutl.exe"
    result = None
    for extra in (["/vss"], []):
        result = subprocess.run([str(tool), "/y", str(SOURCE), *extra, "/d", str(target)],
                                capture_output=True, text=True, errors="replace",
                                creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode == 0 and target.exists():
            return target
    raise OSError("Windows did not allow copying its history file. "
                  + " ".join(result.stdout.split())[-200:])


def drive_letters() -> dict[str, str]:
    r"""{"\device\harddiskvolume3": "C:"}"""
    found = {}
    for drive in win32api.GetLogicalDriveStrings().split("\0"):
        drive = drive.rstrip("\\")
        try:
            if drive:
                found[win32file.QueryDosDevice(drive).split("\0")[0].lower()] = drive
        except win32file.error:
            continue
    return found

def service_info(name: str) -> tuple[str, str] | None:
    """(title, program) of a service: "Dnscache" -> ("DNS Client", "...svchost.exe")."""
    try:
        manager = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
        try:
            service = win32service.OpenService(manager, name, win32service.SERVICE_QUERY_CONFIG)
            try:
                config = win32service.QueryServiceConfig(service)
            finally:
                win32service.CloseServiceHandle(service)
        finally:
            win32service.CloseServiceHandle(manager)
    except win32service.error:
        return None
    command = os.path.expandvars(config[3])
    if command.startswith('"'):
        return config[8], command[1:].split('"')[0]
    end = command.lower().find(".exe")
    return config[8], command[:end + 4] if end >= 0 else command


def true_case(path: str) -> str:
    """Windows stores some paths in lower case; ask the disk for the real spelling."""
    try:
        return str(Path(path).resolve(strict=True))
    except OSError:
        return path


def identify(name: str, drives: dict[str, str]) -> tuple[str, str, str | None, str | None]:
    """(identity, exe name, path, description), the same way the collector does it."""
    if name.lower().startswith("\\device\\"):
        device = "\\".join(name.split("\\")[:3])
        path = true_case(drives.get(device.lower(), device) + name[len(device):])
        return app_identity(path), path.rsplit("\\", 1)[-1], path, file_description(path)
    if name == UNKNOWN.exe_name:
        return UNKNOWN.identity, name, None, UNKNOWN.description
    if name.lower() == "system":
        return SYSTEM.identity, SYSTEM.exe_name, None, SYSTEM.description
    if "__" in name and "\\" not in name:        # a Microsoft Store app
        short = name.split("_")[0]
        return "store:" + short.lower(), short, None, "Microsoft Store app"
    service = service_info(name) if "\\" not in name else None
    if service:
        title, path = service[0], true_case(service[1])
        exe = path.rsplit("\\", 1)[-1]
        if exe.lower() == "svchost.exe":
            return (f"{app_identity(path)}|{title.lower()}", f"svchost ({title})", path,
                    "Windows service")
        return app_identity(path), exe, path, file_description(path)
    return name.lower(), name.rsplit("\\", 1)[-1], None, None


def read_history(file: Path) -> dict[tuple[int, str], list[int]]:
    """{(hour, SRUM app name): [down, up]}"""
    from dissect.esedb.tools.sru import SRU
    records = []
    with open(file, "rb") as handle:
        for entry in SRU(handle).get_table_entries(table_name="network_data"):
            try:
                name = entry["AppId"]
            except IndexError:
                name = UNKNOWN.exe_name     # an app that Windows no longer lists
            down, up = entry["BytesRecvd"] or 0, entry["BytesSent"] or 0
            if down >= 0 and up >= 0:
                records.append((entry["TimeStamp"].timestamp(),
                                (entry["InterfaceLuid"], entry["L2ProfileId"]), name, down, up))
    return combine(records)


def combine(records) -> dict[tuple[int, str], list[int]]:
    """records: (time, network adapter, app name, down, up)

    Besides one record per app, Windows writes one WITHOUT a name that is the
    total of all apps. Adding that too would count everything twice. Only what
    it has more than the apps together is new: traffic without a known app.
    """
    totals: dict[tuple[int, str], list[int]] = {}
    rest: dict[tuple, list[int]] = {}

    def add(when, name, down, up):
        if down + up > 0:
            # The time is when the hour was written down, so step back into it.
            total = totals.setdefault((models.hour_start(when - 1), name), [0, 0])
            total[0] += down
            total[1] += up

    for when, adapter, name, down, up in records:
        left = rest.setdefault((when, adapter), [0, 0])
        sign = -1 if name else 1
        left[0] += sign * down
        left[1] += sign * up
        if name:
            add(when, name, down, up)
    for (when, _), (down, up) in rest.items():
        add(when, UNKNOWN.exe_name, max(0, down), max(0, up))
    return totals


def store(conn, totals: dict[tuple[int, str], list[int]]) -> tuple[int, int, int, int]:
    """Save hours from before NetWatch's own data. (apps, bytes, first hour, last hour)"""
    drives = drive_letters()
    network = models.upsert_network(conn, NETWORK, "other")
    for table in ("usage_hourly", "traffic_hourly", "traffic_daily"):
        conn.execute(f"DELETE FROM {table} WHERE network_id = ?", (network,))   # import again
    own = conn.execute("SELECT MIN(ts) FROM usage_hourly").fetchone()[0]
    rows = [(hour, name, *t) for (hour, name), t in totals.items() if own is None or hour < own]
    if not rows:
        return 0, 0, 0, 0
    models.add_destination(conn, UNKNOWN_IP, False)
    ids, first = {}, {}
    for hour, name, _, _ in rows:
        first[name] = min(hour, first.get(name, hour))
    for name, hour in first.items():
        identity, exe, path, description = identify(name, drives)
        known = conn.execute("SELECT id FROM apps WHERE identity = ?", (identity,)).fetchone()
        ids[name] = known["id"] if known else models.upsert_app(
            conn, identity, exe, path, description, hour)
        conn.execute("UPDATE apps SET first_seen = MIN(first_seen, ?) WHERE id = ?",
                     (hour, ids[name]))
    models.add_usage(conn, [(hour, ids[name], network, down, up) for hour, name, down, up in rows])
    for table, bucket in (("traffic_hourly", models.hour_start), ("traffic_daily", models.day_start)):
        conn.executemany(
            f"INSERT INTO {table} VALUES (?, ?, ?, ?, 'TCP', 0, ?, ?) ON CONFLICT DO UPDATE SET "
            "bytes_down = bytes_down + excluded.bytes_down, bytes_up = bytes_up + excluded.bytes_up",
            [(bucket(hour), ids[name], UNKNOWN_IP, network, down, up)
             for hour, name, down, up in rows])
    hours = [r[0] for r in rows]
    return len(set(ids.values())), sum(r[2] + r[3] for r in rows), min(hours), max(hours)


def import_history(conn) -> str:
    """Administrator only. Returns a sentence that says what happened."""
    folder = Path(tempfile.mkdtemp(prefix="srum-", dir=paths.ensure_data_dir()))
    try:
        totals = read_history(copy_database(folder))
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    with conn:
        apps, total, first, last = store(conn, totals)
    if not apps:
        return "Windows has no history from before NetWatch started, so nothing was added."
    a, b = datetime.fromtimestamp(first), datetime.fromtimestamp(last)
    return (f"Imported {total / 1e9:.1f} GB for {apps} apps, from {a.day} {a:%b} to {b.day} {b:%b}.")
