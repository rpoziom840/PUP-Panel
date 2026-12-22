@echo off
setlocal
set "PROJECT=%~dp0..\.."
set "PUP_PYTHON=%PROJECT%\.venv\Scripts\python.exe"
set "PUP_NOTICES=%PROJECT%\.venv\release-notices"
if not exist "%PUP_PYTHON%" set "PUP_PYTHON=%PROJECT%\pup_panel\.venv\runtime\Scripts\python.exe"
if not exist "%PUP_NOTICES%\LGPL-3.0.txt" set "PUP_NOTICES=%PROJECT%\pup_panel\.venv\release-notices"
if exist "%PROJECT%\pup_panel\.venv\release-tools\PyInstaller" set "PYTHONPATH=%PROJECT%\pup_panel\.venv\release-tools;%PYTHONPATH%"
if not exist "%PUP_PYTHON%" (
    echo Brak srodowiska Pythona. Zobacz instrukcje przygotowania w README.md.
    exit /b 1
)
if "%~1"=="" (
    echo Uzycie: ZBUDUJ-PACZKE.bat v0.3.5-test.2
    exit /b 2
)
"%PUP_PYTHON%" "%~dp0build_release.py" "%~1" --notices "%PUP_NOTICES%"
exit /b %ERRORLEVEL%
