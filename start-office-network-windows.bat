@echo off
cd /d "%~dp0"
set KIOSK_BIND=0.0.0.0
start "" http://localhost:8000
where py >nul 2>nul && (py server.py) || (python server.py)
pause
