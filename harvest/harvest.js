// saved-videos harvest snippet.
//
// Run it on a TikTok collection or Favourites page, an Instagram Saved or saved-collection
// page, or a YouTube playlist page (Watch Later: youtube.com/playlist?list=WL, Liked videos:
// list=LL, or any playlist). It scrolls to the end by itself and collects post links on every
// scroll step into window.__sv (a Set), because Instagram's grid unloads rows it has scrolled
// past. YouTube /watch?v= and /shorts/ links become one canonical watch URL per video id. It
// stops after 3 rounds in a row add no new links.
//
//   1. Run this whole file once. It returns straight away and keeps scrolling in the background.
//   2. window.__svStatus()  ->  "running: 120 links after 14 rounds"  ...  "done: 213 links ..."
//   3. window.__svChunk(0), window.__svChunk(1), ...  ->  about 1000 characters of URLs each,
//      newline-joined, after a "# chunk 1 of 5, 213 links" line. Save them all to one text
//      file and run:  python -m saved_videos add --batch NAME --file links.txt --source chrome
//
// Optional: window.__svStart({pause: 2500}) restarts with a longer wait per round (slow pages).
(() => {
  const host = location.hostname.replace(/^www\./, "");
  const site = /(^|\.)tiktok\.com$/.test(host) ? "tiktok"
    : /(^|\.)instagram\.com$/.test(host) ? "instagram"
    : /(^|\.)youtube\.com$/.test(host) ? "youtube" : null;
  if (!site) return "saved-videos: open a TikTok, Instagram or YouTube collection or playlist page first.";

  window.__sv = window.__sv instanceof Set ? window.__sv : new Set();
  const SELECTOR = site === "tiktok" ? 'a[href*="/video/"]'
    : site === "youtube" ? 'a[href*="watch?v="], a[href*="/shorts/"]'
    : 'a[href*="/p/"], a[href*="/reel/"]';

  // Absolute, canonical post URL, or null for anything that is not a post link.
  function canonical(href) {
    let u;
    try { u = new URL(href, location.origin); } catch (e) { return null; }
    if (site === "tiktok") {
      const m = u.pathname.match(/^\/@([^/]+)\/video\/(\d+)/);
      return m ? `https://www.tiktok.com/@${m[1]}/video/${m[2]}` : null;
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

  function collect() {
    let added = 0;
    document.querySelectorAll(SELECTOR).forEach((a) => {
      const url = canonical(a.getAttribute("href") || "");
      if (url && !window.__sv.has(url)) { window.__sv.add(url); added++; }
    });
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

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const state = window.__svState = window.__svState || { running: false, done: false, rounds: 0, idle: 0 };

  async function run(pause = 1500, maxRounds = 3000) {
    if (state.running) return;
    Object.assign(state, { running: true, done: false, rounds: 0, idle: 0 });
    collect();
    while (state.idle < 3 && state.rounds < maxRounds) {
      const before = window.__sv.size;
      const el = scroller();
      const view = el.clientHeight || window.innerHeight;
      const atBottom = el.scrollTop + view >= el.scrollHeight - 5;
      if (atBottom) el.scrollTop = Math.max(0, el.scrollTop - 300); // nudge so lazy loaders fire
      collect();
      await sleep(150);
      el.scrollTop = atBottom ? el.scrollHeight : el.scrollTop + Math.max(200, Math.floor(view * 0.8));
      await sleep(pause);
      collect();
      state.rounds++;
      state.idle = window.__sv.size === before ? state.idle + 1 : 0;
    }
    Object.assign(state, { running: false, done: true });
  }

  window.__svStatus = () => {
    const word = state.done ? "done" : state.running ? "running" : "not started";
    return `${word}: ${window.__sv.size} links after ${state.rounds} rounds`;
  };

  window.__svChunk = (i = 0) => {
    const urls = [...window.__sv];
    const chunks = [];
    let cur = [];
    let len = 0;
    for (const u of urls) {
      if (cur.length && len + u.length + 1 > 1000) { chunks.push(cur.join("\n")); cur = []; len = 0; }
      cur.push(u);
      len += u.length + 1;
    }
    if (cur.length) chunks.push(cur.join("\n"));
    if (!(i >= 0 && i < chunks.length)) return `# no chunk ${i + 1}: ${chunks.length} chunks, ${urls.length} links`;
    return `# chunk ${i + 1} of ${chunks.length}, ${urls.length} links\n${chunks[i]}`;
  };

  window.__svStart = (opts = {}) => { run(opts.pause, opts.maxRounds); return window.__svStatus(); };

  run();
  return `saved-videos: scrolling ${site}; ${window.__sv.size} links so far. Check window.__svStatus().`;
})();
