@echo off
rem Opens the NetWatch dashboard. It can start the collector for you.
cd /d "%~dp0"
start "" ".venv\Scripts\pythonw.exe" -m netwatch.main
