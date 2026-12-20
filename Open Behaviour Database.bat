@echo off
rem Double-click launcher: opens behavior.db with whatever program Windows has it
rem associated with - DB Browser for SQLite, if you installed it as suggested in the
rem README, lets you both browse AND edit it from there. The first time you run this,
rem if nothing's associated yet, Windows will ask you to pick a program - choose DB
rem Browser for SQLite (and tick "always use this app" so it's a one-time question).
cd /d %~dp0
if not exist "behavior.db" (
    echo No behavior.db yet - run SafeGuard at least once first, with someone in view,
    echo or run seed_demo_data.py to add some made-up data.
    pause
    exit /b
)
start "" "behavior.db"
