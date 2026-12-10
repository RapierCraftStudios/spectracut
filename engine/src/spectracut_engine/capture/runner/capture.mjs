// SpectraCut generic capture runner. Executes a job JSON produced by spectracut_engine.capture.plan().
//   node capture.mjs <job.json> <out dir>
// Writes <out>/shots/<id>.png and <out>/manifest.json (a ScreenSet). Generalised from the TokenBaton pipeline
// (capture.mjs: device viewports + theme + sandbox guard + page-script state setup; "connecting…" take discarded).
import {createRequire} from "node:module";
import {readFileSync, writeFileSync, mkdirSync} from "node:fs";
import {createHash} from "node:crypto";

const [jobPath, outDir] = process.argv.slice(2);
if (!jobPath || !outDir) { console.error("usage: node capture.mjs <job.json> <out dir>"); process.exit(64); }
const job = JSON.parse(readFileSync(jobPath, "utf8"));
mkdirSync(`${outDir}/shots`, {recursive: true});

// ---------------------------------------------------------------- sandbox guard
export function hostAllowed(url, allow) {
  let u; try { u = new URL(url); } catch { return false; }
  if (u.protocol !== "http:" && u.protocol !== "https:") return false;
  const port = u.port || (u.protocol === "https:" ? "443" : "80");
  return allow.some(a => { a = a.toLowerCase().trim(); return a.includes(":") ? a === `${u.hostname.toLowerCase()}:${port}` : a === u.hostname.toLowerCase(); });
}
const withQuery = (url, k, v) => { const u = new URL(url); u.searchParams.set(k, v); return u.toString(); };

// ---------------------------------------------------------------- playwright loading
function loadPlaywright() {
  const require = createRequire(import.meta.url);
  const home = process.env.HOME || "";
  const cands = [job.browser.playwright_module, process.env.PLAYWRIGHT_MODULE, "playwright-core", "playwright"].filter(Boolean);
  const paths = [process.cwd(), `${process.cwd()}/..`, `${home}/shots-tool`, `${home}/rw-render`];
  for (const c of cands) {
    for (const opts of [undefined, {paths}]) {
      try { return require(opts ? require.resolve(c, opts) : c); } catch {}
    }
  }
  throw new Error("playwright not found; set browser.playwright_module or $PLAYWRIGHT_MODULE");
}

// ---------------------------------------------------------------- in-page metrics
// Runs inside the page. `region` is a CSS-px clip {x,y,width,height} or null (the viewport).
function collectMetrics({region}) {
  const BUSY_TEXT = /\b(loading|connecting|reconnecting|spinner|skeleton|please wait|fetching|syncing|processing)\b/i;
  const BUSY_CLASS = /(^|[\s_-])(skeleton|spinner|shimmer|loading|placeholder-glow)([\s_-]|$)/i;
  const scale = window.devicePixelRatio || 1;
  const vw = window.innerWidth, vh = window.innerHeight;
  const R = region ? {l: region.x, t: region.y, r: region.x + region.width, b: region.y + region.height} : {l: 0, t: 0, r: vw, b: vh};
  const inRegion = r => r.width > 0 && r.height > 0 && r.right > R.l && r.left < R.r && r.bottom > R.t && r.top < R.b;
  const parseColor = s => { const m = s.match(/rgba?\(([^)]+)\)/); if (!m) return null; const p = m[1].split(/[ ,/]+/).filter(Boolean).map(Number); return {r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1}; };
  const over = (top, bot) => ({r: top.r * top.a + bot.r * (1 - top.a), g: top.g * top.a + bot.g * (1 - top.a), b: top.b * top.a + bot.b * (1 - top.a), a: 1});
  const lum = c => { const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }; return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b); };
  const ratio = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const visible = el => {
    for (let e = el; e && e.nodeType === 1; e = e.parentElement) {
      const cs = getComputedStyle(e);
      if (cs.display === "none" || cs.visibility === "hidden" || parseFloat(cs.opacity) === 0) return false;
    }
    return true;
  };
  const effOpacity = el => { let o = 1; for (let e = el; e && e.nodeType === 1; e = e.parentElement) o *= parseFloat(getComputedStyle(e).opacity); return o; };
  const bgOf = el => {
    const layers = [];
    for (let e = el; e && e.nodeType === 1; e = e.parentElement) {
      const c = parseColor(getComputedStyle(e).backgroundColor);
      if (c && c.a > 0) { layers.push(c); if (c.a >= 0.99) break; }
    }
    let acc = {r: 255, g: 255, b: 255, a: 1};
    for (let i = layers.length - 1; i >= 0; i--) acc = over(layers[i], acc);
    return acc;
  };
  const stats = a => {
    if (!a.length) return {count: 0, min: 0, p10: 0, median: 0};
    const s = [...a].sort((x, y) => x - y), q = f => s[Math.min(s.length - 1, Math.floor(f * (s.length - 1)))];
    return {count: s.length, min: s[0], p10: q(0.1), median: q(0.5)};
  };
  const fonts = [], contrasts = [], rects = [];
  const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const busy = new Set();
  for (let n = w.nextNode(); n; n = w.nextNode()) {
    const t = n.nodeValue.trim(); const el = n.parentElement;
    if (!t || !el || /^(SCRIPT|STYLE|NOSCRIPT|TEXTAREA)$/.test(el.tagName)) continue;
    const range = document.createRange(); range.selectNodeContents(n);
    const rect = range.getBoundingClientRect();
    if (!inRegion(rect) || !visible(el)) continue;
    const cs = getComputedStyle(el);
    fonts.push(parseFloat(cs.fontSize) * scale);
    const fg = parseColor(cs.color); const bg = bgOf(el);
    if (fg) { const eff = {...fg, a: fg.a * effOpacity(el)}; contrasts.push(ratio(over(eff, bg), bg)); }
    rects.push(rect);
    if (t.length < 60 && BUSY_TEXT.test(t)) busy.add(`text:${t.slice(0, 40)}`);
  }
  const all = document.body.querySelectorAll("*");
  for (const el of all) {
    const r = el.getBoundingClientRect();
    if (!inRegion(r) || r.width * r.height < 16) continue;
    const isBusyEl = el.getAttribute("aria-busy") === "true" || el.getAttribute("role") === "progressbar"
      || BUSY_CLASS.test(typeof el.className === "string" ? el.className : (el.getAttribute("class") || ""));
    if (isBusyEl && visible(el)) busy.add(`el:${el.tagName.toLowerCase()}.${String(el.className || el.getAttribute("role") || "aria-busy").slice(0, 30)}`);
  }
  // density: share of a 24x16 grid over the region holding text, media, or a distinct box
  const GX = 24, GY = 16, cells = new Set();
  const mark = r => {
    const x0 = Math.max(0, Math.floor((Math.max(r.left, R.l) - R.l) / (R.r - R.l) * GX)), x1 = Math.min(GX - 1, Math.floor((Math.min(r.right, R.r) - R.l) / (R.r - R.l) * GX - 1e-6));
    const y0 = Math.max(0, Math.floor((Math.max(r.top, R.t) - R.t) / (R.b - R.t) * GY)), y1 = Math.min(GY - 1, Math.floor((Math.min(r.bottom, R.b) - R.t) / (R.b - R.t) * GY - 1e-6));
    for (let x = x0; x <= x1; x++) for (let y = y0; y <= y1; y++) cells.add(y * GX + x);
  };
  rects.forEach(mark);
  const rootBg = bgOf(document.body);
  for (const el of all) {
    const r = el.getBoundingClientRect();
    if (!inRegion(r) || r.width * r.height < 400 || !visible(el)) continue;
    if (/^(IMG|SVG|CANVAS|VIDEO|PICTURE)$/i.test(el.tagName)) { mark(r); continue; }
    if (r.width * r.height > 0.5 * (R.r - R.l) * (R.b - R.t)) continue;
    const c = parseColor(getComputedStyle(el).backgroundColor);
    if (c && c.a > 0.3 && Math.abs(lum(over(c, rootBg)) - lum(rootBg)) > 0.01) mark(r);
  }
  return {font_px: stats(fonts), contrast: stats(contrasts), busy_count: busy.size, busy_samples: [...busy].slice(0, 6), density: cells.size / (GX * GY)};
}

// ---------------------------------------------------------------- main
const pw = loadPlaywright();
const exe = job.browser.executable_path || process.env.SPECTRACUT_CHROMIUM || undefined;
const browser = await pw.chromium.launch({executablePath: exe, args: job.browser.args || []});
const records = [];
let blocked = 0;

async function runStep(page, step, cap) {
  switch (step.op) {
    case "goto": {
      let u = new URL(step.url, page.url() && page.url() !== "about:blank" ? page.url() : cap.url).toString();
      if (!hostAllowed(u, job.allow_hosts)) throw new Error(`goto refused: ${u} not in allow_hosts`);
      if (cap.theme.query) u = withQuery(u, cap.theme.query.key, cap.theme.query.value);
      await page.goto(u, {waitUntil: "load"}); break;
    }
    case "click": await page.locator(step.selector).first().click(); break;
    case "type": step.clear === false ? await page.locator(step.selector).first().pressSequentially(step.text) : await page.locator(step.selector).first().fill(step.text); break;
    case "press": step.selector ? await page.locator(step.selector).first().press(step.key) : await page.keyboard.press(step.key); break;
    case "eval": await page.evaluate(step.script); break;
    case "wait": await page.waitForTimeout(step.ms); break;
    case "set_storage":
      await page.evaluate(([area, k, v]) => (area === "session" ? sessionStorage : localStorage).setItem(k, v), [step.area || "local", step.key, step.value]);
      if (step.reload) await page.reload({waitUntil: "load"});
      break;
    case "scroll":
      if (step.selector) await page.locator(step.selector).first().scrollIntoViewIfNeeded();
      else await page.evaluate(y => window.scrollTo(0, y), step.y);
      break;
    default: throw new Error(`unknown step op ${step.op}`);
  }
}

async function captureOne(cap) {
  const d = cap.device, t = cap.theme;
  const ctx = await browser.newContext({
    viewport: {width: d.width, height: d.height}, deviceScaleFactor: d.scale, isMobile: !!d.mobile, hasTouch: !!d.mobile,
    colorScheme: t.color_scheme || "light", timezoneId: job.browser.timezone, locale: job.browser.locale,
  });
  const errors = [];
  try {
    await ctx.addInitScript(({fixtures, theme}) => {
      try { window.__FIXTURES__ = fixtures; } catch {}
      try { if (theme.storage) (theme.storage.area === "session" ? sessionStorage : localStorage).setItem(theme.storage.key, theme.storage.value); } catch {}
      const apply = () => {
        const h = document.documentElement; if (!h) return false;
        if (theme.html_class) h.classList.add(theme.html_class);
        if (theme.html_attr) h.setAttribute(theme.html_attr.key, theme.html_attr.value);
        return true;
      };
      if (theme.html_class || theme.html_attr) { if (!apply()) document.addEventListener("DOMContentLoaded", apply); }
    }, {fixtures: job.fixtures || {}, theme: t});
    // sandbox guard on every request (page, subresources, XHR): non-allowed hosts are aborted, never fetched
    await ctx.route("**/*", route => {
      const u = route.request().url();
      if (/^(data|blob|about):/.test(u) || hostAllowed(u, job.allow_hosts)) return route.fallback();
      blocked++; errors.push(`blocked request ${u.slice(0, 80)}`); return route.abort("blockedbyclient");
    });
    for (const [glob, body] of Object.entries(job.route_fixtures || {}))
      await ctx.route(glob, route => route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(body)}));
    const page = await ctx.newPage();
    page.on("pageerror", e => errors.push(`pageerror ${String(e.message).slice(0, 120)}`));
    if (!hostAllowed(cap.url, job.allow_hosts)) throw new Error(`refused: ${cap.url} not in allow_hosts`);
    await page.goto(cap.url, {waitUntil: "load"});
    for (const s of cap.steps) await runStep(page, s, cap);
    if (cap.wait_for) {
      const to = cap.wait_for.timeout_ms || 15000;
      if (cap.wait_for.selector) await page.waitForSelector(cap.wait_for.selector, {timeout: to, state: "visible"}).catch(e => errors.push(`wait_for selector: ${e.message.split("\n")[0]}`));
      else await page.waitForFunction(cap.wait_for.function, null, {timeout: to}).catch(e => errors.push(`wait_for function: ${e.message.split("\n")[0]}`));
    }
    await page.evaluate(() => document.fonts && document.fonts.ready);
    // busy indicators get settle_busy_ms to clear; a state that stays busy is reported, not hidden
    const arg = {region: cap.hero_region};
    let m = await page.evaluate(collectMetrics, arg);
    const t0 = Date.now(); let settled = true;
    while (m.busy_count > 0 && Date.now() - t0 < (job.browser.settle_busy_ms || 0)) { await page.waitForTimeout(200); m = await page.evaluate(collectMetrics, arg); }
    if (m.busy_count > 0) settled = false;
    await page.waitForTimeout(250);
    m = await page.evaluate(collectMetrics, arg);
    for (const sel of cap.redact || []) await page.evaluate(s => document.querySelectorAll(s).forEach(e => { e.style.filter = "blur(10px)"; }), sel);
    const file = `shots/${cap.id}.png`;
    const shotOpts = {path: `${outDir}/${file}`, fullPage: !!cap.full_page, animations: "disabled"};
    if (cap.hero_region) { shotOpts.clip = {x: cap.hero_region.x, y: cap.hero_region.y, width: cap.hero_region.width, height: cap.hero_region.height}; shotOpts.fullPage = false; }
    await page.screenshot(shotOpts);
    const buf = readFileSync(`${outDir}/${file}`);
    const w = buf.readUInt32BE(16), h = buf.readUInt32BE(20);   // PNG IHDR
    records.push({id: cap.id, screen: cap.screen, state: cap.state, device: d.name, theme: t.name, file,
      sha256: createHash("sha256").update(buf).digest("hex"), width: w, height: h, scale: d.scale, url: page.url(),
      metrics: {...m, settled, errors}, verdict: {status: "unrated", reasons: [], score: 0, per_usage: {}}, picked: false});
    console.log("shot", cap.id, `${w}x${h}`, `busy=${m.busy_count}`, `median=${m.font_px.median}`);
  } catch (e) {
    errors.push(String(e.message).split("\n")[0]);
    console.log("FAIL", cap.id, errors.join(" | "));
    records.push({id: cap.id, screen: cap.screen, state: cap.state, device: d.name, theme: t.name, file: "", sha256: "", width: 1, height: 1,
      scale: d.scale, url: cap.url, metrics: {errors}, verdict: {status: "unrated", reasons: [], score: 0, per_usage: {}}, picked: false});
  } finally { await ctx.close(); }
}

for (const cap of job.captures) await captureOne(cap);   // sequential: one job, one browser, low priority
await browser.close();
writeFileSync(`${outDir}/manifest.json`, JSON.stringify({job: job.job, captures: records}, null, 1));
console.log(`done ${records.length} captures, ${blocked} blocked requests`);
