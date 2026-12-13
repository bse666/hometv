"""Decide per video whether to re-encode it or pass its video through.

Re-encoding (``transcode``) gives every channel one clean format: scaled,
letter-/pillarboxed, colour-normalised to BT.709 SDR, with OSD and
burnt-in subtitles. It costs CPU, a lot of it for 4K or HDR sources.

Passing through (``copy``) remuxes the original video track into the
stream (audio is still converted to AAC stereo). It costs almost nothing
but skips everything above, and tuning in snaps to a keyframe.

``auto`` copies videos taller than ``copy_above_height`` (default 1080,
so 4K and up) and transcodes the rest.

Configuration lives in ``channels.yaml``::

    transcode:
      default: auto            # auto | transcode | copy
      profile: light           # profile for transcoded videos (optional)
      copy_above_height: 1080
      profiles:
        light: {height: 576, preset: superfast, crf: 24, max_bitrate_kbps: 2500}
      rules:
        - when: {min_height: 1440}
          mode: copy
        - when: {video_codec: mpeg2video}
          mode: transcode
          profile: light

Channels can have their own ``transcode`` section (without ``profiles``);
its rules are checked before the global ones, the first match wins.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from typing import Any

from .channels import ConfigError, Item, _check_rule, matches

log = logging.getLogger(__name__)

MODES = ("auto", "transcode", "copy")
# Video codecs that MPEG-TS carries and IPTV players commonly decode.
COPY_CODECS = {"h264", "hevc", "mpeg2video", "mpeg1video"}
PRESETS = ("ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow")
PROFILE_KEYS = {"height": int, "preset": str, "crf": int, "max_bitrate_kbps": int, "fps": int}
BUILTIN_PROFILES: dict[str, dict] = {
    "sd": {"height": 576},
    "hd": {"height": 720},
    "fullhd": {"height": 1080},
}


@dataclass(frozen=True)
class Profile:
    name: str
    height: int | None = None
    preset: str | None = None
    crf: int | None = None
    max_bitrate_kbps: int | None = None
    fps: int | None = None

    def apply(self, out):
        """Return an OutputProfile with this profile's values filled in."""
        changes = {}
        if self.height:
            changes["height"] = self.height
        if self.preset:
            changes["preset"] = self.preset
        if self.crf is not None:
            changes["crf"] = self.crf
        if self.max_bitrate_kbps:
            changes["maxrate_kbps"] = self.max_bitrate_kbps
        if self.fps:
            changes["fps"] = self.fps
        return replace(out, **changes)


@dataclass(frozen=True)
class Rule:
    when: dict
    mode: str = "transcode"
    profile: str | None = None


@dataclass(frozen=True)
class Policy:
    default: str | None = None
    profile: str | None = None
    rules: tuple[Rule, ...] = ()


@dataclass(frozen=True)
class TranscodeConfig:
    policy: Policy = Policy()
    profiles: dict = field(default_factory=dict)
    copy_above_height: int | None = None


@dataclass(frozen=True)
class Effective:
    """Channel rules + global rules, ready for :func:`decide`."""

    default: str | None
    profile: str | None
    rules: tuple[Rule, ...]
    profiles: dict
    copy_above_height: int | None


@dataclass(frozen=True)
class Decision:
    mode: str  # "transcode" or "copy"
    profile: Profile | None = None
    reason: str = "default"

    @property
    def label(self) -> str:
        if self.mode == "copy":
            return "copy"
        return f"transcode:{self.profile.name}" if self.profile else "transcode"


def _mode(value: Any, where: str) -> str:
    mode = str(value).strip().lower()
    if mode in {"passthrough", "remux"}:
        mode = "copy"
    if mode not in MODES:
        raise ConfigError(f"{where}: mode must be one of {', '.join(MODES)} (got {value!r})")
    return mode


def _profile_ref(value: Any, where: str, profiles: dict | None) -> str | None:
    if value in (None, ""):
        return None
    name = str(value)
    if profiles is not None and name not in profiles:
        raise ConfigError(f"{where}: unknown profile {name!r} (known: {', '.join(sorted(profiles))})")
    return name


def parse_profiles(raw: Any, where: str) -> dict[str, Profile]:
    merged: dict[str, dict] = {k: dict(v) for k, v in BUILTIN_PROFILES.items()}
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: profiles must be a mapping like {{light: {{height: 576}}}}")
    for name, values in raw.items():
        pw = f"{where} {name}"
        if not isinstance(values, dict):
            raise ConfigError(f"{pw}: expected a mapping like {{height: 576, preset: veryfast}}")
        unknown = set(values) - set(PROFILE_KEYS)
        if unknown:
            raise ConfigError(f"{pw}: unknown key(s) {', '.join(sorted(unknown))}")
        merged[str(name)] = dict(values)
    out = {}
    for name, values in merged.items():
        pw = f"{where} {name}"
        clean: dict = {}
        for key, value in values.items():
            if value in (None, ""):
                continue
            try:
                clean[key] = PROFILE_KEYS[key](value)
            except (TypeError, ValueError) as exc:
                raise ConfigError(f"{pw}: {key} must be a {PROFILE_KEYS[key].__name__}") from exc
        if "height" in clean and not 144 <= clean["height"] <= 2160:
            raise ConfigError(f"{pw}: height must be between 144 and 2160")
        if "preset" in clean and clean["preset"] not in PRESETS:
            raise ConfigError(f"{pw}: preset must be one of {', '.join(PRESETS)}")
        if "crf" in clean and not 0 <= clean["crf"] <= 51:
            raise ConfigError(f"{pw}: crf must be between 0 and 51")
        out[name] = Profile(name=name, **clean)
    return out


def parse_policy(raw: Any, where: str, profiles: dict | None = None) -> Policy | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        return Policy(default=_mode(raw, where))
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: expected a mapping with default, profile and rules")
    allowed = {"default", "profile", "rules", "profiles", "copy_above_height"}
    unknown = set(raw) - allowed
    if unknown:
        raise ConfigError(f"{where}: unknown key(s) {', '.join(sorted(unknown))}")
    rules = []
    raw_rules = raw.get("rules") or []
    if not isinstance(raw_rules, list):
        raise ConfigError(f"{where}: rules must be a list")
    for i, rr in enumerate(raw_rules, start=1):
        rw = f"{where} rule #{i}"
        if not isinstance(rr, dict) or "when" not in rr:
            raise ConfigError(f"{rw}: expected {{when: {{...}}, mode: copy|transcode, profile: ...}}")
        when = rr.get("when") or {}
        _check_rule(when, f"{rw} when")
        mode = _mode(rr.get("mode", "transcode"), rw)
        rules.append(Rule(when=when, mode=mode, profile=_profile_ref(rr.get("profile"), rw, profiles)))
    return Policy(
        default=_mode(raw["default"], where) if raw.get("default") not in (None, "") else None,
        profile=_profile_ref(raw.get("profile"), where, profiles),
        rules=tuple(rules),
    )


def parse_transcode(raw: Any, where: str = "transcode") -> TranscodeConfig:
    if raw is None:
        return TranscodeConfig(profiles=parse_profiles(None, f"{where} profiles"))
    if isinstance(raw, str):
        return TranscodeConfig(Policy(default=_mode(raw, where)), parse_profiles(None, f"{where} profiles"))
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: expected a mapping")
    profiles = parse_profiles(raw.get("profiles"), f"{where} profiles")
    above = raw.get("copy_above_height")
    try:
        above = int(above) if above not in (None, "") else None
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{where}: copy_above_height must be a number") from exc
    policy = parse_policy({k: v for k, v in raw.items() if k not in {"profiles", "copy_above_height"}}, where, profiles)
    return TranscodeConfig(policy or Policy(), profiles, above)


def config_from_text(text: str) -> TranscodeConfig:
    import yaml

    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML: {exc}") from exc
    return parse_transcode(data.get("transcode") if isinstance(data, dict) else None)


def effective(channel_policy: Policy | None, config: TranscodeConfig) -> Effective:
    ch = channel_policy or Policy()
    return Effective(
        default=ch.default or config.policy.default,
        profile=ch.profile or config.policy.profile,
        rules=ch.rules + config.policy.rules,
        profiles=config.profiles,
        copy_above_height=config.copy_above_height,
    )


def decide(item: Item, policy: Effective | None, *, default_mode: str = "auto",
           copy_above_height: int = 1080) -> Decision:
    """What to do with this video's picture on this channel."""
    policy = policy or Effective(None, None, (), {}, None)
    view = item.rule_view()
    mode, profile_name, reason = (policy.default or default_mode), policy.profile, "default"
    for i, rule in enumerate(policy.rules, start=1):
        if matches(rule.when, view):
            mode, reason = rule.mode, f"rule #{i}"
            profile_name = rule.profile or policy.profile
            break
    if mode not in MODES:
        mode = "auto"
    if mode == "auto":
        limit = policy.copy_above_height or copy_above_height
        if item.height and item.height > limit:
            mode, reason = "copy", f"auto: {item.height}p > {limit}p"
        else:
            mode = "transcode"
    if mode == "copy" and (item.video_codec or "").lower() not in COPY_CODECS:
        log.info("%s: %s cannot be passed through into MPEG-TS, transcoding instead",
                 item.relpath, item.video_codec or "unknown codec")
        mode, reason = "transcode", f"{item.video_codec or 'unknown codec'} cannot be passed through"
    if mode == "copy":
        return Decision("copy", None, reason)
    profile = policy.profiles.get(profile_name) if profile_name else None
    return Decision("transcode", profile, reason)


def attach(channels: list, text: str | None) -> TranscodeConfig:
    """Give every channel its effective policy (channel rules, then global ones)."""
    config = config_from_text(text) if text else parse_transcode(None)
    for ch in channels:
        ch.transcode = effective(ch.transcode, config)
    return config


def summary(channel, *, default_mode: str, copy_above_height: int) -> dict:
    """How many of a channel's videos are transcoded or passed through."""
    counts = {"transcode": 0, "copy": 0}
    items = list(channel.items) + [it for b in getattr(channel, "blocks", []) for it in b.items]
    seen = set()
    for it in items:
        if it.media_id in seen or it.kind != "program":
            continue
        seen.add(it.media_id)
        counts[decide(it, channel.transcode, default_mode=default_mode, copy_above_height=copy_above_height).mode] += 1
    return counts
