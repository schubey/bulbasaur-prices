@echo off
cd /d "%~dp0"
rem Get the latest collection (and anything pushed from the Mac) before updating
git pull --rebase --autostash || echo Could not pull from GitHub, carrying on with the copy on this computer.
python fetch_prices.py
if errorlevel 1 (pause & exit /b)
python rebuild_dashboard.py
if errorlevel 1 (pause & exit /b)
start "" "%~dp0dashboard.html"
