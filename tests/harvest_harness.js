// Runs harvest/harvest.js against fake grid pages in a node vm, on a virtual clock (setTimeout
// waits cost no real time). Exits 1 on failure.
// usage: node harvest_harness.js <path to harvest.js>
//
// Each fake page models something seen on the real sites:
// - posts load a page at a time, some time after the grid reaches the bottom (`latency`);
// - Instagram shows its first 21 posts at once, so several steps go by with no new links before
//   the bottom is reached (`firstLoad`, `perRow`);
// - grids that keep only rows near the screen in the DOM (`buffer`) and draw placeholders after
//   a fast jump, until the user scrolls slowly over them again (`placeholders`);
// - TikTok's header notifications panel holds video links on every page (`inbox`), and the grid
//   sits in a `data-e2e` list (`grid`).
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const code = fs.readFileSync(process.argv[2], "utf8");

const HOSTS = { tiktok: "www.tiktok.com", instagram: "www.instagram.com", youtube: "www.youtube.com",
  "youtube-music": "music.youtube.com" };
const NOISE = ["/explore/", "/@someone", "/music/sound-1", "/playlist?list=WL", "/watch?v=tooshort", "/shorts/",
  "https://www.google.com/watch?v=abcdefghijk", "/@someone/live"];

function clock() {
  const timers = [];
  let now = 0;
  let seq = 0;
  return {
    get now() { return now; },
    setTimeout(fn, ms) { timers.push({ at: now + Math.max(0, ms || 0), seq: seq++, fn }); },
    // Run timers in time order until cond() holds. Promise continuations run between timers.
    async until(cond, limitMs = 24 * 3600 * 1000) {
      for (;;) {
        await new Promise((r) => setImmediate(r));
        if (cond()) return;
        assert.ok(timers.length, "nothing scheduled and not finished");
        timers.sort((a, b) => a.at - b.at || a.seq - b.seq);
        const t = timers.shift();
        now = t.at;
        assert.ok(now <= limitMs, "virtual time limit reached");
        t.fn();
      }
    },
  };
}

function page(site, o) {
  const opt = { rowHeight: 100, perRow: 1, firstLoad: 20, pageSize: 12, latency: 0, buffer: 2,
    placeholders: false, view: 800, grid: null, inbox: [], ...o };
  const time = clock();
  const rowsOf = (n) => Math.ceil(n / opt.perRow);
  const painted = new Set();
  let loading = false;
  const scroller = {
    _top: 0,
    loaded: Math.min(opt.total, opt.firstLoad),
    clientHeight: opt.view,
    get scrollHeight() { return Math.max(opt.view, rowsOf(this.loaded) * opt.rowHeight); },
    get scrollTop() { return this._top; },
    set scrollTop(v) {
      const before = this._top;
      this._top = Math.max(0, Math.min(v, this.scrollHeight - this.clientHeight));
      if (!opt.placeholders || Math.abs(this._top - before) <= 250) paintVisible();
      if (this._top + this.clientHeight >= this.scrollHeight - 5 && !loading && this.loaded < opt.total) {
        loading = true;
        time.setTimeout(() => {
          this.loaded = Math.min(opt.total, this.loaded + opt.pageSize);
          loading = false;
        }, opt.latency);
      }
    },
  };
  function visibleRows() {
    const first = Math.floor(scroller._top / opt.rowHeight);
    const last = Math.ceil((scroller._top + opt.view) / opt.rowHeight);
    return [first, Math.min(rowsOf(scroller.loaded), last)];
  }
  function paintVisible() {
    const [first, last] = visibleRows();
    for (let r = first; r < last; r++) painted.add(r);
  }
  paintVisible();
  const anchor = (href, inInbox = false) => ({ getAttribute: () => href, closest: (sel) => (inInbox ? {} : null) });
  function gridAnchors() {
    // Rows near the viewport only; rows further away are unloaded (and must be painted again).
    const [first, last] = visibleRows();
    const lo = Math.max(0, first - opt.buffer);
    const hi = Math.min(rowsOf(scroller.loaded), last + opt.buffer);
    for (const r of [...painted]) if (r < lo || r >= hi) painted.delete(r);
    const out = [];
    for (let r = lo; r < hi; r++) {
      if (opt.placeholders && !painted.has(r)) continue;
      for (let i = r * opt.perRow; i < Math.min(scroller.loaded, (r + 1) * opt.perRow); i++) {
        for (const href of [].concat(opt.makeHref(i))) out.push(anchor(href));
      }
    }
    return out;
  }
  const extras = () => [...NOISE.map((h) => anchor(h)), ...opt.inbox.map((h) => anchor(h, true))];
  const gridEl = { querySelectorAll: () => [...gridAnchors(), ...NOISE.map((h) => anchor(h))] };
  const document = {
    scrollingElement: scroller,
    documentElement: scroller,
    querySelectorAll(sel) {
      if (sel === "div, main, section") return [];
      if (sel.includes("data-e2e")) return opt.grid && sel.includes(opt.grid) ? [gridEl] : [];
      return [...extras(), ...gridAnchors()];
    },
  };
  // Just enough of Blob, URL.createObjectURL and <a download> for __svSave().
  const saved = [];
  const logs = [];
  class FakeURL extends URL {
    static createObjectURL(blob) { saved.push({ blob }); return `blob:fake/${saved.length}`; }
    static revokeObjectURL(href) { saved.find((x) => x.href === href).revoked = true; }
  }
  document.body = { appendChild: (el) => { el.attached = true; } };
  document.createElement = (tag) => ({ tag, style: {}, click() {
    assert.ok(this.attached, "link clicked before it was added to the page");
    Object.assign(saved[saved.length - 1], { href: this.href, download: this.download });
  }, remove() { this.attached = false; } });
  const host = HOSTS[site];
  const ctx = {
    URL: FakeURL,
    Blob: class { constructor(parts, opts) { this.text = parts.join(""); this.type = opts.type; } },
    console: { log: (m) => logs.push(m) },
    location: { hostname: host, origin: `https://${host}` },
    document,
    getComputedStyle: () => ({ overflowY: "visible" }),
    setTimeout: (fn, ms) => time.setTimeout(fn, ms),
  };
  ctx.window = ctx;
  ctx.window.innerHeight = opt.view;
  return { ctx, time, saved, logs };
}

async function check(name, site, o, expect, options) {
  const { ctx, time, saved, logs } = page(site, o);
  if (options) ctx.__svOptions = options;
  vm.createContext(ctx);
  const msg = vm.runInContext(code, ctx);
  assert.match(msg, /scrolling/, name);
  assert.match(logs[0], /run __svSave\(\) to download links\.txt/, name); // the start hint
  await time.until(() => ctx.window.__svState.done);
  const got = [...ctx.window.__sv];
  // __svSave(): one links.txt download with every link, one per line, for people without Claude.
  assert.match(ctx.window.__svSave(), new RegExp(`^saved-videos: ${expect.total} links saved as links\\.txt`), name);
  assert.strictEqual(saved.length, 1, name);
  assert.strictEqual(saved[0].download, "links.txt", name);
  assert.strictEqual(saved[0].blob.type, "text/plain", name);
  assert.deepStrictEqual(saved[0].blob.text.trimEnd().split("\n"), got, name);
  await time.until(() => saved[0].revoked);
  assert.strictEqual(got.length, expect.total, `${name}: collected ${got.length} of ${expect.total}`);
  assert.match(ctx.window.__svStatus(), new RegExp(`^done: ${expect.total} links`), name);
  const seen = [];
  let i = 0;
  for (;;) {
    const chunk = ctx.window.__svChunk(i);
    if (chunk.startsWith("# no chunk")) break;
    // The browser tool cuts returned strings at 1000 characters: the whole string, header
    // line included, stays under 950.
    assert.ok(chunk.length < 950, `${name}: chunk ${i + 1} is ${chunk.length} characters`);
    const [head, ...urls] = chunk.split("\n");
    assert.match(head, new RegExp(`^# chunk ${i + 1} of \\d+, ${expect.total} links$`), name);
    seen.push(...urls);
    i++;
  }
  if (expect.total > 15) assert.ok(i > 1, `${name}: expected several chunks`);
  assert.strictEqual(new Set(seen).size, expect.total, name);
  assert.strictEqual(seen[0], expect.first, name);
  assert.ok(seen.every((u) => u.startsWith("https://")), name);
  for (const u of expect.has || []) assert.ok(got.includes(u), `${name}: missing ${u}`);
  for (const frag of expect.never || []) assert.ok(!got.some((u) => u.includes(frag)), `${name}: has ${frag}`);
  return { got, ctx, time };
}

(async () => {
  // TikTok: videos and photo posts, inside the collection grid. The notifications panel's
  // video links must not leak in.
  const tt = (i) => (i % 4 === 3 ? `/@chef.anna/photo/${7300000000000000000n + BigInt(i)}`
    : `/@chef.anna/video/${7300000000000000000n + BigInt(i)}?is_from_webapp=1`);
  const inbox = ["/@inbox.person/video/7111111111111111111", "https://www.tiktok.com/@inbox.person/video/7111111111111111112"];
  const ttExpect = { total: 57, first: "https://www.tiktok.com/@chef.anna/video/7300000000000000000",
    has: ["https://www.tiktok.com/@chef.anna/photo/7300000000000000003"], never: ["inbox.person"] };
  await check("tiktok collection", "tiktok",
    { total: 57, makeHref: tt, grid: "collection-item-list", inbox, latency: 800 }, ttExpect);
  await check("tiktok profile grid", "tiktok",
    { total: 57, makeHref: tt, grid: "user-post-item-list", inbox, latency: 800 }, ttExpect);
  // No grid list on the page: the whole page is read, still without the notifications panel.
  await check("tiktok without a grid list", "tiktok", { total: 57, makeHref: tt, inbox, latency: 800 }, ttExpect);

  // Instagram shows its first 21 posts at once (7 rows of 3): three steps down find nothing new
  // before the bottom, which must not end the harvest.
  const ig = (i) => (i % 2 ? `/p/CODE${i}/` : `/someone/reel/CODE${i}/?igsh=x`);
  const igFirst = "https://www.instagram.com/reel/CODE0/";
  const tall = { total: 60, makeHref: ig, perRow: 3, rowHeight: 400, firstLoad: 21, pageSize: 12, latency: 1200,
    buffer: 1000 };
  await check("instagram first 21 at once", "instagram", tall, { total: 60, first: igFirst });
  await check("instagram first 21 at once, no final pass", "instagram", tall, { total: 60, first: igFirst },
    { finalPass: false });

  // A grid that unloads rows and draws placeholders after fast jumps: only the slow final pass
  // sees every row.
  const unloading = { total: 90, makeHref: ig, perRow: 3, rowHeight: 300, firstLoad: 21, pageSize: 12, latency: 1500,
    buffer: 1, placeholders: true };
  await check("instagram unloading grid", "instagram", unloading, { total: 90, first: igFirst });
  // ...and without the final pass it does miss posts (so the case above tests the pass).
  {
    const { ctx, time } = page("instagram", unloading);
    ctx.__svOptions = { finalPass: false };
    vm.createContext(ctx);
    vm.runInContext(code, ctx);
    await time.until(() => ctx.window.__svState.done);
    assert.ok(ctx.window.__sv.size < 90, `no final pass still found ${ctx.window.__sv.size}`);
  }

  // A slow loader (7 s, longer than two rounds at the bottom): the harvest keeps waiting at the
  // bottom (about 3 s a round, 3 idle rounds) instead of giving up.
  const slow = await check("slow loader", "instagram",
    { total: 70, makeHref: ig, perRow: 3, rowHeight: 300, firstLoad: 21, pageSize: 12, latency: 7000 },
    { total: 70, first: igFirst }, { finalPass: false });
  assert.ok(slow.time.now > 3 * 3000, "should have waited at the bottom");

  // Watch Later / Liked / playlist pages: watch links with list parameters, Shorts links, and the
  // same video twice in different forms. One canonical URL per video id.
  const yid = (i) => `vid${String(i).padStart(5, "0")}_-x`;
  await check("youtube", "youtube", { total: 40, latency: 500, makeHref: (i) => (i % 7 === 6 ? [`/shorts/${yid(i)}`]
    : [`/watch?v=${yid(i)}&list=WL&index=${i + 1}&pp=sAQB`,
      ...(i % 3 === 0 ? [`/shorts/${yid(i)}?feature=share`] : []),
      ...(i % 5 === 0 ? [`https://www.youtube.com/watch?v=${yid(i)}&t=30s`] : [])]) },
    { total: 40, first: "https://www.youtube.com/watch?v=vid00000_-x" });
  // YouTube Music uses relative "watch?v=" links.
  await check("youtube music", "youtube-music", { total: 30, makeHref: (i) => `watch?v=${yid(i)}&list=LM` },
    { total: 30, first: "https://www.youtube.com/watch?v=vid00000_-x" });

  // Long URLs still make chunks under 950 characters.
  await check("long urls", "tiktok", { total: 40, grid: "collection-item-list",
    makeHref: (i) => `/@a.very.long.creator.handle.name.here/video/${7300000000000000000n + BigInt(i)}` },
  { total: 40, first: "https://www.tiktok.com/@a.very.long.creator.handle.name.here/video/7300000000000000000" });
  console.log("harvest ok");
})().catch((e) => { console.error(e); process.exit(1); });
