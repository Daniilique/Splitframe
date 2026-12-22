@echo off
rem Double-click to install the UltraDisplay host. Pass -AutoStart to start it at sign-in,
rem or -Uninstall to remove it.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
