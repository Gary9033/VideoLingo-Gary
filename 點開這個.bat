@echo off
chcp 65001 >nul 2>&1
cd /D "%~dp0"

set PORT=8501
set URL=http://localhost:%PORT%

echo Starting VideoLingo Streamlit...
echo URL: %URL%
echo.

if not exist ".venv\Scripts\python.exe" (
    echo ERROR: .venv was not found.
    echo Please run setup first:
    echo   python setup_env.py
    pause
    exit /b 1
)

start "" "%URL%"
".venv\Scripts\python.exe" -m streamlit run st.py --server.port %PORT% --server.headless true

pause
