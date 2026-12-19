# saved-videos: design spec

Turn a backlog of saved and liked TikToks, Instagram posts and YouTube videos (Watch Later,
Liked, playlists) into short review cards in Markdown notes, so they can be cleared without
rewatching, and file the useful ones by topic. Everything runs on your own machine: the only
outside calls are the downloads (yt-dlp) and one headless `claude -p` call per video on your
own Claude Code login.

## Design decisions

- **Review in a note.** Every card lands in `<output_dir>/<inbox_dir>/<batch>.md`; the reviewer
  ticks keep or unticks to drop; `file <batch>` moves the ticked ones into
  `<output_dir>/<topics_dir>/<Topic>/<topic_note_name>`. The notes are plain Markdown and work
  well inside an Obsidian vault, but no vault is required.
- **Link lists** come from (1) a browser snippet that scrolls a collection or playlist page in
  the user's own logged-in browser (main path), (2) the official TikTok or Instagram data export
  in JSON (covers likes), (3) a Google Takeout of YouTube playlists, or (4) yt-dlp flat
  extraction of a public playlist or collection.
- **Text** comes from platform subtitles, else local faster-whisper, else (little speech) still
  frames that Claude reads. The post caption is always included: creators put recipes,
  addresses and prices there.
- **Cards** are written by headless `claude -p`, with flags that strip Claude Code's per-call
  overhead (see "card" below).
- **Downloaded media is deleted** once a card exists; only text is kept.
- **Settings** live in a gitignored `config.toml` at the repository root; precedence is
  command-line flags, then `config.toml`, then defaults.

## Requirements and platform notes

- Python 3.11 or newer (developed on 3.12; `tomllib` is used), in a venv at `.venv`.
- ffmpeg on PATH. faster-whisper must be fed a numpy array (16 kHz mono float32 decoded with
  ffmpeg): some PyAV builds reject `metadata_errors` when given a file path.
- `claude` CLI (Claude Code), logged in. `--bare` is unusable with an OAuth (subscription)
  login, so the other flags below do the stripping. Plugin SessionStart hooks can inject large
  context into every call: `--setting-sources ""` turns them off.
- Windows: every subprocess call uses `encoding="utf-8", errors="replace"`, never `text=True`
  alone (the default code page garbles non-ASCII output).
- Notes are written atomically (temp file + `os.replace`). The tool never runs git in the
  output folder.
- Everything is fetched logged out by default (see "Instagram" below). Chrome on Windows blocks
  yt-dlp's `--cookies-from-browser` (app-bound encryption), so a user who wants Instagram posts
  only their account can see exports an optional `data/cookies.txt` with a browser extension.
  Nothing in this project ever opens, prints or copies that file; only yt-dlp reads it.

## Layout

```
saved_videos/      cli.py config.py store.py ids.py importers.py takeout.py fetch.py youtube.py
                   tiktok.py guest.py images.py extract.py card.py render.py filing.py export.py
harvest/harvest.js browser snippet: auto-scroll a collection page, collect post links
skills/saved/      Claude Code skill (/saved); .claude-plugin/ holds the plugin manifests
scripts/           check_public.py: leak check before publishing
tests/             pytest, fixtures/
config.toml        GITIGNORED personal settings (config.example.toml documents every key)
data/              GITIGNORED: state.db, media/, cookies.txt, logs
```

Run as `python -m saved_videos <command>` with the venv's Python.

## Settings (`config.toml`)

| Key | Default | Meaning |
|---|---|---|
| `output_dir` | `./output` | folder the notes go in |
| `inbox_dir` | `inbox` | batch notes, inside `output_dir` |
| `topics_dir` | `topics` | one folder per topic, inside `output_dir` |
| `topic_note_name` | `Saved videos.md` | the note filed cards are appended to |
| `archive_dir` | `archive` | reviewed batch notes, inside `output_dir` |
| `whisper_model` | `small` | a faster-whisper model name (downloaded on first use) or a model folder |
| `claude_model` | `sonnet` | model for `claude -p` |
| `extra_topics` | `[]` | topics offered besides the folders already in `topics_dir` |

Relative paths in the file are read from the file's folder. Topics offered to Claude are the
subfolder names of `topics_dir` (hidden and `_`-prefixed folders skipped) plus `extra_topics`.
Flags: `--config FILE`, `--output-dir DIR`, `--data DIR`, and `run --model M`. Unknown keys and
wrong types are errors with a readable message. Tests never read a real `config.toml`.

## Commands

| Command | Does |
|---|---|
| `add --batch NAME (URL... or --file F) [--source chrome] [--topic NAME]` | queue links; `--topic` stores a default topic with each new item |
| `add --batch NAME --playlist URL` | queue a public TikTok collection, or a public or unlisted YouTube playlist, via yt-dlp flat extraction |
| `import PATH [--batch NAME]` | read a TikTok or Instagram export, or a Google Takeout of YouTube playlists (zip, folder or file); default batch names like `tiktok-favourites`, `tiktok-likes`, `instagram-saved`, `instagram-liked`, `youtube-playlists`, `youtube-watch-later`, `youtube-liked` |
| `run [--batch NAME] [--limit N] [--platform tiktok/instagram/youtube] [--model M]` | fetch, extract, card every queued item, resumable; re-renders the batch note after each card so review can start while it runs |
| `status` | settings file in use, output folder, counts by batch and state |
| `file BATCH` | file ticked cards, record unticked as dropped, move the note to `archive_dir` |
| `retry BATCH` | requeue failed items |
| `export (BATCH or --all) [--format html/docx/pdf] [--kept-only] [--out PATH]` | a digest of cards grouped by topic |

## Units

- **ids**: normalise any TikTok / Instagram URL form (`tiktok.com/@u/video/ID`, `tiktok.com/@u/photo/ID`,
  `tiktokv.com/share/video/ID`, `vm.tiktok.com` short links resolved at fetch time,
  `instagram.com/p|reel|reels|tv/CODE`) to key `tiktok:ID` / `instagram:CODE` plus a canonical URL
  (a photo post keeps its `/photo/` URL; videos and photo posts share one id series and key space).
  Same video in two batches: first wins.
- **importers**: walk the export JSON recursively; collect every string that is a TikTok or
  Instagram post URL with its nearest timestamp/date sibling; label the source by file name and
  key path (favourites vs likes vs saved vs liked vs a saved collection name). Works on both
  older and newer TikTok key names (`FavoriteVideoList`, `ItemFavoriteList`, `Date`/`date`,
  `Link`/`link`) and Instagram (`saved_saved_media`, `likes_media_likes`, `string_map_data`,
  `string_list_data`, `href`, `timestamp`). Tells the user to choose JSON, not HTML, when exporting.
- **store**: SQLite `data/state.db`, one row per video: key, platform, url, batch, source, saved_at,
  status (queued, fetched, extracted, carded, failed, filed, dropped), error, caption, uploader,
  duration, transcript, transcript_source (subtitles, whisper, frames, images, caption-only), card_json,
  keep, topic, chapters, default_topic (from `add --topic`), timestamps. Columns added after the
  first release (chapters, default_topic) are added to older databases on connect. Only forward
  moves (plus retry); every step is idempotent.
- **fetch**: yt-dlp as a library. Small format (about 540p or below). Subtitles incl. auto
  subtitles. Keeps caption/description, uploader, duration. Pacing: TikTok 3-6 s random between
  items; Instagram 20-40 s, logged out (see "Instagram" below). Classifies errors (removed, private,
  login required, geo-blocked, rate-limited, image post / no video). On a rate limit, or a login
  wall on Instagram, that platform's run stops (no hammering); the queue stays.
- **extract**: subtitles (VTT/SRT to plain text, timestamps stripped, rolling duplicates
  removed) else whisper (int8, auto language, VAD on). If speech is under about 15 words,
  ffmpeg takes 5 evenly spaced frames (JPEG, about 720 px tall) for the card step. A photo post
  (images, no video) has no speech: source `images`, and all its images go to the card step.
- **card**: one `claude -p` call per video, `--json-schema` for `title` (60 chars max), `topic`,
  `summary` (3 sentences max), `details` (concrete items: quantities, steps, names, addresses,
  prices, products, links mentioned), `keep` (bool), `reason` (12 words max), `language`. Prompt
  rules: use only the transcript, caption, frames and images given; never invent details; mark
  misheard-looking proper nouns with `(?)`; with a default topic (`add --topic X`), file under X
  unless the post is clearly unrelated, and only then (or with no default topic) pick an existing
  topic when one fits, otherwise one short Title Case topic (a typed default topic keeps its
  spelling); British English; no em dashes. Flags: `--output-format json`,
  `--system-prompt` (short), `--setting-sources ""`, `--strict-mcp-config`,
  `--disable-slash-commands`, `--no-session-persistence`, and `--tools ""`; frames (or a photo
  post's images) reach Claude by allowing only the Read tool with `--add-dir` on that item's
  frame or image folder, all in the one call; the timeout grows by 10 s per picture. Three card
  failures in a row (a usage limit or a login problem) stop the run.
- **render**: batch note `<inbox_dir>/<batch>.md`, grouped `## <Topic>`, failed items under
  `## Couldn't fetch` with link and reason. Each card:

  ```
  ### Crispy chilli oil noodles
  - [x] keep <!-- sv:tiktok:7312345678901234567 -->
  topic:: Cooking
  [@creator on TikTok](https://...) · saved 4 Mar 2026 · from subtitles
  Summary sentences.
  - 200 g wheat noodles
  - ...
  Claude: keep (clear recipe with quantities)
  ```

  The tick starts as Claude's suggestion. Before every re-render, the existing note is parsed
  and the reviewer's edits (tick state, `topic::` value) are written back to the store, so
  re-rendering never loses them. British dates (`4 Mar 2026`). A short header explains tick =
  file, untick = drop, and names the topic note path from the settings.
- **filing**: append each ticked card to `<topics_dir>/<Topic>/<topic_note_name>` (create folder
  and note if missing, frontmatter `type: saved-videos`), skipping any card whose marker is
  already there (idempotent). Mark unticked as dropped. Move the batch note to
  `<archive_dir>/<batch>.md` (never overwriting an earlier one). Print counts and where things went.
- **export**: cards (carded, filed or dropped; `--kept-only` keeps ticked ones) after reading
  note edits back, grouped by topic: title, platform and creator, link, summary, details.
  HTML is one self-contained file (inline CSS with a print style, no scripts or remote assets,
  CJK fonts in the stack). DOCX via python-docx with real hyperlinks. PDF prints that HTML with
  a headless Edge, Chrome or Chromium (`--headless --print-to-pdf`, a fresh temporary profile,
  no header or footer), found in the usual places on Windows, macOS and Linux or named by
  `SAVED_VIDEOS_BROWSER`; with none found, the error suggests html or docx. Default path
  `<output_dir>/exports/<batch>.<ext>`.

## YouTube

- **ids**: `youtube.com/watch?v=ID` (other parameters such as `list`, `index`, `t`, `si`, `pp`
  ignored), `youtu.be/ID`, `youtube.com/shorts/ID` (also `live/` and `embed/`), on `www.`, `m.`
  and `music.` hosts. Key `youtube:<11-char id>`, canonical URL `https://www.youtube.com/watch?v=ID`.
- **No YouTube cookies, ever.** `data/cookies.txt` is only for Instagram. Private lists (Watch
  Later `list=WL`, Liked videos `list=LL`) come in through the browser harvest, which runs in the
  user's own logged-in browser; `add --playlist` refuses them and says so.
- **Ways in**: (1) `harvest.js` on any YouTube playlist page collects `/watch?v=` and `/shorts/`
  links, one canonical URL per video id; (2) `add --playlist` for a public or unlisted playlist
  (yt-dlp flat extraction); (3) `import` of a Google Takeout.
- **Takeout** (`takeout.py`; layout taken from Google's Data Portability schema reference for
  "YouTube and YouTube Music", plus Invidious and FreeTube issue reports from users importing
  these files): `Takeout/YouTube and YouTube Music/playlists/` holds one `<title>-videos.csv` per
  playlist with `Video ID,Playlist Video Creation Timestamp` (ISO 8601), and `playlists.csv`
  with each playlist's metadata (no video ids). Older exports have `<title>.csv` with a header
  block (Playlist Id, Channel Id, Time Created, Time Updated, Title, Description, Visibility), a
  blank line, then `Video Id,Time Added`. Headers and folder names follow the Takeout language
  and the file suffix varies (`-videos`, `-Videos`, `-video`), so a playlist file is recognised by
  shape: a block of at most three columns, one of them 11-character video ids. Batches: `Watch
  later` -> `youtube-watch-later`, `Liked videos` / `Liked music` -> `youtube-liked`, any other
  playlist -> `youtube-playlists` with source `youtube-playlist/<title>` (a named playlist wins
  over Watch later, which wins over Liked). Watch history is never imported: history folders are
  skipped and YouTube links in JSON are labelled `youtube-history` but never queued.
- **fetch** (`youtube.py`): one metadata extraction (`process=False`), then a subtitles-only pass
  with `skip_download`. Track order: manual subtitles (original language, then English, then any;
  live chat is not a track), then auto-captions in the original language (`<lang>-orig`, else the
  `language` field), then English auto-captions. If there are none (or the file is empty), the
  audio only is downloaded (`ba/b`, original-language track first, smallest bitrate) for whisper,
  which stops after the first hour. A small video copy (about 480p, video only) is downloaded only
  for a Short (3 minutes or less) whose speech is under 15 words, and only then, for frames.
  Chapters are stored (`chapters` column, JSON). The uploader is the channel name. Pacing 3 to 8 s.
- **Errors**: "Sign in to confirm you're not a bot", captchas, "unusual traffic" and consent pages
  are `bot check`, which stops the YouTube part of the run like a rate limit (the queue stays).
  "Sign in to confirm your age" and members-only videos are `login required` for that item only.
  `ignore_no_formats_error` must never be set: yt-dlp would turn the bot wall into a warning.
- **JavaScript runtime**: yt-dlp 2026.12.12 needs an external JS runtime to solve YouTube's
  player challenges. Without one it warns "No supported JavaScript runtime could be found ...
  YouTube extraction without a JS runtime has been deprecated, and some formats may be missing"
  (measured: 98 formats instead of 105). Only deno is enabled by default, so
  `js_runtimes={"node": {}}` is set whenever `node --version` works (yt-dlp needs node 22 or
  newer). Node also needs the solver scripts from the `yt-dlp-ejs` package (0.9.0, the version
  yt-dlp pins); the npm download route works only with deno or bun.
- **card**: videos over 10 minutes get their chapter titles in the prompt and up to 10 key points
  in `details` (capped at 10). Any transcript over 48,000 characters (about an hour of speech,
  about 12,000 tokens) is cut between words; the prompt says so and the card's source line says
  how much it covers ("transcript cut: covers about the first 35 of 95 minutes"). The same note
  appears when whisper stopped at an hour.
- **render**: `[Channel name on YouTube](https://www.youtube.com/watch?v=ID)`, no `@`.

## Photo posts

- **TikTok slideshows** (`/@user/photo/ID`; often a third or more of a saved collection). yt-dlp
  2026.12.12 has no extractor for `/photo/` URLs ("Unsupported URL"), and on the same post's
  `/video/ID` URL it returns only the soundtrack (`vcodec` none). So `tiktok.py` reads the post
  itself, logged out: the `/@user/video/ID` page (the `/photo/ID` page carries no post data for a
  visitor; `@_` works when the handle is unknown) has a `__UNIVERSAL_DATA_FOR_REHYDRATION__`
  JSON block whose `webapp.video-detail` item holds `imagePost.images[].imageURL.urlList` (each
  image on two or three CDN mirrors), `imagePost.title`, `desc`, `contents[].desc` (the caption
  and any per-slide text), `author.uniqueId` and `music`. The caption sent to Claude is the title,
  the caption and the per-slide text (each once), plus `Music: <title> (<artist>)` unless the
  sound is "original sound". Status codes as yt-dlp reads them: 10216 and 10222 private, 10204 IP
  blocked, anything else not 0 removed. A page without the data block is TikTok's challenge page:
  `bot check`, which stops the TikTok run. A photo post reaches this path as a `/photo/` URL, as a
  short link yt-dlp resolves to one ("Unsupported URL: .../photo/ID"), or as a `/video/` or share
  URL that yt-dlp reads as sound only (data exports list photo posts that way).
- **Requests** go through `guest.py`: one curl_cffi session impersonating Chrome, with no cookie
  file and no account (only the cookies a site gives any visitor, in memory). Tests replace it
  with a fake; a test that tries to open the real one fails.
- **Images** (`images.py`): every image, in slide order, no cap below the 100 a Claude request
  takes (TikTok allows 35). Each mirror is tried in turn; an image that fails on all of them is
  skipped. ffmpeg shrinks each to at most 1000 px on its long side (JPEG, never enlarged), as
  `<media>/images/image_NN.jpg`; without ffmpeg, a JPEG, PNG, WebP or GIF is kept as it is and
  anything else is dropped. Live on 19 Dec 2026, logged out: 3 of 3 public photo posts (7, 2 and 10
  slides) fetched, 68 to 212 KB per slide at 563 x 1000.
- **card**: the prompt has no transcript block; it says the post is a photo post with N images
  and lists them for the Read tool, all in one call. The card's source line says `from images`.

## Instagram

- **Logged out first** (`instagram.py`). One request to the public embed page,
  `https://www.instagram.com/p/<code>/embed/captioned/` (reels too, same shortcode), through the
  guest session. Its `contextJSON` (a JSON string inside a JSON call in the page's script) holds
  `gql_data.shortcode_media`: `__typename` (GraphVideo, GraphImage, GraphSidecar),
  `edge_media_to_caption`, `owner.username`, `video_url`, `video_duration`, `display_url`,
  `edge_sidecar_to_children` and `clips_music_attribution_info` (a named song is added to the
  caption). A video is downloaded from `video_url` (full quality, the only file offered); a
  photo becomes one image; a carousel becomes every item's `display_url` as images (a video item
  gives its cover), except a carousel of videos only, which becomes its first video.
- **Fallbacks**: when the embed page has no post data or a video has no `video_url`, yt-dlp with
  no cookies (its logged-out GraphQL query), 5 to 10 s after the embed request. Only when that
  fails with `login required`, `private` or `other` and `data/cookies.txt` exists: yt-dlp once
  more with the file. Never after a rate limit.
- **Walls**: HTTP 429 or a redirect to `/accounts/login` (or `/challenge`) on the embed page, and
  yt-dlp's rate-limit and login messages, stop the Instagram part of the run; the rest stays
  queued. The advice printed is to wait a few hours.
- **Live, logged out, 19 Dec 2026**: 5 public posts, paced 20 to 40 s: 4 videos with sound (3
  straight from the embed page, 1 through yt-dlp because the embed page had no `video_url`) and 1
  carousel of 8 photos (800 x 1000 after shrinking). No login wall.

## Measured cost (sonnet, input tokens per card)

| Case | Input tokens |
|---|---|
| `claude -p` with default flags (13 Dec 2026) | about 39,000 |
| Lean flags, text card (13 Dec 2026) | about 2,100 |
| Lean flags, 46 s YouTube Short from subtitles (14 Dec 2026) | 1,964 |
| Lean flags, 18 min 40 s video, 12 chapters, 18,430-character transcript (14 Dec 2026) | 8,488 |
| Lean flags, 42 s Short with no captions (audio, whisper, 5 frames) (14 Dec 2026) | 8,780 |
| Lean flags, TikTok slideshow of 10 slides at 1000 px, all read in one call (19 Dec 2026) | 21,521 |

`--tools ""` alone drops about 25,000 tokens of tool definitions; `--setting-sources ""` stops
plugin SessionStart hooks from adding context.

## Testing

- Unit tests (pytest, no network, no `claude`, no real notes folder): ids; importers on
  fixtures for both TikTok key styles and Instagram saved/liked/collections; Takeout layouts;
  VTT/SRT to text; store transitions; render then parse round trip that preserves edited ticks
  and topics; filing idempotency in a temp folder; card step with a fake `claude` subprocess
  (valid, fenced, partial, truncated and error output); settings precedence and validation;
  export in each format (the PDF test is skipped when no browser exists); `harvest.js` in node
  against a fake virtualised grid (skipped without node); ffmpeg tests skipped without ffmpeg;
  the leak check on a scratch repository.
- Live smoke tests go into a temporary output folder (`--output-dir`, `--data`), never a real
  notes folder.
- CI (`.github/workflows/tests.yml`): pytest on ubuntu-latest and windows-latest, Python 3.12.
