# okazje-olx

Monitor okazji z OLX z historią ogłoszeń i prostym panelem w przeglądarce. Śledzi:
- **iPhone'y**: 13 (zwykły, Pro, Pro Max), 14–16 (wszystkie wersje, także Plus i 16e), 17, 17e, Air, 17 Pro, 17 Pro Max.
  Ceny są porównywane osobno dla każdej pamięci.
- **Apple Watch**: Ultra, Ultra 2, Ultra 3, Series 9, 10, 11 i SE. Ceny porównywane osobno dla rozmiaru koperty.
- **Nintendo Switch**: OLED, zwykły, Lite, Switch 2.

- **Co 5 minut** sprawdza najnowsze ogłoszenia każdego produktu i wyłapuje okazje.
- **Co 3 godziny** pobiera cały rynek danej wersji (pełny przegląd). Dzięki temu mediana jest liczona
  ze wszystkich aktywnych ogłoszeń, a ogłoszenia, które zniknęły z OLX (najpewniej sprzedane), trafiają
  do historii razem z ceną i czasem, przez jaki wisiały.
- Z ogłoszenia wyciąga: pamięć, kondycję baterii, pudełko, ładowarkę, odległość od Warszawy,
  firma czy osoba prywatna, wysyłkę OLX, zmiany ceny.
- Nowe ogłoszenie albo obniżka poniżej 80% mediany = okazja (opcjonalnie powiadomienie na Telegram).

## Uruchamianie
| Plik | Co robi |
|---|---|
| `start.bat` | Pierwsze uruchomienie (tworzy `.venv`). Jeśli program już działa w tle, tylko otwiera panel. |
| `autostart_wlacz.bat` | Program działa cały czas w tle (bez okna) i startuje razem z Windowsem. |
| `autostart_wylacz.bat` | Usuwa z autostartu i zatrzymuje program. |
| `zatrzymaj.bat` | Zatrzymuje program (autostart zostaje). |
| `instalacja.bat` | Instalacja na nowym komputerze: środowisko, zasilanie, autostart (uruchom jako administrator). |
| `polacz_z_github.bat` | Jednorazowo: podpina program pod GitHuba – od tej pory sam się aktualizuje. |
| `tailscale_panel.bat` | Jednorazowo: udostępnia panel w prywatnej sieci Tailscale (dostęp z telefonu spoza domu). |

## Panel poza domem (Tailscale)
1. Na komputerze z programem i na telefonie zainstaluj Tailscale i zaloguj się tym samym kontem.
2. Na komputerze z programem uruchom `tailscale_panel.bat` – pokaże adres `https://<komputer>.<siec>.ts.net`.
3. Ten adres otwieraj na telefonie (z włączonym Tailscale) z dowolnego miejsca. Widzą go tylko Twoje urządzenia.

Panel: http://localhost:8765. Program działa tylko wtedy, gdy komputer jest włączony
(w uśpieniu nie sprawdza OLX, a po wybudzeniu sam rusza dalej).

## Panel
- Zakładki: „Wszystkie okazje” i osobno każda wersja telefonu (liczba = ile jest okazji).
- „Aktywne / Zniknięte”: aktualne ogłoszenia albo te, które zniknęły w ostatnich 30 dniach.
- Filtry: pamięć, maks. odległość, min. bateria, z pudełkiem, bez firm, tylko okazje, sortowanie.
- Pod zakładkami: mediany aktywnych i zniknętych ogłoszeń dla każdej pamięci oraz ile zwykle wisiały.
- Przekreślona cena = było drożej, gdy program pierwszy raz zobaczył ogłoszenie.

Bateria i pudełko są odczytywane z tytułu i opisu („kondycja baterii 87%”, „bez pudełka”...).
Gdy sprzedający ich nie poda, panel pokazuje „?”.

## Ustawienia
Na górze `okazje_olx.py`: `WERSJE` (iPhone'y), `ZEGARKI`, `KONSOLE`, progi okazji, `CO_ILE_SEKUND`, `PELNY_CO_GODZIN`,
`SKAD` (punkt, od którego liczona jest odległość), `PORT`. Po zmianie: `zatrzymaj.bat`, potem `start.bat`.

## Instalacja na innym komputerze i aktualizacje
1. Zainstaluj Pythona (python.org, zaznacz „Add python.exe to PATH”) i Gita (git-scm.com).
2. Przenieś folder (z plikami `.env` i `historia.db`) i uruchom `instalacja.bat` jako administrator.
3. Uruchom `polacz_z_github.bat` i wklej adres prywatnego repozytorium.

Od tej chwili program sam co 30 minut (`AKTUALIZACJA_CO_MINUT`) sprawdza GitHuba, pobiera poprawki,
w razie potrzeby doinstalowuje biblioteki, restartuje się i wysyła wiadomość na Telegram.
`historia.db`, `.env` i dziennik nie trafiają do repozytorium – zostają na komputerze.

## Powiadomienia na telefon (Telegram, opcjonalnie)
Skopiuj `.env.example` jako `.env` i wpisz token bota oraz chat id
(instrukcja na górze `okazje_olx.py`). Plik `.env` nie trafia do gita.

- **Filtry powiadomień** – w panelu „🔔 powiadomienia”: odległość / wysyłka OLX, bateria, bez firm,
  z pudełkiem, wybrane produkty. Telefon dostaje tylko pasujące okazje, panel pokazuje wszystkie.
- W wiadomości: **szacowany zarobek** (mediana cen ogłoszeń, które zniknęły, minus cena),
  🔥🔥 przy cenie ≤ 70% mediany.
- Przyciski: **📊 Statystyki** (wykresy w panelu – pojawia się po pierwszym otwarciu panelu przez Tailscale)
  i **🙈 Nie interesuje** (koniec powiadomień o tym ogłoszeniu, np. o obniżkach).
- **Komendy bota**: `/okazje`, `/stan`, `/pauza 2h`, `/wznow`, `/podsumowanie`, `/pomoc`.
- **Podsumowanie dnia** o 21:00 (`PODSUMOWANIE_O`): nowe ogłoszenia, co się sprzedawało, zmiany cen.
- **„Zniknęła z OLX”** – cicha odpowiedź na powiadomienie, gdy ta okazja zniknie: widać, jak szybko trzeba reagować.

## Pliki
- `okazje_olx.py` – program (sprawdzanie OLX, historia, serwer panelu)
- `panel.html` – wygląd panelu
- `historia.db` – baza z historią ogłoszeń i cen (tworzy się sama, SQLite)
- `okazje.log` – dziennik programu
