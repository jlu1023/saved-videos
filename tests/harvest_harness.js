// Runs harvest/harvest.js against a fake, virtualised grid page in a node vm. Exits 1 on failure.
// usage: node harvest_harness.js <path to harvest.js>
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const code = fs.readFileSync(process.argv[2], "utf8");

const HOSTS = { tiktok: "www.tiktok.com", instagram: "www.instagram.com", youtube: "www.youtube.com",
  "youtube-music": "music.youtube.com" };

function page(site, total, makeHref) {
  const ROW = 100;
  const scroller = {
    _top: 0,
    loaded: 20,
    clientHeight: 800,
    get scrollHeight() { return this.loaded * ROW; },
    get scrollTop() { return this._top; },
    set scrollTop(v) {
      this._top = Math.max(0, Math.min(v, this.scrollHeight - this.clientHeight));
      if (this._top + this.clientHeight >= this.scrollHeight - 5) this.loaded = Math.min(total, this.loaded + 12);
    },
  };
  const anchor = (href) => ({ getAttribute: () => href });
  const document = {
    scrollingElement: scroller,
    documentElement: scroller,
    querySelectorAll(sel) {
      if (sel === "div, main, section") return [];
      // Only rows near the viewport exist in the DOM (like Instagram's grid).
      const first = Math.max(0, Math.floor(scroller._top / ROW) - 2);
      const last = Math.min(scroller.loaded, Math.ceil((scroller._top + scroller.clientHeight) / ROW) + 2);
      const out = [anchor("/explore/"), anchor("/@someone"), anchor("/music/sound-1"),
        anchor("/playlist?list=WL"), anchor("/watch?v=tooshort"), anchor("/shorts/"),
        anchor("https://www.google.com/watch?v=abcdefghijk")];
      for (let i = first; i < last; i++) for (const href of [].concat(makeHref(i))) out.push(anchor(href));
      return out;
    },
  };
  const host = HOSTS[site];
  const ctx = {
    URL,
    location: { hostname: host, origin: `https://${host}` },
    document,
    getComputedStyle: () => ({ overflowY: "visible" }),
    setTimeout: (fn) => setImmediate(fn),
  };
  ctx.window = ctx;
  ctx.window.innerHeight = 800;
  return ctx;
}

async function check(site, total, makeHref, expectFirst) {
  const ctx = page(site, total, makeHref);
  vm.createContext(ctx);
  const msg = vm.runInContext(code, ctx);
  assert.match(msg, /scrolling/);
  for (let i = 0; i < 100000 && !ctx.window.__svState.done; i++) await new Promise((r) => setImmediate(r));
  assert.ok(ctx.window.__svState.done, "never finished");
  assert.strictEqual(ctx.window.__sv.size, total, `${site}: collected ${ctx.window.__sv.size} of ${total}`);
  assert.match(ctx.window.__svStatus(), new RegExp(`^done: ${total} links`));
  const seen = [];
  let i = 0;
  for (;;) {
    const chunk = ctx.window.__svChunk(i);
    if (chunk.startsWith("# no chunk")) break;
    const [head, ...urls] = chunk.split("\n");
    assert.match(head, new RegExp(`^# chunk ${i + 1} of \\d+, ${total} links$`));
    assert.ok(urls.join("\n").length <= 1000, "chunk over 1000 characters");
    seen.push(...urls);
    i++;
  }
  assert.ok(i > 1, "expected several chunks");
  assert.strictEqual(new Set(seen).size, total);
  assert.strictEqual(seen[0], expectFirst);
  assert.ok(seen.every((u) => u.startsWith("https://")));
}

(async () => {
  await check("tiktok", 57, (i) => `/@chef.anna/video/${7300000000000000000n + BigInt(i)}?is_from_webapp=1`,
    "https://www.tiktok.com/@chef.anna/video/7300000000000000000");
  await check("instagram", 45, (i) => (i % 2 ? `/p/CODE${i}/` : `/someone/reel/CODE${i}/?igsh=x`),
    "https://www.instagram.com/reel/CODE0/");
  // Watch Later / Liked / playlist pages: watch links with list parameters, Shorts links, and the
  // same video twice in different forms. One canonical URL per video id.
  const yid = (i) => `vid${String(i).padStart(5, "0")}_-x`;
  await check("youtube", 40, (i) => (i % 7 === 6 ? [`/shorts/${yid(i)}`]
    : [`/watch?v=${yid(i)}&list=WL&index=${i + 1}&pp=sAQB`,
      ...(i % 3 === 0 ? [`/shorts/${yid(i)}?feature=share`] : []),
      ...(i % 5 === 0 ? [`https://www.youtube.com/watch?v=${yid(i)}&t=30s`] : [])]),
    "https://www.youtube.com/watch?v=vid00000_-x");
  // YouTube Music uses relative "watch?v=" links.
  await check("youtube-music", 30, (i) => `watch?v=${yid(i)}&list=LM`, "https://www.youtube.com/watch?v=vid00000_-x");
  console.log("harvest ok");
})().catch((e) => { console.error(e); process.exit(1); });
