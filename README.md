# NetWatch

Monitors internet usage per app and per destination on Windows.

## Install, update and remove

Open `dist\NetWatch\NetWatch Setup.exe` and choose Yes. It copies NetWatch to
`C:\Program Files\NetWatch`, starts it with Windows and adds shortcuts. Run a newer
Setup the same way to update; your history and settings stay. To install it on another
PC, copy the whole `dist\NetWatch` folder there. Python is not needed.

To remove it: Windows Settings > Apps > Installed apps > NetWatch > Uninstall.

| Program | What it does |
|---|---|
| `NetWatch.exe` | the window and the tray icon, with normal rights |
| `NetWatch Collector.exe` | records the traffic, as Administrator, without a window |
| `NetWatch Setup.exe` | installing, and jobs that need permission, such as blocking |

## Build it from the source code (normal terminal)

```powershell
cd D:\APPS\NetWatch
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
& ".\Build NetWatch.bat"
```

The build ends with a self-test of the finished package. For a new version, change
`VERSION` in `netwatch\programs.py` first.

The sections below run NetWatch straight from the source code, for development. Stop
the installed collector first (tray icon > Stop collector).
## Run the collector (Administrator terminal)

```powershell
D:\APPS\NetWatch\.venv\Scripts\python.exe -m netwatch.collector.service --console
```

Run it from `D:\APPS\NetWatch`. The header shows how traffic is captured:

| Header | Meaning |
|---|---|
| `exact (ETW)` | Windows reports every app's bytes. |
| `ESTIMATED per app` | Not Administrator. The total is right, the split per app is a guess. |

## Run the dashboard

Double-click `Start NetWatch.bat`, or use a normal terminal:

```powershell
D:\APPS\NetWatch\.venv\Scripts\pythonw.exe -m netwatch.main
```

Run it from `D:\APPS\NetWatch`. If the collector is not running, the dashboard
offers to start it as Administrator. Closing the window keeps NetWatch in the
tray; right-click the tray icon and choose Quit to end the dashboard. The
collector is a separate program that keeps recording in the background, without a
window. Use "Stop collector" in the tray menu to end it.

### Fonts

The design uses Inter and JetBrains Mono. Put their `.ttf` files in
`netwatch\ui\fonts` before building. Without them, Segoe UI and Consolas are used.

## Reports

Choose a period and filters on the Reports screen, then export to CSV, Excel or PDF.
"Edit schedule" makes reports by itself; the default is a PDF of the past week, every
Monday at 09:00, in `Documents\NetWatch`. The tray icon must be running for this.

## Limits, alerts and blocking

- Set the data plan and the alerts on the "Limits & settings" screen.
- "Set app limit" on the Apps screen only warns you. "Block internet" adds an outbound
  rule to Windows Firewall, named `NetWatch block: <path>`. If another firewall, such
  as McAfee, is in charge, that rule may have no effect; NetWatch tells you when a
  blocked app still connects.
- "Import Windows history" adds what Windows recorded per app before NetWatch started.
  It has no destinations, and it includes traffic inside your home network.

Blocking, importing and "Start with Windows" ask for Administrator permission.

## Run the tests (normal terminal)

```powershell
.venv\Scripts\python.exe -m pytest
```

## Countries and providers (optional)

1. Make a free account at maxmind.com and download **GeoLite2 Country** and
   **GeoLite2 ASN** in `.mmdb` format.
2. Put `GeoLite2-Country.mmdb` and `GeoLite2-ASN.mmdb` in
   `C:\ProgramData\NetWatch\geoip`. A running collector picks them up by itself.

## Where the data is

`C:\ProgramData\NetWatch`: `netwatch.db` (database) and `collector.log`
(problems). Only you, Administrators and Windows itself can open the folder.
Set `NETWATCH_DATA_DIR` to use another folder.

| Data | Kept for |
|---|---|
| Per second (`traffic_live`) | 5 minutes |
| Per minute | the retention setting, 30 days by default |
| Per hour | 400 days |
| Per day | forever |

## What the numbers mean

- Windows reports the data apps send and receive, without packet headers. Your
  provider counts the headers too, so its figure will be a few percent higher.
- Traffic inside your home network is stored, but not counted as internet.
- With a VPN, the same data can be counted twice: for the app and for the VPN program.
- Browsers with "secure DNS" switched on hide site names from Windows. Those
  connections show the server's own name, or only its IP address.
