@echo off
rem Builds dist\NetWatch, then checks that nothing is missing.
cd /d "%~dp0"
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --log-level WARN --distpath dist --workpath build packaging\netwatch.spec || goto failed
start "" /wait "dist\NetWatch\NetWatch.exe" --self-test "%cd%\build\self-test.txt"
set result=%errorlevel%
type "build\self-test.txt"
if not "%result%"=="0" goto failed
echo.
echo Done. Open "dist\NetWatch\NetWatch Setup.exe" to install or update.
exit /b 0
:failed
echo.
echo The build failed.
exit /b 1
