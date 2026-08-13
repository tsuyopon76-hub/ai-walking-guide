@echo off
setlocal
cd /d "%~dp0"

set "VENV_DIR=%LOCALAPPDATA%\walking-guide-public\venv"
set "DATA_ROOT=%~dp0sample-data"
set "CACHE_ROOT=%LOCALAPPDATA%\walking-guide-public\cache"
set "LOG_ROOT=%LOCALAPPDATA%\walking-guide-public\logs"
set "OUTPUT_ROOT=%LOCALAPPDATA%\walking-guide-public\output"
set "CONFIG_PATH=%LOCALAPPDATA%\walking-guide-public\config.local.env"
set "PORT=8501"

set "WALKING_GUIDE_DATA=%DATA_ROOT%"
set "WALKING_GUIDE_CACHE=%CACHE_ROOT%"
set "WALKING_GUIDE_LOGS=%LOG_ROOT%"
set "WALKING_GUIDE_OUTPUT=%OUTPUT_ROOT%"
set "WALKING_GUIDE_ENV=%CONFIG_PATH%"

if not exist "%VENV_DIR%\Scripts\python.exe" (
    where py >nul 2>&1
    if not errorlevel 1 (py -3 -m venv "%VENV_DIR%") else (python -m venv "%VENV_DIR%")
    if errorlevel 1 exit /b 1
)

set "PYTHON_EXE=%VENV_DIR%\Scripts\python.exe"
"%PYTHON_EXE%" -m pip install -r requirements.txt
if errorlevel 1 exit /b 1
"%PYTHON_EXE%" -m streamlit run app.py --server.headless false --server.address localhost --server.port %PORT% --browser.gatherUsageStats false
endlocal
