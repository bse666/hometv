# Roadmap

Ideas that are agreed but not built yet. Roughly in priority order within each section.

## Channels

- **Smarter block edges.** Optionally let a running program finish before a time block starts (instead of cutting it), with the block starting late or a filler covering the gap.
- **Pre-transcoding.** Convert expensive sources (4K, HDR, exotic codecs) ahead of time in the background into a cache, so playback needs no live re-encoding and no passthrough compromises. Runs at night (configurable window, e.g. 01:00-06:00) and works first through what the schedules will play next.
- **Requests from the player.** Order a video from the IPTV client itself (e.g. a "request" channel that lists choices), not only from the web page.
- **Seasonal channels.** Channels or blocks that only exist in a date range and come back every year: Christmas (December), Halloween (late October), summer holidays. E.g. `season: {from: "12-01", to: "12-26"}` on a channel or block, with matching templates.
- **Requests from the phone.** A mobile-first request page: search the library, see a preview (poster, plot, length, a short clip), pick a channel and time, done. Builds on the request channel.
- **Per-weekday blocks.** Time blocks that only apply on certain days (`days: [sat, sun]`).

## Presentation in the player

- **Channel order, numbers, logos and groups.** Drag-and-drop ordering and renumbering in the web page, custom logo upload per channel (instead of the generated tile), and player groups (`group-title`) managed from the editor.
- **"Up next" card.** A generated still or short clip between programs announcing the next one, as an additional break element.

- **More players.** "Open in ..." links like the VLC ones for Kodi, Infuse, TiviMate and Jellyfin/Plex, as far as each app offers a way to open a stream or import a playlist.
- **Preferred player.** Pick a player once; the browser remembers it and all icons use it.
- **Copy link button.** Copy a channel's stream address, for players without a link format.
- **Preview in the browser.** Watch a channel in a small player on the web page, without any app.

## Insights

- **Viewer statistics.** Record what is watched when and on which channel (tune-ins, minutes watched, zapping) and show it on a statistics page.
- **Automatic channel suggestions.** From the statistics and the library, propose new channels or changes (e.g. "series X is watched every evening: give it a block at 20:15"), applied with one click in the editor.

## Platform

- **Backup and export.** Download the channel configuration and the database (requests, scan results) as one file from the web page and restore it; optional scheduled backups into the data folder.

- **NVIDIA hardware encoding** (NVENC), next to the existing VA-API / Quick Sync support.
- **TrueNAS app catalog entry** with an install form, instead of "Install via YAML".
- **HDHomeRun emulation** so Plex and Jellyfin can add HomeTV as a tuner without M3U.
- **Optional login** for the web page and editor.
