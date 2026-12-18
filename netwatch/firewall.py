"""Blocks the internet for single apps, with rules in Windows Firewall.

Reading the rules works for everyone; changing them needs Administrator rights
and happens in netwatch.admin.
"""
import os
import subprocess
import winreg
from pathlib import Path

PREFIX = "NetWatch block: "
_RULES = r"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules"


def why_not(path: str | None) -> str:
    """A reason why this app cannot be blocked, or ""."""
    if not path or not Path(path).is_absolute() or '"' in path:
        return "Windows does not say which file this app is, so it cannot be blocked."
    if Path(path).name.lower() == "svchost.exe":
        return ("Many Windows services share this file. Blocking it would cut off the whole PC, "
                "so NetWatch does not offer it.")
    return ""


def blocked_paths() -> list[str]:
    """Files that NetWatch blocks now, read from Windows' own list of rules."""
    found = []
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _RULES) as key:
        for i in range(winreg.QueryInfoKey(key)[1]):
            rule = str(winreg.EnumValue(key, i)[1])
            if PREFIX not in rule:
                continue
            parts = dict(p.partition("=")[::2] for p in rule.split("|"))
            if parts.get("Active") == "TRUE" and parts.get("Action") == "Block" \
                    and parts.get("App"):
                found.append(os.path.expandvars(parts["App"]))
    return sorted(set(found), key=str.lower)


def is_blocked(path: str | None) -> bool:
    return bool(path) and path.lower() in (p.lower() for p in blocked_paths())


def _netsh(*arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run(["netsh", "advfirewall", "firewall", *arguments], capture_output=True,
                          text=True, errors="replace", creationflags=subprocess.CREATE_NO_WINDOW)


def block(path: str) -> None:
    """Administrator only."""
    reason = why_not(path)
    if reason:
        raise ValueError(reason)
    _netsh("delete", "rule", f"name={PREFIX}{path}")        # never two rules for one app
    result = _netsh("add", "rule", f"name={PREFIX}{path}", "dir=out", "action=block",
                    f"program={path}", "enable=yes", "profile=any")
    if result.returncode:
        raise OSError(result.stdout.strip() or result.stderr.strip())


def unblock(path: str) -> None:
    """Administrator only."""
    result = _netsh("delete", "rule", f"name={PREFIX}{path}")
    if result.returncode and is_blocked(path):
        raise OSError(result.stdout.strip() or result.stderr.strip())
