@echo off
cd /d "%~dp0"
if not exist "build\os_core.dll" powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\build.ps1"
if not exist "build\os_core.dll" exit /b 1
py -3 gui\app.py
if errorlevel 1 pause
