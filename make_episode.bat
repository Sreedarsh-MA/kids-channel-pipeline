@echo off
cd /d "%~dp0"
echo Building every episode in episodes\pending ...
python make_episode.py --pending
if errorlevel 1 (
  echo.
  echo Something failed - see the messages above.
)
echo.
pause
