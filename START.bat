@echo off
setlocal
cd /d "%~dp0"
set "PUP_PANEL_PYTHON=python"
if exist "pup_panel\.venv\runtime\Scripts\python.exe" set "PUP_PANEL_PYTHON=pup_panel\.venv\runtime\Scripts\python.exe"
if exist ".venv\Scripts\python.exe" set "PUP_PANEL_PYTHON=.venv\Scripts\python.exe"
"%PUP_PANEL_PYTHON%" main.py
if errorlevel 1 pause
