@echo off
title AIRSS Backend [Port 8080]
cd /d "%~dp0.."
set "PYTHONPATH=%CD%"
set "AIRSS_DATA_DIR=%CD%\.tmpdata\dev"
set "AIRSS_COOKIE_SECURE=false"
set "AIRSS_CORS_ORIGINS=*"

echo ========================================================
echo              AIRSS Backend Server (Port 8080)
echo ========================================================
echo Directory: %CD%
echo Data Dir:  %AIRSS_DATA_DIR%
echo Listening: http://0.0.0.0:8080 (LAN Accessible)
echo ========================================================
echo.

:loop
"C:\Users\rokja\miniforge3\envs\airss\python.exe" -m airss.main --data-dir "%AIRSS_DATA_DIR%" --host 0.0.0.0 --port 8080 --no-cookie-secure

echo.
echo ========================================================
echo [Notice] Backend server stopped or restarted.
echo Auto-restarting in 2 seconds... (Press Ctrl+C to stop)
echo ========================================================
timeout /t 2 /nobreak >nul
goto loop
