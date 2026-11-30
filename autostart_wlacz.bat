@echo off
rem Dodaje program do autostartu Windows (dziala w tle, bez okna) i od razu go uruchamia.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Najpierw uruchom raz start.bat, zeby przygotowac srodowisko.
    pause
    exit /b 1
)
powershell -NoProfile -Command "$s = (New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Startup') + '\Okazje OLX.lnk'); $s.TargetPath = (Resolve-Path '.venv\Scripts\pythonw.exe').Path; $s.Arguments = 'okazje_olx.py --w-tle'; $s.WorkingDirectory = (Get-Location).Path; $s.Description = 'Okazje OLX - monitor w tle'; $s.Save()"
if errorlevel 1 (
    echo Nie udalo sie dodac do autostartu.
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" okazje_olx.py --w-tle
echo.
echo Gotowe. Program dziala w tle i bedzie startowal razem z Windowsem.
echo Panel: http://localhost:8765   (albo dwuklik na start.bat)
echo Zatrzymanie: zatrzymaj.bat, wylaczenie autostartu: autostart_wylacz.bat
pause
