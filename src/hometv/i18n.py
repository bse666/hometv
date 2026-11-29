"""Tiny translation layer.

Each language is one JSON file in ``hometv/locales`` (``en.json``,
``de.json``, ...). To add a language, copy ``en.json``, translate the
values and set ``HOMETV_LANGUAGE`` to the file name. Missing keys fall
back to English.
"""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources

DEFAULT = "en"


@lru_cache(maxsize=None)
def _load(lang: str) -> dict:
    try:
        text = resources.files("hometv.locales").joinpath(f"{lang}.json").read_text(encoding="utf-8")
    except (FileNotFoundError, ModuleNotFoundError):
        return {}
    return json.loads(text)


def available() -> list[str]:
    return sorted(p.name[:-5] for p in resources.files("hometv.locales").iterdir() if p.name.endswith(".json"))


class Translator:
    def __init__(self, lang: str = DEFAULT):
        lang = (lang or DEFAULT).lower().split("-")[0].split("_")[0]
        self.lang = lang if lang in available() else DEFAULT
        self._strings = {**_load(DEFAULT), **_load(self.lang)}

    def __call__(self, key: str, **kwargs) -> str:
        text = self._strings.get(key, key)
        return text.format(**kwargs) if kwargs and isinstance(text, str) else text

    def list(self, key: str) -> list:
        value = self._strings.get(key, [])
        return list(value) if isinstance(value, list) else [value]
