@echo off
setlocal
if exist "%~dp0TheOnigiriShop.exe" (
  start "" "%~dp0TheOnigiriShop.exe" --project-database
  exit /b
)
where pyw >nul 2>nul
if errorlevel 1 (
  start "" pythonw -B "%~dp0Source\windows_launcher.py" --project-database
) else (
  start "" pyw -3 -B "%~dp0Source\windows_launcher.py" --project-database
)
