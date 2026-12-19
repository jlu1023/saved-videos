"""Photo posts (TikTok slideshows, Instagram photos and carousels): download every image and
shrink it for the card step.

Each image is saved as `<media dir>/images/image_NN.jpg`, at most IMAGE_MAX_SIDE pixels on its
long side (ffmpeg), so a 35-slide slideshow stays affordable and Claude can still read the text
on each slide. Without ffmpeg, an image that is already JPEG, PNG, WebP or GIF is kept as it is.
All of them go to Claude in one card call, through the Read tool, like video frames.
"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from . import guest

log = logging.getLogger("saved_videos.images")

IMAGE_MAX_SIDE = 1000
MAX_IMAGES = 100  # the most images one Claude request takes; real posts have at most 35
DIR_NAME = "images"
_MAGIC = {b"\xff\xd8\xff": ".jpg", b"\x89PNG": ".png", b"GIF8": ".gif"}


def image_dir(media_dir: Path) -> Path:
    return Path(media_dir) / DIR_NAME


def find(media_dir: Path) -> list[Path]:
    d = image_dir(media_dir)
    return sorted(p for p in d.glob("image_*") if p.suffix.lower() in (".jpg", ".png", ".gif", ".webp")) \
        if d.is_dir() else []


def _kind(path: Path) -> str | None:
    head = path.read_bytes()[:12]
    for magic, ext in _MAGIC.items():
        if head.startswith(magic):
            return ext
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    return None


def shrink(src: Path, dest: Path, max_side: int = IMAGE_MAX_SIDE) -> Path | None:
    """A JPEG at most max_side pixels on its long side, or the original if ffmpeg can't help
    and Claude can read it as it is. None if the file is not a usable image."""
    # Fit inside max_side x max_side, keeping the shape; small images are never enlarged.
    scale = f"scale='min({max_side},iw)':'min({max_side},ih)':force_original_aspect_ratio=decrease"
    try:
        p = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", str(src), "-vf", scale,
                            "-frames:v", "1", "-q:v", "3", str(dest)],
                           capture_output=True, encoding="utf-8", errors="replace", timeout=60)
        if p.returncode == 0 and dest.exists() and dest.stat().st_size > 0:
            src.unlink(missing_ok=True)
            return dest
        log.info("ffmpeg could not shrink %s: %s", src.name, p.stderr.strip()[-200:])
    except (OSError, subprocess.SubprocessError) as e:
        log.info("ffmpeg not usable for %s: %s", src.name, e)
    dest.unlink(missing_ok=True)
    ext = _kind(src)
    if ext is None:
        src.unlink(missing_ok=True)
        return None
    kept = dest.with_suffix(ext)
    src.replace(kept)
    return kept


def download(http, candidates: list[list[str]], media_dir: Path, platform: str,
             headers: dict | None = None) -> list[Path]:
    """Every image of a post, in order. `candidates` holds, per image, the URLs to try (mirrors).
    Images that fail on every mirror are skipped."""
    out_dir = image_dir(media_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    saved = []
    for n, urls in enumerate(candidates[:MAX_IMAGES], 1):
        raw = out_dir / f"raw_{n:02d}"
        for url in urls:
            if guest.save(http, url, raw, platform, headers=headers):
                break
        else:
            log.info("image %d of %d: no mirror worked", n, len(candidates))
            continue
        img = shrink(raw, out_dir / f"image_{n:02d}.jpg")
        if img is not None:
            saved.append(img)
    return saved
