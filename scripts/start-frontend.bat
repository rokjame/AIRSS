@echo off
title AIRSS Frontend [Port 5173]
cd /d "%~dp0..\frontend"

echo ========================================================
echo             AIRSS Frontend Dev Server (Port 5173)
echo ========================================================
echo Directory: %CD%
echo Listening: http://0.0.0.0:5173
echo API Proxy: http://127.0.0.1:8080
echo ========================================================
echo.

call npm run dev -- --host 0.0.0.0 --port 5173

echo.
echo ========================================================
echo [Notice] Frontend server stopped.
echo ========================================================
pause
