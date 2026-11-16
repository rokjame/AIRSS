@echo off
title AIRSS Launcher
cd /d "%~dp0"

echo ========================================================
echo                     AIRSS Launcher
echo ========================================================
echo [1/2] Opening Backend in new window (Port 8080)...
start "AIRSS Backend (8080)" cmd /k "%~dp0scripts\start-backend.bat"

echo [2/2] Opening Frontend in new window (Port 5173)...
start "AIRSS Frontend (5173)" cmd /k "%~dp0scripts\start-frontend.bat"

echo.
echo ========================================================
echo Both windows have been opened!
echo.
echo Local Access:
echo   - Frontend (Recommended): http://localhost:5173
echo   - Backend Direct:        http://localhost:8080
echo.
echo LAN Access:
echo   - WLAN 2: http://192.168.1.13:5173
echo   - WLAN:   http://192.168.2.147:5173
echo.
echo Keep the backend and frontend terminal windows open!
echo ========================================================
echo.
pause
