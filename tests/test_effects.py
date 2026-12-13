import asyncio
import subprocess
from datetime import datetime, timezone

import pytest

from hometv.channels import ConfigError, build, parse_config
from hometv.effects import OFF, Logo, merge, parse_effects
from hometv.schedule import BlockSchedule, Schedule, make_schedule
from hometv.stream import ChannelStream, OutputProfile, ffmpeg_command, noise_command

from .conftest import make_video, needs_ffmpeg

UTC = timezone.utc


def ts(day, hh, mm=0):
    return datetime(2026, 1, day, hh, mm, tzinfo=UTC).timestamp()


def media(n=4, minutes=25):
    return [{"id": i, "path": f"/m/S/e{i}.mkv", "relpath": f"S/e{i}.mkv", "title": f"e{i}", "duration": minutes * 60.0,
             "category": "S"} for i in range(n)]


def test_parse_effects():
    fx = parse_effects({"tune_in_noise": 1.5, "logo": True, "off_air": ["01:00-06:00", {"start": "23:30", "end": "24:00"}],
                        "test_card": "PAL"}, "e")
    assert fx.tune_in_noise == 1.5 and fx.logo == Logo() and fx.test_card == "pal"
    assert fx.off_air == ((60, 360), (1410, 1440))
    assert parse_effects({"logo": "HTV"}, "e").logo.text == "HTV"
    assert parse_effects({"logo": {"position": "bottom-left", "opacity": 0.4}}, "e").logo.position == "bottom-left"
    assert parse_effects("off", "e") == OFF and parse_effects(None, "e") == OFF
    for bad in ({"tune_in_noise": 30}, {"logo": {"position": "middle"}}, {"off_air": "nonsense"},
                {"test_card": "relative.png"}, {"what": 1}, {"logo": {"image": "logo.png"}}, {"off_air": ["02:00-02:00"]}):
        with pytest.raises(ConfigError):
            parse_effects(bad, "e")


def test_channel_effects_lay_over_the_defaults():
    assert merge({"logo": True, "tune_in_noise": 1}, {"tune_in_noise": 0}) == {"logo": True, "tune_in_noise": 0}
    assert merge({"logo": True}, "off") == "off" and merge({"logo": True}, None) == {"logo": True}
    specs = parse_config("""
effects: {logo: true, tune_in_noise: 2}
channels:
  - {number: 1, include: [{category: S}]}
  - {number: 2, include: [{category: S}], effects: {tune_in_noise: 0, logo: {text: Zwei}}}
  - {number: 3, include: [{category: S}], effects: off}
""")
    a, b, c = (s.effects for s in specs)
    assert a.tune_in_noise == 2 and a.logo == Logo()
    assert b.tune_in_noise == 0 and b.logo.text == "Zwei"
    assert c == OFF
    with pytest.raises(ConfigError):
        parse_config("effects: {tune_in_noise: x}\nchannels: [{number: 1, include: [{category: S}], effects: off}]")


def test_off_air_shows_the_test_card_and_wins_over_blocks():
    specs = parse_config("""
channels:
  - number: 1
    include: [{category: S}]
    blocks: [{start: "00:00", end: "03:00", include: [{category: S}]}]
    effects: {off_air: ["02:00-06:00"]}
""")
    ch = build(specs, media(), off_air_title="Sendepause")[0]
    s = make_schedule(ch, tz=UTC)
    assert isinstance(s, BlockSchedule)
    assert s.at(ts(5, 1, 59)).item.kind == "program"
    card = s.at(ts(5, 2, 0))
    assert card.item.kind == "off_air" and card.item.title == "Sendepause"
    assert card.end == ts(5, 6, 0)
    assert s.at(ts(5, 6, 0)).item.kind == "program"
    guide = s.programs(ts(5, 1), ts(5, 7))
    assert [p.item.title for p in guide if p.item.kind == "off_air"] == ["Sendepause"]
    # Breaks never surround the test card.
    assert all(sl.item.kind in ("program", "off_air") for sl in s.between(ts(5, 0), ts(5, 8)))


def test_off_air_across_midnight_without_other_blocks():
    ch = build(parse_config('channels: [{number: 1, include: [{category: S}], effects: {off_air: "23:00-01:00"}}]'),
               media())[0]
    s = make_schedule(ch, tz=UTC)
    assert s.at(ts(5, 23, 30)).item.kind == "off_air"
    assert s.at(ts(6, 0, 59)).item.kind == "off_air"
    assert s.at(ts(6, 1, 0)).item.kind == "program"
    no_fx = build(parse_config("channels: [{number: 1, include: [{category: S}]}]"), media())[0]
    assert type(make_schedule(no_fx)) is Schedule


def test_commands_for_logo_test_card_and_static(tmp_path):
    specs = parse_config("""
channels:
  - {number: 7, name: Retro, include: [{category: S}],
     effects: {logo: {text: "R7", position: bottom-left}, off_air: ["01:00-02:00"], test_card: smpte}}
""")
    ch = build(specs, media())[0]
    prog = ch.items[0]
    profile = OutputProfile(height=240)
    cmd = ffmpeg_command(prog, channel=ch, offset=0, length=5, ts_offset=0, profile=profile, workdir=str(tmp_path),
                         show_logo=True)
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert "logo.txt" in graph and "x=w*0.04" in graph
    assert (tmp_path / "logo.txt").read_text() == "R7"
    without = ffmpeg_command(prog, channel=ch, offset=0, length=5, ts_offset=0, profile=profile, workdir=str(tmp_path))
    assert "logo.txt" not in without[without.index("-filter_complex") + 1]
    card = ch.blocks[0].items[0]
    cmd = ffmpeg_command(card, channel=ch, offset=0, length=5, ts_offset=0, profile=profile, workdir=str(tmp_path))
    assert any(a.startswith("smptehdbars=") for a in cmd) and any(a.startswith("sine=") for a in cmd)
    assert (tmp_path / "card_name.txt").read_text() == "7  Retro"
    noise = noise_command(channel=ch, length=1.5, ts_offset=0, profile=profile)
    assert any(a.startswith("anoisesrc=") for a in noise) and "1.500" in noise


def test_image_logo_and_test_card(tmp_path):
    img = tmp_path / "logo.png"
    img.write_bytes(b"png")
    specs = parse_config(f"""
channels:
  - {{number: 1, include: [{{category: S}}], effects: {{logo: {{image: "{img}"}}, test_card: "{img}", off_air: "01:00-02:00"}}}}
""")
    ch = build(specs, media())[0]
    work = tmp_path / "w"
    work.mkdir()
    cmd = ffmpeg_command(ch.items[0], channel=ch, offset=0, length=5, ts_offset=0, profile=OutputProfile(),
                         workdir=str(work), show_logo=True)
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert f"movie=filename={work}/logo.png" in graph and "overlay=" in graph and graph.endswith("[vout]")
    cmd = ffmpeg_command(ch.blocks[0].items[0], channel=ch, offset=0, length=5, ts_offset=0, profile=OutputProfile(),
                         workdir=str(work))
    assert "-loop" in cmd and f"{work}/testcard.png" in cmd


@needs_ffmpeg
def test_generated_pictures_encode(tmp_path):
    specs = parse_config("""
channels:
  - {number: 2, name: Test, include: [{category: S}], effects: {logo: true, off_air: ["01:00-02:00"]}}
""")
    ch = build(specs, media())[0]
    profile = OutputProfile(height=240, preset="ultrafast")
    for name, cmd in (
        ("card", ffmpeg_command(ch.blocks[0].items[0], channel=ch, offset=0, length=1, ts_offset=0,
                                profile=profile, workdir=str(tmp_path))),
        ("noise", noise_command(channel=ch, length=1, ts_offset=0, profile=profile)),
    ):
        out = tmp_path / f"{name}.ts"
        r = subprocess.run(cmd[:-1] + [str(out)], capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stderr
        assert out.stat().st_size > 1000


@needs_ffmpeg
def test_tune_in_static_comes_first(tmp_path):
    from hometv.channels import Channel, Item
    from hometv.effects import Effects

    p = make_video(tmp_path / "v.mp4", "320x240", seconds=2)
    ch = Channel(number=1, name="T", items=[Item(1, str(p), "v.mp4", "v", 2.0)], order="sequential",
                 effects=Effects(tune_in_noise=1.0))
    sched = Schedule(ch, epoch=0)
    played = []

    async def run():
        cs = ChannelStream(ch, sched, OutputProfile(height=240, preset="ultrafast"), "ffmpeg", clock=lambda: 0.0)
        real = cs._play

        async def spy(cmd):
            played.append("noise" if any(a.startswith("anoisesrc") for a in cmd) else "program")
            return await real(cmd)

        cs._play = spy
        q = cs.subscribe()
        while len(played) < 2:
            await asyncio.wait_for(q.get(), timeout=20)
        await cs.stop()

    asyncio.run(run())
    assert played[:2] == ["noise", "program"]
