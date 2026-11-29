# HomeTV

HomeTV turns your own videos, movies and series into always-on TV channels and serves them as IPTV in your home network. Channels "keep running" while nobody watches: when you tune in, you land wherever the program is right now, just like broadcast TV. You switch channels in any IPTV player (VLC, Kodi, TiviMate, Jellyfin Live TV, ...).

Runs primarily as a Docker container (including as a TrueNAS SCALE app), and also directly with Python on Linux, macOS and Windows. No GPU needed.

## Quick start (Docker Compose)

```bash
cp .env.example .env     # set MEDIA_PATH, PUID/PGID, HOMETV_LANGUAGE
docker compose up -d
```

Open `http://<host>:8410`. The page lists the channels and what is on, and shows the two URLs your IPTV player needs:

- Playlist: `http://<host>:8410/playlist.m3u`
- Program guide: `http://<host>:8410/epg.xml`

## TrueNAS SCALE

TrueNAS SCALE 24.10 ("Electric Eel") or newer: *Apps → Discover Apps → ⋮ → Install via YAML*, paste [`truenas/docker-compose.yaml`](truenas/docker-compose.yaml) and change the two host paths under `volumes` to your datasets. The container runs as TrueNAS' `apps` user (568:568), which needs read access to the media dataset and write access to the data dataset.

## How it works

1. **Library.** HomeTV scans the media folders with `ffprobe` and stores duration, resolution, display aspect ratio, colour space, HDR, interlacing and audio tracks in SQLite. New, changed and deleted files are picked up on the next scan (hourly by default). A missing or unmounted folder never wipes the library.
2. **Channels.** Rules in `channels.yaml` decide which videos go on which channel. Without that file, HomeTV makes one channel per top-level folder plus an "everything" channel.
3. **Schedule.** Each channel's playlist loops forever from a fixed starting point, so the clock alone decides what plays. No background work happens while nobody watches.
4. **Streaming.** When a player tunes in, ffmpeg starts at the current position and encodes video after video into one continuous MPEG-TS stream with a fixed frame size, frame rate, BT.709 colour and stereo AAC audio. All viewers of a channel share one encoder, which stops a few seconds after the last one leaves.

### Picture and colour

- Videos are never cropped or stretched. 4:3 content on a 16:9 channel gets black bars left and right, and widescreen content on a 4:3 channel gets bars top and bottom. Anamorphic DVD rips are shown at their real aspect ratio.
- Every video is converted to one colour space (BT.709, limited range): SD material (BT.601) is converted, HDR (HDR10/HLG) is tone mapped to SDR, and interlaced material is deinterlaced.
- Aspect ratio and colour are detected for every file, but they are only information. A channel is only limited by format if you write a rule for it.

## Web page

`http://<host>:8410` shows every channel with what is on now and next, the player URLs, library statistics, which encoder is in use, which channels are being watched, and the most recent log lines ("Problems only" filters warnings and errors). **Edit channels** opens an editor for `channels.yaml` with a live preview of which videos each channel gets; saving applies the channels immediately. There is no login, so only expose the port inside your home network.

## Subtitles, audio tracks and on-screen channel info

- **Audio:** the track in the preferred language is used (`HOMETV_AUDIO_LANGUAGES`, by default from `HOMETV_LANGUAGE`), otherwise the file's default track. Channels can override this with `audio_language`.
- **Subtitles** are burned into the picture when a channel (or `HOMETV_SUBTITLE_LANGUAGES`) asks for a language: `subtitles: [ger, deu, de]`. Embedded text and bitmap (PGS/DVD) subtitles work, as do files next to the video such as `Movie.de.srt` or `Movie.ger.forced.srt`. If the audio is already in that language, only *forced* subtitles are shown.
- **On-screen display:** the channel number and name appear for a few seconds when you tune in and when a new program starts (`HOMETV_OSD_SECONDS`, `0` = off, or `osd: false` per channel).

## Hardware encoding (optional)

CPU encoding is the default and needs nothing. If your server has an Intel or AMD GPU (also the graphics built into most Intel CPUs), HomeTV can encode with VA-API or Intel Quick Sync and use far less CPU:

1. Pass the GPU into the container and allow access to it. Find the group of the device with `stat -c %g /dev/dri/renderD128` on the host.
   ```yaml
   devices:
     - /dev/dri:/dev/dri
   group_add:
     - "107"   # the group id from the stat command
   ```
2. Set `HOMETV_HWACCEL=auto` (or `vaapi` / `qsv`).

At start HomeTV test-encodes a few frames. If that fails, it stays on CPU and says so in the log; the status page shows the encoder in use. If the GPU fails during playback, the channel falls back to CPU by itself.

## Media layout

Any layout works. HomeTV reads a few things from paths:

```
media/
├── Series/
│   └── Star Trek/Season 1/Star Trek - S01E01 - The Man Trap.mkv
├── Movies/
│   └── Sci-Fi/Alien (1979).mkv
└── Cartoons/
    └── ...
```

- The first folder is the *category*, every folder is a *tag*.
- Episodes are recognised from `S01E02` or `1x02`; the series name comes from the nearest folder (season folders such as `Season 1` or `Staffel 1` are skipped).
- A year in the file name (`Alien (1979)`) becomes the year.

### NFO files and artwork

If your library was organised with Kodi, Jellyfin, Emby, tinyMediaManager, Sonarr or Radarr, HomeTV also reads their `.nfo` files: `<video>.nfo` or `movie.nfo` (title, plot, year, genres, rating, season/episode) and `tvshow.nfo` in a series folder (series name, genres, plot). Posters come from `<video>-poster.jpg`, `<video>-thumb.jpg`, `poster.jpg`, `folder.jpg` or `cover.jpg`, or from a poster URL in the NFO. NFO values win over what the file name suggests. All of it shows up in the program guide, and genres can be used in channel rules (`genre: Comedy`). Changed NFO or artwork files are picked up on the next scan.

## Channels

On first start HomeTV writes `channels.example.yaml` into the data folder. Copy it to `channels.yaml` in the same folder and edit it. Changes are picked up within seconds, no restart needed.

```yaml
defaults:
  format: auto        # "16:9", "4:3" or "auto" (majority of the content)
  order: interleave   # interleave | sequential | shuffle

channels:
  - number: 1
    name: Series
    include:
      - category: Series

  - number: 2
    name: Movies
    order: shuffle
    include:
      - category: Movies
    exclude:
      - max_minutes: 60

  - number: 3
    name: Saturday Morning Cartoons
    format: "4:3"
    include:
      - tag: [Cartoons, Animation]
      - series: "The Smurfs*"
```

A video is on a channel when it matches **any** include rule and **no** exclude rule. Inside one rule, all fields must match. Text fields accept wildcards (`*`, `?`), ignore case and may be lists. Rules can be nested with `all:` (and), `any:` (or) and `not:`:

```yaml
include:
  - all:
      - category: Series
      - not: {genre: [Kids, Animation]}
      - any:
          - {year_to: 1999}
          - {rating_min: 8}
```

| Rule field | Matches |
|---|---|
| `category` | first folder below the media folder |
| `tag` | any folder in the path |
| `series`, `title` | series name, title |
| `path` | path below the media folder, e.g. `Movies/Sci-Fi/*` |
| `genre` | genre from `.nfo` files |
| `tag` | also `<tag>` entries from `.nfo` files |
| `rating_min`, `rating_max` | rating from `.nfo` files (0–10) |
| `aspect` | `4:3` or `16:9` as detected |
| `color_standard` | `bt601`, `bt709`, `bt2020` |
| `hdr`, `interlaced` | `true` / `false` |
| `year_from`, `year_to` | year from the file name |
| `min_minutes`, `max_minutes` | running time |

Per channel you can also set `audio_language`, `subtitles` and `osd` (see below). Orders: `interleave` rotates between series (episode 1 of A, episode 1 of B, episode 2 of A, ...); `sequential` plays the library in order; `shuffle` plays a new random order on every loop.

### Tuning in

`resume` decides what you see when you switch to a channel that nobody was watching:

- `continuous` (default): wherever the program is right now, like live TV
- `program_start`: the current program from its beginning; the channel then runs a little behind its guide until you switch away
- `random`: a random point in the channel's loop

### Time blocks

Channels can have daily time windows with their own program. Outside all blocks the channel's regular content plays. Each block (and the regular content) only "runs" while it is on air, so tomorrow's morning block continues where today's stopped. Programs are cut when a block starts or ends, like a broadcaster switching on the hour. Times use the container's time zone (`TZ`); blocks may cross midnight.

```yaml
  - number: 4
    name: Family
    include: [{category: Series}]
    blocks:
      - name: Cartoons
        start: "06:00"
        end: "09:00"
        include: [{tag: Cartoons}]
      - name: Movie night
        start: "20:15"
        end: "22:30"
        order: shuffle
        include: [{category: Movies, rating_min: 7}]
```

The **Edit channels** page offers all of this as a form (rule groups with AND/OR/NOT, time blocks, order, tune-in behaviour, languages), with a YAML tab for everything else.

## Languages

The web page, generated channel names and program guide come in English (`en`) and German (`de`). Set `HOMETV_LANGUAGE=de`. The language also picks the preferred audio track (German: `ger`/`deu`/`de`), which you can override with `HOMETV_AUDIO_LANGUAGES`.

To add a language, copy [`src/hometv/locales/en.json`](src/hometv/locales/en.json) to e.g. `fr.json`, translate the values and set `HOMETV_LANGUAGE=fr`. Missing keys fall back to English.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `HOMETV_MEDIA_DIRS` | `/media` | media folders, several separated by `:` (Windows: `;`) |
| `HOMETV_DATA_DIR` | `/data` | database, `channels.yaml` |
| `HOMETV_PORT` | `8410` | HTTP port |
| `HOMETV_LANGUAGE` | `en` | `en`, `de`, or any added locale |
| `HOMETV_BASE_URL` | *(from request)* | public address used in the playlist, e.g. `http://nas.local:8410` |
| `HOMETV_SCAN_INTERVAL_MINUTES` | `60` | automatic rescans, `0` = only at start |
| `HOMETV_SCAN_WORKERS` | `4` | parallel ffprobe calls |
| `HOMETV_EPG_HOURS` | `48` | how far the program guide looks ahead |
| `HOMETV_OUTPUT_HEIGHT` | `720` | output height; width follows the channel format (720 → 1280×720 or 960×720) |
| `HOMETV_OUTPUT_FPS` | `25` | output frame rate |
| `HOMETV_X264_PRESET` | `veryfast` | encoder speed vs. quality (`ultrafast` … `medium`) |
| `HOMETV_X264_CRF` | `23` | quality, lower is better |
| `HOMETV_MAX_BITRATE_KBPS` | `4000` | video bitrate cap |
| `HOMETV_AUDIO_BITRATE_KBPS` | `160` | AAC bitrate |
| `HOMETV_AUDIO_LANGUAGES` | *(from language)* | preferred audio tracks, e.g. `ger,deu,eng` |
| `HOMETV_ENCODER_THREADS` | `0` | ffmpeg threads per channel, `0` = automatic |
| `HOMETV_SUBTITLE_LANGUAGES` | *(off)* | burn in subtitles in these languages, e.g. `ger,deu,de` |
| `HOMETV_OSD_SECONDS` | `5` | channel number/name overlay, `0` = off |
| `HOMETV_HWACCEL` | `none` | `none` (CPU), `auto`, `vaapi`, `qsv` |
| `HOMETV_HW_DEVICE` | `/dev/dri/renderD128` | GPU device for hardware encoding |

CPU use: each channel that someone is watching needs one encoder. At the defaults (720p, `veryfast`) a current 4-core CPU handles several channels at once. On a weak CPU, try `HOMETV_X264_PRESET=ultrafast` or `HOMETV_OUTPUT_HEIGHT=576`.

## HTTP endpoints

| Path | |
|---|---|
| `/` | status page |
| `/playlist.m3u` | channel list for IPTV players |
| `/epg.xml` | XMLTV program guide |
| `/stream/<number>.ts` | live channel stream (MPEG-TS) |
| `/logo/<number>.svg` | generated channel logo |
| `/poster/<media id>` | local artwork of a video |
| `/api/channels`, `/api/channels/<n>/schedule?hours=6` | channels and schedule as JSON |
| `/api/library`, `/api/library/stats`, `POST /api/library/scan` | library |
| `/channels/edit`, `GET/PUT /api/channels/config`, `POST /api/channels/preview` | channel editor |
| `/api/status`, `/api/logs?level=WARNING` | encoder, active channels, recent log lines |
| `/docs` | interactive API documentation |

## Without Docker

Needs Python 3.11+ and ffmpeg/ffprobe in `PATH`.

```bash
pip install -e '.[dev]'
hometv --media ~/Videos --data ./data scan
hometv --media ~/Videos --data ./data list
hometv --media ~/Videos --data ./data serve
pytest
```

## Roadmap

See [docs/ROADMAP.md](docs/ROADMAP.md).
