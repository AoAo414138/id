@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================================
echo   GUI 主程序 AppleID存在检测.exe  -  Nuitka 加固编译
echo   含: 机器码激活界面(非对称授权) ; customtkinter 界面
echo ============================================================
echo.

echo [1/2] 安装/更新 Nuitka 与界面依赖 ...
python -m pip install -U nuitka zstandard ordered-set customtkinter
if errorlevel 1 goto :err

echo.
echo [2/2] 编译 GUI (无控制台窗口; 首次会自动下载 C 编译器, 请耐心等待) ...
python -m nuitka --onefile --standalone --assume-yes-for-downloads --windows-icon-from-ico=app.ico ^
  --enable-plugin=tk-inter ^
  --include-package=customtkinter --include-package-data=customtkinter ^
  --include-module=license_guard --include-module=_lic_crypto ^
  --include-package=psutil ^
  --windows-console-mode=disable ^
  --python-flag=no_docstrings,no_asserts ^
  --output-filename=AppleID存在检测.exe --remove-output ^
  app.py
if errorlevel 1 goto :err
rem 如需图标, 加:  --windows-icon-from-ico=app.ico

echo.
echo ============================================================
echo   完成! 生成了 AppleID存在检测.exe
echo   与 engine.exe 放同一目录发布即可。
echo   注意: _authority.py / keygen.py / _gen_keys.py 为作者私有, 切勿放进发布目录!
echo ============================================================
pause
exit /b 0

:err
echo.
echo [错误] 打包失败, 请把上面的报错发我排查
pause
exit /b 1
