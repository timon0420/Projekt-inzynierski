# Aplikacja webowa

Strona internetowa projektu. Pełni dwie funkcje: prezentuje projekt (opis, moduły, instrukcja, pliki do pobrania) oraz pozwala użyć smartfona jako kamery systemu — przesyła obraz z kamery telefonu przez serwer do aplikacji desktopowej.

[← Dokumentacja całego projektu](../README.md)

## Główne zadania

- strona główna z opisem projektu, modułów i instrukcją uruchomienia,
- linki do pobrania aplikacji sterującej i wizualizacji manipulatora,
- utworzenie sesji i wyświetlenie kodu, który użytkownik wpisuje w pozostałych modułach,
- przechwytywanie obrazu z kamery urządzenia i wysyłanie go w postaci klatek JPEG,
- prezentacja stanu sesji: czy aplikacja desktopowa i Unity są połączone oraz jakie źródło obrazu wybrano.

## Technologie

| Technologia | Zastosowanie |
|---|---|
| [React 19](https://react.dev/) | interfejs użytkownika |
| [React Router 7](https://reactrouter.com/) | podstrony `/` i `/camera` |
| [Vite 8](https://vite.dev/) | serwer deweloperski i budowanie aplikacji |
| WebSocket API, MediaDevices API (`getUserMedia`), Canvas API | komunikacja, dostęp do kamery, kodowanie JPEG |
| Docker + [nginx](https://nginx.org/) | serwowanie zbudowanej aplikacji |

## Struktura

```text
web-cam/
├── frontend/
│   ├── src/
│   │   ├── App.jsx            routing: / → Home, /camera → Camera
│   │   ├── pages/Home.jsx     strona główna z opisem projektu
│   │   ├── pages/Camera.jsx   transmisja wideo z kamery telefonu
│   │   └── styles/            global.css (paleta, przyciski), home.css, camera.css
│   ├── index.html
│   └── package.json
├── Dockerfile                 budowanie (Node 22) + serwowanie (nginx 1.27)
└── nginx.conf.template        konfiguracja nginx: SPA, cache, nagłówki bezpieczeństwa
```

## Jak działa

### Strona główna (`/`)

Zawiera nagłówek z tematem pracy, cztery kafelki (transmisja wideo, pobranie aplikacji sterującej, pobranie wizualizacji, przewinięcie do opisu) oraz sekcję z opisem projektu, modułów i krokami uruchomienia. Adresy plików do pobrania ustawia się przy budowaniu:

```jsx
// src/pages/Home.jsx
const RELEASES_URL = 'https://github.com/timon0420/Projekt-inzynierski/releases/latest'
const DESKTOP_APP_URL = import.meta.env.VITE_DESKTOP_APP_URL || RELEASES_URL
const VISUALIZATION_URL = import.meta.env.VITE_VISUALIZATION_URL || RELEASES_URL
```

### Transmisja wideo (`/camera`)

1. **Sesja** — po wejściu na stronę tworzona jest sesja (`POST /api/sessions`). Dane sesji zapisywane są w `sessionStorage`, więc odświeżenie strony nie tworzy nowego kodu. Przy chwilowej niedostępności serwera (kody 502–504, np. „usypianie” darmowego hostingu) żądanie jest ponawiane do 4 razy.
2. **Połączenia** — hook `useChannel` utrzymuje dwa połączenia WebSocket: `video` (wysyłka klatek) i `angles` (odbiór stanu sesji). Po zerwaniu łączy się ponownie z rosnącym odstępem; po 3 nieudanych próbach uznaje sesję za utraconą i tworzy nową.
3. **Stan sesji** — wiadomości `status` informują, czy aplikacja desktopowa (`python`) i Unity są połączone oraz jakie źródło obrazu wybrano. Przycisk *Uruchom kamerę* jest aktywny dopiero, gdy aplikacja desktopowa wybrała kamerę webową.
4. **Kamera** — `getUserMedia` uruchamia tylną kamerę (`facingMode: 'environment'`) w rozdzielczości 640×480.
5. **Wysyłka klatek** — co 110 ms klatka jest rysowana na ukrytym elemencie `canvas`, kodowana do JPEG (jakość 0,7) i wysyłana binarnie.

```jsx
// src/pages/Camera.jsx — wysyłanie klatek
const interval = setInterval(() => {
    const socket = videoSocketRef.current
    ...
    // Sieć nie nadąża: pomijamy klatkę zamiast kolejkować opóźnienie.
    if (socket.bufferedAmount > MAX_BUFFERED_BYTES) return

    encodingRef.current = true
    canvas.getContext('2d').drawImage(video, 0, 0, 640, 480)
    canvas.toBlob((blob) => {
        try {
            if (blob && blob.size <= MAX_FRAME_BYTES && socket.readyState === WebSocket.OPEN) socket.send(blob)
        } finally {
            encodingRef.current = false
        }
    }, 'image/jpeg', 0.7)
}, FRAME_INTERVAL_MS)
```

Kontrola `bufferedAmount` (maks. 256 KB w buforze) oraz flaga `encodingRef` sprawiają, że przy słabym łączu klatki są pomijane, a nie kolejkowane — obraz w aplikacji desktopowej pozostaje aktualny.

Odbiór stanu sesji:

```jsx
// src/pages/Camera.jsx
const handleAnglesMessage = useCallback((event) => {
    if (typeof event.data !== 'string') return
    const message = JSON.parse(event.data)
    if (message.type === 'status') {
        setPeers({ python: Boolean(message.python), unity: Boolean(message.unity) })
        setSource(message.source || '')
    }
}, [])
```

Gdy aplikacja desktopowa przełączy się na kamerę lokalną lub połączenie zostanie przerwane, kamera telefonu jest automatycznie wyłączana.

## Współpraca z innymi modułami

- **Serwer WebSocket** — tworzenie sesji (`POST /api/sessions`), wysyłka klatek (`/ws/video/browser`), odbiór stanu sesji (`/ws/angles/browser`).
- **Aplikacja desktopowa** — odbiera wysyłane klatki i analizuje je; użytkownik wpisuje w niej kod wyświetlony na stronie.
- **Unity** — korzysta z tego samego kodu sesji; strona pokazuje, czy model jest połączony.

## Uruchomienie

Tryb deweloperski:

```bash
cd web-cam/frontend
npm install
npm run dev
```

Kamera w przeglądarce wymaga bezpiecznego połączenia — na telefonie stronę trzeba otworzyć przez HTTPS (lub `localhost`).

Budowanie i uruchomienie w Dockerze:

```bash
cd web-cam
docker build -t web-cam --build-arg VITE_API_BASE_URL=https://test-ws-7v80.onrender.com .
docker run -p 10000:10000 web-cam
```

Zmienne (ustawiane podczas budowania):

| Zmienna | Opis |
|---|---|
| `VITE_API_BASE_URL` | adres serwera WebSocket (domyślnie `https://test-ws-7v80.onrender.com`) |
| `VITE_DESKTOP_APP_URL` | link do pobrania aplikacji sterującej |
| `VITE_VISUALIZATION_URL` | link do pobrania wizualizacji manipulatora |

Kontener nginx nasłuchuje na porcie z `PORT` (domyślnie `10000`), udostępnia `/healthz`, przekierowuje nieznane ścieżki do `index.html` (routing po stronie przeglądarki) i ustawia długie cache dla plików z `/assets/`.
