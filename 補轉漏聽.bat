@echo off
chcp 65001 >nul
cd /D "%~dp0"
".venv\Scripts\python.exe" -X utf8 -m core.recover_missed_speech %*
pause
