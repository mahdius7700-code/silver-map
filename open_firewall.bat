@echo off
chcp 65001 >nul
net session >nul 2>&1
if %errorlevel% neq 0 (
  echo Asking for administrator permission ...
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
netsh advfirewall firewall delete rule name="SilverMap 5050" >nul 2>&1
netsh advfirewall firewall add rule name="SilverMap 5050" dir=in action=allow protocol=TCP localport=5050 profile=private,domain
echo.
echo Firewall rule added for Private/Domain networks (TCP 5050).
echo If your network type is "Public", change it to "Private" in Windows network settings.
pause
