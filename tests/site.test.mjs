// Motion Radar site checks: run with `node tests/site.test.mjs` from the repo root.
// Serves the repo, opens every view at desktop and phone width in Chromium, and fails on
// script errors, serious accessibility findings (axe-core), sideways scrolling on phones,
// pills of one group with different widths, see-through hover cards, and charts without zoom.
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { chromium } from 'playwright';

const ROOT = process.cwd(), PORT = 8765 + Math.floor(Math.random() * 1000);
const VIEWS = ['tournaments', 'tournaments/lineup', 'tournaments/standings', 'tournaments/chart', 'tournaments/analytics',
  'creators', 'cards', 'charts', 'radar', 'wallets', 'rewind'];
const ZOOMABLE = {'tournaments/chart': ['tv'], 'tournaments/analytics': ['ana1', 'ana2'], creators: ['pps'], radar: ['radar'], cards: ['cs']};
const TYPES = {'.html': 'text/html', '.json': 'application/json', '.js': 'text/javascript', '.css': 'text/css'};
const AXE = fs.readFileSync(path.join(ROOT, 'node_modules/axe-core/axe.min.js'), 'utf8');
// the wallet the checks look at: MR_WALLET, or the leader of the newest saved tournament
const WALLET = process.env.MR_WALLET || (() => {
  const dir = path.join(ROOT, 'data/tournaments'), files = fs.existsSync(dir) ? fs.readdirSync(dir).filter(f => /^0x.*\.json$/.test(f)) : [];
  const docs = files.map(f => JSON.parse(fs.readFileSync(path.join(dir, f)))).filter(d => d.snaps?.length).sort((a, b) => String(b.meta?.startsAt).localeCompare(String(a.meta?.startsAt)));
  return docs[0]?.snaps.at(-1).users[0]?.walletAddress || '0x0000000000000000000000000000000000000001';
})();

const server = http.createServer((req, res) => {
  const u = decodeURIComponent(new URL(req.url, 'http://x').pathname), f = path.join(ROOT, u === '/' ? 'index.html' : u);
  if (!f.startsWith(ROOT) || !fs.existsSync(f) || fs.statSync(f).isDirectory()){ res.writeHead(404); res.end('{}'); return; }
  res.writeHead(200, {'Content-Type': TYPES[path.extname(f)] || 'application/octet-stream'}); fs.createReadStream(f).pipe(res);
});
await new Promise(r => server.listen(PORT, r));

const fails = [], note = m => { fails.push(m); console.log('FAIL', m); };
const browser = await chromium.launch(process.env.MR_CHROME ? {executablePath: process.env.MR_CHROME} : {});

async function open(width){
  const ctx = await browser.newContext({viewport: {width, height: width < 500 ? 800 : 900}, isMobile: width < 500, hasTouch: width < 500});
  await ctx.addInitScript(w => { try { localStorage.setItem('mr-anw', w); } catch (e) {} }, WALLET);
  const page = await ctx.newPage(), errors = [];
  page.on('pageerror', e => errors.push(String(e).slice(0, 300)));
  if (process.env.MR_LWC) await page.route('https://cdn.jsdelivr.net/npm/lightweight-charts@*/**', r => r.fulfill({path: process.env.MR_LWC, headers: {'Access-Control-Allow-Origin': '*', 'Content-Type': 'text/javascript'}}));
  if (process.env.MR_OFFLINE) await page.route(/^https:\/\/(rpc\.fluent\.xyz|fonts\.)/, r => r.abort());
  await page.goto(`http://localhost:${PORT}/#tournaments`);
  // the site's state lives in top-level let/const bindings, which are globals but not window properties
  await page.waitForFunction('typeof DATA !== "undefined" && DATA', null, {timeout: 120000});
  await page.waitForFunction('typeof AN !== "undefined" && AN', null, {timeout: 90000}).catch(() => console.log('note: on-chain card data did not load; card checks are limited'));
  await page.waitForTimeout(1500);
  return {ctx, page, errors};
}

// desktop: errors, accessibility, consistency, zoom
{
  const {ctx, page, errors} = await open(1344);
  await page.addScriptTag({content: AXE});
  for (const v of VIEWS){
    await page.evaluate(h => { location.hash = h; }, v); await page.waitForTimeout(1300);
    const ax = await page.evaluate(async () => (await axe.run(document, {resultTypes: ['violations'], runOnly: {type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']}}))
      .violations.filter(x => x.impact === 'critical' || x.impact === 'serious').map(x => `${x.id} (${x.impact}) ×${x.nodes.length}: ${x.nodes[0].target.join(' ')}`));
    ax.forEach(a => note(`accessibility ${v}: ${a}`));
    const pills = await page.evaluate(() => {
      const bad = [], same = (els, what) => { const w = [...els].filter(e => e.offsetParent).map(e => Math.round(e.getBoundingClientRect().width)); if (w.length > 1 && Math.max(...w) - Math.min(...w) > 1) bad.push(`${what}: ${w.join(',')}`); };
      document.querySelectorAll('.tv-rules').forEach(g => same(g.querySelectorAll('.tv-pill'), 'rule pills'));
      document.querySelectorAll('table').forEach(t => { same(t.querySelectorAll('.rch'), 'rarity pills in ' + (t.id || 'a table')); same(t.querySelectorAll('td .tv-pill'), 'pills in ' + (t.id || 'a table')); });
      document.querySelectorAll('.tvp-l').forEach(g => same(g.querySelectorAll('.tv-pill.sm'), 'boost pills'));
      return bad;
    });
    pills.forEach(p => note(`consistency ${v}: ${p}`));
    for (const k of ZOOMABLE[v] || []){
      const ok = await page.evaluate(async k => {
        const w = document.querySelector(`.zw[data-zk="${k}"]`);
        if (!w && k === 'cs' && !AN) return 'ok';   // the cards chart needs the on-chain data
        if (!w || !ZMETA[k]) return 'no zoom wrapper';
        const d0 = ZMETA[k].dom.slice(); w.querySelector('[data-z="in"]').click(); await new Promise(r => setTimeout(r, 300));
        const d1 = ZMETA[k].dom; if (!(d1[1] - d1[0] < d0[1] - d0[0])) return 'zoom in did nothing';
        document.querySelector(`.zw[data-zk="${k}"] [data-z="reset"]`).click(); await new Promise(r => setTimeout(r, 300));
        return ZM[k] ? 'reset did not reset' : 'ok';
      }, k);
      if (ok !== 'ok') note(`zoom ${v} ${k}: ${ok}`);
    }
  }
  const opaque = await page.evaluate(() => ['tip', 'itip', 'tvSide'].map(id => { const e = document.getElementById(id); if (!e) return null; const c = getComputedStyle(e), bg = c.backgroundImage + ' ' + c.backgroundColor; return /rgba\([^)]*,\s*0?\.\d+\)/.test(c.backgroundImage) || /rgba\([^)]*,\s*0?\.\d+\)/.test(c.backgroundColor) && !/gradient/.test(c.backgroundImage) ? id + ': ' + bg : null; }).filter(Boolean));
  opaque.forEach(o => note(`hover card not opaque: ${o}`));
  errors.forEach(e => note(`script error (desktop): ${e}`));
  await ctx.close();
}
// phone: errors and sideways scrolling
{
  const {ctx, page, errors} = await open(390);
  for (const v of VIEWS){
    await page.evaluate(h => { location.hash = h; }, v); await page.waitForTimeout(1100);
    const o = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    if (o > 1) note(`phone ${v}: page scrolls sideways by ${o}px`);
  }
  errors.forEach(e => note(`script error (phone): ${e}`));
  await ctx.close();
}
await browser.close(); server.close();
console.log(fails.length ? `\n${fails.length} problem(s) found` : `\nAll checks passed: ${VIEWS.length} views at 1344 and 390 px`);
process.exit(fails.length ? 1 : 0);
