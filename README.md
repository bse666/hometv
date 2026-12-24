<p align="center"><img src="src/hometv/static/icon.svg" alt="HomeTV" width="128"></p>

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
- HDR sources are shrunk to the output size *before* tone mapping, which makes 4K HDR several times cheaper to convert.
- Videos can also be passed through without re-encoding, see [Transcoding or passthrough](#transcoding-or-passthrough). By default anything taller than 1080p (4K) is passed through.

## Web page

### Playlist address

The playlist and the guide contain full links (`http://<address>/stream/1.ts`), so they must use an address your players can reach, never `localhost`. HomeTV takes, in this order: `HOMETV_BASE_URL`, the address saved under **Address for players** on the web page, the address a reverse proxy passes on (`X-Forwarded-Host`/`-Proto`/`-Prefix`), and otherwise the address you opened the page with. If that is `localhost`, the page shows a warning: enter the NAS address there once (e.g. `http://192.168.1.10:8410`) and players pick it up with the next playlist refresh.

`http://<host>:8410` shows every channel with what is on now and next, the player URLs, library statistics, which encoder is in use, which channels are being watched, and the most recent log lines ("Problems only" filters warnings and errors). **TV guide** (`/guide`) shows all channels on a time line with what runs now and next; click a program for its description and poster. **Edit channels** opens an editor for `channels.yaml` with a live preview of which videos each channel gets; saving applies the channels immediately. The editor lists the channels on the left in their logo colours (a swipeable strip on phones) and shows one channel at a time, split into collapsible sections; the settings for all channels (transcoding, breaks, retro effects) sit at the top of the list. There is no login, so only expose the port inside your home network.

### Open in VLC

The cone icon next to a channel (channel list, TV guide, request page) opens it in VLC; the one next to the playlist address opens all channels. What happens depends on the device:

| Device | Link |
|---|---|
| Android | opens the VLC app directly (`intent://`); if VLC is missing, Chrome offers it in the Play Store |
| iPhone, iPad | opens the VLC app directly (`vlc-x-callback://`), after the browser asks once |
| Windows, macOS, Linux | downloads a small `.m3u` file. If it opens in another program, set VLC as the default for `.m3u` files |

In the TV guide, clicking the program that is on now (highlighted) also opens its channel in VLC and shows its details below; other programs only show their details. On the start page the current title (▶) opens the channel too.

The links use the [playlist address](#playlist-address), so phones need that to be the server's real address, not `localhost`.

### QR code for phones

**Show QR code for your phone** on the start page, TV guide and request page unfolds a code that opens that page on a phone or tablet in the same network. It also uses the [playlist address](#playlist-address); while that is `localhost`, the page asks for the real address instead.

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

## Transcoding or passthrough

Each video is either **transcoded** (re-encoded to the channel's format, the normal case) or **passed through** (`copy`: the original video track is sent as it is, only the audio is converted to AAC stereo). Re-encoding 4K on a CPU is expensive, often too slow for real time even on a fast machine; passing it through costs almost nothing.

| Mode | What happens |
|---|---|
| `auto` (default) | pass through videos taller than `copy_above_height` (default 1080, so 4K and up), transcode the rest |
| `transcode` | always re-encode, optionally with a named profile |
| `copy` | always pass through |

**Passthrough has drawbacks**, which the editor also points out:

- no scaling, no black bars and no colour normalisation: HDR looks pale on SDR TVs, and players may switch resolution or briefly stutter between programs
- no channel overlay and no burnt-in subtitles
- tuning in starts at the nearest keyframe, a few seconds off the schedule
- the player has to decode the source (e.g. HEVC 4K) and the network has to carry its bitrate
- codecs MPEG-TS cannot carry (AV1, VP9, ...) are transcoded anyway, and so is a video whose passthrough fails

Set it in `channels.yaml` (or in the editor), globally and per channel. Rules use the same fields as channel rules, the first match wins, and channel rules are checked before the global ones:

```yaml
transcode:
  default: auto            # auto | transcode | copy
  copy_above_height: 1080
  profile: hd              # profile for transcoded videos (optional)
  profiles:                # built in: sd (576p), hd (720p), fullhd (1080p)
    light: {height: 576, preset: superfast, crf: 24, max_bitrate_kbps: 2500}
  rules:
    - when: {min_height: 1440}
      mode: copy
    - when: {video_codec: [mpeg2video], max_height: 576}
      mode: transcode
      profile: light

channels:
  - number: 5
    name: Cinema 4K
    include: [{min_height: 2000}]
    transcode: {default: copy}
  - number: 6
    name: Kids
    include: [{genre: Animation}]
    transcode:
      rules:
        - when: {hdr: true}
          mode: transcode    # tone mapped, with overlay and subtitles
```

Profile keys: `height`, `preset` (x264 speed), `crf` (quality), `max_bitrate_kbps`, `fps`; anything left out comes from the global settings. The editor preview shows per channel how many videos are transcoded and passed through, and the status page shows what each running channel is doing right now. Without a `transcode` section, `HOMETV_TRANSCODE` and `HOMETV_AUTO_COPY_ABOVE_HEIGHT` set the default.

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

If your library was organised with Kodi, Jellyfin, Emby, tinyMediaManager, Sonarr or Radarr, HomeTV also reads their `.nfo` files: `<video>.nfo` or `movie.nfo` (title, plot, year, genres, age rating, rating, season/episode) and `tvshow.nfo` in a series folder (series name, genres, age rating, plot). Posters come from `<video>-poster.jpg`, `<video>-thumb.jpg`, `poster.jpg`, `folder.jpg` or `cover.jpg`, or from a poster URL in the NFO. NFO values win over what the file name suggests. All of it shows up in the program guide, and genres can be used in channel rules (`genre: Comedy`).

New and changed NFO files, artwork and subtitle files are picked up on the next scan (hourly, or "Scan library now" on the web page), also for videos that are already in the library. Only these small files are read again, not the videos. "Read all .nfo files again" (or `hometv scan --metadata`) does that for the whole library. The web page shows how many videos have a genre and an age rating, and warns when NFO files cannot be read because of missing permissions.

#### Age ratings (FSK, MPAA)

`<mpaa>` and `<certification>` are understood in every notation tinyMediaManager writes: `FSK 12`, `Rated PG-13`, `DE: FSK 12`, `Germany: FSK 12`, `DE_FSK12` or `DE:FSK 12 / DE:FSK12 / DE:12 / DE:ab 12`. An episode without its own rating uses the one of its series. There are two ways to use them in channel rules:

```yaml
include:
  - {age_max: 12}                          # FSK 0, 6, 12 and G, PG, PG-13, TV-Y, TV-G, TV-PG ...
  - {certification: [FSK 16, "TV-MA"]}     # exactly these ratings
```

`age_max` and `age_min` compare ratings of different countries by age:

| Age | FSK | MPAA | US TV |
|---|---|---|---|
| 0 | FSK 0 | G | TV-Y, TV-G |
| 6 | FSK 6 | PG | TV-Y7, TV-PG |
| 12 | FSK 12 | PG-13 | |
| 14 | | | TV-14 |
| 16 | FSK 16 | R | |
| 18 | FSK 18 | NC-17 | TV-MA |

Ratings of other countries count with the number they contain (`GB 15` is 15). If a file has several ratings, the first one decides. Videos without an age rating match neither `age_max` nor `age_min`, so nothing unrated slips into a kids' channel. Find them with `has_certification: false`.

The editor lists the ratings in your library from harmless to strictest, FSK and US ratings together. Hover over one (or tap it) to read what it means.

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
| `certification` | age rating from `.nfo` files, e.g. `FSK 12` or `[PG, PG-13]` |
| `age_max`, `age_min` | age rating at most / at least, across FSK, MPAA and others (see [age ratings](#age-ratings-fsk-mpaa)) |
| `has_certification` | `true` / `false`: has an age rating |
| `aspect` | `4:3` or `16:9` as detected |
| `color_standard` | `bt601`, `bt709`, `bt2020` |
| `hdr`, `interlaced` | `true` / `false` |
| `year_from`, `year_to` | year from `.nfo`, else the file name, else the closest folder name (`Star Trek (1966)/Season 1/...`) |
| `min_minutes`, `max_minutes` | running time |
| `video_codec` | e.g. `h264`, `hevc`, `mpeg2video`, `av1` |
| `container` | file type, e.g. `mkv`, `mp4`, `avi` |
| `min_height`, `max_height` | picture height in pixels (2160 = 4K) |
| `min_bitrate_kbps`, `max_bitrate_kbps` | overall bitrate of the file |

Many files have no `.nfo` or other description. These fields only look at folders, file names and the file itself:

| Rule field | Matches |
|---|---|
| `folder` | any folder in the path, including season folders, e.g. `Staffel*` |
| `filename` | the file name with extension, e.g. `*German*.mkv` |
| `path_regex`, `filename_regex` | regular expression, case-insensitive, matches anywhere, e.g. `720p\|1080p` |
| `kind` | `episode` (series or episode number found) or `movie` |
| `season_from`, `season_to`, `episode_from`, `episode_to` | from `S01E02`, `1x02` or `.nfo` |
| `has_nfo` | `true` / `false`: has `.nfo` details (plot, genre, rating or age rating) |
| `min_size_mb`, `max_size_mb` | file size |
| `file_date_from`, `file_date_to` | file date, e.g. `2024-06-01` |
| `newer_than_days`, `older_than_days` | file date relative to today ("recently added") |
| `audio_language`, `subtitle_language` | has a track in this language, e.g. `[ger, deu]` |

A field whose information is missing for a file (no season number, no year anywhere) does not match, so `not:` or `exclude` with such a field keeps those files. Combine them freely:

```yaml
  - number: 12
    name: New arrivals
    order: shuffle
    include: [{newer_than_days: 30}]
  - number: 13
    name: Classic Trek, seasons 1-2
    include: [{folder: "Star Trek (1966)", season_to: 2}]
  - number: 14
    name: German movies without info files
    include: [{kind: movie, has_nfo: false, filename_regex: "german|deutsch"}]

Per channel you can also set `audio_language`, `subtitles`, `osd` (see below) and `transcode` (see [Transcoding or passthrough](#transcoding-or-passthrough)). Orders: `interleave` rotates between series (episode 1 of A, episode 1 of B, episode 2 of A, ...); `sequential` plays the library in order; `shuffle` plays a new random order on every loop.

### Breaks: idents, commercials and fillers

Short clips can run around the programs, like on real TV. Put them in their own folders (e.g. `Idents`, `Ads`, `Fillers`) and pick them with rules:

```yaml
breaks:                          # default for every channel
  ident: [{category: Idents}]    # one random ident before each program
  commercials: [{category: Ads}] # random clips after each program ...
  commercials_count: 2           # ... this many
  fill_to_minutes: 30            # 0 (off), 15, 30 or 60: programs start on the grid
  fillers: [{category: Fillers}] # pads the gap up to the next start; empty = commercials

channels:
  - number: 7
    name: Movies
    include: [{category: Movies}]
    breaks: off                  # no breaks here
  - number: 8
    name: Retro
    include: [{tag: 80s}]
    breaks:                      # own settings instead of the defaults
      commercials: [{path: "Ads/80s/*"}]
      commercials_count: 3
```

With `fill_to_minutes`, every program plus its breaks fills whole 15/30/60-minute slots: programs start at :00 and :30 and the last filler is cut where needed. Break clips never show up as programs on a channel that uses them, and the guide shows each break as part of the program around it. The channel overlay only appears for programs, not for clips.

### Retro effects: static, test card, station logo

```yaml
effects:                         # default for every channel
  tune_in_noise: 1.5             # seconds of static ("snow" and hiss) when tuning in; 0 = off
  logo: true                     # station logo: the channel name in the top-right corner
  off_air: ["02:00-06:00"]       # daily off-air times: test card instead of programs
  test_card: smpte               # smpte, pal, testsrc or an image, e.g. /data/testcard.png

channels:
  - number: 1
    name: Das Erste Retro
    include: [{category: Serien}]
    effects:                     # laid over the defaults key by key
      logo: {text: "ER", position: top-left, opacity: 0.5}   # or {image: /data/logos/er.png}
  - number: 2
    name: Kids
    include: [{category: Kids}]
    effects: off                 # no effects here
```

* **Static** plays when an encoder starts, i.e. when the first viewer tunes in; the program then joins live. A second viewer of a channel that is already running gets no static, because all viewers of a channel share one stream.
* **Off air** shows the test card with the channel number and name, the current time and a quiet 1 kHz tone. Off-air times win over time blocks and show up as "Off air" in the guide and EPG; no breaks are added around them.
* **Logo** (text or a PNG with transparency) appears during programs, not during idents or commercials. Positions: `top-right`, `top-left`, `bottom-right`, `bottom-left`; `opacity` 0.1-1. Like the channel overlay it needs re-encoding, so videos that are passed through show no logo.

The editor has a "Retro effects" entry for all channels and a section per channel.

### Teletext info channel

A channel with `type: teletext` needs no videos. It shows teletext-style pages that flip by themselves: what runs now and next on every channel, the lineup at 20:15 (tonight, or tomorrow once 20:15 has passed), and the date and time in the header.

```yaml
channels:
  - number: 100
    name: HomeTV Text
    type: teletext
    page_seconds: 12      # how long each page stays (default 12)
    show: [1, 2, 3]       # which channels to list (default: all)
```

In the editor, pick "Teletext: info pages" as the channel type or add the "HomeTV Text" template. The pages follow `HOMETV_LANGUAGE` and the container's time zone (`TZ`). The guide and EPG show the channel as one long program.

### Templates

The editor can add a channel from a template ("Saturday Morning Cartoons", "Sitcom Marathon", "80s Movies", "Late Night" with horror from 23:00, "Retro TV" up to 1999 with breaks, "Documentaries", "Family" with kids' shows during the day, "HomeTV Text" teletext pages) and fill a breaks section from a break template (`ident_only`, `classic`, `commercial_block`, `half_hour_grid`). In YAML, refer to them by name; anything set on the channel wins:

```yaml
templates:                       # your own, next to the built-in ones
  cinema: {order: shuffle, no_repeat_hours: 72, include: [{category: Movies}], breaks: trailers}
break_templates:
  trailers: {commercials: [{category: Trailers}], commercials_count: 3}

channels:
  - number: 10
    template: sitcom_marathon
    name: Sitcoms
  - number: 11
    template: cinema
    name: Cinema
```

Built-in templates look for typical folder names in English and German (`Movies`/`Filme`, `Series`/`Serien`, `Ads`/`Werbung`, `Idents`/`Senderkennung`, `Fillers`/`Füller`) and for genres from `.nfo` files.

### Requests ("Wunschsendung")

A channel with `requests: true` (or the template `request_tv`) is a request channel. On the **Requests** page (`/requests`) you search the library (forgiving: any word order, case, accents and small typos don't matter; title, series, episode codes like `s1e3`, genre, year and file path are searched, best matches first), pick a video and order it for a time or right now. The ordered video takes over that slot, and the channel's regular program keeps running underneath and continues afterwards. If the chosen time is taken, the page shows the next free time (after the orders in the way, on a full minute, where the whole video fits) with a one-click "Schedule at HH:MM instead" button. Orders are kept in the database across restarts. Someone already watching the channel switches to an order that starts "now" within a second. The guide and XMLTV show the ordered videos.

API: `GET/POST /api/requests` (`{"channel": 9, "media_id": 123, "start": <unix time>}`; a taken slot answers 409 with `detail` and `suggested_start`), `DELETE /api/requests/{id}`, `GET /api/library/search?q=`.

### Repeats and weighting

```yaml
  - number: 6
    name: Sitcoms
    order: shuffle
    no_repeat_hours: 24      # the same episode not again within a day
    max_in_a_row: 2          # at most two episodes of one series back to back
    include: [{genre: Sitcom}]
    weights:                 # first matching line counts, 1-10
      - when: {series: "The Simpsons"}
        weight: 3            # comes up three times per loop
      - when: {year_to: 1979}
        weight: 2
```

`weights` work with every order: with `interleave` a heavier series gets extra turns in the rotation, with `sequential` the heavier videos are played again after the full pass, and with `shuffle` they are mixed in. `no_repeat_hours` and `max_in_a_row` apply to `shuffle` (the other orders already spread things out). They are best effort: a channel with only a few hours of videos has to repeat sooner. Both can also go under `defaults:` for all channels.

### No duplicate videos

The same video should not run on two channels at once, or one right after the other. Every channel in `shuffle` order therefore plans around the other channels and keeps the same video at least `no_repeat_across_hours` (default 3) away from where it airs elsewhere. Channels in `interleave` or `sequential` order keep their episode order; the shuffled channels bend around them, lower channel numbers first. Only the order within a loop changes, so the schedule stays fixed by the clock and the guide stays right. Like the other repeat rules this is best effort: a small channel that shares all its videos with another may still meet it now and then.

HomeTV also finds **copies of the same video under different paths**, without any `.nfo` files:

- identical files (same size and same bytes at the start, middle and end; computed once per file during the scan),
- the same episode (series, season and episode number from folders and file names like `S01E02` or `1x02`) or the same film (title and year from the file name, e.g. `Alien (1979).mkv`), when the running times differ by at most 3 % (at least 90 s). A director's cut with a different length stays separate.

A channel plays only the best copy (tallest picture, then highest bitrate). Copies count as the same video for the rule above. The start page shows how many copies were found, with a link to the list (`GET /api/library/duplicates`).

```yaml
defaults:
  no_repeat_across_hours: 4    # for all channels
channels:
  - number: 9
    name: Everything
    order: shuffle
    no_repeat_across_hours: 0  # this channel may overlap with the others
    duplicates: keep           # and plays every copy
    include: [{}]
```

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
| `HOMETV_BASE_URL` | *(automatic)* | address players use in the playlist and guide, e.g. `http://192.168.1.10:8410` (see below) |
| `HOMETV_ALLOWED_HOSTS` | *(LAN names)* | extra host names the web page answers to, comma-separated, e.g. `tv.example.com,*.example.org`; `*` = any (see [Security](#security)) |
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
| `HOMETV_TRANSCODE` | `auto` | default for the video track: `auto`, `transcode` or `copy` (passthrough) |
| `HOMETV_AUTO_COPY_ABOVE_HEIGHT` | `1080` | `auto` passes through videos taller than this |

CPU use: each channel that someone is watching needs one encoder. At the defaults (720p, `veryfast`) a current 4-core CPU handles several channels at once. On a weak CPU, try `HOMETV_X264_PRESET=ultrafast` or `HOMETV_OUTPUT_HEIGHT=576`. 4K sources are passed through by default because re-encoding them is by far the most expensive part.

## Security

HomeTV has no login: everyone on your home network can watch and change channels. It does refuse what a web page from *elsewhere* could try through the browser of someone at home:

- **Unknown host names** (DNS rebinding) get `421`. Allowed are IP addresses, single names (`nas`, `truenas`), local names (`*.local`, `*.lan`, `*.home.arpa`, `*.fritz.box`, ...), the host of `HOMETV_BASE_URL` and of the address saved on the page. Behind a reverse proxy with a real domain, add it to `HOMETV_ALLOWED_HOSTS`.
- **Changes from other sites** (POST/PUT/DELETE with a foreign `Origin`, or `Sec-Fetch-Site: cross-site`) get `403`. Players, `curl` and scripts are not affected.
- Request bodies are limited to 2 MB, YAML that expands to a huge structure is refused, rule regexes run with a time limit, posters are only served from the media folders, and pages may not be framed by other sites.

Do not expose HomeTV directly to the internet; put it behind a VPN or a reverse proxy with a login if you need it on the road. Report security problems as described in [docs/SECURITY.md](docs/SECURITY.md).

## HTTP endpoints

| Path | |
|---|---|
| `/` | status page |
| `/playlist.m3u` | channel list for IPTV players (`?download=true` saves it as a file) |
| `/guide`, `/api/guide` | TV guide as a web page / JSON (`offset`, `hours`) |
| `/epg.xml` | XMLTV program guide |
| `/stream/<number>.ts` | live channel stream (MPEG-TS) |
| `/stream/<number>.m3u` | channel list with only this channel, to open it in a player |
| `/logo/<number>.svg` | generated channel logo |
| `/poster/<media id>` | local artwork of a video |
| `/api/channels`, `/api/channels/<n>/schedule?hours=6` | channels and schedule as JSON |
| `/api/library`, `/api/library/stats`, `POST /api/library/scan` | library (`scan?metadata=true` reads all `.nfo` files again) |
| `/api/library/values` | genres, age ratings, codecs, ... found in the library |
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

## Security updates

Dependencies and the image are checked and updated weekly; see [docs/SECURITY.md](docs/SECURITY.md).

## Roadmap

See [docs/ROADMAP.md](docs/ROADMAP.md).
