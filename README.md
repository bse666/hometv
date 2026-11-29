# HomeTV

Selbstgebauter Dienst, der aus lokalen Videos, Filmen und Serien thematische TV-Kanäle erzeugt und sie als IPTV-Stream im Heimnetz bereitstellt. Die Kanäle laufen „virtuell“ weiter: Wer einschaltet, landet dort, wo das Programm laut Uhrzeit gerade ist.

Läuft primär als Docker-Container (auch als TrueNAS-App), aber ebenso direkt mit Python auf Linux, macOS und Windows.

## Stand

| Schritt | Inhalt | Status |
|---|---|---|
| 1 | Grundgerüst, Docker, Mediathek-Scan | ✅ |
| 2 | Kanäle (4:3 / 16:9 getrennt) und deterministischer Sendeplan | geplant |
| 3 | IPTV-Ausgabe (M3U + XMLTV-EPG), ffmpeg-Stream mit einheitlichem Farbraum | geplant |
| 4 | Extras: Hardware-Transcoding, Senderlogo, Weboberfläche | später |

## Mediathek

Der Dienst durchsucht die Medienordner, liest mit `ffprobe` Dauer, Auflösung, Seitenverhältnis und Farbraum aus und speichert alles in SQLite (`/data/hometv.sqlite3`). Neue und geänderte Dateien werden beim nächsten Scan erkannt, gelöschte entfernt. Ein leerer oder nicht eingehängter Ordner löscht nichts aus der Mediathek.

- **Seitenverhältnis:** aus dem *Anzeige*-Seitenverhältnis, also werden anamorphe DVD-Rips richtig erkannt. Unter 1,55 gilt als `4:3`, sonst `16:9` (inklusive Kinoformate).
- **Farbraum:** `bt601` (SD), `bt709` (HD) oder `bt2020`, plus HDR-Erkennung (HDR10/PQ, HLG). Fehlen die Angaben in der Datei, wird wie bei Playern üblich nach Auflösung geraten.
- **Themen:** aus der Ordnerstruktur. Der erste Ordner ist die *Kategorie*, alle weiteren werden *Tags*. Serien, Staffeln und Folgen werden aus Namen wie `S01E02` oder `1x02` erkannt.

Empfohlene Ablage:

```
media/
├── Serien/
│   └── Star Trek/Staffel 1/Star Trek - S01E01 - Titel.mkv
├── Filme/
│   └── Science-Fiction/Alien (1979).mkv
└── Cartoons/
    └── ...
```

## Start mit Docker Compose

```bash
cp .env.example .env     # MEDIA_PATH, PUID/PGID anpassen
docker compose up -d
```

Danach erreichbar unter `http://<host>:8410`, API-Dokumentation unter `/docs`.

Das Image wird per GitHub Actions als `ghcr.io/bse666/hometv` gebaut (amd64 und arm64). Bis zum ersten Build auf `main` kann es mit `docker compose up -d --build` lokal gebaut werden.

## TrueNAS SCALE

Ab TrueNAS SCALE 24.10 („Electric Eel“): *Apps → Discover Apps → Install via YAML* und den Inhalt von [`truenas/docker-compose.yaml`](truenas/docker-compose.yaml) einfügen. Die beiden Pfade unter `volumes` auf deine Datasets anpassen. Der Container läuft als TrueNAS-Benutzer `apps` (568:568), der Lesezugriff auf das Medien-Dataset und Schreibzugriff auf das Daten-Dataset braucht.

## Konfiguration

| Variable | Standard | Bedeutung |
|---|---|---|
| `HOMETV_MEDIA_DIRS` | `/media` | Medienordner, mehrere getrennt mit `:` (Windows `;`) |
| `HOMETV_DATA_DIR` | `/data` | Ablage für Datenbank und Zustand |
| `HOMETV_PORT` | `8410` | HTTP-Port |
| `HOMETV_SCAN_INTERVAL_MINUTES` | `60` | Automatischer Scan, `0` = nur beim Start |
| `HOMETV_SCAN_WORKERS` | `4` | Parallele ffprobe-Aufrufe |

## API

| Methode | Pfad | |
|---|---|---|
| GET | `/health` | Lebenszeichen |
| GET | `/api/library/stats` | Anzahl, Stunden, Verteilung nach Format, Kategorie, Farbraum |
| GET | `/api/library?aspect=4:3&category=Serien` | Mediathek-Einträge |
| POST | `/api/library/scan` | Scan sofort starten |

## Ohne Docker

```bash
pip install -e '.[dev]'          # braucht ffmpeg/ffprobe im PATH
hometv --media ~/Videos --data ./data scan
hometv --media ~/Videos --data ./data list
hometv --media ~/Videos --data ./data serve
pytest
```
