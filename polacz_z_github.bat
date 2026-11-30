@echo off
chcp 65001 >nul
rem Jednorazowo na starym laptopie: podpina folder pod repozytorium na GitHubie (samoaktualizacja).
cd /d "%~dp0"
where git >nul 2>&1 || (
    echo Nie znaleziono Gita. Zainstaluj go z https://git-scm.com/download/win i uruchom ten plik ponownie.
    pause
    exit /b 1
)
set /p ADRES=Wklej adres repozytorium (np. https://github.com/nazwa/okazje-olx.git): 
if not exist ".git" git init -b main
git remote remove origin >nul 2>&1
git remote add origin %ADRES%
echo Lacze z GitHubem - jesli pojawi sie okno logowania, zaloguj sie na swoje konto...
git fetch origin
if errorlevel 1 (
    echo Nie udalo sie pobrac repozytorium - sprawdz adres i logowanie.
    pause
    exit /b 1
)
rem Pliki programu = wersja z GitHuba. Baza, .env i dziennik sa w .gitignore - zostaja nietkniete.
git reset --hard origin/main
git branch --set-upstream-to=origin/main main
curl -s -m 5 -X POST -H "X-Panel: 1" http://127.0.0.1:8765/api/zakoncz >nul 2>&1
timeout /t 3 >nul
start "" ".venv\Scripts\pythonw.exe" okazje_olx.py --w-tle
echo.
echo Gotowe. Program bedzie sam pobieral poprawki z GitHuba (co 30 min) i sie restartowal.
pause
