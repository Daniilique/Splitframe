@echo off
rem Starts the UltraDisplay host. To change its options, add them after %* below, e.g.
rem   --output 2   or   --bitrate 30M   (run "UltraDisplay.cmd --help" to see them all).
title UltraDisplay
cd /d "%~dp0"
"%~dp0python\python.exe" "%~dp0ultradisplay_host.py" %*
if errorlevel 1 pause
