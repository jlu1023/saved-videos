#!/usr/bin/env python3
"""Check that nothing private is about to be published.

Reads markers, one per line and case-insensitive, from `private/leak-markers.txt` (gitignored;
blank lines and lines starting with `#` are skipped). Then searches:

- the path and the staged content of every tracked file (`git ls-files`), text and binary;
  inside PDFs, compressed streams are inflated and searched too (rendered PDF text is
  glyph-encoded, so check the HTML it was printed from as well);
- the message, author name and email, and committer name and email of every commit on the
  current branch.

A marker with a slash or backslash also matches its other spellings (`a/b`, `a\\b`, `a\\\\b`).
Markers containing "@" are never printed: hits show them as `marker N`.

Exit status: 0 no hits, 1 hits (listed), 2 could not run (no markers file, not a git repo).

    python scripts/check_public.py [--markers FILE] [--no-history]
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MARKERS = ROOT / "private" / "leak-markers.txt"


class Marker:
    def __init__(self, n: int, text: str):
        self.n = n
        self.text = text
        low = text.lower()
        forms = {low, low.replace("\\", "/"), low.replace("/", "\\"),
                 low.replace("/", "\\").replace("\\", "\\\\")}
        self.forms = sorted(forms)
        self.byte_forms = sorted({f.encode(enc) for f in forms for enc in ("utf-8", "utf-16-le", "utf-16-be")})

    @property
    def label(self) -> str:
        return f"marker {self.n}" if "@" in self.text else f"marker {self.n} ({self.text!r})"

    def in_text(self, low: str) -> bool:
        return any(f in low for f in self.forms)

    def in_bytes(self, low: bytes) -> bool:
        return any(f in low for f in self.byte_forms)


def read_markers(path: Path) -> list[Marker]:
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    return [Marker(i, line.strip()) for i, line in enumerate(lines, 1)
            if line.strip() and not line.strip().startswith("#")]


def git(repo: Path, *args: str) -> bytes:
    p = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", errors="replace").strip())
    return p.stdout


def tracked(repo: Path) -> list[tuple[str, str]]:
    """(path, blob id) of every tracked file, as staged."""
    out = []
    for rec in git(repo, "ls-files", "-s", "-z").split(b"\0"):
        if rec:
            meta, path = rec.split(b"\t", 1)
            out.append((path.decode("utf-8", errors="replace"), meta.split()[1].decode()))
    return out


def blobs(repo: Path, ids: list[str]) -> dict[str, bytes]:
    if not ids:
        return {}
    p = subprocess.run(["git", "-C", str(repo), "cat-file", "--batch"], input="\n".join(ids).encode() + b"\n",
                       capture_output=True)
    data, out, pos = p.stdout, {}, 0
    for blob_id in ids:
        nl = data.index(b"\n", pos)
        header = data[pos:nl].split()
        size = int(header[2])
        out[blob_id] = data[nl + 1:nl + 1 + size]
        pos = nl + 1 + size + 1
    return out


def inflated(data: bytes) -> list[bytes]:
    found = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.S):
        try:
            found.append(zlib.decompress(m.group(1)))
        except zlib.error:
            pass
    return found


def mask(line: str, markers: list[Marker]) -> str:
    for m in markers:
        if "@" in m.text:
            line = re.sub(re.escape(m.text), f"<marker {m.n}>", line, flags=re.I)
    return line[:160]


def scan_files(repo: Path, markers: list[Marker]) -> tuple[list[str], int]:
    hits = []
    files = tracked(repo)
    content = blobs(repo, sorted({b for _, b in files}))
    for path, blob_id in files:
        for m in markers:
            if m.in_text(path.lower()):
                hits.append(f"{path}: file path has {m.label}")
        data = content[blob_id]
        binary = b"\0" in data[:8000] or path.lower().endswith((".pdf", ".png", ".jpg", ".docx"))
        if binary:
            parts = [data.lower()] + [s.lower() for s in (inflated(data) if data.startswith(b"%PDF") else [])]
            for m in markers:
                if any(m.in_bytes(p) for p in parts):
                    hits.append(f"{path}: binary content has {m.label}")
            continue
        for n, line in enumerate(data.decode("utf-8", errors="replace").splitlines(), 1):
            low = line.lower()
            for m in markers:
                if m.in_text(low):
                    hits.append(f"{path}:{n}: {m.label}: {mask(line.strip(), markers)}")
    return hits, len(files)


def scan_history(repo: Path, markers: list[Marker]) -> tuple[list[str], int]:
    try:
        raw = git(repo, "log", "-z", "--format=%H%x1f%an%x1f%ae%x1f%cn%x1f%ce%x1f%B", "HEAD")
    except RuntimeError:
        return [], 0  # no commits yet
    hits, count = [], 0
    fields = ("author name", "author email", "committer name", "committer email", "message")
    for rec in raw.decode("utf-8", errors="replace").split("\0"):
        if not rec.strip():
            continue
        count += 1
        sha, *values = rec.split("\x1f")
        for name, value in zip(fields, values):
            low = value.lower()
            for m in markers:
                if m.in_text(low):
                    hits.append(f"commit {sha[:8]} {name}: {m.label}")
    return hits, count


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Search tracked files and branch history for private markers.")
    ap.add_argument("--markers", type=Path, default=MARKERS, help=f"markers file (default {MARKERS})")
    ap.add_argument("--repo", type=Path, default=ROOT, help="repository to check (default: this one)")
    ap.add_argument("--no-history", action="store_true", help="check tracked files only, not commits")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if not args.markers.is_file():
        print(f"check_public: no markers file at {args.markers}", file=sys.stderr)
        return 2
    markers = read_markers(args.markers)
    if not markers:
        print(f"check_public: {args.markers} holds no markers", file=sys.stderr)
        return 2
    try:
        branch = git(args.repo, "rev-parse", "--abbrev-ref", "HEAD").decode().strip()
        hits, n_files = scan_files(args.repo, markers)
        n_commits = 0
        if not args.no_history:
            more, n_commits = scan_history(args.repo, markers)
            hits += more
    except (RuntimeError, OSError) as e:
        print(f"check_public: {e}", file=sys.stderr)
        return 2
    scope = f"{len(markers)} markers, {n_files} tracked files"
    scope += "" if args.no_history else f", {n_commits} commit{'s' if n_commits != 1 else ''} on {branch}"
    for h in hits:
        print(h)
    if hits:
        print(f"check_public: {len(hits)} hit{'s' if len(hits) != 1 else ''} ({scope})")
        return 1
    print(f"check_public: no hits ({scope})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
