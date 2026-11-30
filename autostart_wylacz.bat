@echo off
rem Usuwa program z autostartu Windows i zatrzymuje go.
cd /d "%~dp0"
powershell -NoProfile -Command "Remove-Item -ErrorAction SilentlyContinue ([Environment]::GetFolderPath('Startup') + '\Okazje OLX.lnk')"
curl -s -m 5 -X POST -H "X-Panel: 1" http://127.0.0.1:8765/api/zakoncz >nul 2>&1
echo Usunieto z autostartu i zatrzymano program.
pause
