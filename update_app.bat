@echo off
rem Install the newest build into dist\OMR Studio, keeping your data untouched.
rem Your exams, scans and settings live in Documents\OMR Studio and %APPDATA% - this only replaces the program.
rem Copies of the program left in dist_new / dist_stage by earlier builds are updated too, so whichever one a
rem shortcut points to is current. Start the app from dist\OMR Studio\OMR Studio.exe from now on.
setlocal
cd /d "%~dp0"
set "SRC="
if exist "%TEMP%\omrstudio-build\dist\OMR Studio\OMR Studio.exe" set "SRC=%TEMP%\omrstudio-build\dist\OMR Studio"
if not defined SRC if exist "dist_stage\OMR Studio\OMR Studio.exe" set "SRC=dist_stage\OMR Studio"
if not defined SRC if exist "dist_new\OMR Studio\OMR Studio.exe" set "SRC=dist_new\OMR Studio"
if not defined SRC (
  echo No new build found. Run build.bat first.
  pause
  exit /b 1
)
:wait
tasklist /FI "IMAGENAME eq OMR Studio.exe" 2>nul | find /I "OMR Studio.exe" >nul
if not errorlevel 1 (
  echo Please close OMR Studio to finish the update...
  timeout /t 3 >nul
  goto wait
)
echo Installing the new version...
robocopy "%SRC%" "dist\OMR Studio" /MIR /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 goto failed
for %%D in (dist_new dist_stage) do (
  if exist "%%D\OMR Studio\OMR Studio.exe" if /I not "%SRC%"=="%%D\OMR Studio" (
    robocopy "%SRC%" "%%D\OMR Studio" /MIR /NFL /NDL /NJH /NJS /NP >nul
    if errorlevel 8 goto failed
  )
)
echo Done. Starting OMR Studio...
start "" "dist\OMR Studio\OMR Studio.exe"
exit /b 0

:failed
echo The update could not be copied. Close OMR Studio and try again.
pause
exit /b 1
