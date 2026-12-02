@echo off
title UHYTD
cd /d "%~dp0"
echo Starting UHYTD...

rem 1) get the latest version of the app (if this folder came from GitHub)
where git >nul 2>nul && git pull -q >nul 2>nul

rem 2) keep yt-dlp and the other packages up to date (YouTube changes often)
python -m pip install -q -U "yt-dlp[default]" deno >nul 2>nul
python -m pip install -q -r requirements.txt >nul 2>nul

rem 3) open the app in Chrome (falls back to the default browser) once the server is up
set "CHROME=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME%" set "CHROME=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME%" set "CHROME=%LocalAppData%\Google\Chrome\Application\chrome.exe"
if exist "%CHROME%" (
  start "" cmd /c "timeout /t 3 >nul & start "" "%CHROME%" http://localhost:8000"
) else (
  start "" cmd /c "timeout /t 3 >nul & start "" http://localhost:8000"
)

rem 4) stop an older UHYTD that may still be running on port 8000
for /f "tokens=5" %%p in ('netstat -ano ^| findstr ":8000 " ^| findstr LISTENING') do taskkill /F /PID %%p >nul 2>nul

rem 5) run the server (close this window to stop UHYTD)
python server.py
pause
