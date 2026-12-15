@echo off
setlocal
cd /d "%~dp0"
set "SCRIPT=server.py"
if /I "%~1"=="diagnostic" set "SCRIPT=diagnostic.py"
set "ARGS="
if /I "%~1"=="endurance" (
  set "SCRIPT=endurance.py"
  set ARGS=%2 %3 %4 %5 %6 %7 %8 %9
)
py -3 -c "import sys; sys.exit(sys.version_info < (3,11))" >nul 2>nul
if not errorlevel 1 (
  py -3 "%SCRIPT%" %ARGS%
  goto end
)
python -c "import sys; sys.exit(sys.version_info < (3,11))" >nul 2>nul
if not errorlevel 1 (
  python "%SCRIPT%" %ARGS%
  goto end
)
echo Python 3.11 ou plus recent est requis.
echo https://www.python.org/downloads/windows/
:end
pause
