@echo off
setlocal
set "QN_PYTHON="
cd /d "%~dp0" || exit /b 1

if exist "%~dp0QuickNote.exe" goto :bundled

if defined QUICKNOTE_PYTHON call :select_python "%QUICKNOTE_PYTHON%"
if defined QN_PYTHON goto :source
call :select_python "%~dp0.venv\Scripts\python.exe"
if defined QN_PYTHON goto :source
for /f "delims=" %%P in ('py -3 -c "import sys; print(sys.executable)" 2^>nul') do (
    if not defined QN_PYTHON call :select_python "%%P"
)
if defined QN_PYTHON goto :source
for /f "delims=" %%P in ('where.exe python.exe 2^>nul') do (
    if not defined QN_PYTHON if /i not "%%P"=="%LOCALAPPDATA%\Microsoft\WindowsApps\python.exe" call :select_python "%%P"
)
if defined QN_PYTHON goto :source

rem Optional compatibility for installations created with WorkBuddy.
call :select_python "%USERPROFILE%\.workbuddy\binaries\python\envs\qn-dev\Scripts\python.exe"
if defined QN_PYTHON goto :source

echo QuickNote needs Python 3.10 or newer with its dependencies installed.
echo Run py -3 -m venv .venv, then .venv\Scripts\python.exe -m pip install -r requirements.txt.
pause
exit /b 1

:bundled
if /i "%~1"=="--check" (
    start "" /wait "%~dp0QuickNote.exe" --check
    exit /b
)
start "" "%~dp0QuickNote.exe"
exit /b

:source
if /i "%~1"=="--check" (
    "%QN_PYTHON%" -X utf8 "%~dp0main.py" --check
    exit /b
)
set "QN_GUI=%QN_PYTHON%"
for %%P in ("%QN_PYTHON%") do if exist "%%~dpPpythonw.exe" set "QN_GUI=%%~dpPpythonw.exe"
start "" "%QN_GUI%" "%~dp0main.py"
exit /b

:select_python
if not exist "%~1" exit /b 1
"%~1" -c "import sys; assert sys.version_info >= (3, 10); import pynput, win32gui, pystray, PIL, tkinter" >nul 2>&1
if errorlevel 1 exit /b 1
set "QN_PYTHON=%~1"
exit /b 0
