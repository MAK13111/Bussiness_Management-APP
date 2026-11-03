@echo off
REM build_tools\build.bat
REM Double-click to rebuild BMS.exe from scratch.
REM Must be run from the project root (where app.py lives).
REM
REM Usage:
REM   build.bat            -- console build (for debugging)
REM   build.bat --windowed -- windowed/noconsole build (final release)

setlocal enabledelayedexpansion

cd /d "%~dp0.."
set "ROOT=%CD%"
set "VENV=%ROOT%\.venv"
set "PYTHON=%VENV%\Scripts\python.exe"
set "PIP=%VENV%\Scripts\pip.exe"

echo ============================================================
echo BMS build script  --  root: %ROOT%
echo ============================================================

REM ?? Backup existing dist\ and build\ (never delete) ?????????????????????
for /f "tokens=1-3 delims=/ " %%a in ("%date%") do set _D=%%c%%a%%b
for /f "tokens=1-2 delims=: " %%a in ("%time: =0%") do set _T=%%a%%b
set TS=%_D%_%_T%

if exist "%ROOT%\dist" (
    echo Backing up dist\ to dist_backup_%TS% ...
    rename "%ROOT%\dist" "dist_backup_%TS%"
)
if exist "%ROOT%\build" (
    echo Backing up build\ to build_backup_%TS% ...
    rename "%ROOT%\build" "build_backup_%TS%"
)

REM ?? Create / verify venv ????????????????????????????????????????????????
if not exist "%PYTHON%" (
    echo Creating virtual environment at %VENV% ...
    python -m venv "%VENV%"
    if errorlevel 1 (
        echo ERROR: Failed to create venv. Make sure Python is on PATH.
        pause & exit /b 1
    )
)

REM ?? Install / upgrade dependencies ??????????????????????????????????????
echo Installing/upgrading dependencies ...
"%PIP%" install --upgrade pip --quiet
"%PIP%" install -r "%ROOT%\requirements.txt" pyinstaller --quiet
if errorlevel 1 (
    echo ERROR: pip install failed.
    pause & exit /b 1
)
echo Dependencies OK.

REM ?? Generate Windows version info file ??????????????????????????????????
"%PYTHON%" -c ^
"from PyInstaller.utils.win32.versioninfo import VSVersionInfo, FixedFileInfo, StringFileInfo, StringTable, StringStruct, VarFileInfo, VarStruct; ^
v = VSVersionInfo(ffi=FixedFileInfo(filevers=(1,0,0,0), prodvers=(1,0,0,0)), ^
  kids=[StringFileInfo([StringTable('040904B0', [StringStruct('CompanyName','BMS'), ^
    StringStruct('FileDescription','BMS Business Management System'), ^
    StringStruct('FileVersion','1.0.0.0'), ^
    StringStruct('InternalName','BMS'), ^
    StringStruct('LegalCopyright',''), ^
    StringStruct('OriginalFilename','BMS.exe'), ^
    StringStruct('ProductName','BMS'), ^
    StringStruct('ProductVersion','1.0.0.0')])]), ^
    VarFileInfo([VarStruct('Translation', [1033, 1200])])]); ^
open(r'%ROOT%\build_tools\BMS_version.txt','w').write(str(v))"
echo Version info generated.

REM ?? Run PyInstaller ?????????????????????????????????????????????????????
echo Running PyInstaller ...
"%PYTHON%" -m PyInstaller "%ROOT%\build_tools\BMS.spec" ^
    --distpath "%ROOT%\dist" ^
    --workpath "%ROOT%\build" ^
    --noconfirm
if errorlevel 1 (
    echo ERROR: PyInstaller build failed.
    pause & exit /b 1
)

echo.
echo ============================================================
echo Build complete!
echo Output: %ROOT%\dist\BMS\BMS.exe
echo ============================================================

REM ?? Verify critical files ????????????????????????????????????????????????
echo.
echo Verifying critical assets in dist\BMS\_internal ...
set "INT=%ROOT%\dist\BMS\_internal"
set "ALL_OK=1"

for %%F in (
    "%INT%\static\Styles\style.css"
    "%INT%\templates\base.html"
    "%INT%\core\schema.sql"
    "%INT%\.env"
    "%INT%\BMS.ico"
    "%INT%\BMS_logo.png"
    "%INT%\escpos\capabilities.json"
) do (
    if exist %%F (
        echo   [OK] %%F
    ) else (
        echo   [MISSING] %%F
        set "ALL_OK=0"
    )
)

REM Check for reportlab fonts
dir "%INT%\reportlab\fonts\Helvetica*.pfb" /b 2>nul | findstr /i "Helvetica" >nul
if errorlevel 1 (
    echo   [MISSING] reportlab fonts in %INT%\reportlab\fonts\
    set "ALL_OK=0"
) else (
    echo   [OK] reportlab fonts present
)

if "%ALL_OK%"=="1" (
    echo.
    echo All critical assets verified OK.
) else (
    echo.
    echo WARNING: Some assets are missing from the bundle!
)

echo.
pause
