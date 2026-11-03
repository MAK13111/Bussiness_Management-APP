@echo off
REM build_tools\build_installer.bat
REM Builds BMS-Setup.exe using Inno Setup 6.
REM Run from project root OR double-click this file.

setlocal enabledelayedexpansion
cd /d "%~dp0.."
set "ROOT=%CD%"

echo ============================================================
echo BMS Installer build  --  root: %ROOT%
echo ============================================================

REM ?? Check that dist\BMS\BMS.exe exists ??????????????????????????????????
if not exist "%ROOT%\dist\BMS\BMS.exe" (
    echo ERROR: dist\BMS\BMS.exe not found.
    echo Please run build_tools\build.bat first.
    pause & exit /b 1
)

REM -- Find Inno Setup 6 ----------------------------------------
set "ISCC="
if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" set "ISCC=C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "C:\Program Files\Inno Setup 6\ISCC.exe" set "ISCC=C:\Program Files\Inno Setup 6\ISCC.exe"

if not defined ISCC (
    echo Inno Setup 6 not found. Attempting to install via winget ...
    winget install --id JRSoftware.InnoSetup --source winget --silent --accept-source-agreements --accept-package-agreements
    if errorlevel 1 (
        echo ERROR: Could not install Inno Setup automatically.
        echo Please install Inno Setup 6 from https://jrsoftware.org/isdl.php
        pause & exit /b 1
    )
    if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
    if not defined ISCC if exist "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" set "ISCC=C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
    if not defined ISCC if exist "C:\Program Files\Inno Setup 6\ISCC.exe" set "ISCC=C:\Program Files\Inno Setup 6\ISCC.exe"
    if not defined ISCC (
        echo ERROR: Inno Setup installed but ISCC.exe still not found. Please restart and retry.
        pause & exit /b 1
    )
)

echo Using Inno Setup: %ISCC%

REM ?? Create output dir ????????????????????????????????????????????????????
if not exist "%ROOT%\dist\installer" mkdir "%ROOT%\dist\installer"

REM ?? Build installer ??????????????????????????????????????????????????????
echo Building installer ...
"%ISCC%" /Q "%ROOT%\build_tools\BMS_setup.iss"
if errorlevel 1 (
    echo ERROR: Inno Setup compilation failed.
    pause & exit /b 1
)

if not exist "%ROOT%\dist\installer\BMS-Setup.exe" (
    echo ERROR: BMS-Setup.exe not found after build.
    pause & exit /b 1
)

echo.
echo ============================================================
echo Installer built successfully!
for %%I in ("%ROOT%\dist\installer\BMS-Setup.exe") do (
    echo   Path: %%~fI
    echo   Size: %%~zI bytes
)
echo ============================================================
echo.
pause
