@echo off
setlocal
chcp 65001 >nul
where node.exe >nul 2>nul
if errorlevel 1 (
  echo Aster Translate requires Node.js 24 or newer on PATH.
  if "%~1"=="" pause
  exit /b 1
)
node.exe "%~dp0bin\aster-translate.mjs" %*
set "rc=%errorlevel%"
if not "%rc%"=="0" if "%~1"=="" pause
exit /b %rc%
