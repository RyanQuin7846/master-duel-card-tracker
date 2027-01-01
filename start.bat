@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
set "UV="
for /f "delims=" %%i in ('where uv 2^>nul') do if not defined UV set "UV=%%i"
if not defined UV (
  echo 没有找到 uv，请先安装： winget install astral-sh.uv
  pause
  exit /b 1
)
"%UV%" run python -m mdtool %*
if errorlevel 1 pause
