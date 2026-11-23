@echo off
REM Launched by start-detached.ps1 through WMI, so it does not belong to any
REM terminal's job object: closing the console window or the laptop entering
REM modern standby (S0) will not terminate it.
title AIRSS Frontend [Port 5173]
cd /d "%~dp0..\frontend"

:loop
echo.>> "%CD%\..\logs\frontend.out.log"
echo ===== %DATE% %TIME% frontend starting =====>> "%CD%\..\logs\frontend.out.log"
node node_modules\vite\bin\vite.js --host 0.0.0.0 --port 5173 >> "%CD%\..\logs\frontend.out.log" 2>> "%CD%\..\logs\frontend.err.log"

echo ===== %DATE% %TIME% frontend exited, restart in 2s =====>> "%CD%\..\logs\frontend.out.log"
timeout /t 2 /nobreak >nul
goto loop
