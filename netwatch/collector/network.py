"""Finds out which network the PC is using (Wi-Fi name or adapter name)."""
import logging
import socket
import time
import winreg

import psutil

log = logging.getLogger(__name__)

ADAPTERS_KEY = (r"SYSTEM\CurrentControlSet\Control\Network"
                r"\{4D36E972-E325-11CE-BFC1-08002BE10318}")


def default_adapter() -> str | None:
    """Name of the adapter that carries internet traffic, e.g. "Wi-Fi"."""
    for family, target in ((socket.AF_INET, "8.8.8.8"),
                           (socket.AF_INET6, "2001:4860:4860::8888")):
        try:
            # "Connecting" a UDP socket sends nothing. It only makes Windows
            # pick a route, which tells us the local address in use.
            with socket.socket(family, socket.SOCK_DGRAM) as s:
                s.connect((target, 53))
                address = s.getsockname()[0]
        except OSError:
            continue
        for name, addresses in psutil.net_if_addrs().items():
            if any(a.address.split("%")[0] == address for a in addresses):
                return name
    return None


def _media_type(name: str) -> int | None:
    """Media type of an adapter from the registry; 2 means Wi-Fi."""
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, ADAPTERS_KEY) as root:
        for i in range(winreg.QueryInfoKey(root)[0]):
            guid = winreg.EnumKey(root, i)
            try:
                with winreg.OpenKey(root, guid + r"\Connection") as key:
                    if winreg.QueryValueEx(key, "Name")[0] != name:
                        continue
                    try:
                        return winreg.QueryValueEx(key, "MediaSubType")[0]
                    except OSError:
                        return None
            except OSError:
                continue
    return None


def _profile_name(adapter: str) -> str | None:
    """Windows' name for the connected network. On Wi-Fi this is the SSID.

    Asking the Wi-Fi driver directly needs Location permission on Windows 11;
    the list of connection profiles does not.
    """
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    wmi = win32com.client.GetObject(r"winmgmts:root\StandardCimv2")
    for profile in wmi.ExecQuery("SELECT Name, InterfaceAlias FROM MSFT_NetConnectionProfile"):
        if profile.InterfaceAlias == adapter:
            return profile.Name
    return None


_name_cache: dict[str, tuple[float, str | None]] = {}


def _cached_profile_name(adapter: str) -> str | None:
    """The lookup costs some CPU, so repeat it only every 30 seconds."""
    now = time.monotonic()
    expires, name = _name_cache.get(adapter, (0.0, None))
    if now >= expires:
        name = _profile_name(adapter)
        _name_cache[adapter] = (now + 30, name)
    return name


def active_network() -> tuple[str, str]:
    """(name, type) of the network in use; type is 'wifi', 'ethernet' or 'other'."""
    adapter = default_adapter()
    if adapter is None:
        return "Offline", "other"
    try:
        if _media_type(adapter) == 2:
            return (_cached_profile_name(adapter) or adapter), "wifi"
        return adapter, ("ethernet" if adapter.lower().startswith("ethernet") else "other")
    except Exception as exc:
        log.warning("Could not read the network name: %s", exc)
        return adapter, "other"
