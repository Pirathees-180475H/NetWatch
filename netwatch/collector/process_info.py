"""Turns a process id into an app: exe name, path and description."""
import re
import time
from dataclasses import dataclass

import psutil
import win32api
import win32service

RECHECK_SECONDS = 30    # Windows reuses process ids, so look again now and then


@dataclass(frozen=True)
class AppInfo:
    identity: str           # stable key, see schema.sql
    exe_name: str
    path: str | None = None
    description: str | None = None


# Special process ids without an exe file.
SYSTEM = AppInfo("system", "System", None, "Windows kernel and drivers")
UNKNOWN = AppInfo("unknown", "Unknown", None, "App closed before it could be identified")


def app_identity(path: str) -> str:
    r"""Lower-case path with version numbers in FOLDER names replaced by "*".

    ...\Discord\app-1.0.9163\Discord.exe  ->  ...\discord\app-*\discord.exe
    """
    folder, sep, exe = path.lower().rpartition("\\")
    return re.sub(r"\d+(\.\d+)+", "*", folder) + sep + exe


def file_description(path: str) -> str | None:
    """The "File description" you see in the file's Properties > Details."""
    try:
        translations = win32api.GetFileVersionInfo(path, r"\VarFileInfo\Translation")
        for language, codepage in translations:
            text = win32api.GetFileVersionInfo(
                path, rf"\StringFileInfo\{language:04x}{codepage:04x}\FileDescription")
            if text and text.strip():
                return text.strip()
    except Exception:       # no version information in the file
        pass
    return None


class ProcessTable:
    def __init__(self):
        self._cache: dict[int, tuple[float, float, AppInfo]] = {}
        self._descriptions: dict[str, str | None] = {}

    def lookup(self, pid: int) -> AppInfo:
        if pid == 4:
            return SYSTEM
        if pid == 0:
            return UNKNOWN
        now = time.monotonic()
        cached = self._cache.get(pid)
        if cached and now < cached[0]:
            return cached[2]
        try:
            proc = psutil.Process(pid)
            created = proc.create_time()
            if cached and cached[1] == created:
                info = cached[2]            # still the same process
            else:
                info = self._describe(proc)
        except psutil.Error:
            # It has just closed. Trailing packets still belong to it.
            return cached[2] if cached else UNKNOWN
        self._cache[pid] = (now + RECHECK_SECONDS, created, info)
        return info

    def _describe(self, proc: psutil.Process) -> AppInfo:
        name = proc.name()
        try:
            path = proc.exe()
        except psutil.AccessDenied:
            path = None
        if not path or "\\" not in path:
            return AppInfo(name.lower(), name)      # protected Windows process
        if path not in self._descriptions:
            self._descriptions[path] = file_description(path)
        if name.lower() == "svchost.exe":
            service = self._service_name(proc)
            if service:
                return AppInfo(f"{app_identity(path)}|{service.lower()}",
                               f"svchost ({service})", path, "Windows service")
        return AppInfo(app_identity(path), name, path, self._descriptions[path])

    @staticmethod
    def _service_name(proc: psutil.Process) -> str | None:
        """Which Windows service a svchost.exe runs, e.g. "Windows Update".

        None if it hosts several, because then the traffic could be any of them.
        """
        try:
            manager = win32service.OpenSCManager(
                None, None, win32service.SC_MANAGER_ENUMERATE_SERVICE)
            try:
                services = win32service.EnumServicesStatusEx(
                    manager, win32service.SERVICE_WIN32, win32service.SERVICE_ACTIVE)
            finally:
                win32service.CloseServiceHandle(manager)
        except win32service.error:
            return None
        names = [s["DisplayName"] for s in services if s["ProcessId"] == proc.pid]
        return names[0] if len(names) == 1 else None

    def forget_closed(self) -> None:
        """Drop processes that no longer exist, so memory does not grow."""
        alive = set(psutil.pids())
        self._cache = {p: v for p, v in self._cache.items() if p in alive}
