@echo off
rem V3.1 formal release build (ASCII-only to avoid cmd encoding breakage)
rem 1) PyInstaller -> dist\U1mATester.exe
rem 2) Stage release\ and release\portable\
rem 3) Optional Chinese-named EXE for docs compatibility
chcp 65001 >nul
cd /d "%~dp0"

set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"

set "ROOT=%~dp0"
set "ROOT=%ROOT:~0,-1%"

echo ==== Build VaristorPro.exe (V3.1 PySide6) ====
"%PY%" -m PyInstaller --noconfirm --clean --onefile --windowed --exclude-module tkinter --name VaristorPro --icon "%ROOT%\resources\app_icon.ico" --add-data "%ROOT%\sounds;sounds" --add-data "%ROOT%\resources;resources" --add-data "%ROOT%\version.json;." --add-data "%ROOT%\docs\使用说明.md;docs" --distpath "%ROOT%\dist" --workpath "%ROOT%\build\VaristorPro" --specpath "%ROOT%\build" "%ROOT%\启动软件V3.pyw"
if errorlevel 1 goto :error

echo ==== Stage release\ ====
"%PY%" "%ROOT%\tools\stage_release.py" --root "%ROOT%"
if errorlevel 1 goto :error

echo.
echo Build OK.
echo   Formal EXE : dist\VaristorPro.exe
echo   Release    : release\VaristorPro.exe
echo   Portable   : release\portable\
echo   Installer  : compile installer\installer.iss with Inno Setup 6
echo.
exit /b 0

:error
echo ==== Build FAILED ====
exit /b 1
