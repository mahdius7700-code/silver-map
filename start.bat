@echo off
chcp 65001 >nul
cd /d %~dp0
rem stop every older SilverMap instance (e.g. one started with Windows from another folder)
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*app.py*' -and $_.Name -like 'python*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
for /f "tokens=5" %%a in ('netstat -ano ^| findstr :5050 ^| findstr LISTENING') do taskkill /F /PID %%a >nul 2>&1
if not exist venv (
  echo Creating the environment...
  py -m venv venv
)
call venv\Scripts\activate
rem Optional: put a mirror address in mirror.txt (one line, e.g. https://example.com/simple) if pypi.org is slow or blocked.
set "IDX="
if exist mirror.txt for /f "usebackq delims=" %%m in ("mirror.txt") do set "IDX=-i %%m"
set "OPT=--timeout 20 --retries 1 --disable-pip-version-check %IDX%"
set "ONLINE=1"
python -c "import urllib.request;urllib.request.urlopen('https://pypi.org/simple/',timeout=6)" 2>nul || set "ONLINE="
if not defined ONLINE echo [INFO] pypi.org is not reachable - missing optional packages are skipped.
rem Each package is installed only if it is missing, so a slow network never blocks a normal start.
python -c "import flask" 2>nul || pip install %OPT% flask
python -c "import pyzipper" 2>nul || if defined ONLINE pip install %OPT% pyzipper
python -c "import openpyxl" 2>nul || if defined ONLINE pip install %OPT% openpyxl
python -c "import PIL" 2>nul || if defined ONLINE pip install %OPT% Pillow
python -c "import playwright" 2>nul || if defined ONLINE pip install %OPT% playwright
python -c "import fitz" 2>nul || if defined ONLINE pip install %OPT% pymupdf
python -c "import pypdf" 2>nul || if defined ONLINE pip install %OPT% pypdf >nul 2>&1
python -c "import pyproj" 2>nul || if defined ONLINE pip install %OPT% pyproj >nul 2>&1
python -c "import flask" 2>nul || (
  echo.
  echo Flask is not installed and pypi.org could not be reached. Connect to the internet / a VPN and run start.bat again.
  pause
  exit /b 1
)
python -c "import PIL" 2>nul || echo [INFO] Pillow is not installed - Chrome/Edge will prepare the documents instead (images only, no PDF).
python app.py
pause
