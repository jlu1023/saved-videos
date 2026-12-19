// saved-videos harvest snippet.
//
// Run it on a TikTok collection, Favourites or profile page, an Instagram Saved or
// saved-collection page, or a YouTube playlist page (Watch Later: youtube.com/playlist?list=WL,
// Liked videos: list=LL, or any playlist). It collects post links into window.__sv (a Set) on
// every scroll step, because Instagram's grid unloads rows it has scrolled past.
//
// How it scrolls: it steps down the page until it reaches the bottom, then waits about 3 s at
// the bottom for more posts to load. A round counts as idle only when it is at the bottom, the
// page did not grow and no new links appeared; after 3 idle rounds in a row it makes one slow
// pass from the top to the bottom (about 220 px every 300 ms) to pick up rows the fast scroll
// skipped, and then stops.
//
// TikTok: only links inside the grid are read (the collection or profile grid), because the
// notifications panel in the header holds video links on every page. Photo posts
// (/@user/photo/ID) are collected as well as videos. YouTube /watch?v= and /shorts/ links
// become one canonical watch URL per video id.
//
//   1. Run this whole file once. It returns straight away and keeps scrolling in the background.
//   2. window.__svStatus()  ->  "running: 120 links after 14 rounds"  ...  "done: 213 links ..."
//   3. Either window.__svSave(): your browser downloads every link as links.txt (no extension
//      or clipboard permission needed). Or, for Claude in Chrome and other tools that read
//      return values: window.__svChunk(0), window.__svChunk(1), ...  ->  newline-joined URLs
//      after a "# chunk 1 of 5, 213 links" line, each whole string under 950 characters; save
//      them all to one text file. Then run:
//      python -m saved_videos add --batch NAME --file links.txt --source chrome
//
// Optional: window.__svStart({pause: 2500, bottomWait: 5000}) restarts with longer waits (slow
// pages); {finalPass: false} skips the slow pass. Setting window.__svOptions to the same kind of
// object before running this file applies it to the first run too.
(() => {
  const host = location.hostname.replace(/^www\./, "");
  const site = /(^|\.)tiktok\.com$/.test(host) ? "tiktok"
    : /(^|\.)instagram\.com$/.test(host) ? "instagram"
    : /(^|\.)youtube\.com$/.test(host) ? "youtube" : null;
  if (!site) return "saved-videos: open a TikTok, Instagram or YouTube collection or playlist page first.";

  window.__sv = window.__sv instanceof Set ? window.__sv : new Set();
  const SELECTOR = site === "tiktok" ? 'a[href*="/video/"], a[href*="/photo/"]'
    : site === "youtube" ? 'a[href*="watch?v="], a[href*="/shorts/"]'
    : 'a[href*="/p/"], a[href*="/reel/"]';
  // TikTok grids: a collection (or Favourites), else a profile's posts.
  const TIKTOK_GRIDS = '[data-e2e="collection-item-list"], [data-e2e="user-post-item-list"]';
  const TIKTOK_INBOX = '[data-e2e*="inbox"]';
  const CHUNK_BODY = 880; // URL characters per chunk; with its header line a chunk stays under 950

  // Absolute, canonical post URL, or null for anything that is not a post link.
  function canonical(href) {
    let u;
    try { u = new URL(href, location.origin); } catch (e) { return null; }
    if (site === "tiktok") {
      const m = u.pathname.match(/^\/@([^/]+)\/(video|photo)\/(\d+)/);
      return m ? `https://www.tiktok.com/@${m[1]}/${m[2]}/${m[3]}` : null;
    }
    if (site === "youtube") {
      if (!/(^|\.)youtube\.com$/.test(u.hostname)) return null;
      const shorts = u.pathname.match(/^\/shorts\/([^/?#]+)/);
      const id = u.pathname === "/watch" ? u.searchParams.get("v") : shorts ? shorts[1] : null;
      return id && /^[A-Za-z0-9_-]{11}$/.test(id) ? `https://www.youtube.com/watch?v=${id}` : null;
    }
    const m = u.pathname.match(/^\/(?:[^/]+\/)?(p|reel)\/([A-Za-z0-9_-]+)/);
    return m ? `https://www.instagram.com/${m[1]}/${m[2]}/` : null;
  }

  // Where to look for links: on TikTok the grid only (the whole page if there is no grid,
  // minus the notifications panel); elsewhere the whole page.
  function anchors() {
    if (site !== "tiktok") return [...document.querySelectorAll(SELECTOR)];
    const grids = [...document.querySelectorAll(TIKTOK_GRIDS)];
    if (grids.length) return grids.flatMap((g) => [...g.querySelectorAll(SELECTOR)]);
    return [...document.querySelectorAll(SELECTOR)].filter((a) => !(a.closest && a.closest(TIKTOK_INBOX)));
  }

  function collect() {
    let added = 0;
    for (const a of anchors()) {
      const url = canonical(a.getAttribute("href") || "");
      if (url && !window.__sv.has(url)) { window.__sv.add(url); added++; }
    }
    return added;
  }

  // The page itself, unless the grid scrolls inside a panel.
  function scroller() {
    const doc = document.scrollingElement || document.documentElement;
    if (doc.scrollHeight > window.innerHeight + 50) return doc;
    let best = null;
    document.querySelectorAll("div, main, section").forEach((el) => {
      const s = getComputedStyle(el).overflowY;
      if ((s === "auto" || s === "scroll") && el.scrollHeight > el.clientHeight + 50
          && (!best || el.scrollHeight > best.scrollHeight)) best = el;
    });
    return best || doc;
  }

  const viewOf = (el) => el.clientHeight || window.innerHeight;
  const atBottom = (el) => el.scrollTop + viewOf(el) >= el.scrollHeight - 5;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const state = window.__svState = window.__svState
    || { running: false, done: false, rounds: 0, idle: 0, phase: "", pass: 0 };

  async function run(opts = {}) {
    const pause = opts.pause || 1500; // after each step down
    const bottomWait = opts.bottomWait || 3000; // at the bottom, for more posts to load
    const maxRounds = opts.maxRounds || 3000;
    const step = opts.step || 220; // final pass
    const stepPause = opts.stepPause || 300;
    if (state.running) return;
    Object.assign(state, { running: true, done: false, rounds: 0, idle: 0, phase: "scrolling", pass: 0 });
    collect();
    while (state.idle < 3 && state.rounds < maxRounds) {
      const before = window.__sv.size;
      const el = scroller();
      const height = el.scrollHeight;
      const bottom = atBottom(el);
      if (bottom) {
        el.scrollTop = Math.max(0, el.scrollTop - 300); // nudge so lazy loaders fire
        collect();
        await sleep(150);
        el.scrollTop = el.scrollHeight;
        await sleep(bottomWait);
      } else {
        el.scrollTop = el.scrollTop + Math.max(200, Math.floor(viewOf(el) * 0.8));
        await sleep(pause);
      }
      collect();
      state.rounds++;
      const grew = scroller().scrollHeight > height;
      state.idle = bottom && !grew && window.__sv.size === before ? state.idle + 1 : 0;
    }
    if (opts.finalPass !== false) {
      // Slowly from the top to the bottom: grids that unload rows, or draw placeholders while
      // scrolling fast, show every row on the way.
      state.phase = "final pass";
      let el = scroller();
      el.scrollTop = 0;
      await sleep(stepPause);
      collect();
      for (let i = 0; i < 100000; i++) {
        el = scroller();
        if (atBottom(el)) {
          const height = el.scrollHeight;
          await sleep(bottomWait);
          collect();
          if (scroller().scrollHeight <= height) break;
          continue;
        }
        const from = el.scrollTop;
        el.scrollTop = from + step;
        await sleep(stepPause);
        collect();
        if (el.scrollTop <= from) break; // the page would not scroll further
        state.pass = Math.min(100, Math.round((100 * (el.scrollTop + viewOf(el))) / el.scrollHeight));
      }
    }
    Object.assign(state, { running: false, done: true, phase: "" });
  }

  window.__svStatus = () => {
    const word = state.done ? "done" : state.running ? "running" : "not started";
    const pass = state.running && state.phase === "final pass" ? ` (final pass ${state.pass}%)` : "";
    return `${word}: ${window.__sv.size} links after ${state.rounds} rounds${pass}`;
  };

  window.__svChunk = (i = 0) => {
    const urls = [...window.__sv];
    const chunks = [];
    let cur = [];
    let len = 0;
    for (const u of urls) {
      if (cur.length && len + u.length + 1 > CHUNK_BODY) { chunks.push(cur.join("\n")); cur = []; len = 0; }
      cur.push(u);
      len += u.length + 1;
    }
    if (cur.length) chunks.push(cur.join("\n"));
    if (!(i >= 0 && i < chunks.length)) return `# no chunk ${i + 1}: ${chunks.length} chunks, ${urls.length} links`;
    return `# chunk ${i + 1} of ${chunks.length}, ${urls.length} links\n${chunks[i]}`;
  };

  // Download every link as links.txt, one per line, through a temporary <a download> link.
  window.__svSave = (name = "links.txt") => {
    const urls = [...window.__sv];
    const blob = new Blob([urls.join("\n") + "\n"], { type: "text/plain" });
    const href = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = href;
    a.download = name;
    a.style.display = "none";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(href), 10000);
    const note = state.done ? "" : " (still scrolling: run it again when __svStatus() says done)";
    return `saved-videos: ${urls.length} links saved as ${name} in your downloads folder${note}.`;
  };

  window.__svStart = (opts = {}) => { run(opts); return window.__svStatus(); };

  run(window.__svOptions || {});
  const hint = `saved-videos: scrolling ${site}; ${window.__sv.size} links so far. When __svStatus() says done,`
    + " run __svSave() to download links.txt.";
  if (typeof console !== "undefined") console.log(hint);
  return hint;
})();
