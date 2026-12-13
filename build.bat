@echo off
rem Build a standalone Windows app:  dist\OMR Studio\OMR Studio.exe
rem Optional installer: install Inno Setup 6 and run  iscc installer.iss
setlocal
cd /d "%~dp0"
echo [1/4] Installing requirements...
python -m pip install --disable-pip-version-check -q -r requirements.txt || goto :error
echo [2/4] Running tests...
python tests\test_grading.py || goto :error
set QT_QPA_PLATFORM=offscreen
python tests\test_engine.py || goto :error
set QT_QPA_PLATFORM=
echo [3/4] Rendering the app icon...
python tools\make_icon.py || goto :error
echo [4/4] Building with PyInstaller...
python -m PyInstaller --noconfirm --clean omrstudio.spec || goto :error
echo.
echo Done:  dist\OMR Studio\OMR Studio.exe
where iscc >nul 2>nul && (iscc installer.iss && echo Installer: dist\OMRStudio-Setup.exe)
exit /b 0
:error
echo.
echo Build failed. See the messages above.
exit /b 1
