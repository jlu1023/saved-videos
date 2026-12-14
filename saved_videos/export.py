"""`export`: a digest of cards grouped by topic, as HTML, Word (.docx) or PDF.

- html: one self-contained file with inline CSS and a print style; no scripts, fonts or
  images are fetched from anywhere.
- docx: written with python-docx.
- pdf: the same HTML printed by a headless Edge, Chrome or Chromium found on this machine
  (`--headless --print-to-pdf`), so CJK text renders with the system's own fonts. The browser
  runs with a fresh, temporary profile: it never sees the user's browsing data.

Each card shows its title, platform and creator, link, summary and details. Before exporting,
tick and topic edits in each batch note are read back into the queue, as `run` and `file` do.
"""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import config, render, store

FORMATS = ("html", "docx", "pdf")
CARD_STATUSES = ("carded", "filed", "dropped")
PDF_TIMEOUT_S = 120
NO_BROWSER = ("PDF export needs Microsoft Edge, Google Chrome or Chromium, and none was found. "
              "Export with --format html or --format docx instead, or set SAVED_VIDEOS_BROWSER "
              "to the browser's full path.")
_XML_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")


class ExportError(Exception):
    pass


@dataclass
class Entry:
    key: str
    topic: str
    title: str
    platform: str  # display name: TikTok, Instagram, YouTube
    creator: str | None  # "@handle" on TikTok and Instagram, the channel name on YouTube
    url: str
    summary: str
    details: list[str] = field(default_factory=list)
    keep: bool = True

    @property
    def byline(self) -> str:
        return f"{self.platform} · {self.creator}" if self.creator else self.platform


def _clean(text) -> str:
    return _XML_BAD.sub("", render._one_line(str(text or "")))


def entry(row: dict) -> Entry:
    card = json.loads(row["card_json"])
    platform = render.PLATFORM_NAME.get(row["platform"], row["platform"])
    creator = None
    if row.get("uploader"):
        creator = _clean(row["uploader"]) if row["platform"] == "youtube" else f"@{_clean(row['uploader'])}"
    return Entry(
        key=row["key"],
        topic=_clean(row.get("topic")) or "Unsorted",
        title=_clean(render.card_title(row)),
        platform=platform,
        creator=creator,
        url=row["url"],
        summary=_clean(card.get("summary")),
        details=[d for d in (_clean(x) for x in card.get("details") or []) if d],
        keep=bool(row.get("keep")),
    )


def collect(conn, cfg: config.Config, batch: str | None = None, kept_only: bool = False) -> list[Entry]:
    """Cards in one batch (or every batch), oldest first, after reading back note edits."""
    for b in ([batch] if batch else store.batches(conn)):
        render.sync_edits(conn, cfg, b)
    rows = [r for r in store.rows(conn, batch, CARD_STATUSES) if r.get("card_json")]
    if kept_only:
        rows = [r for r in rows if r.get("keep")]
    return [entry(r) for r in rows]


def grouped(entries: list[Entry]) -> list[tuple[str, list[Entry]]]:
    groups: dict[str, list[Entry]] = {}
    for e in entries:
        groups.setdefault(e.topic, []).append(e)
    return [(t, groups[t]) for t in sorted(groups, key=str.lower)]


def title_for(batch: str | None) -> str:
    return f"Saved videos: {batch}" if batch else "Saved videos: all batches"


def summary_line(entries: list[Entry], kept_only: bool, now: datetime) -> str:
    n, topics = len(entries), len({e.topic for e in entries})
    line = (f"{n} card{'s' if n != 1 else ''} in {topics} topic{'s' if topics != 1 else ''}"
            f" · exported {now.day} {now:%b %Y}")
    return line + (" · kept cards only" if kept_only else "")


def _link_text(url: str) -> str:
    return re.sub(r"^https?://(www\.)?", "", url)


def _safe_href(url: str) -> str:
    return url if re.match(r"^https?://", url or "") else "#"


# ---------- HTML ----------

CSS = """
:root {
  --ink: #1c1b19; --muted: #6b6760; --rule: #e4e0d8; --paper: #ffffff; --desk: #f4f1ea;
  --accent: #a3401c; --tiktok: #111111; --instagram: #b1306b; --youtube: #c4302b;
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body {
  margin: 0; background: var(--desk); color: var(--ink);
  font: 16px/1.6 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial,
    "Noto Sans", "PingFang SC", "Hiragino Sans", "Microsoft YaHei", "Yu Gothic", "Malgun Gothic",
    "Noto Sans CJK SC", "Noto Sans CJK JP", sans-serif;
}
main { max-width: 46rem; margin: 2.5rem auto; padding: 3rem 3.25rem 3.5rem; background: var(--paper);
  border: 1px solid var(--rule); border-radius: 6px; }
header { border-bottom: 2px solid var(--ink); padding-bottom: 1.25rem; margin-bottom: 0.5rem; }
.kicker { margin: 0 0 .35rem; font-size: .75rem; letter-spacing: .14em; text-transform: uppercase;
  color: var(--accent); font-weight: 600; }
h1 { margin: 0; font-size: 2rem; line-height: 1.2; letter-spacing: -0.01em; }
.meta { margin: .5rem 0 0; color: var(--muted); font-size: .9rem; }
nav ol { list-style: none; margin: 1rem 0 0; padding: 0; display: flex; flex-wrap: wrap; gap: .35rem .5rem; }
nav li { font-size: .82rem; }
nav a { color: var(--ink); text-decoration: none; border: 1px solid var(--rule); border-radius: 99px;
  padding: .1rem .6rem; display: inline-block; }
nav a span { color: var(--muted); margin-left: .25rem; }
section { margin-top: 2.25rem; }
h2 { font-size: .8rem; letter-spacing: .14em; text-transform: uppercase; color: var(--muted);
  margin: 0 0 .25rem; padding-bottom: .4rem; border-bottom: 1px solid var(--rule); }
h2 .count { font-weight: 400; margin-left: .35rem; }
article { padding: 1.1rem 0 1.2rem; border-bottom: 1px solid var(--rule); }
article:last-child { border-bottom: 0; }
h3 { margin: 0; font-size: 1.15rem; line-height: 1.35; }
.byline { margin: .2rem 0 0; font-size: .85rem; color: var(--muted); }
.platform { font-weight: 600; }
.platform.tiktok { color: var(--tiktok); }
.platform.instagram { color: var(--instagram); }
.platform.youtube { color: var(--youtube); }
.link { margin: .15rem 0 .6rem; font-size: .8rem; }
.link a { color: var(--accent); text-decoration: none; word-break: break-all; }
.link a:hover { text-decoration: underline; }
.summary { margin: 0; }
.details { margin: .55rem 0 0; padding-left: 1.15rem; }
.details li { margin: .15rem 0; }
.details li::marker { color: var(--accent); }
footer { margin-top: 2rem; color: var(--muted); font-size: .75rem; }
@media (max-width: 40rem) {
  main { margin: 0; padding: 1.75rem 1.25rem; border: 0; border-radius: 0; }
}
@page { size: A4; margin: 16mm 15mm 18mm; }
@media print {
  body { background: #fff; font-size: 10.5pt; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
  main { max-width: none; margin: 0; padding: 0; border: 0; }
  nav a { border-color: #ccc; }
  section { margin-top: 1.4rem; }
  h2 { break-after: avoid; page-break-after: avoid; }
  article { break-inside: avoid; page-break-inside: avoid; }
  .link a { color: var(--ink); }
}
""".strip()


def _slug(text: str, used: set[str]) -> str:
    base = re.sub(r"[^\w]+", "-", text.lower(), flags=re.U).strip("-") or "topic"
    slug, n = f"t-{base}", 2
    while slug in used:
        slug, n = f"t-{base}-{n}", n + 1
    used.add(slug)
    return slug


def to_html(entries: list[Entry], title: str, kept_only: bool = False, now: datetime | None = None) -> str:
    now = now or datetime.now()
    esc = html.escape
    groups = grouped(entries)
    used: set[str] = set()
    ids = {topic: _slug(topic, used) for topic, _ in groups}
    out = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{esc(title)}</title>",
        f"<style>\n{CSS}\n</style>",
        "</head>",
        "<body>",
        "<main>",
        "<header>",
        '<p class="kicker">Saved videos digest</p>',
        f"<h1>{esc(title)}</h1>",
        f'<p class="meta">{esc(summary_line(entries, kept_only, now))}</p>',
    ]
    if len(groups) > 1:
        out.append("<nav><ol>")
        out += [f'<li><a href="#{ids[t]}">{esc(t)}<span>{len(items)}</span></a></li>' for t, items in groups]
        out.append("</ol></nav>")
    out.append("</header>")
    for topic, items in groups:
        out.append(f'<section id="{ids[topic]}">')
        out.append(f'<h2>{esc(topic)}<span class="count">{len(items)}</span></h2>')
        for e in items:
            plat = esc(e.platform)
            byline = f'<span class="platform {plat.lower()}">{plat}</span>'
            if e.creator:
                byline += f" · {esc(e.creator)}"
            out += [
                "<article>",
                f"<h3>{esc(e.title)}</h3>",
                f'<p class="byline">{byline}</p>',
                f'<p class="link"><a href="{esc(_safe_href(e.url))}">{esc(_link_text(e.url))}</a></p>',
                f'<p class="summary">{esc(e.summary)}</p>',
            ]
            if e.details:
                out.append('<ul class="details">')
                out += [f"<li>{esc(d)}</li>" for d in e.details]
                out.append("</ul>")
            out.append("</article>")
        out.append("</section>")
    out += [
        "<footer>Summaries were written by Claude from each video's caption and transcript;"
        " check details against the video before relying on them.</footer>",
        "</main>",
        "</body>",
        "</html>",
    ]
    return "\n".join(out) + "\n"


# ---------- DOCX ----------

def _hyperlink(paragraph, url: str, text: str) -> None:
    from docx.opc.constants import RELATIONSHIP_TYPE
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    r_id = paragraph.part.relate_to(url, RELATIONSHIP_TYPE.HYPERLINK, is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), r_id)
    run = OxmlElement("w:r")
    props = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "A3401C")
    props.append(color)
    size = OxmlElement("w:sz")
    size.set(qn("w:val"), "18")
    props.append(size)
    run.append(props)
    t = OxmlElement("w:t")
    t.text = text
    t.set(qn("xml:space"), "preserve")
    run.append(t)
    link.append(run)
    paragraph._p.append(link)


def write_docx(path: Path, entries: list[Entry], title: str, kept_only: bool = False,
               now: datetime | None = None) -> Path:
    from docx import Document
    from docx.shared import Pt, RGBColor

    now = now or datetime.now()
    muted = RGBColor(0x6B, 0x67, 0x60)
    doc = Document()
    props = doc.core_properties
    props.title, props.author, props.last_modified_by, props.comments = title, "saved-videos", "saved-videos", ""
    props.created = props.modified = now
    doc.styles["Normal"].font.size = Pt(10.5)

    doc.add_heading(title, level=0)
    meta = doc.add_paragraph().add_run(summary_line(entries, kept_only, now))
    meta.font.color.rgb = muted
    for topic, items in grouped(entries):
        doc.add_heading(f"{topic} ({len(items)})", level=1)
        for e in items:
            doc.add_heading(e.title, level=2)
            by = doc.add_paragraph()
            by.paragraph_format.space_after = Pt(0)
            run = by.add_run(e.byline)
            run.italic = True
            run.font.color.rgb = muted
            link = doc.add_paragraph()
            _hyperlink(link, _safe_href(e.url), _link_text(e.url))
            doc.add_paragraph(e.summary)
            for d in e.details:
                doc.add_paragraph(d, style="List Bullet")
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    return path


# ---------- PDF ----------

def browser_candidates(platform: str | None = None, env=None) -> list[str]:
    """Places Edge, Chrome and Chromium usually live, most likely first."""
    platform = platform or sys.platform
    env = os.environ if env is None else env
    if platform == "win32":
        roots = [env.get(k) for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
        rels = [r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe",
                r"Chromium\Application\chrome.exe"]
        found = [str(Path(root) / rel) for rel in rels for root in roots if root]
        return found + ["msedge", "chrome"]
    if platform == "darwin":
        apps = ["Google Chrome.app/Contents/MacOS/Google Chrome",
                "Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                "Chromium.app/Contents/MacOS/Chromium"]
        home = env.get("HOME")
        return ([f"/Applications/{a}" for a in apps]
                + ([f"{home}/Applications/{a}" for a in apps] if home else []))
    return ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
            "microsoft-edge", "microsoft-edge-stable"]


def find_browser(platform: str | None = None, env=None, which=shutil.which, isfile=os.path.isfile) -> str | None:
    env = os.environ if env is None else env
    override = env.get("SAVED_VIDEOS_BROWSER")
    if override:
        return override if isfile(override) else which(override)
    for c in browser_candidates(platform, env):
        if "/" in c or "\\" in c:  # a file path, else a command name on PATH
            if isfile(c):
                return c
        else:
            hit = which(c)
            if hit:
                return hit
    return None


def print_command(browser: str, src: Path, target: Path, profile: Path, no_sandbox: bool = False) -> list[str]:
    cmd = [browser, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
           "--disable-extensions", "--disable-sync", f"--user-data-dir={profile}",
           "--no-pdf-header-footer", "--print-to-pdf-no-header", f"--print-to-pdf={target}"]
    if no_sandbox:
        cmd.append("--no-sandbox")
    return cmd + [src.as_uri()]


def _wait_for(path: Path, seconds: float = 10.0) -> bool:
    deadline = time.monotonic() + seconds
    last = -1
    while time.monotonic() < deadline:
        size = path.stat().st_size if path.exists() else 0
        if size > 0 and size == last:
            return True
        last = size
        time.sleep(0.25)
    return path.exists() and path.stat().st_size > 0


def write_pdf(path: Path, html_text: str, browser: str | None = None, run=subprocess.run,
              wait: float = 10.0) -> Path:
    browser = browser or find_browser()
    if not browser:
        raise ExportError(NO_BROWSER)
    with tempfile.TemporaryDirectory(prefix="saved-videos-pdf-", ignore_cleanup_errors=True) as tmp:
        tmp = Path(tmp)
        src, target = tmp / "digest.html", tmp / "digest.pdf"
        src.write_text(html_text, encoding="utf-8")
        # Linux containers often cannot start Chrome's sandbox; the page is our own static HTML.
        attempts = [False, True] if sys.platform.startswith("linux") else [False]
        err = ""
        for no_sandbox in attempts:
            cmd = print_command(browser, src, target, tmp / f"profile-{int(no_sandbox)}", no_sandbox)
            try:
                p = run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=PDF_TIMEOUT_S)
            except FileNotFoundError:
                raise ExportError(f"Couldn't start {browser}. {NO_BROWSER}")
            except subprocess.TimeoutExpired:
                raise ExportError(f"{browser} took over {PDF_TIMEOUT_S} s to print the PDF. "
                                  "Try --format html and print it from a browser instead.")
            if _wait_for(target, wait):
                path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(target, path)
                return path
            err = ((p.stderr or "") + (p.stdout or "")).strip()[-300:]
    raise ExportError(f"{browser} did not write a PDF{': ' + err if err else ''}. "
                      "Try --format html or --format docx instead.")


# ---------- entry point ----------

def default_path(cfg: config.Config, batch: str | None, fmt: str, kept_only: bool) -> Path:
    name = (batch or "all-batches") + ("-kept" if kept_only else "")
    return cfg.output_dir / "exports" / f"{name}.{fmt}"


def export(conn, cfg: config.Config, batch: str | None, fmt: str = "html", kept_only: bool = False,
           out: str | os.PathLike | None = None, now: datetime | None = None) -> tuple[Path | None, int]:
    """Write the digest. Returns (path, number of cards); (None, 0) when there is nothing to export."""
    if fmt not in FORMATS:
        raise ExportError(f"Unknown format {fmt!r}: use one of {', '.join(FORMATS)}.")
    entries = collect(conn, cfg, batch, kept_only)
    if not entries:
        return None, 0
    if out is None:
        path = default_path(cfg, batch, fmt, kept_only)
    else:
        path = Path(out)
        if path.is_dir():
            path = path / default_path(cfg, batch, fmt, kept_only).name
    title = title_for(batch)
    if fmt == "docx":
        write_docx(path, entries, title, kept_only, now)
    else:
        text = to_html(entries, title, kept_only, now)
        if fmt == "html":
            config.atomic_write(path, text)
        else:
            write_pdf(path, text)
    return path, len(entries)
