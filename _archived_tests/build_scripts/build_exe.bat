@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================================
echo   引擎 engine.exe  -  Nuitka 加固编译(源码 -^> 机器码)
echo   含: 非对称授权校验(license_guard) + 功能授权绑定(content_guard)
echo ============================================================
echo.

echo [1/2] 安装/更新 Nuitka ...
python -m pip install -U nuitka zstandard ordered-set
if errorlevel 1 goto :err

echo.
echo [2/2] 编译引擎 engine.exe (首次会自动下载 C 编译器, 请耐心等待) ...
rem 说明: 不用 --lto (Nuitka 自带 zig 编译器开 LTO 会报 __DENORML/__INFL 链接错); 加固靠机器码编译+剥离docstring
python -m nuitka --onefile --standalone --assume-yes-for-downloads --windows-icon-from-ico=app.ico ^
  --python-flag=no_docstrings,no_asserts ^
  --include-module=license_guard --include-module=content_guard --include-module=_lic_crypto ^
  --include-data-files=disposable_domains.txt=disposable_domains.txt ^
  --output-filename=engine.exe --remove-output ^
  check_appleid_create.py
if errorlevel 1 goto :err

echo.
echo ============================================================
echo   完成! 生成了 engine.exe (源码已编译成机器码, 无 .py 可反编译)
echo   注意: _authority.py / keygen.py / _gen_keys.py 为作者私有, 切勿放进发布目录!
echo ============================================================
pause
exit /b 0

:err
echo.
echo [错误] 打包失败, 请把上面的报错发我排查
pause
exit /b 1
