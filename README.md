# System sterowania modelem manipulatora robota z wykorzystaniem systemu wizyjnego

Projekt inżynierski — kierunek Informatyka.

System pozwala sterować wirtualnym modelem ramienia robota ruchem dłoni. Kamera (komputera lub smartfona) rejestruje dłoń, aplikacja desktopowa rozpoznaje jej położenie i ułożenie, przelicza je na kąty sześciu przegubów, a model manipulatora w Unity odtwarza ten ruch w czasie rzeczywistym. Moduły komunikują się przez serwer WebSocket, dzięki czemu mogą działać na różnych urządzeniach i w różnych sieciach.

## Spis treści

1. [Moduły](#moduły)
2. [Architektura](#architektura)
3. [Przepływ danych](#przepływ-danych)
4. [Sesja i parowanie modułów](#sesja-i-parowanie-modułów)
5. [Format wiadomości](#format-wiadomości)
6. [Kąty przegubów](#kąty-przegubów)
7. [Technologie](#technologie)
8. [Uruchomienie całego systemu](#uruchomienie-całego-systemu)
9. [Struktura repozytorium](#struktura-repozytorium)

## Moduły

| Moduł | Katalog | Główne zadanie | Dokumentacja |
|---|---|---|---|
| Aplikacja desktopowa (sterująca) | [desktop-app/](desktop-app/) | Akwizycja obrazu, wykrywanie dłoni, obliczanie kątów przegubów | [desktop-app/README.md](desktop-app/README.md) |
| Aplikacja webowa | [web-cam/](web-cam/) | Strona projektu oraz przesyłanie obrazu z kamery smartfona | [web-cam/README.md](web-cam/README.md) |
| Serwer WebSocket | [websocket/](websocket/) | Tworzenie sesji, parowanie modułów i przekazywanie danych między nimi | [websocket/README.md](websocket/README.md) |
| Model manipulatora (Unity) | [Manipulator/Projekt/](Manipulator/Projekt/) | Wizualizacja ramienia robota sterowanego odebranymi kątami | [Manipulator/README.md](Manipulator/README.md) |

## Architektura

```mermaid
flowchart LR
    subgraph Telefon["Smartfon (opcjonalnie)"]
        WEB["Aplikacja webowa<br/>React"]
    end
    subgraph PC["Komputer użytkownika"]
        DESK["Aplikacja desktopowa<br/>Python · MediaPipe"]
        CAM[("Kamera lokalna")]
        UNITY["Model manipulatora<br/>Unity"]
    end
    SRV["Serwer WebSocket<br/>FastAPI"]

    CAM -- "klatki wideo" --> DESK
    WEB -- "klatki JPEG<br/>kanał video" --> SRV
    SRV -- "klatki JPEG" --> DESK
    DESK -- "kąty przegubów<br/>kanał angles" --> SRV
    SRV -- "kąty przegubów" --> UNITY
    SRV -- "status sesji" --> WEB
```

Każdy moduł łączy się wyłącznie z serwerem — moduły nie muszą znać swoich adresów ani znajdować się w tej samej sieci. Serwer nie przechowuje danych trwale: sesje istnieją w pamięci i wygasają automatycznie.

Obraz może pochodzić z dwóch źródeł:

- **kamera lokalna** — kamera podłączona do komputera z aplikacją desktopową (domyślny tryb, najmniejsze opóźnienie),
- **kamera webowa** — kamera smartfona, której obraz aplikacja webowa wysyła przez serwer do aplikacji desktopowej.

Niezależnie od źródła analiza obrazu odbywa się zawsze w aplikacji desktopowej.

## Przepływ danych

1. **Akwizycja obrazu** — klatka z kamery lokalnej (OpenCV) albo klatka JPEG odebrana z aplikacji webowej.
2. **Wykrycie dłoni** — model MediaPipe Hand Landmarker zwraca 21 punktów charakterystycznych dłoni.
3. **Obliczenie kątów** — położenie dłoni w kadrze, jej odległość od kamery, przechył i otwarcie są przeliczane na 6 kątów (0–180°), a następnie wygładzane filtrem One Euro.
4. **Wysyłka** — kąty trafiają do serwera kanałem `angles` (ok. 33 razy na sekundę).
5. **Przekazanie** — serwer waliduje wiadomość i przekazuje ją do modelu Unity tej samej sesji.
6. **Wizualizacja** — Unity płynnie obraca przeguby modelu do odebranych kątów.

Na każdym etapie przekazywana jest wyłącznie **najnowsza** wartość (kolejki o rozmiarze 1 lub czyszczone przed dodaniem nowej wiadomości), dzięki czemu opóźnienie nie narasta, gdy któryś z modułów chwilowo nie nadąża.

## Sesja i parowanie modułów

Moduły jednej instalacji łączy **sesja** identyfikowana kodem w formacie `XXXX-XXXX` (np. `7K4M-P2QX`). Kod tworzy aplikacja webowa albo — przy kamerze lokalnej — aplikacja desktopowa. Pozostałe moduły wpisują ten kod i otrzymują od serwera własny token dostępu.

```mermaid
sequenceDiagram
    participant W as Aplikacja webowa
    participant S as Serwer
    participant D as Aplikacja desktopowa
    participant U as Unity

    W->>S: POST /api/sessions
    S-->>W: code, browserToken
    Note over W: wyświetla kod sesji
    D->>S: POST /api/sessions/pair {code, role: "python"}
    S-->>D: token
    U->>S: POST /api/sessions/pair {code, role: "unity"}
    S-->>U: token
    W->>S: WS /ws/video/browser?token=…
    D->>S: WS /ws/video/python, /ws/angles/python
    U->>S: WS /ws/angles/unity
    D->>S: {"type":"source","source":"remote_camera"}
    S-->>W: {"type":"status", python: true, unity: true, source: …}
    loop co klatkę
        W->>S: JPEG
        S->>D: JPEG
        D->>S: {"type":"angles", angles:[…]}
        S->>U: {"type":"angles", angles:[…]}
    end
```

Zasady sesji (szczegóły w [websocket/README.md](websocket/README.md)):

- kod można wykorzystać do parowania przez 15 minut od utworzenia sesji,
- każda rola (`python`, `unity`) może sparować się z sesją tylko raz — dlatego aplikacja desktopowa zapamiętuje token i pozwala go świadomie zresetować,
- sesja wygasa po 4 godzinach lub po 5 minutach bez żadnego połączonego klienta.

## Format wiadomości

| Kanał | Nadawca → odbiorca | Treść |
|---|---|---|
| `video` | aplikacja webowa → aplikacja desktopowa | binarna klatka JPEG (≤ 200 KB, maks. ~30 kl./s) |
| `angles` | aplikacja desktopowa → Unity | JSON z sześcioma kątami |
| `angles` | aplikacja desktopowa → serwer | JSON z wybranym źródłem obrazu |
| `angles` | serwer → aplikacja webowa | JSON ze stanem sesji |

Przykład wiadomości z kątami:

```json
{"type":"angles","angles":[93.6,107.5,61.5,101.0,90.0,169.9],"timestamp":1760965200.12,"sequence":1542}
```

Przykład wiadomości o stanie sesji, wysyłanej do aplikacji webowej:

```json
{"type":"status","python":true,"pythonVideo":true,"pythonAngles":true,"unity":true,"source":"remote_camera"}
```

## Kąty przegubów

Aplikacja desktopowa wysyła 6 wartości w zakresie 0–180°. Wartość 90° oznacza pozycję startową — położenie dłoni z chwili uruchomienia kamery staje się punktem odniesienia.

| Kąt | Przegub modelu | Ruch manipulatora | Sterujący ruch dłoni |
|---|---|---|---|
| 1 | `Joint1` | obrót ramienia w lewo / prawo | przesunięcie dłoni w poziomie kadru |
| 2 | `Joint2` | ramię | kinematyka odwrotna (patrz niżej) |
| 3 | `Joint3` | łokieć | kinematyka odwrotna |
| 4 | `Joint4` | nadgarstek — utrzymuje chwytak poziomo | wynika z kątów 2 i 3 |
| 5 | `Joint5` | przechył chwytaka (maks. ±30°) | przechył / obrót dłoni |
| 6 | palce chwytaka | otwarcie (180) i zamknięcie (0) chwytaka | otwarcie i zaciśnięcie dłoni |

Kąty 2–4 wyznacza kinematyka odwrotna: ruch dłoni w górę kadru wysuwa ramię do przodu, w dół — cofa je; zbliżenie dłoni do kamery unosi ramię, oddalenie — obniża. Przegub 4 kompensuje obrót przegubów 2 i 3, więc chwytak przez cały czas pozostaje równoległy do podłoża.

## Technologie

| Moduł | Język | Najważniejsze technologie |
|---|---|---|
| Aplikacja desktopowa | Python 3 | PyQt6, OpenCV, MediaPipe Tasks (Hand Landmarker), NumPy, websockets |
| Aplikacja webowa | JavaScript | React 19, React Router 7, Vite 8, WebSocket API, MediaDevices API, Docker + nginx |
| Serwer | Python 3 | FastAPI, Uvicorn, Pydantic 2, asyncio |
| Model manipulatora | C# | Unity 6 (6000.4), Universal Render Pipeline, Input System, uGUI, `System.Net.WebSockets` |

## Uruchomienie całego systemu

Kolejność uruchamiania nie jest istotna — moduły same łączą się ponownie z serwerem. Domyślnie wszystkie moduły korzystają z serwera `https://test-ws-7v80.onrender.com`.

**Wariant A — kamera lokalna**

1. Uruchom aplikację desktopową (`python run.py` w katalogu `desktop-app`), zostaw pole kodu puste, wybierz *Kamera lokalna* i kliknij *Uruchom kamerę lokalną*. W polu pojawi się kod nowej sesji.
2. Uruchom model w Unity, wpisz ten kod w menu głównym i kliknij *Rozpocznij symulację*.

**Wariant B — kamera smartfona**

1. Otwórz na telefonie stronę `/camera` aplikacji webowej — wyświetli się kod sesji.
2. W aplikacji desktopowej wpisz kod, wybierz *Kamera webowa (smartfon)* i uruchom odbiór obrazu.
3. Na telefonie kliknij *Uruchom kamerę*.
4. W Unity wpisz ten sam kod i rozpocznij symulację.

**Serwer lokalny** (zamiast serwera w chmurze) — uruchom `python run.py` w katalogu `websocket` i wskaż jego adres w modułach: zmienna `WEBSOCKET_API_URL` w aplikacji desktopowej, `VITE_API_BASE_URL` w aplikacji webowej oraz pole `serverUrl` komponentu `AnglesReceiver` w Unity.

Testy wydajnościowe serwera opisano w [testy wydajnościowe/README.md](testy%20wydajno%C5%9Bciowe/README.md).

## Struktura repozytorium

```text
.
├── desktop-app/          aplikacja desktopowa (Python, PyQt6, MediaPipe)
│   ├── app/              kod aplikacji
│   ├── hand_landmarker.task   model MediaPipe do wykrywania dłoni
│   └── run.py            punkt wejścia
├── web-cam/              aplikacja webowa
│   ├── frontend/         kod React (Vite)
│   ├── Dockerfile        budowanie obrazu z serwerem nginx
│   └── nginx.conf.template
├── websocket/            serwer sesji i przekazywania danych (FastAPI)
│   ├── app/
│   └── run.py
├── Manipulator/Projekt/  projekt Unity z modelem manipulatora
└── testy wydajnościowe/  testy serwera WebSocket w narzędziu k6
```
