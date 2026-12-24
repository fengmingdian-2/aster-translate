@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
set "PY=python"
if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"
"%PY%" -X utf8 "%~dp0scripts\start.py" "%~1"
set "EC=%errorlevel%"
pause
exit /b %EC%
