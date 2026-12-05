@echo off
chcp 65001 >nul
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Startup')+'\SilverMap.lnk');$s.TargetPath='wscript.exe';$s.Arguments='\"%~dp0run_hidden.vbs\"';$s.WorkingDirectory='%~dp0';$s.Save()"
echo Autostart installed. SilverMap will start with Windows.
pause
