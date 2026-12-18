@echo off
setlocal
cd /d "%~dp0"
set "PY=D:\code\miniforge\pac\envs\sd310\python.exe"
if not exist "%PY%" (
  echo Python environment not found: %PY%
  pause
  exit /b 1
)
"%PY%" -m glassplayer %*
