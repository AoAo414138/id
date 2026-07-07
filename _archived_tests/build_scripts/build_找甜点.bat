@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================================
echo   找甜点 (代理并发甜点探测器) - Nuitka 编译为 找甜点.exe
echo   控制台程序; 多进程绕开 GIL 探测代理并发天花板
echo ============================================================
echo.

echo [1/2] 安装/更新 Nuitka 与依赖 ...
python -m pip install -U nuitka zstandard ordered-set requests urllib3
if errorlevel 1 goto :err

echo.
echo [2/2] 编译 找甜点.exe (首次会自动下载 C 编译器, 请耐心等待) ...
rem 控制台模式保留(要看实时扫描输出); --onefile 多进程已在源码用 mp.freeze_support() 处理
python -m nuitka --onefile --standalone --assume-yes-for-downloads ^
  --include-package=requests --include-package=urllib3 --include-package=certifi ^
  --include-package=charset_normalizer --include-package=idna ^
  --python-flag=no_docstrings,no_asserts ^
  --output-filename=找甜点.exe --remove-output ^
  找甜点.py
if errorlevel 1 goto :err

echo.
echo ============================================================
echo   完成! 生成了 找甜点.exe
echo   用法: 双击运行(读同目录 proxy_settings.json 的 apple_proxy),
echo         或命令行  找甜点.exe --max 8000 --procs 30
echo ============================================================
pause
exit /b 0

:err
echo.
echo [错误] 打包失败, 请把上面的报错发我排查
pause
exit /b 1
