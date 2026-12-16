@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -File ".\scripts\phone.ps1"
if errorlevel 1 pause
