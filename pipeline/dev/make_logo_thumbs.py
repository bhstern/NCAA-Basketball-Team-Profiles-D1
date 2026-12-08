"""
Dev only — small team-logo thumbnails for the Home page.
--------------------------------------------------------
Reads every team logo in logos/teams/ (the folder js/core.js TDIR points to) and writes a copy
no larger than 48 px on its longest side, same filename, into logos/teams_thumb/. Home shows
logos at 16 px, so 48 px stays sharp on 3x screens. Transparency is kept (RGBA), then the image
is quantized to a 256-colour palette with alpha and saved with PNG optimize.

Never modifies the originals: they are only opened for reading, and the output folder must not
be the source folder. Idempotent: a thumb newer than its source is skipped. A source Pillow
cannot read (e.g. an SVG saved with a .png name) is reported and skipped; Home then falls back
to the full-size logo for that team.

Usage:
    python -m pipeline.dev.make_logo_thumbs
"""

import io
import os
from pathlib import Path

from PIL import Image

from pipeline import config

SRC = config.REPO_ROOT / "logos" / "teams"
OUT = config.REPO_ROOT / "logos" / "teams_thumb"
MAX_PX = 48


def thumb_bytes(src):
    with Image.open(src) as im:
        im = im.convert("RGBA")
        im.thumbnail((MAX_PX, MAX_PX), Image.Resampling.LANCZOS)
        plain, pal = io.BytesIO(), io.BytesIO()
        im.save(plain, "PNG", optimize=True)
        im.quantize(256, method=Image.Quantize.FASTOCTREE).save(pal, "PNG", optimize=True)
    a, b = plain.getvalue(), pal.getvalue()
    return b if len(b) < len(a) else a


def main():
    if OUT.resolve() == SRC.resolve():
        raise SystemExit("REFUSED: output folder is the source folder")
    OUT.mkdir(exist_ok=True)
    sources = sorted(p for p in SRC.iterdir() if p.suffix.lower() == ".png")
    made = skipped = 0
    unreadable = []
    for src in sources:
        dst = OUT / src.name
        if dst.exists() and dst.stat().st_mtime > src.stat().st_mtime:
            skipped += 1
            continue
        try:
            data = thumb_bytes(src)
        except Exception as e:                      # not an image Pillow can read
            unreadable.append(f"{src.name} ({type(e).__name__})")
            continue
        tmp = dst.with_suffix(".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, dst)
        made += 1
    thumbs = sorted(OUT.glob("*.png"), key=lambda p: -p.stat().st_size)
    total = sum(p.stat().st_size for p in thumbs)
    print(f"source {SRC.relative_to(config.REPO_ROOT)}: {len(sources)} logos "
          f"({sum(p.stat().st_size for p in sources):,} B)")
    print(f"thumbs {OUT.relative_to(config.REPO_ROOT)}: {len(thumbs)} files, {total:,} B "
          f"(written {made}, up to date {skipped}, unreadable {len(unreadable)})")
    for p in unreadable:
        print(f"  UNREADABLE (skipped; Home falls back to the full-size logo): {p}")
    print("10 largest thumbs:")
    for p in thumbs[:10]:
        with Image.open(p) as im:
            print(f"  {p.name:40} {p.stat().st_size:>6,} B  {im.size[0]}x{im.size[1]}")


if __name__ == "__main__":
    main()
