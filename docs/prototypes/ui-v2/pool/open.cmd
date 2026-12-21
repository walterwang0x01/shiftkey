@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ShiftKey pool prototype v2 - close this window to stop.
node serve.mjs
pause
