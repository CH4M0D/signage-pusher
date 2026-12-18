@echo off
rem Builds dist\SignagePusher\SignagePusher.exe (runs the tests first).
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    python -m venv .venv || goto :error
    .venv\Scripts\python -m pip install -r signage_pusher\requirements.txt || goto :error
)
.venv\Scripts\python build.py %* || goto :error
echo.
echo Done: dist\SignagePusher\SignagePusher.exe and the installer in dist\
exit /b 0
:error
echo Build failed.
exit /b 1
