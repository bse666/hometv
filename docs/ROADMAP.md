# Roadmap

Ideas that are agreed but not built yet. Roughly in priority order within each section.

## Channels

- **Channel templates.** One-click starting points in the editor, e.g. "Saturday morning cartoons", "80s movies", "Sitcom marathon", "Late-night horror", that fill in rules, order and time blocks.
- **Repeat protection and weighting.** Avoid showing the same video again within N hours/days on a channel (and optionally across channels); give some series or genres more air time than others (`weight: 2`); limit how many episodes of one series run back to back.
- **Smarter block edges.** Optionally let a running program finish before a time block starts (instead of cutting it), with the block starting late or a filler covering the gap.
- **Per-weekday blocks.** Time blocks that only apply on certain days (`days: [sat, sun]`).

## Presentation in the player

- **Channel order, numbers, logos and groups.** Drag-and-drop ordering and renumbering in the web page, custom logo upload per channel (instead of the generated tile), and player groups (`group-title`) managed from the editor.
- **Fillers and bumpers between programs.** Short clips ("We'll be right back", channel idents, old commercials from a folder) played between programs or to fill gaps up to the next full or half hour, optionally with an "Up next" card.

## Platform

- **NVIDIA hardware encoding** (NVENC), next to the existing VA-API / Quick Sync support.
- **TrueNAS app catalog entry** with an install form, instead of "Install via YAML".
- **HDHomeRun emulation** so Plex and Jellyfin can add HomeTV as a tuner without M3U.
- **Optional login** for the web page and editor.
