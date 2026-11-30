@echo off
chcp 65001 >nul
rem Udostepnia panel (http://localhost:8765) w prywatnej sieci Tailscale - tylko Twoim urzadzeniom.
rem Jednorazowo. Ustawienie zostaje po restarcie komputera.
set "TS=C:\Program Files\Tailscale\tailscale.exe"
if not exist "%TS%" (
    echo Nie znaleziono Tailscale. Zainstaluj go z https://tailscale.com/download/windows,
    echo zaloguj sie ^(np. kontem Google^) i uruchom ten plik ponownie.
    pause
    exit /b 1
)
echo Udostepniam panel w Twojej sieci Tailscale...
echo Jesli ponizej pojawi sie link do wlaczenia HTTPS - otworz go, kliknij "Enable" i uruchom ten plik ponownie.
echo.
"%TS%" serve --bg http://127.0.0.1:8765
echo.
echo ===== Adres panelu (otworz go na telefonie z wlaczonym Tailscale): =====
"%TS%" serve status
echo.
pause
