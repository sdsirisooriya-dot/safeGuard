@echo off
cd /d %~dp0
echo Installing SafeGuard packages for Python 3.11 ...
py -3.11 -m pip install --upgrade pip
py -3.11 -m pip install -r requirements.txt
rem Some packages pull in the "headless" OpenCV, which cannot open windows. Replace it.
py -3.11 -m pip uninstall -y opencv-python-headless >nul 2>&1
py -3.11 -m pip install --force-reinstall --no-deps opencv-python
if not exist config.json copy config.example.json config.json
echo.
echo Done. Open config.json, add your Telegram token + chat id, then run test_telegram.bat
pause
