@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PORT=5000

echo Starting MarketPrice Kyiv on http://localhost:%PORT% ...
start "" cmd /c "timeout /t 2 /nobreak >nul && start http://localhost:%PORT%"
".\venv\Scripts\python.exe" webapp.py
pause
