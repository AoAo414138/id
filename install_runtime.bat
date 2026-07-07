@echo off
setlocal
cd /d "%~dp0"
title Install VC++ Runtime (required on Windows Server 2012 R2)

echo ============================================================
echo   Installing Microsoft Visual C++ x64 Runtime
echo   (Required ONCE on Windows Server 2012 R2 / 8.1, so that
echo    web.exe / engine.exe can start. Win10/2016+ usually have it.)
echo ============================================================
echo.

if not exist "vc_redist.x64.exe" (
  echo [ERROR] vc_redist.x64.exe not found next to this script.
  pause
  exit /b 1
)

vc_redist.x64.exe /install /passive /norestart
echo.
echo Done. ("already installed" / code 1638 is fine - it means it is present.)
echo Now start the service with:  start.bat   or   kanhu_start.bat
pause
