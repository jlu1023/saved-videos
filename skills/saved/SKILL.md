---
name: saved
description: Clear a backlog of saved or liked TikToks, Instagram posts and YouTube videos with the saved-videos tool - set it up, collect the links (a Chrome harvest of a collection or playlist page, a data export, or a public playlist), turn them into review cards, file the keepers by topic and export a digest. Use when the user types /saved, or asks to go through, summarise, file or export their saved videos, or to collect the links from a TikTok or Instagram collection or a YouTube playlist.
argument-hint: "[setup | collect URL | import PATH | playlist URL | run [BATCH] | status | file BATCH | export BATCH | retry BATCH]"
---

# /saved: clear saved TikToks, Instagram posts and YouTube videos

Request: `$ARGUMENTS`

**The tool folder** (`TOOL` below) is a clone of the saved-videos repository. Find it once per session, in this order: the `SAVED_VIDEOS_HOME` environment variable; the current folder, if it holds `saved_videos/` and `requirements.txt`; `${CLAUDE_PLUGIN_ROOT}`. A plugin install folder is replaced on every plugin update, taking the queue and settings with it, so if `TOOL` is `${CLAUDE_PLUGIN_ROOT}`, suggest a clone in a folder of the user's choice plus `SAVED_VIDEOS_HOME` (see setup).

`SV <command>` means, run from `TOOL`: `.venv\Scripts\python -m saved_videos <command>` on Windows, `.venv/bin/python -m saved_videos <command>` elsewhere. `docs/SPEC.md` in `TOOL` is the design; `README.md` has the details.

Flow: collect links into a batch -> `run` (download, transcript, card) -> the user ticks keep or unticks in `<output_dir>/<inbox_dir>/<batch>.md` -> `file <batch>` moves kept cards into `<topics_dir>/<Topic>/<topic_note_name>` -> optionally `export`.

## Commands

| Request | Do |
|---|---|
| `setup` | the setup steps below |
| `collect <url> [batch]` | the Chrome harvest below, then `SV add --batch <batch> --file <links file> --source chrome`. Without Claude in Chrome, the user can paste `harvest/harvest.js` into their browser console and run `window.__svSave()`, which downloads `links.txt` |
| `import <path>` | `SV import <path>`: a TikTok or Instagram data export (JSON), or a Google Takeout of YouTube playlists (CSV); zip, folder or file |
| `playlist <url> [batch]` | a public or unlisted YouTube playlist, or a public TikTok collection: `SV add --batch <batch> --playlist <url>`. Watch Later and Liked videos are private: use `collect` |
| `run [batch]` | `SV run [--batch <batch>]` as a BACKGROUND command (hundreds of videos take hours); report `SV status` when asked |
| `status` | `SV status`, paste the table |
| `file <batch>` | only after the user says they have reviewed that batch: `SV file <batch>`, paste the counts |
| `export <batch or all> [html, docx or pdf] [kept]` | `SV export <batch>` (or `--all`) with `--format` and `--kept-only` as asked; give the path it prints |
| `retry <batch>` | `SV retry <batch>`, then offer `run` |

Batch names: short kebab-case names from the source, for example `tiktok-recipes`, `insta-travel`, `yt-watch-later`.

Default topic: when the user says a collection belongs to one topic ("these are all philosophy", "start a Philosophy topic from this"), add `--topic <Topic>` to the `SV add` command. Claude then files every card in that batch under it unless a post is clearly unrelated. It only applies to links not already queued.

## Setup

1. **Check the tools.** Python 3.11 or newer (`py -3.12 --version` on Windows, `python3 --version` elsewhere), `ffmpeg -version`, `node --version` (22 or newer, needed for YouTube), and `claude --version` (Claude Code, logged in). Report anything missing with the install hint from `README.md`; do not install system packages without asking.
2. **Find or make `TOOL`.** If there is no clone yet, ask where to put one, `git clone` the repository there, and tell the user they can set `SAVED_VIDEOS_HOME` to that folder.
3. **Virtual environment.** If `TOOL/.venv` is missing: create it with that Python (`py -3.12 -m venv .venv` or `python3 -m venv .venv`) and install `requirements.txt` into it.
4. **Settings.** If `TOOL/config.toml` is missing, copy `config.example.toml` to it and ask the user: where should the notes go (`output_dir`, for example a folder inside their Obsidian vault), which folder names they want, and whether they already have a faster-whisper model folder (otherwise `small` downloads on first use, about 460 MB). Write only what they answer; never guess paths inside their vault.
5. **Confirm.** Run `SV status` and show its `Settings:` and `Output folder:` lines.
6. **Instagram** works logged out for public posts; nothing more is needed. Only if the user asks about posts that need their account, explain the optional `data/cookies.txt` in `README.md` (they export it themselves with a cookies.txt browser extension). Never do this step for them, and never suggest it unasked.

## Collect from a collection or playlist page (Claude in Chrome)

1. Load the Chrome tools in one ToolSearch call (`tabs_context_mcp`, `tabs_create_mcp`, `navigate`, `javascript_tool`, `computer`). Call `tabs_context_mcp` and work in a NEW tab.
2. Open the page the user names: a TikTok collection or Favourites page, the Instagram Saved page or a saved collection, or a YouTube playlist (Watch Later is `youtube.com/playlist?list=WL`, Liked videos is `youtube.com/playlist?list=LL`). If the page shows a login wall, stop and ask the user to log in in that browser.
3. Read `TOOL/harvest/harvest.js` and run its contents with `javascript_tool`. It scrolls by itself, waits at the bottom for more posts, then makes a slow final pass from the top (a few hundred posts take a minute or two). Poll `window.__svStatus()` until it starts with `done:`; while it says `final pass`, keep waiting.
4. Read the links with `window.__svChunk(0)`, `window.__svChunk(1)` and so on (each under 950 characters, so nothing is cut; `get_page_text` can hang on long pages, so do not use it). Write them all to `TOOL/data/links-<batch>.txt` with the Write tool.
5. `SV add --batch <batch> --file data/links-<batch>.txt --source chrome`, then tell the user how many were queued and how many were already known.

## Rules

- Never open, print or copy `data/cookies.txt`, and never read a browser's cookie or password stores. Only yt-dlp reads that file, only for Instagram, and only after the logged-out ways fail. TikTok and YouTube never get cookies from this tool.
- Bulk downloading is against TikTok's and Instagram's terms of service and can get an account restricted. Keep the built-in pacing; never shorten it. When a run stops for a rate limit, an Instagram login wall or a YouTube bot check, the rest stays queued: do not retry the same day without asking.
- Never unsave, unlike or change anything on TikTok, Instagram or YouTube. The user does that.
- The tool is the only writer of the notes under `output_dir`. Do not edit them yourself, and never run git in the user's notes folder.
- Do not run `file` until the user says the batch is reviewed: unticked cards are recorded as dropped.
- Cards are summaries of unverified social posts. When quoting a detail from one, say it came from a video.
