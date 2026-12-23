@echo off
rem Runs UltraDisplay in this console window, instead of as an icon next to the clock (the Start
rem menu shortcut). Quit that copy first. Options go after the command, e.g.
rem   UltraDisplay.cmd --output 2 --bitrate 30M   (run "UltraDisplay.cmd --help" to see them all).
title UltraDisplay
cd /d "%~dp0"
"%~dp0python\python.exe" "%~dp0ultradisplay_host.py" %*
if errorlevel 1 pause
