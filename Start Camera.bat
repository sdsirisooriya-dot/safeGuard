@echo off
rem Double-click launcher: starts the room monitor straight away (same as run.py's
rem menu option 1), no menu to click through first. Drag this file onto your Desktop
rem (right-click it > Send to > Desktop (create shortcut)) if you want it there too -
rem a ready-made copy already sits on your Desktop as well.
cd /d %~dp0
py -3.11 -m safeguard %*
pause
