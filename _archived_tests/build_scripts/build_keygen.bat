@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================================
echo   作者工具: 授权码生成器.exe  (Ed25519 私钥签发, 仅本机用)
echo   ⚠️ 内含私钥, 严禁外发/打包进客户端发布目录!
echo ============================================================
echo.

if not exist "_authority.py" goto :nokey
findstr /C:"@@" "_authority.py" >nul 2>nul
if not errorlevel 1 goto :nokey

python -m pip install -U nuitka zstandard ordered-set
if errorlevel 1 goto :err

python -m nuitka --onefile --standalone --assume-yes-for-downloads --windows-icon-from-ico=app.ico ^
  --enable-plugin=tk-inter ^
  --include-module=_authority --include-module=license_guard --include-module=_lic_crypto ^
  --windows-console-mode=disable ^
  --python-flag=no_docstrings,no_asserts ^
  --output-filename=授权码生成器.exe --remove-output ^
  keygen.py
if errorlevel 1 goto :err

echo.
echo ============================================================
echo   完成! 生成 授权码生成器.exe  (留作者本机发证, 切勿外发)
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
