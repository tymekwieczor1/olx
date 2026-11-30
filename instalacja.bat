@echo off
chcp 65001 >nul
rem Instalacja Okazje OLX na nowym komputerze: srodowisko, zasilanie, autostart, uruchomienie.
cd /d "%~dp0"
echo === Instalacja Okazje OLX na tym komputerze ===
echo.

set "PY="
where py >nul 2>&1 && set "PY=py -3"
if not defined PY where python >nul 2>&1 && set "PY=python"
if not defined PY (
    echo Nie znaleziono Pythona. Zainstaluj go z https://www.python.org/downloads/
    echo WAZNE: w instalatorze zaznacz "Add python.exe to PATH", potem uruchom ten plik ponownie.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/4] Tworze srodowisko .venv ...
    %PY% -m venv .venv
    if errorlevel 1 (
        echo Nie udalo sie utworzyc srodowiska. Zainstaluj Pythona z python.org i sprobuj ponownie.
        pause
        exit /b 1
    )
)
echo [2/4] Instaluje biblioteki ...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo Blad instalacji bibliotek - sprawdz internet i sprobuj ponownie.
    pause
    exit /b 1
)

echo [3/4] Zasilanie: na zasilaczu bez usypiania i bez reakcji na zamkniecie klapy ...
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION 0 >nul 2>&1
if errorlevel 1 echo    (Klapy nie udalo sie ustawic - uruchom ten plik jako administrator albo zmien recznie.)
powercfg /setactive SCHEME_CURRENT

echo [4/4] Autostart i uruchomienie ...
powershell -NoProfile -Command "$s = (New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Startup') + '\Okazje OLX.lnk'); $s.TargetPath = (Resolve-Path '.venv\Scripts\pythonw.exe').Path; $s.Arguments = 'okazje_olx.py --w-tle'; $s.WorkingDirectory = (Get-Location).Path; $s.Description = 'Okazje OLX - monitor w tle'; $s.Save()"
start "" ".venv\Scripts\pythonw.exe" okazje_olx.py --w-tle
timeout /t 5 >nul
start "" http://localhost:8765

echo.
echo Gotowe! Program dziala w tle i startuje razem z Windowsem. Panel: http://localhost:8765
echo Pamietaj: laptop podlaczony do pradu.
pause
