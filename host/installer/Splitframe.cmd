@echo off
rem Runs Splitframe in this console window, instead of as an icon next to the clock (the Start
rem menu shortcut). Quit that copy first. Options go after the command, e.g.
rem   Splitframe.cmd --output 2 --bitrate 30M   (run "Splitframe.cmd --help" to see them all).
title Splitframe
cd /d "%~dp0"
"%~dp0python\python.exe" "%~dp0splitframe_host.py" %*
if errorlevel 1 pause
