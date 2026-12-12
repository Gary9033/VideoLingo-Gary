@echo off
chcp 65001 >nul 2>&1
cd /D "%~dp0"

set PORT=8501
set URL=http://localhost:%PORT%

echo Starting VideoLingo Streamlit...
echo URL: %URL%
echo.

start "" "%URL%"

if exist ".venv\Scripts\streamlit.exe" (
    ".venv\Scripts\streamlit.exe" run st.py --server.port %PORT% --server.headless true
) else if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m streamlit run st.py --server.port %PORT% --server.headless true
) else (
    echo ERROR: .venv was not found.
    echo Please run setup first:
    echo   python setup_env.py
    pause
    exit /b 1
)

pause
