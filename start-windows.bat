@echo off
cd /d "%~dp0"
start "" http://localhost:8000
where py >nul 2>nul && (py server.py) || (python server.py)
pause
