@echo off
setlocal
cd /d "%~dp0"
if exist ".runtime\python.exe" (
  ".runtime\python.exe" launch.py
) else (
  if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" launch.py
  ) else (
    echo Use the Docker or Python setup in README.md.
    pause
    exit /b 1
  )
)
if errorlevel 1 pause
