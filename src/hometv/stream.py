"""Turn a channel's schedule into one continuous MPEG-TS stream.

For every scheduled video one ffmpeg process encodes it, from the
current position, into the channel's fixed output format: same frame
size, frame rate, colour space (BT.709 SDR) and audio layout for every
video, so IPTV players see one uninterrupted channel. Timestamps are
continued across videos with ``-output_ts_offset``.

One encoder per channel is shared by all viewers of that channel and
stops shortly after the last viewer leaves.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import shutil
import subprocess
import time
from dataclasses import dataclass
from functools import lru_cache

from .channels import Channel, Item
from .schedule import Schedule, Slot

log = logging.getLogger(__name__)

TS_PACKET = 188
CHUNK = TS_PACKET * 348  # ~64 KiB, always whole TS packets


@dataclass(frozen=True)
class OutputProfile:
    height: int = 720
    fps: int = 25
    preset: str = "veryfast"
    crf: int = 23
    maxrate_kbps: int = 4000
    audio_kbps: int = 160
    audio_languages: tuple[str, ...] = ("ger", "deu", "de")
    threads: int = 0  # 0 = ffmpeg decides

    def size(self, fmt: str) -> tuple[int, int]:
        w = self.height * (4 if fmt == "4:3" else 16) // (3 if fmt == "4:3" else 9)
        return w - w % 2, self.height - self.height % 2


@lru_cache(maxsize=4)
def has_filter(ffmpeg: str, name: str) -> bool:
    try:
        out = subprocess.run([ffmpeg, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    return any(line.split()[1:2] == [name] for line in out.splitlines() if line.strip())


def fit(display_aspect: float, frame_w: int, frame_h: int) -> tuple[int, int]:
    """Largest even size with the video's display aspect inside the frame."""
    if display_aspect >= frame_w / frame_h:
        w, h = frame_w, round(frame_w / display_aspect)
    else:
        w, h = round(frame_h * display_aspect), frame_h
    return max(2, w - w % 2), max(2, h - h % 2)


_MATRIX = {"bt601": "bt601", "bt709": "bt709", "bt2020": "bt2020"}


def video_filter(item: Item, frame_w: int, frame_h: int, fps: int, tonemap: bool) -> str:
    w, h = fit(item.display_aspect, frame_w, frame_h)
    chain = []
    if item.interlaced:
        chain.append("bwdif=mode=send_frame:deint=interlaced")
    in_range = "full" if item.color_range == "pc" else "tv"
    if item.hdr and tonemap:
        # HDR -> linear light -> BT.709 primaries -> tone map -> SDR BT.709.
        chain += [
            "zscale=t=linear:npl=100",
            "format=gbrpf32le",
            "zscale=p=bt709",
            "tonemap=tonemap=hable:desat=0",
            "zscale=t=bt709:m=bt709:r=tv",
            "format=yuv420p",
        ]
        in_matrix, in_range = "bt709", "tv"
    else:
        in_matrix = _MATRIX.get(item.color_standard, "bt709")
    chain += [
        f"scale={w}:{h}:flags=bicubic:in_color_matrix={in_matrix}:out_color_matrix=bt709"
        f":in_range={in_range}:out_range=tv",
        "setsar=1",
        f"pad={frame_w}:{frame_h}:(ow-iw)/2:(oh-ih)/2:black",
        f"fps={fps}",
        "format=yuv420p",
    ]
    return ",".join(chain)


def pick_audio(item: Item, languages: tuple[str, ...]) -> int | None:
    streams = [dict(a) for a in item.audio_streams]
    if not streams:
        return None
    for lang in languages:
        for a in streams:
            if (a.get("language") or "") == lang:
                return a["index"]
    for a in streams:
        if a.get("default"):
            return a["index"]
    return streams[0]["index"]


def ffmpeg_command(
    item: Item,
    *,
    channel: Channel,
    offset: float,
    length: float,
    ts_offset: float,
    profile: OutputProfile,
    ffmpeg: str = "ffmpeg",
    burst: float = 0.0,
    tonemap: bool = True,
) -> list[str]:
    frame_w, frame_h = profile.size(channel.format)
    gop = profile.fps * 2
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-fflags", "+genpts+discardcorrupt"]
    # Real-time pacing; a short burst at the start fills the player's buffer.
    cmd += ["-readrate", "1"]
    if burst > 0:
        cmd += ["-readrate_initial_burst", f"{burst:g}"]
    if offset > 0.5:
        cmd += ["-ss", f"{offset:.3f}"]
    cmd += ["-i", item.path]
    audio = pick_audio(item, profile.audio_languages)
    if audio is None:
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
    cmd += ["-t", f"{length:.3f}", "-map", "0:v:0", "-map", f"0:{audio}" if audio is not None else "1:a:0"]
    cmd += ["-vf", video_filter(item, frame_w, frame_h, profile.fps, tonemap)]
    cmd += [
        "-c:v", "libx264", "-preset", profile.preset, "-crf", str(profile.crf),
        "-maxrate", f"{profile.maxrate_kbps}k", "-bufsize", f"{profile.maxrate_kbps * 2}k",
        "-profile:v", "high", "-level:v", "4.1",
        "-g", str(gop), "-keyint_min", str(gop), "-sc_threshold", "0",
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv",
    ]
    if profile.threads:
        cmd += ["-threads", str(profile.threads)]
    cmd += [
        "-af", "aresample=48000:async=1:first_pts=0",
        "-c:a", "aac", "-b:a", f"{profile.audio_kbps}k", "-ar", "48000", "-ac", "2",
        "-output_ts_offset", f"{ts_offset:.3f}",
        "-f", "mpegts", "-mpegts_service_id", str(channel.number),
        "-metadata", f"service_name={channel.name}", "-metadata", "service_provider=HomeTV",
        "pipe:1",
    ]
    return cmd


class ChannelStream:
    """One running encoder for a channel, fanned out to all its viewers."""

    def __init__(self, channel: Channel, schedule: Schedule, profile: OutputProfile, ffmpeg: str,
                 idle_seconds: float = 5.0, clock=time.time):
        self.channel = channel
        self.schedule = schedule
        self.profile = profile
        self.ffmpeg = ffmpeg
        self.idle_seconds = idle_seconds
        self.clock = clock
        self.viewers: set[asyncio.Queue] = set()
        self.task: asyncio.Task | None = None
        self.current: Slot | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self.tonemap = has_filter(ffmpeg, "zscale") and has_filter(ffmpeg, "tonemap")

    @property
    def running(self) -> bool:
        return self.task is not None and not self.task.done()

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=256)
        self.viewers.add(q)
        if not self.running:
            self.task = asyncio.create_task(self._run(), name=f"channel-{self.channel.number}")
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self.viewers.discard(q)

    def _broadcast(self, chunk: bytes | None) -> None:
        for q in list(self.viewers):
            try:
                q.put_nowait(chunk)
            except asyncio.QueueFull:
                log.warning("channel %s: viewer too slow, disconnecting", self.channel.number)
                self.viewers.discard(q)
                with contextlib.suppress(asyncio.QueueFull):
                    q.get_nowait()
                    q.put_nowait(None)

    async def _run(self) -> None:
        log.info("channel %s: encoder started", self.channel.number)
        ts_offset = 0.0
        first = True
        idle_since: float | None = None
        try:
            for slot in self.schedule.iter_from(self.clock()):
                offset = slot.offset(self.clock()) if first else 0.0
                length = slot.item.duration - offset
                if length < 0.5:
                    continue
                self.current = slot
                cmd = ffmpeg_command(
                    slot.item, channel=self.channel, offset=offset, length=length, ts_offset=ts_offset,
                    profile=self.profile, ffmpeg=self.ffmpeg, burst=3.0 if first else 0.0, tonemap=self.tonemap,
                )
                first = False
                log.info("channel %s: playing %s from %.0fs", self.channel.number, slot.item.relpath, offset)
                started = time.monotonic()
                self._proc = await asyncio.create_subprocess_exec(
                    *cmd, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
                )
                stderr_task = asyncio.create_task(self._proc.stderr.read())
                stopped = False
                while True:
                    try:
                        chunk = await self._proc.stdout.readexactly(CHUNK)
                    except asyncio.IncompleteReadError as exc:
                        chunk = exc.partial
                    if not chunk:
                        break
                    self._broadcast(chunk)
                    if not self.viewers:
                        idle_since = idle_since or time.monotonic()
                        if time.monotonic() - idle_since > self.idle_seconds:
                            stopped = True
                            break
                    else:
                        idle_since = None
                    if len(chunk) < CHUNK:
                        break
                if stopped:
                    return
                rc = await self._proc.wait()
                err = (await stderr_task).decode(errors="replace").strip()
                if rc != 0:
                    log.warning("channel %s: ffmpeg failed on %s (%s): %s", self.channel.number, slot.item.relpath, rc, err[-500:])
                    if time.monotonic() - started < 1:
                        # Do not spin through a broken file list; give the CPU a break.
                        await asyncio.sleep(1)
                ts_offset += length
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("channel %s: encoder crashed", self.channel.number)
        finally:
            await self._kill()
            self.current = None
            self._broadcast(None)
            self.viewers.clear()
            log.info("channel %s: encoder stopped", self.channel.number)

    async def _kill(self) -> None:
        proc, self._proc = self._proc, None
        if proc and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            with contextlib.suppress(Exception):
                await proc.wait()

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self.task


class StreamManager:
    def __init__(self, profile: OutputProfile, ffmpeg: str = "ffmpeg"):
        self.profile = profile
        self.ffmpeg = ffmpeg
        if not shutil.which(ffmpeg):
            log.error("ffmpeg not found (%s); streams will not work", ffmpeg)
        self.streams: dict[int, ChannelStream] = {}

    def get(self, channel: Channel, schedule: Schedule) -> ChannelStream:
        cs = self.streams.get(channel.number)
        # A channel whose content changed gets a fresh encoder once idle.
        if cs is None or (not cs.running and cs.schedule is not schedule):
            cs = ChannelStream(channel, schedule, self.profile, self.ffmpeg)
            self.streams[channel.number] = cs
        return cs

    async def stop_all(self) -> None:
        for cs in self.streams.values():
            await cs.stop()
