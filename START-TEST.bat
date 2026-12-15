@echo off
setlocal
if not defined PUP_PANEL_DATA_DIR set "PUP_PANEL_DATA_DIR=%LOCALAPPDATA%\PUP Panel\Test"
call "%~dp0START.bat"
