@echo off
setlocal DisableDelayedExpansion
echo schtasks /Create /TN "ZAO-Doorbell-Desktop" /SC MINUTE /MO 5 /IT /TR "\"%~dp0doorbell-desktop.cmd\""
if /I not "%~1"=="--apply" exit /b 0
schtasks /Create /TN "ZAO-Doorbell-Desktop" /SC MINUTE /MO 5 /IT /TR "\"%~dp0doorbell-desktop.cmd\""
exit /b %errorlevel%
