@echo off
rem Double-click launcher: runs seed_demo_data.py, which inserts whatever's currently in
rem that file's DEMO_EPISODES list into behavior.db. Edit that list first (person, area,
rem activity, start/end time) if you want different rows than what's already there.
cd /d %~dp0
py -3.11 seed_demo_data.py
pause
