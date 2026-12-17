@echo off
setlocal
cd /d "%~dp0"
echo NEXUS FARM 0.6 - Installation Windows x64
echo Python, Java, scrcpy et SDK Android. Plusieurs Go de telechargements.
echo Les licences et autorisations Windows restent a valider par vous.
choice /C ON /M "Installer les composants manquants et lancer NEXUS"
if errorlevel 2 exit /b
py -3 -c "import sys; sys.exit(sys.version_info < (3,11))" >nul 2>nul
if not errorlevel 1 (
 py -3 setup_windows.py
 goto end
)
python -c "import sys; sys.exit(sys.version_info < (3,11))" >nul 2>nul
if not errorlevel 1 (
 python setup_windows.py
 goto end
)
winget install --id Python.Python.3.12 --exact --scope user --source winget
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
 "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" setup_windows.py
) else (
 echo Installez Python 3.12 puis relancez Installer.cmd.
)
:end
pause
