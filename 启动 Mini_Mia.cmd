@echo off
setlocal
cd /d "%~dp0"
title Mini_Mia 1.1
set "PY=runtime\python.exe"
if not exist "%PY%" set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo Mini_Mia: Python runtime missing. Extract the full portable ZIP or see README.md.
  pause
  exit /b 1
)
"%PY%" -B -X utf8 server.py --desktop %*
if errorlevel 1 pause
