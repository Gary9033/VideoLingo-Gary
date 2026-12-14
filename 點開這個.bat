@echo off
chcp 65001 >nul 2>&1
cd /D "%~dp0"

set PORT=8501
set URL=http://localhost:%PORT%

set TS_IP=
for /f "delims=" %%I in ('tailscale ip -4 2^>nul') do if not defined TS_IP set TS_IP=%%I

echo Starting VideoLingo Streamlit...
echo URL: %URL%
if defined TS_IP (
    echo Tailscale URL: http://%TS_IP%:%PORT%
) else (
    echo Tailscale URL: not available ^(Tailscale is not running^)
)
echo.

if not exist ".venv\Scripts\python.exe" (
    echo ERROR: .venv was not found.
    echo Please run setup first:
    echo   python setup_env.py
    pause
    exit /b 1
)

rem Keep a copy of all output, so progress can be checked if this window is lost.
set LOG_DIR=runtime\logs
set LOG_FILE=%LOG_DIR%\streamlit.log
if not exist "%LOG_DIR%" mkdir "%LOG_DIR%"
if exist "%LOG_FILE%" move /Y "%LOG_FILE%" "%LOG_DIR%\streamlit.prev.log" >nul
echo Log file: %CD%\%LOG_FILE%
echo.

set PYTHONUNBUFFERED=1
set PYTHONIOENCODING=utf-8

start "" "%URL%"
".venv\Scripts\python.exe" -m streamlit run st.py --server.port %PORT% --server.headless true 2>&1 | powershell -NoProfile -ExecutionPolicy Bypass -Command "[Console]::InputEncoding=[Text.UTF8Encoding]::new($false); [Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); $w=[IO.StreamWriter]::new('%LOG_FILE%', $true, [Text.UTF8Encoding]::new($false)); $w.AutoFlush=$true; try { foreach ($line in $input) { $t=(Get-Date).ToString('HH:mm:ss'); Write-Host $line; $w.WriteLine(\"[$t] $line\") } } finally { $w.Close() }"

pause
