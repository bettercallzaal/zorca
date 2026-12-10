@echo off
setlocal DisableDelayedExpansion
set "DOORBELL_MACHINE=Desktop"
set "DOORBELL_TOKEN_FILE=%USERPROFILE%\.zao\private\notion-precheck.env"
set DOORBELL_DESKTOP_CMD=python "%~dp0doorbell-ring-desktop.py"
set "DOORBELL_LOG_DIR=%USERPROFILE%\.zao\logs"
if not exist "%DOORBELL_LOG_DIR%\." mkdir "%DOORBELL_LOG_DIR%"
if not exist "%DOORBELL_LOG_DIR%\." exit /b 1
rem CMD redirects with a lock that would prevent the helper from appending.
set "DOORBELL_POLL_OUTPUT=%DOORBELL_LOG_DIR%\doorbell-poll-%RANDOM%-%RANDOM%.tmp"
python "%~dp0doorbell.py" --once --json-candidates > "%DOORBELL_POLL_OUTPUT%" 2>&1
set "DOORBELL_EXIT=%errorlevel%"
if exist "%DOORBELL_POLL_OUTPUT%" (
    type "%DOORBELL_POLL_OUTPUT%" >> "%DOORBELL_LOG_DIR%\doorbell-desktop.log"
    if not errorlevel 1 del "%DOORBELL_POLL_OUTPUT%"
)
exit /b %DOORBELL_EXIT%
