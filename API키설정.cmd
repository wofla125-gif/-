@echo off
chcp 65001 >nul
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File "%~dp0launch.ps1" -ManageKeys
if errorlevel 1 pause
