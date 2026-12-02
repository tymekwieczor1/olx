"""
okazje_olx.py – monitor okazji na iPhone'y z OLX + historia ogłoszeń + panel w przeglądarce

Co robi:
  1. Co 5 minut sprawdza najnowsze ogłoszenia każdej wersji (np. 13, 13 Pro...) – wyłapuje okazje.
  2. Co kilka godzin pobiera CAŁY rynek danej wersji (pełny przegląd). Dzięki temu:
     - mediana liczona jest ze wszystkich aktywnych ogłoszeń, a nie tylko najnowszych,
     - widać, które ogłoszenia zniknęły (najpewniej sprzedane) i za ile wisiały.
  3. Wszystko zapisuje w bazie historia.db (ogłoszenia, zmiany cen, zniknięcia).
  4. Z ogłoszenia wyciąga: pamięć, kondycję baterii, pudełko, ładowarkę, odległość, firmę/prywatnie.
  5. Pokazuje to w panelu: http://localhost:8765
  6. Gdy pojawi się NOWE ogłoszenie (albo obniżka) tańsze niż np. 80% mediany – powiadamia
     (panel, dziennik, a z Telegramem także telefon).

Uruchomienie: dwuklik na start.bat. Działanie cały czas w tle: autostart_wlacz.bat.
Zatrzymanie: zatrzymaj.bat (albo zamknij czarne okno, jeśli uruchomiony przez start.bat).

Telegram (opcjonalnie, żeby dostawać okazje na telefon):
  1. W Telegramie napisz do @BotFather -> /newbot -> dostaniesz TOKEN.
  2. Napisz cokolwiek do swojego nowego bota.
  3. Wejdź w przeglądarce na: https://api.telegram.org/bot<TOKEN>/getUpdates
     i odczytaj "chat":{"id": ...} -> to Twój CHAT_ID.
  4. Skopiuj plik .env.example jako .env i wpisz tam oba.
"""

import html
import json
import logging
import logging.handlers
import math
import os
import re
import sqlite3
import statistics
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

# curl_cffi udaje "odcisk" prawdziwego Chrome'a – bez tego OLX zwraca 403.
try:
    from curl_cffi import requests
    UDAWAJ_CHROME = {"impersonate": "chrome"}
except ImportError:
    import requests
    UDAWAJ_CHROME = {}
    print("[!] Brak curl_cffi – OLX pewnie zablokuje zapytania. Zainstaluj: pip install curl_cffi")

# ======================= USTAWIENIA – TU EDYTUJESZ =======================

# Które iPhone'y śledzić: (model, wersja). Każda pozycja to osobna zakładka w panelu.
#   wersja: ""  = podstawowy, możliwe też: "mini", "plus", "pro", "pro max"
# Nowa pozycja: przy pierwszym przeglądzie program tylko zapamiętuje rynek (bez powiadomień).
#   model: "13"... "17", a także "16e", "17e", "air"
WERSJE = [
    ("13", ""), ("13", "pro"), ("13", "pro max"),
    ("14", ""), ("14", "plus"), ("14", "pro"), ("14", "pro max"),
    ("15", ""), ("15", "plus"), ("15", "pro"), ("15", "pro max"),
    ("16e", ""), ("16", ""), ("16", "plus"), ("16", "pro"), ("16", "pro max"),
    ("17e", ""), ("17", ""), ("air", ""), ("17", "pro"), ("17", "pro max"),
]

MIN_CENA = 300               # iPhone: odcina etui, szkła, kable itp.
MAX_CENA = 10000             # 17 Pro Max 1–2TB potrafi kosztować ponad 7 tys.

# Apple Watch – model rozpoznawany z tytułu, ceny porównywane osobno dla rozmiaru koperty (np. 45mm).
#   możliwe: "ultra", "ultra 2", "ultra 3", "series 7"... "series 11", "se 1", "se 2", "se 3"
#   SE: generacja z tytułu/opisu ("SE 2", "2 gen"...) – ogłoszenia bez podanej generacji są pomijane.
ZEGARKI = ["ultra", "ultra 2", "ultra 3", "series 9", "series 10", "series 11", "se 1", "se 2", "se 3"]

# Nintendo Switch – OLX ma filtr modelu. Możliwe: "oled", "standard", "lite", "2",
#   a zamiast "standard" osobno "v1" i "v2" (rozpoznawane z opisu, bez informacji o wersji pomijane).
#   Sprawdzone 29.11.2026: mediana V1 745 zł, V2 749 zł, a wersję podaje tylko ~40% ogłoszeń –
#   rozdzielanie nic nie daje, więc zwykły Switch jest liczony w całości.
KONSOLE = ["oled", "standard", "lite", "2"]

PROG_OKAZJI = 0.80           # okazja = cena <= 80% mediany
PROG_SUPER = 0.70            # cena <= 70% mediany -> "🔥🔥 SUPER OKAZJA" na Telegramie
PROG_PODEJRZANE = 0.55       # poniżej 55% mediany -> ostrzeżenie "możliwe oszustwo"
PODSUMOWANIE_O = 21          # o której wysłać na Telegram podsumowanie dnia (None = nie wysyłaj)
MIN_DO_MEDIANY = 5           # ile ogłoszeń musi być w grupie, żeby liczyć jej medianę

CO_ILE_SEKUND = 300          # szybkie sprawdzenie nowych ogłoszeń (nie schodź poniżej ~3 min)
SZYBKIE_STRONY = 2           # ile stron (po ~50) najnowszych ogłoszeń przy szybkim sprawdzeniu
PELNY_CO_GODZIN = 3          # co ile godzin pobierać cały rynek każdej wersji
ZNIKNIETE_PO = 2             # po ilu pełnych przeglądach bez ogłoszenia uznać je za zniknięte
HISTORIA_DNI = 30            # z ilu ostatnich dni liczyć statystyki zniknięć
NOWE_MAKS_GODZIN = 24        # powiadomienie "OKAZJA" tylko o ogłoszeniach wystawionych na OLX w tym czasie
                             # (stare, tylko "podbite" ogłoszenia nie są nowymi okazjami)

# Od tego punktu liczona jest odległość (domyślnie centrum Warszawy).
# Współrzędne innego miejsca: prawy klik w Google Maps -> pierwsza pozycja w menu.
SKAD = (52.2297, 21.0122)

AKTUALIZACJA_CO_MINUT = 30   # program w tle sprawdza GitHuba i sam się aktualizuje (0 = wyłącz)

PORT = 8765                  # panel: http://localhost:8765
OTWORZ_PRZEGLADARKE = True   # czy przy starcie samemu otworzyć panel (w tle – nigdy)

# Słowa, które prawie zawsze oznaczają problem albo nie-telefon
WYKLUCZ_ZAWSZE = [
    "uszkodzon", "na części", "na czesci", "atrapa", "blokada", "icloud",
    "zablokowan", "nie działa", "nie dziala", "zamienię", "zamienie",
    "kupię", "kupie", "skup", "zbit", "pęknięt", "pekniet",
    "płyta główna", "plyta glowna", "sam wyświetlacz", "sam wyswietlacz",
    "pudełko po", "pudelko po", "bez face id", "face id nie", "faceid nie",
    "simlock", "zalan",
]

# Zwroty, które ZAPRZECZAJĄ problemowi – wycinamy je z tytułu przed sprawdzeniem
# czarnej listy, żeby np. "bez simlocka" czy "iCloud czysty" nie odrzucało ogłoszenia.
WYJATKI = [
    "bez simlock", "bez blokad", "bez icloud", "icloud wolny", "icloud czysty",
    "czysty icloud", "wolny icloud", "nie zbit", "niezbit", "nie pęknięt",
    "nie pekniet", "nie zalan", "niezalan",
]

# Akcesoria: odrzucamy tylko, gdy tytuł się od nich ZACZYNA ("Etui do iPhone 13")
# albo zawiera "do iphone". Dzięki temu "iPhone 13 + etui gratis" przechodzi.
WZOR_AKCESORIA = re.compile(
    r"^\W*(etui|obudow|szkło|szklo|szkiełk|folia|case|kabel|ładowark|ladowark|plecki|pasek|paski|"
    r"bransolet|joy-?con|pad\b|kontroler|stacja\s+dokuj|dock|gra\b|gry\b|karta\s+pami)"
    r"|\bdo\s+(?:iphone|apple\s*watch|nintendo|switch)"
)

FOLDER = Path(__file__).parent
PLIK_BAZY = FOLDER / "historia.db"
PLIK_LOGU = FOLDER / "okazje.log"
PLIK_PANELU = FOLDER / "panel.html"

W_TLE = "--w-tle" in sys.argv   # uruchomienie z autostartu: bez okna i bez otwierania przeglądarki


def wczytaj_env():
    """Wczytuje sekrety (token Telegrama) z pliku .env obok skryptu."""
    plik = FOLDER / ".env"
    if plik.exists():
        for linia in plik.read_text(encoding="utf-8").splitlines():
            if "=" in linia and not linia.strip().startswith("#"):
                klucz, wartosc = linia.split("=", 1)
                os.environ.setdefault(klucz.strip(), wartosc.strip().strip('"'))


wczytaj_env()
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

# ========================================================================

API_URL = "https://www.olx.pl/api/v1/offers/"
KATEGORIA_TELEFONY = 2298    # OLX: Elektronika > Telefony > Smartfony (z filtrem dokładnego modelu)
KATEGORIA_ZEGARKI = 4922     # OLX: smartwatche (bez filtra modelu – rozpoznajemy z tytułu)
KATEGORIA_KONSOLE_NINTENDO = 2270   # OLX: konsole Nintendo (filtr modelu: switch_oled, switch_lite...)
NAGLOWKI = {"Accept": "application/json"}
if not UDAWAJ_CHROME:
    NAGLOWKI["User-Agent"] = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                              "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


# Stan programu widoczny w panelu
BLOKADA = threading.Lock()        # chroni DANE i MEDIANY
BLOKADA_DB = threading.Lock()     # chroni bazę
ODSWIEZ_TERAZ = threading.Event()
DANE = {"status": "Uruchamiam…", "sprawdzono": None, "nastepne": None, "alerty": [], "log": []}
MEDIANY = {}                      # klucz -> statystyki wersji (patrz przelicz_statystyki)

_dziennik = logging.getLogger("okazje")
_dziennik.setLevel(logging.INFO)
_plik_logu = logging.handlers.RotatingFileHandler(PLIK_LOGU, maxBytes=1_000_000, backupCount=2,
                                                  encoding="utf-8")
_plik_logu.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
_dziennik.addHandler(_plik_logu)


def loguj(tekst):
    print(tekst)                  # w tle (pythonw) print po prostu nic nie robi
    _dziennik.info(tekst.strip())
    with BLOKADA:
        DANE["log"].append(f"{datetime.now():%d.%m %H:%M:%S} {tekst.strip()}")
        del DANE["log"][:-200]


def teraz_iso():
    return datetime.now().isoformat(timespec="seconds")


def do_daty(tekst):
    """ISO z OLX (ze strefą) albo nasze (lokalne) -> lokalny datetime bez strefy."""
    if not tekst:
        return None
    try:
        d = datetime.fromisoformat(tekst)
    except ValueError:
        return None
    return d.astimezone().replace(tzinfo=None) if d.tzinfo else d


# ----------------------------- pobieranie z OLX -----------------------------

def _pobierz(url, params=None):
    """Jedno zapytanie HTTP. Zwraca odpowiedź albo None przy błędzie."""
    try:
        odp = requests.get(url, params=params, headers=NAGLOWKI, timeout=20, **UDAWAJ_CHROME)
        if odp.status_code != 200:
            loguj(f"  [!] {odp.status_code} dla {url}")
            return None
        return odp
    except Exception as e:
        loguj(f"  [!] Błąd połączenia: {e}")
        return None


# Wyjątki w nazewnictwie OLX (sprawdzone na żywych danych)
OLX_NAZWY = {("16", "pro"): "iphone-16pro"}


def slug_wersji(model, wersja):
    """("13", "pro max") -> "iphone-13-pro-max" (tak OLX nazywa modele w filtrze)."""
    return OLX_NAZWY.get((model, wersja)) or \
        f"iphone-{model}" + (f"-{wersja.replace(' ', '-')}" if wersja else "")


def zapytaj_api(filtr, od, do, offset):
    """Jedna strona wyników API (filtr = kategoria + model/fraza produktu).
    Zwraca (ogłoszenia, ile_wszystkich) albo None."""
    odp = _pobierz(API_URL, {
        **filtr,
        "offset": offset,
        "limit": 50,
        "sort_by": "created_at:desc",
        "filter_float_price:from": od,
        "filter_float_price:to": do,
    })
    if odp is None:
        return None
    try:
        j = odp.json()
    except ValueError:
        loguj("  [!] API zwróciło coś, co nie jest JSON-em (captcha?)")
        return None
    return j.get("data", []), int((j.get("metadata") or {}).get("visible_total_count") or 0)


def pobierz_ze_strony(fraza, od, do):
    """Zapas: zwykła strona wyników OLX – dane są w niej schowane jako JSON."""
    slug = quote(fraza.strip().replace(" ", "-"))
    wszystkie = []
    for strona in range(1, SZYBKIE_STRONY + 1):
        odp = _pobierz(f"https://www.olx.pl/oferty/q-{slug}/", {
            "search[order]": "created_at:desc",
            "search[filter_float_price:from]": od,
            "search[filter_float_price:to]": do,
            "page": strona,
        })
        if odp is None:
            break
        ogloszenia = wyciagnij_ze_strony(odp.text)
        if not ogloszenia:
            break
        wszystkie.extend(ogloszenia)
        time.sleep(1.5)
    return wszystkie


def wyciagnij_ze_strony(tresc):
    """Wyciąga listę ogłoszeń z window.__PRERENDERED_STATE__ w kodzie strony."""
    m = re.search(r"window\.__PRERENDERED_STATE__\s*=\s*", tresc)
    if not m:
        return []
    try:
        tekst, _ = json.JSONDecoder().raw_decode(tresc[m.end():])
        stan = json.loads(tekst) if isinstance(tekst, str) else tekst
        return stan["listing"]["listing"]["ads"]
    except (ValueError, KeyError, TypeError):
        return []


def pobierz_najnowsze(p):
    """Szybkie sprawdzenie: ~100 najnowszych ogłoszeń produktu. None = nie udało się."""
    wszystkie = []
    for strona in range(SZYBKIE_STRONY):
        wynik = zapytaj_api(p["filtr"], p["od"], p["do"], strona * 50)
        if wynik is None:
            if strona == 0:
                loguj("  API nie odpowiada, próbuję przez stronę wyników...")
                return pobierz_ze_strony(p["fraza"], p["od"], p["do"]) or None
            break
        wszystkie.extend(wynik[0])
        if len(wynik[0]) < 50:
            break
        time.sleep(1)
    return wszystkie


def pobierz_caly_rynek(p):
    """Pełny przegląd: WSZYSTKIE aktywne ogłoszenia produktu. OLX pokazuje max 1000 wyników
    na wyszukiwanie, więc większe przedziały cen dzielimy na pół, aż każdy się zmieści.
    Zwraca listę albo None, jeśli coś się nie udało (wtedy nie oznaczamy zniknięć)."""
    filtr = p["filtr"]
    wynik = {}
    zakresy = [(p["od"], p["do"])]
    while zakresy:
        od, do = zakresy.pop()
        pierwsza = zapytaj_api(filtr, od, do, 0)
        if pierwsza is None:
            return None
        dane, razem = pierwsza
        if razem > 1000 and do - od > 20:
            srodek = (od + do) // 2
            zakresy += [(od, srodek), (srodek, do)]   # zakresy zachodzą na siebie – duplikaty i tak usuwamy
            time.sleep(1)
            continue
        for og in dane:
            wynik[str(og.get("id"))] = og
        offset = 50
        while offset < min(razem, 1000):
            time.sleep(1)
            strona = zapytaj_api(filtr, od, do, offset)
            if strona is None:
                return None
            if not strona[0]:
                break
            for og in strona[0]:
                wynik[str(og.get("id"))] = og
            offset += 50
        time.sleep(1)
    return list(wynik.values())


# ------------------------ odczyt danych z ogłoszenia ------------------------
# OLX zwraca dwa formaty (API i strona wyników) – każda funkcja obsługuje oba.

def parametry(og):
    """Parametry ogłoszenia jako {klucz: wartość}, np. {"phonemodel": "iphone-13-pro"}."""
    wynik = {}
    for p in og.get("params") or []:
        if "normalizedValue" in p:                       # strona wyników
            wynik[p.get("key")] = p["normalizedValue"]
        elif isinstance(p.get("value"), dict):           # API
            wynik[p.get("key")] = p["value"].get("key", p["value"])
    return wynik


def wyciagnij_cene(og):
    """Zwraca (cena w zł, czy do negocjacji) albo (None, False)."""
    cena_strona = (og.get("price") or {}).get("regularPrice") or {}
    if cena_strona.get("value"):
        if cena_strona.get("currencyCode", "PLN") != "PLN":
            return None, False
        return float(cena_strona["value"]), bool(cena_strona.get("negotiable"))
    for p in og.get("params") or []:
        if p.get("key") == "price":
            wartosc = p.get("value") or {}
            if not isinstance(wartosc, dict) or wartosc.get("currency", "PLN") != "PLN":
                return None, False
            cena = wartosc.get("value")
            return (float(cena) if cena else None), bool(wartosc.get("negotiable"))
    return None, False


def czysty_tekst(s):
    """Opis z OLX ma HTML (<br />, &oacute;...) – zamieniamy na zwykły tekst."""
    return html.unescape(re.sub(r"<[^>]+>", " ", s or ""))


# "Kondycja baterii 87%", "bateria: 90 %", "BH 89", "battery health 100%"...
WZOR_BATERIA_PRZED = re.compile(
    r"(?:bater|akumulat|battery|kondycj|\bbh\b|zdrowi)\D{0,30}?(\d{2,3})(?!\d)"
    r"(?!\s*(?:gb|tb|zł|zl|min|h\b|godz|dni|dzień|cykl|r\b|rok|lat|mies))"
)
# "87% baterii", "90% kondycji", "85% bh", "88% max capacity"
WZOR_BATERIA_PO = re.compile(
    r"(?<!\d)(\d{2,3})\s*%\s*(?:kondycj|bater|battery|bh\b|zdrowi|akumul|max|pojemno)"
)


def bateria(tekst):
    """Kondycja baterii w % (50–100) albo None, jeśli sprzedający nie podał."""
    for wzor in (WZOR_BATERIA_PRZED, WZOR_BATERIA_PO):
        for m in wzor.finditer(tekst):
            wartosc = int(m.group(1))
            if 50 <= wartosc <= 100:
                return wartosc
    return None


WZOR_BEZ_PUDELKA = re.compile(
    r"\b(?:bez|brak)\s+(?:\w+\s+){0,2}?(?:pude[lł]|karton|opakowan)"
    r"|(?:pude[lł]\w*|karton\w*|opakowani\w*)\s*[:\-–]?\s*(?:brak|nie\s+ma|nie\s+posiadam)"
    r"|nie\s+(?:mam|posiadam|ma)\s+(?:\w+\s+)?(?:pude[lł]|karton|opakowan)"
)
WZOR_PUDELKO = re.compile(r"pude[lł]k|karton|opakowani|pe[lł]ny\s+(?:komplet|zestaw)")


def pudelko(tekst):
    """'tak' / 'nie' / None (nie wiadomo)."""
    if WZOR_BEZ_PUDELKA.search(tekst):
        return "nie"
    if WZOR_PUDELKO.search(tekst):
        return "tak"
    return None


# --- Problemy opisane w treści ogłoszenia (tytuł bywa czysty, a w opisie "uszkodzone plecki") ---

# Zaprzeczenia wycinamy przed szukaniem problemów: "bez pęknięć", "nie jest zablokowany",
# "brak wad", "zero rys". Słowa pomiędzy nie mogą być czasownikami typu "działa" – inaczej
# "nie działa, uszkodzony" też zostałoby wycięte.
WZOR_ZAPRZECZENIE = re.compile(
    r"\b(?:bez|brak|nie\s+ma|żadnych|zadnych|zero|nie\s+posiada|nigdy\s+nie\s+był\w*|nie\s+był\w*|"
    r"nie\s+jest|nie|ani)\s+(?:(?!dzia|włącz|wlacz|ładuj|laduj|wyświetl|wyswietl)\w+[\s,]+){0,2}?"
    r"(?:uszkodz|pękn|pekn|zbit|rozbit|blokad|zablokow|simlock|zalan|wad|napraw|zamiennik|rys|"
    r"problem|usterk|drift|bana?\b|zbanow|przerob|chip)\w*"
    r"|icloud\w*\s+(?:czyst|woln|wylogowan|odblokowan)\w*|(?:czyst|woln)\w*\s+icloud"
)

WZOR_PROBLEM = re.compile(
    r"\bna\s+cz[eę]ści"
    r"|\bblokad\w*|\bzablokowan\w*|\bsim\s*lock\w*"
    r"|\buszkodz\w*|\bpękni\w*|\bpękł\w*|\bpekni\w*|\bpekl\w*|\bzbit\w*|\brozbit\w*"
    r"|\bnie\s+(?:działa|dziala|włącza|wlacza|ładuje|laduje|reaguje)\w*|\bbootloop|\bsam\s+się\s+restartuje"
    r"|\bbez\s+face\s*id|\bface\s*id\s+nie|\bbrak\s+face\s*id|\bnie\s+ma\s+face\s*id"
    r"|\bzalan\w*|\bzamiennik\w*|\bnieoryginaln\w*|\bnieznan\w+\s+(?:część|czesc|element)"
    r"|\bbez\s+(?:\w+\s+(?:i|oraz)\s+)?(?:ekranu|wyświetlacza|wyswietlacza)|\bwypalon\w*"
    r"|\b(?:pasek|paski|linia|linie|plama|plamy|plamka)\s+na\s+(?:ekranie|wyświetlaczu|wyswietlaczu)"
    # konsole: drift gałek Joy-Con, przeróbki (chip, custom firmware), ban od Nintendo
    r"|\bdrift\w*|\bzbanowan\w*|\bban\s+(?:na|od|online)|\bprzerobion\w*|\bz\s+chipem|\bchip\s+(?:sx|picofly|hwfly)"
    r"|\batmosphere\b|\bcfw\b"
)


def problem_w_opisie(tekst):
    """Zwraca krótki cytat z opisu, jeśli ogłoszenie wspomina o problemie, albo None."""
    maly = tekst.lower()
    if len(maly) != len(tekst):      # bardzo rzadkie znaki zmieniające długość – szukamy w małych
        tekst = maly
    czysty = WZOR_ZAPRZECZENIE.sub(lambda m: " " * len(m.group(0)), maly)   # zachowujemy pozycje
    m = WZOR_PROBLEM.search(czysty)
    if not m:
        return None
    start, koniec = max(0, m.start() - 35), min(len(tekst), m.end() + 35)
    cytat = re.sub(r"\s+", " ", tekst[start:koniec]).strip()
    return ("…" if start else "") + cytat + ("…" if koniec < len(tekst) else "")


def odleglosc_km(og):
    """Odległość w linii prostej od SKAD (km) – OLX podaje przybliżone współrzędne."""
    mapa = og.get("map") or {}
    lat, lon = mapa.get("lat"), mapa.get("lon")
    if lat is None or lon is None:
        return None
    f1, f2 = math.radians(SKAD[0]), math.radians(lat)
    df, dl = f2 - f1, math.radians(lon - SKAD[1])
    a = math.sin(df / 2) ** 2 + math.cos(f1) * math.cos(f2) * math.sin(dl / 2) ** 2
    return round(2 * 6371 * math.asin(math.sqrt(a)))


def zdjecie(og):
    """Adres miniatury pierwszego zdjęcia albo None."""
    zdjecia = og.get("photos") or []
    if not zdjecia:
        return None
    link = zdjecia[0].get("link") if isinstance(zdjecia[0], dict) else zdjecia[0]
    return re.sub(r";s=.*$", ";s=200x200", link) if link else None


WZOR_MODEL = re.compile(
    r"iphone\s*(1[1-9]e(?![a-z])|1[1-9](?!\d))(?:\s*(pro\s*max|promax|pro|mini|plus|pm)(?![a-z]))?")
WZOR_AIR = re.compile(r"iphone\s*(?:1[78]\s*)?air\b")
WZOR_PAMIEC = re.compile(r"(?<!\d)(64|128|256|512)\s*gb|(?<!\d)([12])\s*tb")
# Parametr OLX: "iphone-13-pro-max", "iphone-16pro", "iphone-16e", "iphone-air"
WZOR_MODEL_OLX = re.compile(r"iphone-(1[1-9]e|1[1-9]|air)(?:-?(pro-max|pro|mini|plus))?")


def rozpoznaj_tytul_iphone(tytul, par=None):
    """Zwraca (model, wersja, pamięć), np. ("13", "pro", "256GB"), albo None.
    Parametry OLX (wybierane z listy) są dokładniejsze, ale gdy tytuł podaje INNY numer
    modelu (np. "iPhone 12 Pro", a w parametrach 13 Pro), wierzymy tytułowi."""
    par = par or {}
    t = tytul.lower()

    z_tytulu = None
    m = WZOR_MODEL.search(t)
    if WZOR_AIR.search(t):
        z_tytulu = ("air", "")
    elif m:
        wersja = re.sub(r"\s+", " ", m.group(2) or "")
        z_tytulu = (m.group(1), "pro max" if wersja in ("promax", "pm") else wersja)

    z_parametrow = None
    m = WZOR_MODEL_OLX.fullmatch(str(par.get("phonemodel", "")))
    if m:
        z_parametrow = (m.group(1), (m.group(2) or "").replace("-", " "))

    if z_parametrow and (not z_tytulu or z_tytulu[0] == z_parametrow[0]):
        model, wersja = z_parametrow
    elif z_tytulu:
        model, wersja = z_tytulu
    else:
        return None

    p = WZOR_PAMIEC.fullmatch(str(par.get("builtinmemory_phones", "")).replace(" ", "")) \
        or WZOR_PAMIEC.search(t)
    if p:
        pamiec = f"{p.group(1)}GB" if p.group(1) else f"{p.group(2)}TB"
    else:
        pamiec = "?"
    return model, wersja, pamiec


def uprosc(og):
    """Zamienia surowe dane z OLX na prosty słownik z tym, co nas interesuje."""
    lokalizacja = og.get("location") or {}
    miasto = lokalizacja.get("cityName") or (lokalizacja.get("city") or {}).get("name", "?")
    par = parametry(og)
    cena, negocjacja = wyciagnij_cene(og)
    tytul = og.get("title", "")
    opis = czysty_tekst(og.get("description"))
    tekst = f"{tytul}\n{opis}".lower()
    return {
        "id": str(og.get("id")),
        "tytul": tytul,
        "cena": cena,
        "negocjacja": int(negocjacja),
        "url": og.get("url", ""),
        "miasto": miasto,
        "km": odleglosc_km(og),
        "bateria": bateria(tekst),
        "pudelko": pudelko(tekst),
        "ryzyko": problem_w_opisie(f"{tytul}\n{opis}"),
        "ladowarka": {"yes": "tak", "no": "nie"}.get(par.get("phonecharger")),
        "stan": {"new": "nowy", "used": "używany", "damaged": "uszkodzony"}.get(par.get("state")),
        "wysylka": int(bool(((og.get("delivery") or {}).get("rock") or {}).get("active"))),
        "firma": int(bool(og.get("business") or og.get("isBusiness"))),
        "foto": zdjecie(og),
        "dodane": og.get("created_time") or og.get("createdTime"),
        "opis": re.sub(r"\s+", " ", opis).strip()[:400],
        "_par": par,
        "_tekst": f"{tytul}\n{opis}",     # pełny tekst – do rozpoznania np. rozmiaru zegarka
    }


def nazwa_wersji(model, wersja):
    return f"iPhone {model if model[0].isdigit() else model.title()}" + (f" {wersja.title()}" if wersja else "")


def rozmiar_pamieci(p):
    """Klucz sortowania wariantów: '256GB' -> 256, '2TB' -> 2048, '45mm' -> 45."""
    m = re.match(r"(\d+)\s*(GB|TB|mm)", p or "")
    if not m:
        return 99999
    return int(m.group(1)) * (1024 if m.group(2) == "TB" else 1)


# ------------------------------ Apple Watch ------------------------------

WZOR_WATCH_ULTRA = re.compile(r"ultra\s*([1-3])?(?!\d)")
WZOR_WATCH_SE = re.compile(r"\bse\b")
WZOR_WATCH_SERIA = re.compile(r"(?:series|seria|serii|\bs|watch)\s*(\d{1,2})(?!\d|\s*mm)")
WZOR_WATCH_ROZMIAR = re.compile(r"(?<!\d)(38|40|41|42|44|45|46|49)\s*mm")


def model_zegarka(tytul):
    """'Apple Watch Ultra 2 49mm' -> 'ultra 2', 'Watch S10 46mm' -> 'series 10', None gdy nie wiadomo."""
    t = tytul.lower()
    if not re.search(r"apple\s*watch|\biwatch|\bwatch\b", t):
        return None
    m = WZOR_WATCH_ULTRA.search(t)
    if m:
        return "ultra" + (f" {m.group(1)}" if m.group(1) and m.group(1) != "1" else "")
    if WZOR_WATCH_SE.search(t):
        return "se"   # generację (se 1/2/3) ustala generacja_se()
    m = WZOR_WATCH_SERIA.search(t)
    if m and 3 <= int(m.group(1)) <= 12:
        return f"series {int(m.group(1))}"
    return None


# "SE 2", "SE 2 gen", "SE (2nd gen)", "SE gen 2", "SE 2022"; w opisie: "2 generacji", "drugiej generacji"
WZOR_SE_TYTUL = re.compile(r"\bse\W{0,3}([123])(?!\d)|\bse\W{0,3}gen\w*\.?\s*([123])\b|\bse\W{0,3}(2020|2022|2025)\b")
WZOR_GEN_OPIS = re.compile(r"(?<!\d)([123])\s*(?:\.|nd|rd|st|-?ej)?\s*gen|\bgen\w*\.?\s*([123])\b"
                           r"|\b(pierwsz|drugiej|trzeciej)\w*\s+generacj")
GEN_ROK = {"2020": "1", "2022": "2", "2025": "3"}
GEN_SLOWO = {"pierwsz": "1", "drugiej": "2", "trzeciej": "3"}


def generacja_se(o):
    """'1' / '2' / '3' albo None, gdy sprzedający nie podał generacji SE."""
    m = WZOR_SE_TYTUL.search(o["tytul"].lower())
    if m:
        return m.group(1) or m.group(2) or GEN_ROK[m.group(3)]
    m = WZOR_GEN_OPIS.search(o["_tekst"].lower())
    if m:
        return m.group(1) or m.group(2) or GEN_SLOWO[m.group(3)]
    return None


def rozpoznaj_zegarek(model):
    def rozpoznaj(o, par):
        rozpoznany = model_zegarka(o["tytul"])
        if rozpoznany == "se":
            gen = generacja_se(o)
            rozpoznany = f"se {gen}" if gen else None
        if rozpoznany != model:
            return None
        if model.startswith("ultra"):
            return "49mm"     # Ultra ma tylko jeden rozmiar
        r = WZOR_WATCH_ROZMIAR.search(o["tytul"].lower()) or WZOR_WATCH_ROZMIAR.search(o["_tekst"].lower())
        return f"{r.group(1)}mm" if r else "?"
    return rozpoznaj


# ---------------------------- Nintendo Switch ----------------------------

# Inne modele, których nazwa w tytule zdradza, że sprzedający źle wybrał parametr OLX
SWITCH_KONFLIKTY = {
    "oled": r"\blite\b|switch\s*2\b|switch2",
    "standard": r"\blite\b|\boled\b|switch\s*2\b|switch2",
    "v1": r"\blite\b|\boled\b|switch\s*2\b|switch2",
    "v2": r"\blite\b|\boled\b|switch\s*2\b|switch2",
    "lite": r"\boled\b|switch\s*2\b|switch2",
    "2": r"\blite\b|\boled\b",
}
# Zwykły Switch: V2 (2019+, lepsza bateria) sprzedawano w czerwonym pudełku, model HAC-001(-01)
WZOR_SWITCH_V2 = re.compile(r"\bv\s*2\b|wersj\w*\s*(?:v\s*)?2\b|rewizj\w*\s*2\b|hac-?001\s*\(?-01"
                            r"|czerwon\w*\s+(?:pude|karton|opakow)|\bmariko\b")
WZOR_SWITCH_V1 = re.compile(r"\bv\s*1\b|wersj\w*\s*(?:v\s*)?1\b|rewizj\w*\s*1\b|hac-?001(?!\s*\(?-01)"
                            r"|pierwsz\w*\s+wersj|\b201[78]\b")
FILTR_SWITCH = {"oled": "switch_oled", "standard": "switch_standard", "v1": "switch_standard", "v2": "switch_standard",
                "lite": "switch_lite", "2": "switch_2"}


def rozpoznaj_konsole(model):
    def rozpoznaj(o, par):
        t = o["tytul"].lower()
        if re.search(SWITCH_KONFLIKTY[model], t):
            return None
        if model == "2" and not re.search(r"switch\s*2\b|switch2", t):
            return None   # "Switch v2"/"rewizja 2" to zwykły Switch, nie Switch 2
        if model in ("v1", "v2"):
            tekst = o["_tekst"].lower()
            v1, v2 = bool(WZOR_SWITCH_V1.search(tekst)), bool(WZOR_SWITCH_V2.search(tekst))
            if v1 == v2:
                return None   # nie wiadomo (albo sprzeczne informacje) – nie zgadujemy
            if (model == "v2") != v2:
                return None
        return "konsola"  # bez podziału na warianty – jedna mediana dla modelu
    return rozpoznaj


def rozpoznaj_iphone(model, wersja):
    def rozpoznaj(o, par):
        r = rozpoznaj_tytul_iphone(o["tytul"], par)
        return r[2] if r and r[:2] == (model, wersja) else None
    return rozpoznaj


# ------------------------- rejestr śledzonych produktów -------------------------
# Każdy produkt: klucz (w bazie), nazwa, grupa i krótka nazwa (zakładki w panelu), filtr API,
# przedział cen, sposób rozpoznania wariantu (pamięć / rozmiar) i czy ma sens bateria.

def _iphone(model, wersja):
    gen = "17" if model == "air" else model.rstrip("e")
    krotka = wersja.title() if wersja else ("zwykły" if model == gen else model.title() if model == "air" else model)
    return {"klucz": f"{model}|{wersja}", "nazwa": nazwa_wersji(model, wersja), "grupa": f"iPhone {gen}",
            "krotka": krotka, "fraza": nazwa_wersji(model, wersja).lower(),
            "filtr": {"category_id": KATEGORIA_TELEFONY, "filter_enum_phonemodel[0]": slug_wersji(model, wersja)},
            "od": MIN_CENA, "do": MAX_CENA, "rozpoznaj": rozpoznaj_iphone(model, wersja),
            "wariant": "Pamięć", "bateria": True}


def _zegarek(model):
    se = model.split()[0] == "se"          # "se 2" tak, "series 9" nie
    ladna = model.upper() if se else model.title()
    nazwa = "Apple Watch " + ladna
    zapytanie = "apple watch se" if se else nazwa.lower()   # generację SE sprawdzamy sami
    return {"klucz": f"watch|{model}", "nazwa": nazwa, "grupa": "Apple Watch",
            "krotka": ladna.replace("Series ", "S"), "fraza": zapytanie,
            "filtr": {"category_id": KATEGORIA_ZEGARKI, "query": zapytanie},
            "od": 250, "do": 6000, "rozpoznaj": rozpoznaj_zegarek(model),
            "wariant": "Rozmiar", "bateria": True}


def _konsola(model):
    nazwa = ("Nintendo Switch " + {"oled": "OLED", "standard": "", "v1": "V1", "v2": "V2",
                                   "lite": "Lite", "2": "2"}[model]).strip()
    return {"klucz": f"switch|{model}", "nazwa": nazwa, "grupa": "Switch",
            "krotka": {"oled": "OLED", "standard": "zwykły", "v1": "V1", "v2": "V2", "lite": "Lite", "2": "Switch 2"}[model],
            "fraza": "nintendo switch" if model in ("standard", "v1", "v2") else nazwa.lower(),
            "filtr": {"category_id": KATEGORIA_KONSOLE_NINTENDO, "filter_enum_model[0]": FILTR_SWITCH[model]},
            "od": 250, "do": 4000, "rozpoznaj": rozpoznaj_konsole(model),
            "wariant": "Wariant", "bateria": False}


PRODUKTY = [_iphone(m, w) for m, w in WERSJE] + [_zegarek(m) for m in ZEGARKI] + [_konsola(m) for m in KONSOLE]
PRODUKT = {p["klucz"]: p for p in PRODUKTY}
KOLEJNOSC = [p["klucz"] for p in PRODUKTY]


def nazwa_klucza(klucz):
    return PRODUKT[klucz]["nazwa"] if klucz in PRODUKT else klucz


def pasuje(o, p):
    """Czy ogłoszenie przechodzi filtry słów i ceny produktu."""
    if o["cena"] is None or not (p["od"] <= o["cena"] <= p["do"]):
        return False
    if o["stan"] == "uszkodzony":
        return False
    tytul = o["tytul"].lower()
    if WZOR_AKCESORIA.search(tytul):
        return False
    for zwrot in WYJATKI:
        tytul = tytul.replace(zwrot, " ")
    return not any(slowo in tytul for slowo in WYKLUCZ_ZAWSZE)


# ---------------------------------- baza ----------------------------------

SCHEMAT = """
CREATE TABLE IF NOT EXISTS ogloszenia (
    id TEXT PRIMARY KEY,
    klucz TEXT,            -- wersja, np. "13|pro"
    pamiec TEXT, tytul TEXT, url TEXT, miasto TEXT, km INTEGER,
    bateria INTEGER, pudelko TEXT, ladowarka TEXT, stan TEXT,
    wysylka INTEGER, firma INTEGER, negocjacja INTEGER,
    foto TEXT, opis TEXT,
    dodane TEXT,           -- kiedy wystawione na OLX
    cena REAL,             -- ostatnia znana cena
    cena_start REAL,       -- cena, gdy program pierwszy raz je zobaczył
    pierwszy_raz TEXT,     -- kiedy program pierwszy raz je zobaczył
    ostatnio TEXT,         -- kiedy ostatnio było na OLX
    braki INTEGER DEFAULT 0,  -- w ilu pełnych przeglądach z rzędu go nie było
    zniknelo TEXT,         -- kiedy uznane za zniknięte (najpewniej sprzedane)
    z_importu INTEGER DEFAULT 0, -- 1 = zapamiętane po cichu przy pierwszym przeglądzie
    ryzyko TEXT            -- cytat z opisu, jeśli wspomina o problemie (uszkodzenie, blokada...)
);
CREATE INDEX IF NOT EXISTS ogl_klucz ON ogloszenia(klucz, zniknelo);
CREATE TABLE IF NOT EXISTS ceny (id TEXT, czas TEXT, cena REAL);
CREATE INDEX IF NOT EXISTS ceny_id ON ceny(id);
CREATE TABLE IF NOT EXISTS stan (nazwa TEXT PRIMARY KEY, wartosc TEXT);
-- Dzienna migawka rynku (do wykresów). Dzisiejszy wiersz jest nadpisywany przy każdym
-- sprawdzeniu, więc po północy zostaje w nim stan z końca dnia.
CREATE TABLE IF NOT EXISTS dzienne (
    dzien TEXT, klucz TEXT, pamiec TEXT,
    mediana_akt REAL, n_akt INTEGER,    -- aktywne ogłoszenia (ceny wystawienia)
    mediana_zn REAL, n_zn INTEGER,      -- ogłoszenia, które tego dnia zniknęły (≈ ceny sprzedaży)
    nowe INTEGER,                       -- ile nowych ogłoszeń pojawiło się tego dnia
    PRIMARY KEY (dzien, klucz, pamiec)
);
-- Powiadomienia wysłane na Telegram (do "okazja zniknęła" i podsumowania dnia)
CREATE TABLE IF NOT EXISTS wyslane (id TEXT, czas TEXT, cena REAL, msg INTEGER, zamkniete INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS wyslane_id ON wyslane(id);
-- Ogłoszenia oznaczone na Telegramie jako "nie interesuje" – bez kolejnych powiadomień
CREATE TABLE IF NOT EXISTS ukryte (id TEXT PRIMARY KEY, czas TEXT);
"""
POLA = ["klucz", "pamiec", "tytul", "url", "miasto", "km", "bateria", "pudelko", "ladowarka", "stan",
        "wysylka", "firma", "negocjacja", "foto", "opis", "dodane", "cena", "ryzyko"]

baza = None


def otworz_baze():
    global baza
    baza = sqlite3.connect(PLIK_BAZY, check_same_thread=False)
    baza.row_factory = sqlite3.Row
    baza.executescript(SCHEMAT)
    kolumny = {w[1] for w in baza.execute("PRAGMA table_info(ogloszenia)")}
    if "ryzyko" not in kolumny:
        # Starsza baza: dopisujemy kolumnę i liczymy ją z zapisanego tytułu i opisu
        # (opis w bazie jest skrócony – pełny zostanie sprawdzony przy następnym przeglądzie).
        baza.execute("ALTER TABLE ogloszenia ADD COLUMN ryzyko TEXT")
        wiersze = baza.execute("SELECT id, tytul, opis FROM ogloszenia").fetchall()
        baza.executemany("UPDATE ogloszenia SET ryzyko=? WHERE id=?",
                         [(problem_w_opisie(f"{w['tytul']}\n{w['opis'] or ''}"), w["id"])
                          for w in wiersze])
        baza.commit()


def stan_get(nazwa):
    with BLOKADA_DB:
        w = baza.execute("SELECT wartosc FROM stan WHERE nazwa=?", (nazwa,)).fetchone()
    return w[0] if w else None


def stan_set(nazwa, wartosc):
    with BLOKADA_DB:
        baza.execute("INSERT OR REPLACE INTO stan VALUES (?, ?)", (nazwa, wartosc))
        baza.commit()


# ------------------------------- statystyki -------------------------------

def przelicz_statystyki(klucz):
    """Mediany z całego aktywnego rynku + statystyki ogłoszeń, które zniknęły."""
    od = (datetime.now() - timedelta(days=HISTORIA_DNI)).isoformat(timespec="seconds")
    with BLOKADA_DB:
        aktywne = baza.execute("SELECT pamiec, cena, ryzyko FROM ogloszenia WHERE klucz=? AND zniknelo IS NULL",
                               (klucz,)).fetchall()
        znikniete = baza.execute(
            "SELECT pamiec, cena, COALESCE(dodane, pierwszy_raz) AS start, zniknelo FROM ogloszenia "
            "WHERE klucz=? AND zniknelo >= ?", (klucz, od)).fetchall()

    def mediany_z(wiersze):
        grupy = {}
        for w in wiersze:
            if w["pamiec"] != "?":
                grupy.setdefault(w["pamiec"], []).append(w["cena"])
        return {p: [round(statistics.median(c)), len(c)] for p, c in grupy.items()
                if len(c) >= MIN_DO_MEDIANY}

    mediany = mediany_z(aktywne)
    czasy = []
    for w in znikniete:
        a, b = do_daty(w["start"]), do_daty(w["zniknelo"])
        if a and b and b > a:
            czasy.append((b - a).total_seconds() / 86400)
    okazji = sum(1 for w in aktywne if w["pamiec"] in mediany and not w["ryzyko"]
                 and w["cena"] <= mediany[w["pamiec"]][0] * PROG_OKAZJI)
    with BLOKADA:
        MEDIANY[klucz] = {
            "mediany": mediany,                         # pamięć -> [mediana, ile ogłoszeń]
            "mediany_zn": mediany_z(znikniete),         # to samo dla zniknętych (≈ ceny sprzedaży)
            "aktywnych": len(aktywne),
            "okazji": okazji,
            "zniknietych": len(znikniete),
            "sredni_czas_dni": round(statistics.median(czasy), 1) if czasy else None,
        }
    zapisz_dzien(klucz, aktywne)


def zapisz_dzien(klucz, aktywne):
    """Nadpisuje dzisiejszą migawkę wersji: mediany aktywnych, zniknięte i nowe – per pamięć."""
    dzis = datetime.now().strftime("%Y-%m-%d")
    with BLOKADA_DB:
        znikniete = baza.execute("SELECT pamiec, cena FROM ogloszenia WHERE klucz=? AND zniknelo LIKE ?",
                                 (klucz, dzis + "%")).fetchall()
        nowe = dict(baza.execute(
            "SELECT pamiec, COUNT(*) FROM ogloszenia WHERE klucz=? AND z_importu=0 AND pierwszy_raz LIKE ? "
            "GROUP BY pamiec", (klucz, dzis + "%")).fetchall())
        grupy_akt, grupy_zn = {}, {}
        for w in aktywne:
            grupy_akt.setdefault(w["pamiec"], []).append(w["cena"])
        for w in znikniete:
            grupy_zn.setdefault(w["pamiec"], []).append(w["cena"])
        wiersze = []
        for pamiec in set(grupy_akt) | set(grupy_zn) | set(nowe):
            akt, zn = grupy_akt.get(pamiec, []), grupy_zn.get(pamiec, [])
            wiersze.append((dzis, klucz, pamiec,
                            statistics.median(akt) if akt else None, len(akt),
                            statistics.median(zn) if zn else None, len(zn), nowe.get(pamiec, 0)))
        baza.execute("DELETE FROM dzienne WHERE dzien=? AND klucz=?", (dzis, klucz))
        baza.executemany("INSERT INTO dzienne VALUES (?, ?, ?, ?, ?, ?, ?, ?)", wiersze)
        baza.commit()


def ladny_krok(zakres, ile=24):
    """Okrągła szerokość przedziału histogramu (50, 100, 200, 250, 500 zł...)."""
    surowy = max(zakres / ile, 1)
    rzad = 10 ** math.floor(math.log10(surowy))
    for mnoznik in (1, 2, 2.5, 5, 10):
        if surowy <= mnoznik * rzad:
            return mnoznik * rzad
    return 10 * rzad


def statystyki_wersji(klucz, pamiec):
    """Dane do wykresów jednej wersji: historia dzienna, histogram cen i liczby do kafelków."""
    with BLOKADA_DB:
        ile_pamieci = baza.execute(
            "SELECT pamiec, COUNT(*) AS n FROM ogloszenia WHERE klucz=? AND zniknelo IS NULL AND pamiec != '?' "
            "GROUP BY pamiec ORDER BY n DESC", (klucz,)).fetchall()
        pamieci = [w["pamiec"] for w in ile_pamieci]
        if pamiec not in pamieci:
            pamiec = pamieci[0] if pamieci else ""          # domyślnie najpopularniejsza pamięć
        dni = [dict(w) for w in baza.execute(
            "SELECT dzien, mediana_akt, n_akt, mediana_zn, n_zn, nowe FROM dzienne "
            "WHERE klucz=? AND pamiec=? ORDER BY dzien", (klucz, pamiec))]
        ceny = [w[0] for w in baza.execute(
            "SELECT cena FROM ogloszenia WHERE klucz=? AND pamiec=? AND zniknelo IS NULL", (klucz, pamiec))]
        od = (datetime.now() - timedelta(days=HISTORIA_DNI)).isoformat(timespec="seconds")
        zn = baza.execute(
            "SELECT cena, COALESCE(dodane, pierwszy_raz) AS start, zniknelo FROM ogloszenia "
            "WHERE klucz=? AND pamiec=? AND zniknelo >= ?", (klucz, pamiec, od)).fetchall()
        bateria = baza.execute(
            "SELECT COUNT(bateria), AVG(bateria), SUM(pudelko='tak'), SUM(firma) FROM ogloszenia "
            "WHERE klucz=? AND pamiec=? AND zniknelo IS NULL", (klucz, pamiec)).fetchone()

    histogram = None
    if len(ceny) >= MIN_DO_MEDIANY:
        posort = sorted(ceny)
        p_lo, p_hi = posort[int(len(posort) * 0.02)], posort[int(len(posort) * 0.98) - 1]
        krok = ladny_krok(max(p_hi - p_lo, 100))
        start = math.floor(p_lo / krok) * krok
        kosze = [0] * max(1, math.ceil((p_hi - start) / krok) + 1)
        for c in ceny:   # skrajne ceny lądują w pierwszym/ostatnim przedziale
            kosze[min(max(int((c - start) // krok), 0), len(kosze) - 1)] += 1
        histogram = {"start": start, "krok": krok, "kosze": kosze}

    czasy = [(do_daty(w["zniknelo"]) - do_daty(w["start"])).total_seconds() / 86400 for w in zn
             if do_daty(w["start"]) and do_daty(w["zniknelo"])]
    mediana = statistics.median(ceny) if ceny else None
    return {
        "klucz": klucz, "nazwa": nazwa_klucza(klucz), "pamiec": pamiec, "wariant": PRODUKT[klucz]["wariant"],
        "pamieci": [[w["pamiec"], w["n"]] for w in ile_pamieci],
        "dni": dni,
        "histogram": histogram,
        "kafelki": {
            "aktywnych": len(ceny),
            "mediana": mediana,
            "prog_okazji": mediana * PROG_OKAZJI if mediana else None,
            "okazji": sum(1 for c in ceny if mediana and c <= mediana * PROG_OKAZJI),
            "mediana_zn": statistics.median([w["cena"] for w in zn]) if zn else None,
            "zniknietych": len(zn),
            "czas_dni": round(statistics.median(czasy), 1) if czasy else None,
            "z_bateria": bateria[0], "srednia_bateria": round(bateria[1]) if bateria[1] else None,
            "z_pudelkiem": bateria[2] or 0, "firm": bateria[3] or 0,
        },
        "historia_dni": HISTORIA_DNI,
    }


def klucze_zakladki(zakladka):
    """Zakładka panelu -> lista wersji: "okazje" = wszystkie, "grupa:iPhone 16" = cała generacja,
    "16|pro" = jedna wersja."""
    if zakladka == "okazje":
        return list(KOLEJNOSC)
    if zakladka.startswith("grupa:"):
        return [k for k in KOLEJNOSC if PRODUKT[k]["grupa"] == zakladka[6:]]
    return [zakladka] if zakladka in KOLEJNOSC else []


def porownanie_wersji(klucze=None):
    """Tabela porównawcza wersji (zakładka „Wszystkie” albo cała generacja, np. wszystkie iPhone 16)."""
    dzis = datetime.now().strftime("%Y-%m-%d")
    with BLOKADA_DB:
        nowe_dzis = dict(baza.execute("SELECT klucz, SUM(nowe) FROM dzienne WHERE dzien=? GROUP BY klucz",
                                      (dzis,)).fetchall())
    wynik = []
    for klucz in klucze or KOLEJNOSC:
        with BLOKADA:
            s = dict(MEDIANY.get(klucz) or {})
        wynik.append({"klucz": klucz, "nazwa": nazwa_klucza(klucz), "aktywnych": s.get("aktywnych", 0),
                      "mediany": s.get("mediany", {}), "mediany_zn": s.get("mediany_zn", {}),
                      "okazji": s.get("okazji", 0), "zniknietych": s.get("zniknietych", 0),
                      "czas_dni": s.get("sredni_czas_dni"), "nowe_dzis": nowe_dzis.get(klucz, 0)})
    return {"wersje": wynik, "historia_dni": HISTORIA_DNI, "bateria": analiza_baterii(list(klucze or KOLEJNOSC))}


PRZEDZIALY_BATERII = [("95–100%", 95, 101), ("90–94%", 90, 95), ("85–89%", 85, 90),
                      ("80–84%", 80, 85), ("poniżej 80%", 0, 80)]


def analiza_baterii(klucze):
    """Bateria a sprzedaż: dla każdej generacji iPhone'a i przedziału baterii – ile ogłoszeń było
    na OLX w ostatnich HISTORIA_DNI dniach, ile z nich zniknęło (≈ sprzedane) i jak były wycenione
    względem mediany swojej wersji i pamięci (tańsze znikają szybciej – żeby nie mylić tego z baterią)."""
    klucze = [k for k in klucze if PRODUKT[k]["bateria"] and PRODUKT[k]["grupa"].startswith("iPhone")]
    if not klucze:
        return []
    od = (datetime.now() - timedelta(days=HISTORIA_DNI)).isoformat(timespec="seconds")
    with BLOKADA_DB:
        wiersze = baza.execute(
            f"SELECT klucz, pamiec, cena, bateria, zniknelo FROM ogloszenia WHERE klucz IN "
            f"({','.join('?' * len(klucze))}) AND (ostatnio >= ? OR zniknelo >= ?)", [*klucze, od, od]).fetchall()
    with BLOKADA:
        med = {k: (MEDIANY.get(k) or {}).get("mediany", {}) for k in klucze}

    def przedzial(b):
        if b is None:
            return "nie podana"
        return next(n for n, a, z in PRZEDZIALY_BATERII if a <= b < z)

    dane = {}
    for w in wiersze:
        g = dane.setdefault(PRODUKT[w["klucz"]]["grupa"], {}).setdefault(przedzial(w["bateria"]),
                                                                         {"n": 0, "zn": 0, "cena": [], "cena_zn": []})
        g["n"] += 1
        m = med[w["klucz"]].get(w["pamiec"])
        wzgl = w["cena"] / m[0] * 100 if m else None
        if wzgl:
            g["cena"].append(wzgl)
        if w["zniknelo"]:
            g["zn"] += 1
            if wzgl:
                g["cena_zn"].append(wzgl)

    kolejnosc = [n for n, _, _ in PRZEDZIALY_BATERII] + ["nie podana"]
    wynik = []
    for grupa, przedzialy in dane.items():
        wiersze_g = []
        for nazwa in kolejnosc:
            p = przedzialy.get(nazwa)
            if not p:
                continue
            wiersze_g.append({"przedzial": nazwa, "ogloszen": p["n"], "zniknelo": p["zn"],
                              "procent": round(p["zn"] / p["n"] * 100, 1),
                              "cena": round(statistics.median(p["cena"])) if p["cena"] else None,
                              "cena_zn": round(statistics.median(p["cena_zn"])) if p["cena_zn"] else None})
        wynik.append({"grupa": grupa, "przedzialy": wiersze_g,
                      "zniknelo": sum(p["zn"] for p in przedzialy.values())})
    return wynik


def mediana_dla(klucz, pamiec):
    with BLOKADA:
        m = (MEDIANY.get(klucz) or {}).get("mediany", {}).get(pamiec)
    return m[0] if m else None


# ------------------------------- powiadomienia -------------------------------

def telegram(metoda, czas=15, **dane):
    """Wywołuje API bota. Zwraca pole "result" albo None (brak Telegrama / błąd)."""
    if not (TELEGRAM_TOKEN and TELEGRAM_CHAT_ID):
        return None
    try:
        r = requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/{metoda}", json=dane, timeout=czas)
        odp = r.json()
    except Exception as e:
        if metoda != "getUpdates":
            loguj(f"  [!] Telegram ({metoda}): {e!r}"[:300])
        return None
    if not odp.get("ok"):
        if metoda != "getUpdates":
            loguj(f"  [!] Telegram ({metoda}): {odp.get('description')}"[:300])
        return None
    return odp.get("result")


def wyslij(tekst, przyciski=None, cicho=False, odpowiedz_na=None, podglad=True):
    """Wiadomość do właściciela bota. Zwraca jej numer (do odpowiedzi i edycji) albo None."""
    dane = {"chat_id": TELEGRAM_CHAT_ID, "text": tekst[:4000], "disable_notification": cicho}
    if przyciski:
        dane["reply_markup"] = {"inline_keyboard": przyciski}
    if odpowiedz_na:
        dane["reply_parameters"] = {"message_id": odpowiedz_na, "allow_sending_without_reply": True}
    if not podglad:
        dane["link_preview_options"] = {"is_disabled": True}
    wynik = telegram("sendMessage", **dane)
    return wynik.get("message_id") if wynik else None


# --- filtry powiadomień (ustawiane w panelu: 🔔 powiadomienia) ---
FILTR_POWIADOMIEN_DOMYSLNY = {"km": None, "wysylka": False, "bateria": None, "prywatne": False,
                              "pudelko": False, "produkty": []}       # produkty [] = wszystkie


def filtr_powiadomien():
    try:
        zapisany = json.loads(stan_get("filtr_powiadomien") or "{}")
    except ValueError:
        zapisany = {}
    return {**FILTR_POWIADOMIEN_DOMYSLNY, **{k: v for k, v in zapisany.items() if k in FILTR_POWIADOMIEN_DOMYSLNY}}


def zapisz_filtr_powiadomien(dane):
    def liczba(x, od, do):
        try:
            return min(max(float(x), od), do) if x not in (None, "") else None
        except (TypeError, ValueError):
            return None
    f = {"km": liczba(dane.get("km"), 0, 1000), "bateria": liczba(dane.get("bateria"), 0, 100),
         "wysylka": bool(dane.get("wysylka")), "prywatne": bool(dane.get("prywatne")),
         "pudelko": bool(dane.get("pudelko")),
         "produkty": [k for k in dane.get("produkty") or [] if k in PRODUKT]}
    if set(f["produkty"]) == set(KOLEJNOSC):
        f["produkty"] = []
    stan_set("filtr_powiadomien", json.dumps(f, ensure_ascii=False))
    loguj(f"Zmieniono filtry powiadomień: {opis_filtra(f)}")
    return f


def odbior_ok(o, km, wysylka):
    """Odległość + wysyłka: "do X km lub z wysyłką OLX" (bez km i z wysyłką: tylko z wysyłką)."""
    blisko = km is not None and o["km"] is not None and o["km"] <= km
    if wysylka:
        return bool(o["wysylka"]) or blisko
    return km is None or blisko


def pasuje_do_powiadomien(o, f):
    if f["produkty"] and o["klucz"] not in f["produkty"]:
        return False
    if not odbior_ok(o, f["km"], f["wysylka"]):
        return False
    # bateria: ogłoszenia, w których jej nie podano, przechodzą (często to dobre oferty)
    if f["bateria"] and o["bateria"] is not None and o["bateria"] < f["bateria"]:
        return False
    if f["prywatne"] and o["firma"]:
        return False
    if f["pudelko"] and o["pudelko"] != "tak":
        return False
    return True


def opis_filtra(f):
    czesci = []
    if f["km"] is not None:
        czesci.append(f"do {f['km']:.0f} km" + (" lub z wysyłką OLX" if f["wysylka"] else ""))
    elif f["wysylka"]:
        czesci.append("tylko z wysyłką OLX")
    if f["bateria"]:
        czesci.append(f"bateria od {f['bateria']:.0f}% (lub nie podana)")
    if f["prywatne"]:
        czesci.append("bez firm")
    if f["pudelko"]:
        czesci.append("z pudełkiem")
    if f["produkty"]:
        czesci.append(f"{len(f['produkty'])} z {len(KOLEJNOSC)} produktów")
    return ", ".join(czesci) or "bez ograniczeń (wszystkie okazje)"


def pauza_do():
    d = do_daty(stan_get("pauza_do"))
    return d if d and d > datetime.now() else None


def ukryte(id_):
    with BLOKADA_DB:
        return baza.execute("SELECT 1 FROM ukryte WHERE id=?", (id_,)).fetchone() is not None


# --- treść powiadomienia ---
ADRES_PANELU = None      # adres panelu przez Tailscale (zapamiętywany, gdy otworzysz go z telefonu)


def adres_panelu():
    return ADRES_PANELU or stan_get("adres_panelu")


def zapamietaj_adres_panelu(host):
    """Panel otwarty przez Tailscale (…ts.net) – zapamiętujemy adres do przycisku "📊 Statystyki"."""
    global ADRES_PANELU
    host = (host or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9.-]+\.ts\.net", host):
        return
    adres = f"https://{host}"
    if adres != ADRES_PANELU:
        ADRES_PANELU = adres
        if stan_get("adres_panelu") != adres:
            stan_set("adres_panelu", adres)


def cena_sprzedazy(klucz, pamiec):
    """Mediana cen ogłoszeń, które zniknęły (≈ za ile to się sprzedaje), albo None."""
    with BLOKADA:
        m = (MEDIANY.get(klucz) or {}).get("mediany_zn", {}).get(pamiec)
    return m[0] if m else None


def przyciski_oferty(o, ukryta=False):
    rzad = []
    adres = adres_panelu()
    if adres:
        q = {"widok": "statystyki", "zakladka": o["klucz"], "pamiec": o["pamiec"]}
        rzad.append({"text": "📊 Statystyki",
                     "url": f"{adres}/?" + "&".join(f"{k}={quote(v)}" for k, v in q.items())})
    rzad.append({"text": "🙈 Ukryte (cofnij)", "callback_data": f"pokaz:{o['id']}"} if ukryta
                else {"text": "🙈 Nie interesuje", "callback_data": f"ukryj:{o['id']}"})
    return [rzad]


def dni_tekst(d):
    """Mediana czasu na OLX w dniach -> 'ok. 5 dni', 'ok. 1 dnia', 'niecały dzień'."""
    if d < 1:
        return f"niecały dzień (ok. {max(1, round(d * 24))} godz.)"
    n = round(d)
    return "ok. 1 dnia" if n == 1 else f"ok. {n} dni"


def tekst_powiadomienia(o, mediana, naglowek, dopisek=""):
    nazwa = nazwa_klucza(o["klucz"])
    szczegoly = []
    if PRODUKT.get(o["klucz"], {}).get("bateria", True):
        szczegoly.append(f"🔋 {o['bateria']}%" if o["bateria"] else "🔋 ?")
    if o["pudelko"]:
        szczegoly.append("📦 z pudełkiem" if o["pudelko"] == "tak" else "📦 bez pudełka")
    if o["wysylka"]:
        szczegoly.append("🚚 wysyłka OLX")
    if o["firma"]:
        szczegoly.append("🏪 firma")
    gdzie = o["miasto"] + (f" ({o['km']} km)" if o["km"] is not None else "")
    taniej = (1 - o["cena"] / mediana) * 100
    wariant = "" if o["pamiec"] == "konsola" else f" {o['pamiec']}"
    linie = [f"{naglowek}: {nazwa}{wariant}", o["tytul"],
             f"{o['cena']:.0f} zł{dopisek}  (mediana {mediana:.0f} zł, {taniej:.0f}% taniej)"]
    sprzedaz = cena_sprzedazy(o["klucz"], o["pamiec"])
    if sprzedaz:
        zysk = sprzedaz - o["cena"]
        linie.append(f"💰 ~{zysk:.0f} zł zarobku – sprzedają się zwykle za {sprzedaz:.0f} zł" if zysk > 0
                     else f"💰 sprzedają się zwykle za {sprzedaz:.0f} zł – mało zarobku")
    with BLOKADA:
        czas = (MEDIANY.get(o["klucz"]) or {}).get("sredni_czas_dni")
    if czas is not None:
        linie.append(f"⏳ ogłoszenia {nazwa} wiszą zwykle {dni_tekst(czas)}, zanim znikną")
    linie += [" · ".join(szczegoly), f"📍 {gdzie}", o["url"]]
    return "\n".join(l for l in linie if l)


def powiadom(o, mediana, naglowek, dopisek=""):
    tekst = tekst_powiadomienia(o, mediana, naglowek, dopisek)
    loguj(tekst)
    with BLOKADA:
        DANE["alerty"].insert(0, {"czas": teraz_iso(), "naglowek": naglowek, "id": o["id"]})
        del DANE["alerty"][50:]
    if not (TELEGRAM_TOKEN and TELEGRAM_CHAT_ID) or ukryte(o["id"]):
        return
    if not pasuje_do_powiadomien(o, filtr_powiadomien()):
        loguj("  (bez powiadomienia na Telegram – nie pasuje do filtrów powiadomień)")
        return
    if pauza_do():
        loguj("  (bez powiadomienia na Telegram – powiadomienia wstrzymane)")
        return
    msg = wyslij(tekst, przyciski_oferty(o))
    if msg:
        with BLOKADA_DB:
            baza.execute("INSERT INTO wyslane (id, czas, cena, msg) VALUES (?, ?, ?, ?)",
                         (o["id"], teraz_iso(), o["cena"], msg))
            baza.commit()


def kiedy(iso):
    """'14:05' (dziś), 'wczoraj 14:05' albo '01.12 14:05'."""
    d = do_daty(iso)
    if not d:
        return "?"
    dni_temu = (datetime.now().date() - d.date()).days
    dzien = "" if dni_temu == 0 else "wczoraj " if dni_temu == 1 else d.strftime("%d.%m ")
    return dzien + d.strftime("%H:%M")


def ile_czasu(sekundy):
    m = max(0, round(sekundy / 60))
    if m < 60:
        return f"{m} min"
    if m < 48 * 60:
        return f"{m // 60} godz." + (f" {m % 60} min" if m % 60 and m < 600 else "")
    return f"{m // 1440} dni"


def zglos_znikniete(ids):
    """Okazje, o których było powiadomienie, a które właśnie zniknęły z OLX – krótka, cicha
    odpowiedź na tamto powiadomienie: ile przetrwały, czyli jak szybko trzeba reagować."""
    if not ids or not (TELEGRAM_TOKEN and TELEGRAM_CHAT_ID):
        return
    with BLOKADA_DB:
        wiersze = baza.execute(
            f"SELECT w.id AS wid, MIN(w.czas) AS powiadomienie, MAX(w.msg) AS msg, o.* FROM wyslane w "
            f"JOIN ogloszenia o ON o.id = w.id WHERE w.zamkniete = 0 AND w.id IN ({','.join('?' * len(ids))}) "
            f"GROUP BY w.id", list(ids)).fetchall()
        baza.executemany("UPDATE wyslane SET zamkniete=1 WHERE id=?", [(w["wid"],) for w in wiersze])
        baza.commit()
    if pauza_do():
        return
    for w in wiersze:
        wariant = "" if w["pamiec"] == "konsola" else f" {w['pamiec']}"
        pow_, ost, wyst = do_daty(w["powiadomienie"]), do_daty(w["ostatnio"]), do_daty(w["dodane"])
        linie = [f"⏱ Zniknęła z OLX: {nazwa_klucza(w['klucz'])}{wariant} za {w['cena']:.0f} zł"]
        if pow_ and ost:
            linie.append(f"Ostatnio widziana {kiedy(w['ostatnio'])}"
                         + (f" – {ile_czasu((ost - pow_).total_seconds())} po powiadomieniu" if ost > pow_
                            else " – zaraz po powiadomieniu"))
        if wyst and ost and ost > wyst:
            linie.append(f"Od wystawienia ({kiedy(w['dodane'])}) przetrwała ok. "
                         f"{ile_czasu((ost - wyst).total_seconds())}.")
        wyslij("\n".join(linie), cicho=True, odpowiedz_na=w["msg"], podglad=False)


# --- podsumowanie dnia ---
def podsumowanie_dnia():
    dzis = datetime.now().strftime("%Y-%m-%d")
    tydzien_temu = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")
    with BLOKADA_DB:
        nowe = baza.execute("SELECT klucz, pamiec, cena, ryzyko FROM ogloszenia "
                            "WHERE z_importu=0 AND pierwszy_raz LIKE ?", (dzis + "%",)).fetchall()
        znikniete = baza.execute("SELECT klucz, pamiec, cena FROM ogloszenia WHERE zniknelo LIKE ?",
                                 (dzis + "%",)).fetchall()
        wyslanych = baza.execute("SELECT COUNT(DISTINCT id) FROM wyslane WHERE czas LIKE ?",
                                 (dzis + "%",)).fetchone()[0]
        start = baza.execute("SELECT MIN(dzien) FROM dzienne WHERE dzien >= ?", (tydzien_temu,)).fetchone()[0]
        dzienne = lambda dzien: {(w["klucz"], w["pamiec"]): w for w in baza.execute(
            "SELECT klucz, pamiec, mediana_akt, n_akt FROM dzienne WHERE dzien=?", (dzien,))}
        teraz_d, wtedy_d = dzienne(dzis), dzienne(start) if start else {}

    def okazja(w):
        m = mediana_dla(w["klucz"], w["pamiec"])
        return bool(m) and not w["ryzyko"] and w["cena"] <= m * PROG_OKAZJI

    wariant = lambda p: "" if p == "konsola" else f" {p}"
    linie = [f"📊 Podsumowanie dnia {datetime.now():%d.%m}",
             f"🆕 Nowe ogłoszenia: {len(nowe)} · okazji wśród nich: {sum(map(okazja, nowe))}"
             f" · powiadomień: {wyslanych}",
             f"✅ Zniknęło (≈ sprzedane): {len(znikniete)}"]

    grupy = {}
    for w in znikniete:
        if w["pamiec"] != "?":
            grupy.setdefault((w["klucz"], w["pamiec"]), []).append(w["cena"])
    najczesciej = sorted(grupy.items(), key=lambda x: -len(x[1]))[:5]
    if najczesciej:
        linie.append("\nNajczęściej znikały:")
        linie += [f"• {nazwa_klucza(k)}{wariant(p)} – {len(c)} szt., mediana {statistics.median(c):.0f} zł"
                  for (k, p), c in najczesciej]

    if start and start < dzis:
        zmiany = []
        for klucz_p, t in teraz_d.items():
            s = wtedy_d.get(klucz_p)
            if klucz_p[1] == "?":
                continue
            if s and t["n_akt"] >= 15 and s["n_akt"] >= 15 and s["mediana_akt"] and t["mediana_akt"]:
                zmiana = t["mediana_akt"] / s["mediana_akt"] - 1
                if abs(zmiana) >= 0.02:
                    zmiany.append((zmiana, klucz_p, s["mediana_akt"], t["mediana_akt"]))
        zmiany.sort(key=lambda x: -abs(x[0]))
        linie.append(f"\n📈 Ceny od {start[8:10]}.{start[5:7]} (mediana wystawionych):")
        linie += ([f"• {nazwa_klucza(k)}{wariant(p)}: {a:.0f} → {b:.0f} zł ({z * 100:+.0f}%)"
                   for z, (k, p), a, b in zmiany[:6]] or ["• bez większych zmian (wszędzie poniżej 2%)"])
    else:
        linie.append("\n📈 Trend cen pojawi się, gdy historia obejmie kilka dni.")
    return "\n".join(linie)


def wyslij_podsumowanie_jesli_pora():
    if PODSUMOWANIE_O is None or not (TELEGRAM_TOKEN and TELEGRAM_CHAT_ID):
        return
    teraz = datetime.now()
    dzis = teraz.strftime("%Y-%m-%d")
    if teraz.hour >= PODSUMOWANIE_O and stan_get("podsumowanie") != dzis:
        stan_set("podsumowanie", dzis)
        wyslij(podsumowanie_dnia(), cicho=True)


# --- bot: przyciski pod wiadomościami i komendy ---
KOMENDY = [("okazje", "5 najlepszych okazji teraz (wg filtrów powiadomień)"),
           ("stan", "czy program działa, filtry, pauza"),
           ("pauza", "wstrzymaj powiadomienia, np. /pauza 2h"),
           ("wznow", "wznów powiadomienia"),
           ("podsumowanie", "podsumowanie dzisiejszego dnia"),
           ("pomoc", "lista komend")]


def najlepsze_okazje(ile=5):
    f = filtr_powiadomien()
    oferty = lista_ofert({"zakladka": ["okazje"], "limit": [str(10 ** 6)]}, maks=10 ** 6)["oferty"]
    with BLOKADA_DB:
        schowane = {w[0] for w in baza.execute("SELECT id FROM ukryte")}
    wynik = [o for o in oferty if o["id"] not in schowane and pasuje_do_powiadomien(o, f)]
    wynik.sort(key=lambda o: o["podejrzane"])    # podejrzanie tanie (często oszustwa) na koniec
    return wynik[:ile]


def linia_okazji(o):
    wariant = "" if o["pamiec"] == "konsola" else f" {o['pamiec']}"
    sprzedaz = cena_sprzedazy(o["klucz"], o["pamiec"])
    zysk = f" · 💰 ~{sprzedaz - o['cena']:.0f} zł" if sprzedaz and sprzedaz > o["cena"] else ""
    gdzie = o["miasto"] + (f" ({o['km']} km)" if o["km"] is not None else "") + (" · 🚚" if o["wysylka"] else "")
    return (f"{o['procent'] - 100:+d}% · {o['nazwa']}{wariant} · {o['cena']:.0f} zł{zysk}"
            f"{' ⚠️' if o['podejrzane'] else ''}\n📍 {gdzie}\n{o['url']}")


def odpowiedz_na_komende(tekst):
    slowa = tekst.strip().split()
    komenda = slowa[0].split("@")[0].lower().lstrip("/") if slowa else ""
    if komenda in ("okazje", "top"):
        oferty = najlepsze_okazje()
        if not oferty:
            return "Teraz nie ma okazji pasujących do filtrów powiadomień."
        return "🔥 Najlepsze okazje teraz:\n\n" + "\n\n".join(map(linia_okazji, oferty))
    if komenda == "stan":
        with BLOKADA:
            status, sprawdzono = DANE["status"], DANE["sprawdzono"]
            okazji = sum((MEDIANY.get(k) or {}).get("okazji", 0) for k in KOLEJNOSC)
        p = pauza_do()
        return "\n".join([
            f"✅ Działa na komputerze {os.environ.get('COMPUTERNAME', '?')}, wersja {WERSJA_PROGRAMU}",
            f"Ostatnie sprawdzenie OLX: {kiedy(sprawdzono) if sprawdzono else 'jeszcze nie'}"
            + (f" · teraz: {status}" if status else ""),
            f"Okazji teraz: {okazji} (pasujących do filtrów powiadomień: {len(najlepsze_okazje(10_000))})",
            f"Powiadomienia: {'⏸ wstrzymane do ' + kiedy(p.isoformat()) if p else 'włączone'}",
            f"Filtry powiadomień: {opis_filtra(filtr_powiadomien())}",
            "(zmienisz je w panelu: 🔔 powiadomienia)"])
    if komenda == "pauza":
        m = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*(h|godz|g|m|min|d|dni)?", "".join(slowa[1:]).lower() or "1h")
        if not m:
            return "Np. /pauza 2h, /pauza 30m albo /pauza 1d"
        ile, jedn = float(m.group(1).replace(",", ".")), (m.group(2) or "h")[0]
        jednostka = {"h": "hours", "g": "hours", "m": "minutes", "d": "days"}[jedn]
        do = datetime.now() + timedelta(**{jednostka: min(ile, 30 if jedn == "d" else 30 * 24 * 60)})
        stan_set("pauza_do", do.isoformat(timespec="seconds"))
        return f"⏸ Powiadomienia wstrzymane do {kiedy(do.isoformat())}. /wznow – wcześniej."
    if komenda in ("wznow", "wznów"):
        stan_set("pauza_do", "")
        return "▶️ Powiadomienia włączone."
    if komenda == "podsumowanie":
        return podsumowanie_dnia()
    return ("Komendy:\n" + "\n".join(f"/{k} – {o}" for k, o in KOMENDY)
            + "\n\nPod powiadomieniem: 📊 Statystyki (wykresy w panelu) i 🙈 Nie interesuje "
              "(bez kolejnych powiadomień o tym ogłoszeniu).")


def obsluz_przycisk(cb):
    akcja, _, id_ = (cb.get("data") or "").partition(":")
    with BLOKADA_DB:
        o = baza.execute("SELECT * FROM ogloszenia WHERE id=?", (id_,)).fetchone()
        if akcja == "ukryj":
            baza.execute("INSERT OR REPLACE INTO ukryte VALUES (?, ?)", (id_, teraz_iso()))
        elif akcja == "pokaz":
            baza.execute("DELETE FROM ukryte WHERE id=?", (id_,))
        baza.commit()
    komunikat = {"ukryj": "Nie dostaniesz już powiadomień o tym ogłoszeniu.",
                 "pokaz": "Cofnięte – powiadomienia o tym ogłoszeniu znów włączone."}.get(akcja, "")
    telegram("answerCallbackQuery", callback_query_id=cb["id"], text=komunikat)
    wiad = cb.get("message")
    if o and wiad:
        telegram("editMessageReplyMarkup", chat_id=wiad["chat"]["id"], message_id=wiad["message_id"],
                 reply_markup={"inline_keyboard": przyciski_oferty(dict(o), ukryta=akcja == "ukryj")})


def bot():
    """Wątek w tle: odbiera komendy i kliknięcia przycisków (long polling – bez otwierania portów)."""
    if not (TELEGRAM_TOKEN and TELEGRAM_CHAT_ID):
        return
    telegram("setMyCommands", commands=[{"command": k, "description": o} for k, o in KOMENDY])
    offset = int(stan_get("telegram_offset") or 0)
    while True:
        aktualizacje = telegram("getUpdates", czas=70, offset=offset, timeout=50,
                                allowed_updates=["message", "callback_query"])
        if aktualizacje is None:
            time.sleep(30)        # brak internetu albo bot odpytywany z innego komputera
            continue
        for u in aktualizacje:
            offset = u["update_id"] + 1
            try:
                if "callback_query" in u:
                    cb = u["callback_query"]
                    if str(cb.get("from", {}).get("id")) == TELEGRAM_CHAT_ID:     # tylko właściciel
                        obsluz_przycisk(cb)
                elif "message" in u:
                    m = u["message"]
                    if str(m["chat"]["id"]) == TELEGRAM_CHAT_ID and m.get("text"):
                        wyslij(odpowiedz_na_komende(m["text"]), podglad=False)
            except Exception as e:
                loguj(f"  [!] Bot Telegrama: {e!r}")
        if aktualizacje:
            stan_set("telegram_offset", str(offset))


# ------------------------------- przetwarzanie -------------------------------

def przetworz(p, surowe, pelny):
    """Zapisuje pobrane ogłoszenia produktu do bazy. Przy pełnym przeglądzie oznacza też zniknięte.
    Zwraca (ile pasujących, ile nowych, ile zniknęło)."""
    klucz = p["klucz"]
    cichy = stan_get(f"znane:{klucz}") is None    # przed pierwszym pełnym przeglądem nie alarmujemy
    teraz = teraz_iso()
    wszystkie_id = {str(og.get("id")) for og in surowe}

    oferty = {}
    for og in surowe:
        o = uprosc(og)
        if not pasuje(o, p):
            continue
        wariant = p["rozpoznaj"](o, o["_par"])     # pamięć / rozmiar albo None = to nie ten produkt
        if wariant is None:
            continue
        del o["_par"], o["_tekst"]
        if not p["bateria"]:
            o["bateria"] = None
        o["pamiec"], o["klucz"] = wariant, klucz
        oferty[o["id"]] = o

    do_sprawdzenia = []      # (ogłoszenie, poprzednia cena albo None)
    nowe = zniknelo = 0
    znikniete_id = []
    with BLOKADA_DB:
        for o in oferty.values():
            stary = baza.execute("SELECT cena FROM ogloszenia WHERE id=?", (o["id"],)).fetchone()
            wartosci = [o[p] for p in POLA]
            if stary is None:
                nowe += 1
                baza.execute(
                    f"INSERT INTO ogloszenia (id, {', '.join(POLA)}, cena_start, pierwszy_raz, ostatnio, z_importu) "
                    f"VALUES (?, {', '.join('?' * len(POLA))}, ?, ?, ?, ?)",
                    [o["id"], *wartosci, o["cena"], teraz, teraz, int(cichy)])
                baza.execute("INSERT INTO ceny VALUES (?, ?, ?)", (o["id"], teraz, o["cena"]))
                wystawione = do_daty(o["dodane"])
                swieze = wystawione is not None and \
                    datetime.now() - wystawione <= timedelta(hours=NOWE_MAKS_GODZIN)
                if not cichy and swieze:
                    do_sprawdzenia.append((o, None))
            else:
                baza.execute(
                    f"UPDATE ogloszenia SET {', '.join(p + '=?' for p in POLA)}, ostatnio=?, braki=0, "
                    f"zniknelo=NULL WHERE id=?", [*wartosci, teraz, o["id"]])
                if o["cena"] != stary["cena"]:
                    baza.execute("INSERT INTO ceny VALUES (?, ?, ?)", (o["id"], teraz, o["cena"]))
                    if o["cena"] < stary["cena"] and not cichy:
                        do_sprawdzenia.append((o, stary["cena"]))

        if pelny:
            aktywne = [w[0] for w in baza.execute(
                "SELECT id FROM ogloszenia WHERE klucz=? AND zniknelo IS NULL", (klucz,))]
            for i in aktywne:
                if i in oferty:
                    continue
                if i in wszystkie_id:
                    # Nadal na OLX, tylko przestało przechodzić filtry (np. zmieniony tytuł)
                    baza.execute("UPDATE ogloszenia SET ostatnio=?, braki=0 WHERE id=?", (teraz, i))
                    continue
                w = baza.execute("UPDATE ogloszenia SET braki=braki+1 WHERE id=? RETURNING braki",
                                 (i,)).fetchone()
                if w[0] >= ZNIKNIETE_PO:
                    baza.execute("UPDATE ogloszenia SET zniknelo=? WHERE id=?", (teraz, i))
                    zniknelo += 1
                    znikniete_id.append(i)
        baza.commit()

    if pelny and cichy:
        stan_set(f"znane:{klucz}", teraz)
    przelicz_statystyki(klucz)
    zglos_znikniete(znikniete_id)

    for o, poprzednia in do_sprawdzenia:
        mediana = mediana_dla(klucz, o["pamiec"])
        if not mediana or o["cena"] > mediana * PROG_OKAZJI:
            continue
        if o["ryzyko"]:
            continue      # w opisie jest mowa o problemie (uszkodzenie, blokada...) – nie powiadamiamy
        if poprzednia is not None and poprzednia <= mediana * PROG_OKAZJI:
            continue      # już wcześniej było okazją – nie powtarzamy powiadomienia
        podejrzane = o["cena"] < mediana * PROG_PODEJRZANE
        if poprzednia is None:
            naglowek = ("⚠️ PODEJRZANIE TANIO (sprawdź, czy to nie oszustwo)" if podejrzane
                        else "🔥🔥 SUPER OKAZJA" if o["cena"] <= mediana * PROG_SUPER else "🔥 OKAZJA")
            powiadom(o, mediana, naglowek)
        else:
            powiadom(o, mediana, "📉 OBNIŻKA – teraz okazja", f" (było {poprzednia:.0f} zł)")
    return len(oferty), nowe, zniknelo


def szybkie_sprawdzenie(p):
    surowe = pobierz_najnowsze(p)
    if not surowe:
        loguj(f"  {p['nazwa']}: nie udało się pobrać ogłoszeń.")
        return 0
    _, nowe, _ = przetworz(p, surowe, pelny=False)
    return nowe


def pelny_przeglad(p):
    nazwa, klucz = p["nazwa"], p["klucz"]
    with BLOKADA:
        DANE["status"] = f"Pełny przegląd: {nazwa}…"
    start = time.time()
    stan_set(f"pelny_proba:{klucz}", teraz_iso())
    surowe = pobierz_caly_rynek(p)
    if surowe is None:
        loguj(f"  {nazwa}: pełny przegląd przerwany (błąd OLX) – spróbuję później.")
        return
    pasujace, nowe, zniknelo = przetworz(p, surowe, pelny=True)
    stan_set(f"pelny:{klucz}", teraz_iso())
    loguj(f"  {nazwa}: pełny przegląd – {len(surowe)} ogł. na OLX, {pasujace} pasuje, "
          f"{nowe} nowych, zniknęło {zniknelo} ({time.time() - start:.0f} s)")


def wersje_do_pelnego():
    """Wersje bez żadnego pełnego przeglądu – wszystkie od razu. Poza tym najwyżej jedna
    (najbardziej zaległa) na cykl, żeby rozłożyć ruch do OLX w czasie."""
    nigdy = [p for p in PRODUKTY if stan_get(f"znane:{p['klucz']}") is None]
    if nigdy:
        return nigdy
    granica = datetime.now() - timedelta(hours=PELNY_CO_GODZIN)
    zalegle = []
    for i, p in enumerate(PRODUKTY):
        ostatnio = do_daty(stan_get(f"pelny_proba:{p['klucz']}")) or datetime.min
        if ostatnio < granica:
            zalegle.append((ostatnio, i))
    return [PRODUKTY[min(zalegle)[1]]] if zalegle else []


def monitor():
    """Wątek w tle: szybkie sprawdzenie co CO_ILE_SEKUND + pełne przeglądy co PELNY_CO_GODZIN."""
    for klucz in KOLEJNOSC:
        przelicz_statystyki(klucz)
    while True:
        ODSWIEZ_TERAZ.clear()
        with BLOKADA:
            DANE["status"] = "Sprawdzam nowe ogłoszenia…"
        nowe = 0
        for p in PRODUKTY:
            try:
                nowe += szybkie_sprawdzenie(p)
            except Exception as e:
                loguj(f"  [!] Błąd przy {p['nazwa']}: {e!r}")
            time.sleep(1)
        loguj(f"Szybkie sprawdzenie: {nowe} nowych ogłoszeń.")

        for p in wersje_do_pelnego():
            try:
                pelny_przeglad(p)
            except Exception as e:
                loguj(f"  [!] Błąd pełnego przeglądu {p['nazwa']}: {e!r}")

        try:
            wyslij_podsumowanie_jesli_pora()
        except Exception as e:
            loguj(f"  [!] Błąd podsumowania dnia: {e!r}")

        teraz = datetime.now()
        with BLOKADA:
            DANE["status"] = None
            DANE["sprawdzono"] = teraz.isoformat(timespec="seconds")
            DANE["nastepne"] = (teraz + timedelta(seconds=CO_ILE_SEKUND)).isoformat(timespec="seconds")
        # Czekamy według zwykłego zegara, małymi krokami: zegar odliczania w Windows stoi w czasie
        # uśpienia, więc jedno długie czekanie po wybudzeniu ciągnęłoby się dalej. Tak – po wybudzeniu
        # laptopa sprawdzamy od razu, bo minęło więcej niż CO_ILE_SEKUND.
        nastepne = teraz + timedelta(seconds=CO_ILE_SEKUND)
        while datetime.now() < nastepne and not ODSWIEZ_TERAZ.wait(10):
            pass


# ----------------------------- samoaktualizacja -----------------------------
# Kod leży w prywatnym repozytorium na GitHubie. Program w tle co AKTUALIZACJA_CO_MINUT sprawdza,
# czy jest nowsza wersja; jeśli tak – pobiera ją (git pull), w razie potrzeby doinstalowuje
# biblioteki i uruchamia się od nowa. Baza, .env i dziennik są w .gitignore, więc zostają nietknięte.

BEZ_OKNA = getattr(subprocess, "CREATE_NO_WINDOW", 0)   # żeby w tle nie mrugały czarne okna


def git(*argumenty, czas=120):
    """Uruchamia git w folderze programu. Zwraca (kod, wyjście)."""
    srodowisko = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}      # nigdy nie czekaj na wpisanie hasła
    try:
        w = subprocess.run(["git", *argumenty], cwd=FOLDER, capture_output=True, text=True,
                           encoding="utf-8", errors="replace",
                           timeout=czas, creationflags=BEZ_OKNA, env=srodowisko)
        return w.returncode, (w.stdout + w.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, str(e)


def uruchom_ponownie():
    """Startuje nową kopię programu i kończy obecną. Nowa kopia sama poczeka, aż zwolni się port
    (patrz main) – bez "timeout" w cmd, które w programie bez okna kończy się natychmiast."""
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if not pythonw.exists():
        pythonw = Path(sys.executable)
    subprocess.Popen([str(pythonw), "okazje_olx.py", "--w-tle"], cwd=FOLDER, close_fds=True,
                     creationflags=BEZ_OKNA | getattr(subprocess, "DETACHED_PROCESS", 0)
                     | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    os._exit(0)


def sprawdz_aktualizacje():
    """Zwraca True, jeśli pobrano nową wersję (wtedy trzeba się zrestartować)."""
    if not (FOLDER / ".git").exists():
        return False
    kod, wynik = git("fetch", "--quiet", "origin")
    if kod != 0:
        loguj(f"  [!] Aktualizacja: nie udało się połączyć z GitHubem ({wynik[:150]})")
        return False
    _, lokalnie = git("rev-parse", "HEAD")
    kod, brakuje = git("rev-list", "--count", "HEAD..@{u}")    # ile nowych zmian jest na GitHubie
    if kod != 0 or not brakuje.isdigit() or int(brakuje) == 0:
        return False
    _, zmienione = git("diff", "--name-only", "HEAD", "@{u}")
    kod, wynik = git("merge", "--ff-only", "@{u}")
    if kod != 0:
        loguj(f"  [!] Aktualizacja: nie udało się pobrać zmian ({wynik[:200]})")
        return False
    if "requirements.txt" in zmienione.split():
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", "requirements.txt"],
                       cwd=FOLDER, creationflags=BEZ_OKNA, timeout=600)
    _, opis = git("log", "--format=%s", f"{lokalnie}..HEAD")
    loguj(f"Zaktualizowano program: {opis.replace(chr(10), ' | ')[:300]}")
    if TELEGRAM_TOKEN and TELEGRAM_CHAT_ID:
        try:
            requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
                          data={"chat_id": TELEGRAM_CHAT_ID,
                                "text": f"🔄 Okazje OLX zaktualizowane:\n{opis[:900]}"}, timeout=10)
        except Exception:
            pass
    return True


def powiadom_o_starcie():
    """Wiadomość na Telegram przy każdym uruchomieniu w tle – widać restarty i awarie komputera."""
    if not (TELEGRAM_TOKEN and TELEGRAM_CHAT_ID):
        return
    _, wersja = git("log", "-1", "--format=%h %s")
    komputer = os.environ.get("COMPUTERNAME", "?")
    tekst = f"✅ Okazje OLX uruchomione na komputerze {komputer}" + (f"\nWersja: {wersja[:120]}" if wersja else "")
    for _ in range(5):                 # zaraz po starcie Windowsa internet bywa jeszcze niegotowy
        try:
            requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
                          data={"chat_id": TELEGRAM_CHAT_ID, "text": tekst}, timeout=10)
            return
        except Exception:
            time.sleep(30)


def wersja_programu():
    """Np. 'b0e6434 · 30.11 15:20' – numer i data ostatniej zmiany (pokazywane w panelu)."""
    kod, w = git("log", "-1", "--format=%h · %cd", "--date=format:%d.%m %H:%M")
    return w if kod == 0 else "?"


WERSJA_PROGRAMU = None   # ustawiane przy starcie (git nie musi być wywoływany przy każdym odświeżeniu)
SPRAWDZ_AKTUALIZACJE = threading.Event()


def aktualizator():
    """Wątek w tle: co AKTUALIZACJA_CO_MINUT sprawdza GitHuba; po aktualizacji restartuje program."""
    time.sleep(60)            # najpierw niech program spokojnie wystartuje
    while True:
        try:
            if sprawdz_aktualizacje():
                with BLOKADA:
                    DANE["status"] = "Aktualizacja – uruchamiam ponownie…"
                with BLOKADA_DB:            # nie przerywamy zapisu do bazy w połowie
                    uruchom_ponownie()
        except Exception as e:
            loguj(f"  [!] Błąd aktualizacji: {e!r}")
        if SPRAWDZ_AKTUALIZACJE.wait(AKTUALIZACJA_CO_MINUT * 60):   # przycisk w panelu = sprawdź od razu
            SPRAWDZ_AKTUALIZACJE.clear()
            loguj("Sprawdzam aktualizacje (na żądanie z panelu)…")


# ---------------------------------- panel ----------------------------------

def stan_panelu():
    p = pauza_do()
    powiadomienia_panelu = {"telegram": bool(TELEGRAM_TOKEN and TELEGRAM_CHAT_ID), "filtr": filtr_powiadomien(),
                            "pauza_do": p.isoformat(timespec="seconds") if p else None,
                            "opis": opis_filtra(filtr_powiadomien())}
    wersje = {}
    for klucz in KOLEJNOSC:
        with BLOKADA:
            w = dict(MEDIANY.get(klucz) or {})
        p = PRODUKT[klucz]
        w.update(nazwa=p["nazwa"], grupa=p["grupa"], krotka=p["krotka"], wariant=p["wariant"], bateria=p["bateria"])
        w["pelny"] = stan_get(f"pelny:{klucz}")
        w["znane_od"] = stan_get(f"znane:{klucz}")
        wersje[klucz] = w
    with BLOKADA:
        return {
            "kolejnosc": KOLEJNOSC, "wersje": wersje, "wersja_programu": WERSJA_PROGRAMU,
            "status": DANE["status"], "sprawdzono": DANE["sprawdzono"], "nastepne": DANE["nastepne"],
            "alerty": DANE["alerty"], "log": DANE["log"],
            "powiadomienia": powiadomienia_panelu,
            "ustawienia": {"prog_okazji": PROG_OKAZJI, "prog_podejrzane": PROG_PODEJRZANE,
                           "pelny_co_godzin": PELNY_CO_GODZIN, "historia_dni": HISTORIA_DNI},
        }


def lista_ofert(q, maks=2000):
    """Ogłoszenia dla panelu – filtrowane i sortowane po stronie programu."""
    arg = lambda nazwa, dom="": (q.get(nazwa) or [dom])[0]
    zakladka, widok = arg("zakladka", "okazje"), arg("widok", "aktywne")
    znikniete = widok == "znikniete"
    klucze = klucze_zakladki(zakladka)
    if not klucze:
        return {"razem": 0, "oferty": []}
    sql = (f"SELECT * FROM ogloszenia WHERE klucz IN ({','.join('?' * len(klucze))}) AND zniknelo IS "
           + ("NOT NULL AND zniknelo >= ?" if znikniete else "NULL"))
    parametry_sql = list(klucze)
    if znikniete:
        parametry_sql.append((datetime.now() - timedelta(days=HISTORIA_DNI)).isoformat(timespec="seconds"))
    with BLOKADA_DB:
        wiersze = [dict(w) for w in baza.execute(sql, parametry_sql)]
    with BLOKADA:
        med = {k: (MEDIANY.get(k) or {}).get("mediany", {}) for k in klucze}

    def liczba(nazwa):
        try:
            return float(arg(nazwa))
        except ValueError:
            return None

    km, bat = liczba("km"), liczba("bateria")
    pamiec = arg("pamiec")
    wynik = []
    for o in wiersze:
        m = (med.get(o["klucz"]) or {}).get(o["pamiec"])
        o["procent"] = round(o["cena"] / m[0] * 100) if m else None
        tanio = bool(m) and o["cena"] <= m[0] * PROG_OKAZJI
        o["okazja"] = tanio and not o["ryzyko"]      # problem w opisie = nie okazja
        o["podejrzane"] = bool(m) and o["cena"] < m[0] * PROG_PODEJRZANE
        # "pokaż z problemem" – w okazjach zostają też tanie ogłoszenia z problemem w opisie
        jak_okazja = tanio if arg("ryzyko") == "1" else o["okazja"]
        if zakladka == "okazje" and not znikniete and not jak_okazja:
            continue
        if arg("okazje") == "1" and not jak_okazja:
            continue
        if pamiec and o["pamiec"] != pamiec:
            continue
        if not odbior_ok(o, km, arg("wysylka") == "1"):
            continue
        if bat is not None and (o["bateria"] is None or o["bateria"] < bat):
            continue
        if arg("pudelko") == "1" and o["pudelko"] != "tak":
            continue
        if arg("prywatne") == "1" and o["firma"]:
            continue
        start, koniec = do_daty(o["dodane"] or o["pierwszy_raz"]), do_daty(o["zniknelo"])
        o["dni"] = round((koniec - start).total_seconds() / 86400, 1) if start and koniec else None
        o["nazwa"] = nazwa_klucza(o["klucz"])
        wynik.append(o)

    pamieci = sorted({o["pamiec"] for o in wiersze if o["pamiec"] != "?"},
                     key=rozmiar_pamieci)
    def brak_na_koniec(wartosc):
        """Klucz sortowania rosnąco, z pustymi wartościami na końcu."""
        return (wartosc is None, wartosc or 0)

    def czas(tekst):
        d = do_daty(tekst)
        return d.timestamp() if d else None

    sortowania = {   # najnowsze/najlepsze najpierw = ujemna wartość
        "cena": lambda o: o["cena"],
        "procent": lambda o: (*brak_na_koniec(o["procent"]), o["cena"]),
        "km": lambda o: brak_na_koniec(o["km"]),
        "bateria": lambda o: brak_na_koniec(-o["bateria"] if o["bateria"] else None),
        "dodane": lambda o: brak_na_koniec(-czas(o["dodane"]) if czas(o["dodane"]) else None),
        "zniknelo": lambda o: brak_na_koniec(-czas(o["zniknelo"]) if czas(o["zniknelo"]) else None),
    }
    wynik.sort(key=sortowania.get(arg("sort"), sortowania["procent"]))
    try:
        limit = max(1, min(int(arg("limit", "200")), maks))
    except ValueError:
        limit = 200
    pola = ["id", "tytul", "url", "miasto", "km", "bateria", "pudelko", "ladowarka", "stan", "wysylka",
            "firma", "negocjacja", "foto", "opis", "dodane", "cena", "cena_start", "pierwszy_raz",
            "zniknelo", "pamiec", "klucz", "nazwa", "z_importu", "procent", "okazja", "podejrzane", "dni",
            "ryzyko"]
    return {"razem": len(wynik), "pamieci": pamieci,
            "oferty": [{p: o.get(p) for p in pola} for o in wynik[:limit]]}


class Panel(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass   # bez zaśmiecania dziennika każdym zapytaniem przeglądarki

    def _wyslij(self, tresc, typ="application/json; charset=utf-8", kod=200):
        dane = tresc if isinstance(tresc, bytes) else (
            tresc if isinstance(tresc, str) else json.dumps(tresc, ensure_ascii=False)).encode("utf-8")
        self.send_response(kod)
        self.send_header("Content-Type", typ)
        self.send_header("Content-Length", str(len(dane)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(dane)

    def do_GET(self):
        adres = urlparse(self.path)
        try:
            zapamietaj_adres_panelu(self.headers.get("Host"))
        except Exception:
            pass
        try:
            if adres.path in ("/", "/index.html"):
                self._wyslij(PLIK_PANELU.read_bytes(), "text/html; charset=utf-8")
            elif adres.path == "/api/stan":
                self._wyslij(stan_panelu())
            elif adres.path == "/api/oferty":
                self._wyslij(lista_ofert(parse_qs(adres.query)))
            elif adres.path == "/api/statystyki":
                q = parse_qs(adres.query)
                klucz = (q.get("zakladka") or [""])[0]
                if klucz in KOLEJNOSC:
                    self._wyslij(statystyki_wersji(klucz, (q.get("pamiec") or [""])[0]))
                else:
                    self._wyslij(porownanie_wersji(klucze_zakladki(klucz)))
            else:
                self._wyslij({"blad": "nie ma"}, kod=404)
        except Exception as e:
            loguj(f"  [!] Błąd panelu: {e!r}")
            self._wyslij({"blad": str(e)}, kod=500)

    def do_POST(self):
        # Nagłówek X-Panel wysyła tylko nasz panel – obce strony nie mogą tego zrobić
        # bez zgody serwera, więc nie wyłączą programu "z zewnątrz".
        if self.headers.get("X-Panel") != "1":
            return self._wyslij({"blad": "brak nagłówka X-Panel"}, kod=403)
        if self.path == "/api/odswiez":
            with BLOKADA:
                trwa, ostatnio = DANE["status"], DANE["sprawdzono"]
            if trwa:
                return self._wyslij({"ok": False, "komunikat": trwa})
            if ostatnio and (datetime.now() - datetime.fromisoformat(ostatnio)).total_seconds() < 60:
                return self._wyslij({"ok": False, "komunikat": "Sprawdzono przed chwilą – odczekaj minutę."})
            ODSWIEZ_TERAZ.set()
            return self._wyslij({"ok": True, "komunikat": "Sprawdzam…"})
        if self.path == "/api/aktualizuj":
            if not (W_TLE and AKTUALIZACJA_CO_MINUT and (FOLDER / ".git").exists()):
                return self._wyslij({"ok": False, "komunikat": "Samoaktualizacja działa tylko w programie w tle podpiętym pod GitHuba."})
            SPRAWDZ_AKTUALIZACJE.set()
            return self._wyslij({"ok": True, "komunikat": "Sprawdzam GitHuba… jeśli jest nowa wersja, program zrestartuje się za chwilę."})
        if self.path == "/api/powiadomienia":
            try:
                dlugosc = min(int(self.headers.get("Content-Length") or 0), 100_000)
                dane = json.loads(self.rfile.read(dlugosc) or b"{}")
                if dane.get("wznow"):
                    stan_set("pauza_do", "")
                    loguj("Powiadomienia wznowione z panelu.")
                    return self._wyslij({"ok": True})
                f = zapisz_filtr_powiadomien(dane)
                return self._wyslij({"ok": True, "opis": opis_filtra(f)})
            except (ValueError, TypeError) as e:
                return self._wyslij({"ok": False, "komunikat": f"Złe dane: {e}"}, kod=400)
        if self.path == "/api/zakoncz":
            self._wyslij({"ok": True, "komunikat": "Zamykam program."})
            loguj("Program zatrzymany na żądanie.")
            threading.Timer(0.5, lambda: os._exit(0)).start()
            return
        self._wyslij({"blad": "nie ma"}, kod=404)


def main():
    adres = f"http://localhost:{PORT}"
    # W tle (autostart, restart po aktualizacji) poprzednia kopia może jeszcze przez chwilę trzymać
    # port – czekamy do 30 s, zamiast od razu się poddać.
    for proba in range(30 if W_TLE else 1):
        try:
            serwer = ThreadingHTTPServer(("127.0.0.1", PORT), Panel)
            break
        except OSError:
            if W_TLE and proba < 29:
                time.sleep(1)
                continue
            if not W_TLE:
                print(f"Program już działa (np. w tle). Otwieram panel: {adres}")
                webbrowser.open(adres)
            return

    global WERSJA_PROGRAMU
    WERSJA_PROGRAMU = wersja_programu()
    otworz_baze()
    loguj(f"Start programu{' (w tle)' if W_TLE else ''}, wersja {WERSJA_PROGRAMU}. Panel: {adres}")
    threading.Thread(target=monitor, daemon=True).start()
    threading.Thread(target=bot, daemon=True).start()
    if W_TLE and AKTUALIZACJA_CO_MINUT:
        threading.Thread(target=aktualizator, daemon=True).start()
    if W_TLE:
        threading.Thread(target=powiadom_o_starcie, daemon=True).start()
    if not W_TLE:
        print("Zamknij to okno, żeby zatrzymać program.\n")
        if OTWORZ_PRZEGLADARKE:
            webbrowser.open(adres)
    try:
        serwer.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
