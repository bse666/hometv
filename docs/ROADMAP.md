# Roadmap

Ideas that are agreed but not built yet. Roughly in priority order within each section.

## Channels

- **Repeat protection across channels.** Avoid the same video on two channels at the same time or within N hours.
- **Smarter block edges.** Optionally let a running program finish before a time block starts (instead of cutting it), with the block starting late or a filler covering the gap.
- **Pre-transcoding.** Convert expensive sources (4K, HDR, exotic codecs) ahead of time in the background into a cache, so playback needs no live re-encoding and no passthrough compromises.
- **Requests from the player.** Order a video from the IPTV client itself (e.g. a "request" channel that lists choices), not only from the web page.
- **Per-weekday blocks.** Time blocks that only apply on certain days (`days: [sat, sun]`).

## Presentation in the player

- **Channel order, numbers, logos and groups.** Drag-and-drop ordering and renumbering in the web page, custom logo upload per channel (instead of the generated tile), and player groups (`group-title`) managed from the editor.
- **"Up next" card.** A generated still or short clip between programs announcing the next one, as an additional break element.

## Platform

- **NVIDIA hardware encoding** (NVENC), next to the existing VA-API / Quick Sync support.
- **TrueNAS app catalog entry** with an install form, instead of "Install via YAML".
- **HDHomeRun emulation** so Plex and Jellyfin can add HomeTV as a tuner without M3U.
- **Optional login** for the web page and editor.
