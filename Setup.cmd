@echo off
pwsh -NoProfile -STA -File "%~dp0Setup.ps1"
if errorlevel 1 pause
