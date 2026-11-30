@echo off
rem Zatrzymuje program dzialajacy w tle (autostart zostaje - wystartuje znowu po restarcie Windows).
curl -s -m 5 -X POST -H "X-Panel: 1" http://127.0.0.1:8765/api/zakoncz >nul 2>&1
if errorlevel 1 (echo Program nie dzialal.) else (echo Zatrzymano program.)
pause
