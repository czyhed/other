@echo off
setlocal DisableDelayedExpansion
set "STOREPY=%~dp0resources\agent-payload\tools\python-3.14.9+20261021-win32-x64\python.exe"
if not exist "%STOREPY%" (
  echo Bundled Python is missing. Extract the entire employee ZIP to a short local path first.
  pause
  exit /b 1
)
if not "%~1"=="" goto command
"%STOREPY%" -I -S -B "%~dp0portable-components\restore.py" menu
set "CODE=%ERRORLEVEL%"
pause
exit /b %CODE%
:command
"%STOREPY%" -I -S -B "%~dp0portable-components\restore.py" %*
exit /b %ERRORLEVEL%
