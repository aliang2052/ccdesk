@echo off
setlocal DisableDelayedExpansion
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%~dp0start.ps1"
if not errorlevel 1 exit /b 0
if not "%CCDESK_NO_BROWSER%"=="1" pause
exit /b 1
