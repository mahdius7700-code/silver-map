@echo off
chcp 65001 >nul
echo Stopping every running SilverMap process (any folder) ...
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*app.py*' -and $_.Name -like 'python*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
for /f "tokens=5" %%a in ('netstat -ano ^| findstr :5050 ^| findstr LISTENING') do taskkill /F /PID %%a >nul 2>&1
echo Done.
pause
