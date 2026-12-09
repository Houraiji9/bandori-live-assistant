@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    ".venv\Scripts\python.exe" -c "import PySide6.QtWidgets" >nul 2>nul
    if errorlevel 1 (
        ".venv\Scripts\python.exe" -m pip install -r "requirements.txt" || (pause & exit /b 1)
    )
    start "" ".venv\Scripts\pythonw.exe" "qt_desktop.py"
    exit /b
)
where py >nul 2>nul || (echo Python 3.9+ is required. & pause & exit /b 1)
py -3 -m venv ".venv" || (pause & exit /b 1)
".venv\Scripts\python.exe" -m pip install -r "requirements.txt" || (pause & exit /b 1)
start "" ".venv\Scripts\pythonw.exe" "qt_desktop.py"

