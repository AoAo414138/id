@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================================
echo   一键打包: GUI(AppleID存在检测.exe) + 引擎(engine.exe)
echo ------------------------------------------------------------
echo   首次请先运行:  python _gen_keys.py   (生成密钥并注入)
echo ============================================================
echo.

if not exist "_authority.py" goto :nokey
findstr /C:"@@" "_authority.py" >nul 2>nul
if not errorlevel 1 goto :nokey

echo [步骤 1/2] 打包 GUI ...
call "%~dp0build_gui.bat"
if errorlevel 1 goto :err

echo.
echo [步骤 2/2] 打包引擎 ...
call "%~dp0build_exe.bat"
if errorlevel 1 goto :err

echo.
echo ============================================================
echo   全部完成! 发布目录请只放:
echo     AppleID存在检测.exe  engine.exe  使用说明.txt  proxy_settings.json
echo   切勿放: _authority.py / keygen.py / _gen_keys.py / *.py 源码
echo ============================================================
pause
exit /b 0

:nokey
echo [错误] 尚未初始化密钥。请先运行:  python _gen_keys.py
pause
exit /b 1

:err
echo.
echo [错误] 打包失败, 见上面的报错
pause
exit /b 1
