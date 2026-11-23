@echo off
REM Launched by start-detached.ps1 through WMI, so it does not belong to any
REM terminal's job object: closing the console window or the laptop entering
REM modern standby (S0) will not terminate it.
title AIRSS Backend [Port 8080]
cd /d "%~dp0.."
set "PYTHONPATH=%CD%"
set "AIRSS_DATA_DIR=%CD%\.tmpdata\dev"
set "AIRSS_CORS_ORIGINS=*"

:loop
echo.>> "%CD%\logs\backend.out.log"
echo ===== %DATE% %TIME% backend starting =====>> "%CD%\logs\backend.out.log"
"C:\Users\rokja\miniforge3\envs\airss\python.exe" -m airss.main --data-dir "%AIRSS_DATA_DIR%" --host 0.0.0.0 --port 8080 --no-cookie-secure >> "%CD%\logs\backend.out.log" 2>> "%CD%\logs\backend.err.log"

echo ===== %DATE% %TIME% backend exited, restart in 2s =====>> "%CD%\logs\backend.out.log"
timeout /t 2 /nobreak >nul
goto loop
