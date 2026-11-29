@echo off
setlocal
cd /d "%~dp0"

set "PYTHON_CMD=python"
if exist "%~dp0venv\Scripts\python.exe" (
    "%~dp0venv\Scripts\python.exe" -c "import sys; print(sys.executable)" >nul 2>&1
    if not errorlevel 1 (
        echo Using Virtual Environment...
        set "PYTHON_CMD=%~dp0venv\Scripts\python.exe"
    )
)

echo Starting Pocket TTS Web UI...
rem Opens the browser once the server is ready (set POCKET_TTS_NO_BROWSER=1 to disable)
start "" /b "%PYTHON_CMD%" "%~dp0open_browser.py" http://localhost:8000
"%PYTHON_CMD%" -m uvicorn app:app --host localhost --port 8000 --reload
if errorlevel 1 (
    echo.
    echo Failed to start the app. Make sure Python and the project dependencies are installed.
    pause
)
