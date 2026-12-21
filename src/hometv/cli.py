"""Command line: ``hometv serve``, ``hometv scan``, ``hometv list``."""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

from . import db
from .config import Settings
from .scanner import scan


def _settings(args: argparse.Namespace) -> Settings:
    s = Settings.from_env()
    overrides = {}
    if getattr(args, "media", None):
        overrides["media_dirs"] = [Path(p) for p in args.media]
    if getattr(args, "data", None):
        overrides["data_dir"] = Path(args.data)
    return Settings(**{**s.__dict__, **overrides}) if overrides else s


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hometv", description="Themed TV channels from local videos.")
    parser.add_argument("--media", action="append", help="media folder (repeatable; default from HOMETV_MEDIA_DIRS)")
    parser.add_argument("--data", help="state folder (default from HOMETV_DATA_DIR)")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve", help="run the HTTP service")
    sc = sub.add_parser("scan", help="scan the media folders once")
    sc.add_argument("--metadata", action="store_true", help="read all .nfo files again, even unchanged ones")
    ls = sub.add_parser("list", help="print the library")
    ls.add_argument("--aspect", choices=["4:3", "16:9"])
    ls.add_argument("--json", action="store_true")
    sub.add_parser("stats", help="print library statistics")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = _settings(args)

    if args.command == "serve":
        import uvicorn

        from .app import create_app

        uvicorn.run(create_app(settings), host=settings.host, port=settings.port)
        return 0

    conn = db.connect(settings.db_path)
    if args.command == "scan":
        print(json.dumps(scan(conn, settings.media_dirs, ffprobe=settings.ffprobe, workers=settings.scan_workers,
                              refresh_metadata=args.metadata).as_dict()))
    elif args.command == "stats":
        print(json.dumps(db.stats(conn), indent=2, ensure_ascii=False))
    elif args.command == "list":
        items = db.list_media(conn, aspect=args.aspect)
        if args.json:
            print(json.dumps(items, indent=2, ensure_ascii=False))
        else:
            for m in items:
                hdr = " HDR" if m["hdr"] else ""
                print(f"{m['aspect']:>5} {m['color_standard']}{hdr:4} {m['duration'] / 60:6.1f} min  {m['relpath']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
