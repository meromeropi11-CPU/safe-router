@echo off
chcp 65001 >nul
cd /d %~dp0
echo Safe Router を起動します: http://127.0.0.1:20129/dashboard
echo 止めるときは Ctrl+C
py router.py
pause
