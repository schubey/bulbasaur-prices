@echo off
cd /d "%~dp0"
python fetch_prices.py
if errorlevel 1 (pause & exit /b)
python rebuild_dashboard.py
if errorlevel 1 (pause & exit /b)
python serve.py
if errorlevel 1 pause
