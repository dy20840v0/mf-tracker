@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 厦航积分票跟踪器

rem 选择 Python：优先环境变量 TRACKER_PY，其次 WorkBuddy 内置环境（已装依赖），最后系统 PATH
set "PY=%TRACKER_PY%"
if not defined PY if exist "%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe" set "PY=%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe"
if not defined PY set "PY=python"

echo ============================================
echo   厦航积分票跟踪器 启动中...
echo   使用 Python: %PY%
echo ============================================

"%PY%" -c "import flask,requests,apscheduler,playwright" 2>nul
if errorlevel 1 (
  echo 正在安装依赖，请稍候...
  "%PY%" -m pip install -r requirements.txt
)

start "" http://127.0.0.1:8765
"%PY%" -m backend.app
if errorlevel 1 (
  echo.
  echo 启动失败，请查看上方错误信息。
  echo 常见原因：端口 8765 已被其他程序占用。
)
pause
