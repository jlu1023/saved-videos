# saved-videos

[![tests](https://github.com/jlu1023/saved-videos/actions/workflows/tests.yml/badge.svg)](https://github.com/jlu1023/saved-videos/actions/workflows/tests.yml)

Turn a backlog of saved TikToks, Instagram posts and YouTube videos into short review cards
you can read in a minute, keep the useful ones filed by topic, and export a digest.

![First page of a sample digest made from four public YouTube videos](docs/sample/digest.png)

Sample output from four public YouTube videos: [HTML](docs/sample/digest.html) ·
[PDF](docs/sample/digest.pdf).

## The problem

Saving a video is easy; getting anything out of it later is not. A few hundred saved
TikToks, Reels and Watch Later videos hide recipes, places, techniques and products, and the
only way to find them again is to rewatch everything. This tool reads each video for you: it
turns the video into text, has Claude write a short card (title, summary, the concrete details
such as quantities, steps, addresses and prices, and a keep-or-drop suggestion), and puts the
cards into one Markdown note per batch. You tick what to keep; `file` moves the keepers into one
note per topic. The notes are plain Markdown, so they work well inside an Obsidian vault.

## How it works

```mermaid
flowchart LR
    A["Browser harvest<br/>harvest.js"] --> Q
    B["TikTok or Instagram<br/>data export"] --> Q
    C["Google Takeout<br/>YouTube playlists"] --> Q
    D["Public playlist<br/>add --playlist"] --> Q
    Q[("Queue<br/>SQLite")] --> F["fetch<br/>yt-dlp, paced"]
    F --> S{"speech?"}
    S -->|"subtitles"| T["transcript"]
    S -->|"no subtitles"| W["faster-whisper<br/>on your machine"]
    W --> T
    S -->|"little speech"| R["5 still frames"]
    F -->|"photo post"| I["every slide<br/>1000 px"]
    T --> K["card<br/>one claude -p call"]
    R --> K
    I --> K
    K --> N["batch note<br/>tick keep or drop"]
    N -->|"file"| P["one note per topic"]
    N -->|"export"| E["HTML, Word or PDF digest"]
```

- **Text first.** Platform subtitles when they exist; otherwise local
  [faster-whisper](https://github.com/SYSTRAN/faster-whisper); when there is almost no speech,
  five still frames that Claude reads. The caption or description always goes in too, because
  creators put recipes, addresses and prices there.
- **Photo posts too.** TikTok slideshows, which yt-dlp cannot read, are read from the post's
  page, logged out. Every slide is downloaded and shrunk to 1000 px on its long side, and Claude
  reads them all in the one card call.
- **Gentle on YouTube.** A YouTube video with subtitles is never downloaded: only its metadata
  and one subtitle track. Without subtitles only the audio is fetched. A small video copy is
  fetched only for a Short with almost no speech, for the frames.
- **One lean Claude call per video.** Headless `claude -p` with a JSON schema, on your own
  Claude Code login. Media is deleted as soon as its card exists; only text is kept.
- **Resumable and safe to rerun.** Every step is idempotent. The batch note is rewritten after
  each card so you can review while `run` is going, and your ticks and topic edits are read back
  before every rewrite, so they are never lost.

## What a card costs

`claude -p` with its default settings loads every tool definition, plugin hook and setting
into each call. Measured on sonnet (input tokens per card):

| Case | Input tokens |
|---|---|
| `claude -p` with default flags | about 39,000 |
| With this tool's flags, a short video with subtitles | about 2,100 |
| A long YouTube video (18 min 40 s, 12 chapters) | about 8,500 |
| A Short with no speech (5 frames read by Claude) | about 8,800 |
| A TikTok slideshow of 10 slides (all read by Claude) | about 21,500 |

The flags: `--tools ""` (about 25,000 tokens of tool definitions gone; frames get only the Read
tool, limited to that video's frame folder), `--setting-sources ""` (no plugins, hooks or
memory), `--strict-mcp-config` (no MCP servers), `--disable-slash-commands`,
`--no-session-persistence`, a short `--system-prompt`, and `--json-schema` for the card.
`--bare` would do some of this but works only with API-key logins. The four sample cards above
took 18,582 input tokens in all (1,876 to 8,468 each).

## Setup

You need Python 3.11 or newer (developed on 3.12), ffmpeg, Node.js 22 or newer (for YouTube),
and [Claude Code](https://docs.anthropic.com/en/docs/claude-code) logged in.

```
git clone https://github.com/jlu1023/saved-videos
cd saved-videos

# Windows
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt

# macOS and Linux
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

- **ffmpeg** on PATH: `winget install Gyan.FFmpeg`, `brew install ffmpeg` or
  `sudo apt install ffmpeg`.
- **Node.js 22+** on PATH, for YouTube. yt-dlp needs a JavaScript runtime to solve YouTube's
  player challenges; this tool switches yt-dlp to node whenever `node --version` works, and the
  solver scripts come from the `yt-dlp-ejs` package in `requirements.txt`. If YouTube starts
  failing after an upgrade, upgrade both together: `pip install -U "yt-dlp[default]" yt-dlp-ejs`.
- **Claude Code** (`claude`), logged in once. Cards use your normal Claude plan.
- **Settings:** copy `config.example.toml` to `config.toml` (gitignored) and set at least
  `output_dir`, the folder the notes go in. Every key is documented in the example file:

  | Key | Default | Meaning |
  |---|---|---|
  | `output_dir` | `./output` | where the notes go, for example a folder in your Obsidian vault |
  | `inbox_dir` | `inbox` | batch notes to review |
  | `topics_dir` | `topics` | one folder per topic |
  | `topic_note_name` | `Saved videos.md` | the note filed cards are added to |
  | `archive_dir` | `archive` | reviewed batch notes |
  | `whisper_model` | `small` | a faster-whisper model name (downloaded on first use, about 460 MB) or a model folder |
  | `claude_model` | `sonnet` | model for the cards |
  | `extra_topics` | `[]` | topics to offer besides the folders already in `topics_dir` |

  To keep unreviewed cards out of your notes, point `inbox_dir` and `archive_dir` at a folder
  outside `output_dir`: an absolute path is used as it is, while `topics_dir` stays inside
  `output_dir`.

  Command-line flags win over `config.toml`, which wins over the defaults: `--config FILE`,
  `--output-dir DIR` and `--data DIR` go before the command, `--model M` after `run`.
  `status` prints which settings file is in use.

### As a Claude Code plugin

The repository is also a Claude Code plugin with one skill, `/saved-videos:saved`, which walks
through setup, collects links from a collection page in your browser (with Claude in Chrome),
runs batches in the background, and files or exports them:

```
/plugin marketplace add jlu1023/saved-videos
/plugin install saved-videos@saved-videos
```

(or `/plugin install saved-videos --marketplace jlu1023/saved-videos` on Claude Code 2.1.275 or
later). The plugin copy is replaced on every update, so keep your working clone (with its
`.venv`, `config.toml` and `data/`) elsewhere and point the skill at it with the
`SAVED_VIDEOS_HOME` environment variable.

## Usage

Run every command as `python -m saved_videos <command>` with the venv's Python
(`.venv\Scripts\python` on Windows, `.venv/bin/python` elsewhere).

| Command | Does |
|---|---|
| `add --batch NAME URL...` | queue links (`--file links.txt` for a list, `--source chrome` to label them, `--topic NAME` for a default topic) |
| `add --batch NAME --playlist URL` | queue a public TikTok collection, or a public or unlisted YouTube playlist |
| `import PATH [--batch NAME]` | read a TikTok or Instagram data export, or a Google Takeout of YouTube playlists (zip, folder or file) |
| `run [--batch NAME] [--limit N] [--platform tiktok\|instagram\|youtube] [--model M]` | fetch, extract and card everything queued; safe to stop and rerun |
| `status` | settings in use, then counts per batch and state, and where each batch note is |
| `file BATCH` | ticked cards go to `<topics_dir>/<Topic>/<topic_note_name>`, unticked ones are dropped, the note moves to `<archive_dir>/` |
| `retry BATCH` | queue the failed items again |
| `export (BATCH \| --all) [--format html\|docx\|pdf] [--kept-only] [--out PATH]` | a digest of cards grouped by topic |

A card in a batch note looks like this; untick it to drop it, or edit `topic::` to file it
somewhere else:

```
### Crispy chilli oil noodles
- [x] keep <!-- sv:tiktok:7312345678901234567 -->
topic:: Cooking
[@creator on TikTok](https://...) · saved 4 Mar 2026 · from subtitles
A ten-minute noodle bowl: hot oil poured over chilli flakes and garlic.
- 200 g wheat noodles
- 60 ml neutral oil
Claude: keep (clear recipe with quantities)
```

Failed items are listed under `## Couldn't fetch` with the reason. Topics offered to Claude are
the folders already in `topics_dir` plus `extra_topics`; otherwise Claude picks a short one.

**A default topic for a batch.** `add --batch NAME --file links.txt --topic Philosophy` stores
`Philosophy` with each new item, and the card step asks Claude to file every one of them under it
unless a post is clearly unrelated (then Claude picks a topic as usual). It is a good way to start
a new topic from one collection. The name is kept as you typed it, or spelt like an existing
topic folder with the same letters; items already queued in an earlier batch keep their own.

### Ways in

Three ways to get the links, side by side:

| | (1) Claude in Chrome | (2) Your browser console | (3) Data export or Takeout |
|---|---|---|---|
| **Needs** | Claude Code with Claude in Chrome | any desktop browser | a download from the platform (can take days) |
| **You do** | ask `/saved-videos:saved collect <page URL>` | open the page, paste `harvest/harvest.js` into the console (F12), wait for `window.__svStatus()` to say `done`, then run `window.__svSave()` | request the export in JSON (see below) |
| **The tool does** | runs `harvest.js` in the page, reads the links with `window.__svChunk(0)`, `(1)`, ... and queues them | your browser downloads `links.txt`; then `add --batch NAME --file links.txt --source chrome` | `import <zip>` |
| **Covers** | collections, Favourites, profiles, Saved, playlists including Watch Later and Liked | the same | TikTok and Instagram saves **and likes**, YouTube playlists |

**The harvest (ways 1 and 2).** Open the TikTok collection or Favourites page, the Instagram Saved
page or a saved collection, or a YouTube playlist page (Watch Later is
`youtube.com/playlist?list=WL`, Liked videos is `youtube.com/playlist?list=LL`) in your own
logged-in browser and run `harvest/harvest.js` in it (Chrome's console may ask you to type
`allow pasting` first). It prints a one-line hint, then scrolls to
the end by itself, waiting about 3 seconds at the bottom for more posts to load, and makes one slow
pass from the top to the bottom, because Instagram's grid unloads rows it has scrolled past. On
TikTok it reads only the collection or profile grid (the notifications panel in the header holds
video links too) and collects photo posts as well as videos. `window.__svSave()` downloads every
link as `links.txt`, one per line, with no extension or clipboard permission needed.
`window.__svChunk(0)`, `window.__svChunk(1)` and so on return the same links in pieces under 950
characters each, for tools such as Claude in Chrome that cut longer text at 1000 characters.

**A public or unlisted YouTube playlist** needs no browser:
`add --batch NAME --playlist "https://www.youtube.com/playlist?list=..."`. Watch Later and Liked
videos are private, so use the browser harvest for those.

**From the official data export** (the only way to get TikTok and Instagram likes):

- TikTok: Settings and privacy > Account > Download your data. Choose **JSON** (not TXT), then
  `import <zip>`. Favourites go to batch `tiktok-favourites`, likes to `tiktok-likes`.
- Instagram: Accounts Centre > Your information and permissions > Download your information.
  Choose "Some of your information", tick Saved and Likes, format **JSON** (not HTML), all time,
  low media quality, then `import <zip>`. Saved posts go to `instagram-saved` (collection names
  kept as the source), liked posts to `instagram-liked`.
- YouTube: takeout.google.com, deselect all, tick "YouTube and YouTube Music", and under "All
  YouTube data included" keep only **playlists**, then `import <zip>`. Watch later goes to
  `youtube-watch-later`, Liked videos to `youtube-liked`, other playlists to `youtube-playlists`.

Watch history, shares, messages and liked comments in an export are counted but never queued.

### Instagram works logged out

Public Instagram posts are fetched without any account. For each post the tool reads Instagram's
public embed page (`instagram.com/p/<code>/embed/captioned/`), which gives the caption, the
creator and the video, or the photo, or every item of a carousel. Videos are transcribed like
any other; photos and carousels go to Claude as images. When the embed page has no video link,
yt-dlp tries the post, still logged out. A post only your account can see (a private account you
follow, an age-restricted post) cannot be fetched this way.

**Optional: your own cookies.** If you want those posts too, you can export your Instagram
cookies with a cookies.txt browser extension (Netscape format) and save the file as
`data/cookies.txt`. It is never required: it is used only after the logged-out ways have failed
for a post (never after a rate limit), only by yt-dlp, and only for Instagram. This project never
opens, prints or copies it, and it is gitignored. YouTube and TikTok never get a cookie file
from this tool.

## Export

```
python -m saved_videos export tiktok-recipes                       # HTML
python -m saved_videos export --all --kept-only --format pdf
python -m saved_videos export yt-watch-later --format docx --out watch-later.docx
```

The digest groups cards by topic and shows each card's title, platform and creator, link,
summary and details. It reads your latest ticks from the batch notes first, so `--kept-only`
matches what you ticked. By default it is written to `<output_dir>/exports/<batch>.<ext>`.

- **html**: one self-contained file with inline CSS and a print style; nothing is loaded from
  the web.
- **docx**: a Word document with headings, bullet lists and real links (python-docx).
- **pdf**: the HTML printed by a headless Edge, Chrome or Chromium found on Windows, macOS or
  Linux, so Chinese, Japanese and Korean text renders with your system fonts. The browser runs
  with a fresh temporary profile and no header or footer. With no browser found, the error
  suggests html or docx; set `SAVED_VIDEOS_BROWSER` to a browser's full path to choose one.

## Platform rules and account risk

- **Bulk downloading breaks TikTok's and Instagram's terms of service**, and YouTube's terms
  restrict downloading too. Using this tool can get an account rate-limited, challenged or
  restricted. It is meant for working through videos you saved yourself, for personal use.
- **Nothing is fetched through your accounts** unless you choose to add an Instagram
  `cookies.txt`. That file is your logged-in session: keep it private and never share or commit
  it.
- **Keep the slow pacing.** The tool waits 3 to 6 seconds between TikToks, 20 to 40 seconds
  between Instagram posts and 3 to 8 seconds between YouTube videos, and stops a platform's run
  on a rate limit, an Instagram login wall or a YouTube bot check, leaving the rest queued. Do not
  shorten the waits, and give it a few hours before trying again.
- Cards are summaries written by a language model from captions and transcripts that may be
  misheard; check a detail against the video before relying on it.
- **Use at your own risk.** The software comes with no warranty (see the licence).

## Known limits

- The Google Takeout importer has not yet seen a real export. Its layout comes from Google's
  Data Portability schema reference and reports from people importing these files into
  Invidious and FreeTube, and it is tested on hand-made fixtures in both layouts.
- `harvest/harvest.js` was first run on live TikTok, Instagram and YouTube pages in December
  2026. The problems found there (stopping before the bottom of an Instagram grid, rows skipped
  where Instagram unloads them, TikTok notification links, chunks cut at 1000 characters, photo
  posts not collected) are fixed and covered by the node harness against fake grids, but the
  fixed version has not been rerun on the live sites yet. Page layouts change, so it may need
  adjusting again.
- The TikTok and Instagram export importers are tested on hand-made fixtures that follow the
  documented key names (older and newer TikTok keys, Instagram saved, liked and collections).
- The live smoke tests recorded in `docs/SPEC.md` covered public TikToks and YouTube. Instagram
  as a guest was tested live on 5 public posts in December 2026: 4 videos (3 from the embed page,
  1 through yt-dlp) and 1 carousel of 8 photos, with no login wall. Instagram limits logged-out
  visitors more tightly than TikTok; how many posts a run gets through before a wall is not
  known yet. The optional `cookies.txt` fallback is covered only by unit tests.
- An Instagram carousel that mixes photos and videos is carded from its images (each video item
  gives its cover picture), so speech in those videos is not heard. A carousel of videos only is
  carded from its first video. Videos from the embed page come at full quality (about 13 MB for
  a 90-second reel), larger than yt-dlp's small format.
- The full pipeline has only been run on Windows. CI runs the tests on Ubuntu and Windows;
  macOS is untested, including the browser search for PDF export.
- `whisper_model = "small"` (download by name on first use) has not been exercised here; the
  pipeline was run with a model folder already on disk.
- Whisper transcribes at most the first hour of a video, and transcripts over 48,000 characters
  are cut; the card then says how much it covers.
- Downloads depend on yt-dlp keeping up with the platforms: versions are pinned to the ones
  tested, and a platform change can break fetching until yt-dlp is upgraded.
- TikTok photo posts do not go through yt-dlp (it cannot read them): the tool reads the data
  TikTok embeds in the post page, which TikTok can change at any time. Tested live, logged out,
  on 3 public photo posts (19 slides) in December 2026. TikTok's JavaScript challenge page is not
  solved: when it appears, the TikTok run stops and the rest stays queued. Long slideshows cost
  more to card (about 2,000 input tokens per slide).

## Tests

```
python -m pytest
```

No network, `claude` CLI, `config.toml` or notes folder is needed: the card step runs against a
fake `claude`, the export tests write to temporary folders (the PDF test is skipped when no
browser is found), `harvest.js` runs in node against a fake grid (skipped without node), and the
ffmpeg tests are skipped without ffmpeg. CI runs the suite on Ubuntu and Windows with Python
3.12 (`.github/workflows/tests.yml`).

`scripts/check_public.py` is a leak check for publishing a fork: it reads private markers (one
per line) from the gitignored `private/leak-markers.txt` and searches every tracked file's path
and content plus the current branch's commit messages and author details. Design notes are in
`docs/SPEC.md`.

## Licence

MIT, see [LICENSE](LICENSE).
