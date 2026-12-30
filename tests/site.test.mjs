// Motion Radar site checks: `node tests/site.test.mjs` from the repo root, with the collector's data in ./data.
// 1. Data: every saved tournament update adds up. 2. Pages: every view opens at desktop and phone width without script
// errors, broken values, sideways scrolling or serious accessibility findings. 3. Pictures: every image window opens and
// draws in landscape, square and portrait.
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { chromium } from 'playwright';

const ROOT = process.cwd(), PORT = 8765 + Math.floor(Math.random() * 1000);
const TYPES = {'.html': 'text/html', '.json': 'application/json', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png'};
const AXE = fs.readFileSync(path.join(ROOT, 'node_modules/axe-core/axe.min.js'), 'utf8');
const fails = [], fail = m => { fails.push(m); console.log('FAIL', m); };
const json = f => JSON.parse(fs.readFileSync(path.join(ROOT, 'data', f), 'utf8'));

/* 1. data */
const list = json('tournaments/index.json').tournaments, docs = [];
for (const t of list){
  const f = path.join(ROOT, 'data/tournaments', t.tournamentId + '.json'); if (!fs.existsSync(f)) continue;
  const d = JSON.parse(fs.readFileSync(f)); docs.push([t, d]);
  if (/"(xScore|instagramScore|tiktokScore|youtubeScore)"/.test(JSON.stringify(d.snaps.at(-1) || {}))) fail(t.label + ': per-platform points are in the public file');
  for (const s of d.snaps){
    const U = (s.users || []).slice().sort((a, b) => a.lineupTournamentRank - b.lineupTournamentRank);
    for (const u of U){ const sum = u.lineup.reduce((a, q) => a + (q.talentFinalScore || 0), 0); if (u.lineup.length === 5 && Math.abs(sum - u.lineupFinalScore) > .05){ fail(`${t.label} ${s.asOf}: a lineup does not add up (${sum} and ${u.lineupFinalScore})`); break; } }
    if (U.some((u, i) => i && u.lineupFinalScore > U[i - 1].lineupFinalScore + 1e-6)) fail(`${t.label} ${s.asOf}: places are not in order of points`);
  }
  if (Date.parse(t.endsAt) < Date.now() - 36e5){ const r = path.join(ROOT, 'data/tournaments/results', t.tournamentId + '.json'); if (!fs.existsSync(r)) fail(t.label + ': no results file'); }
}
const newest = docs.filter(([, d]) => d.snaps.length).sort((a, b) => Date.parse(b[0].startsAt) - Date.parse(a[0].startsAt))[0];
// the wallet the pages are opened with: MR_WALLET, or a player in the middle of the newest tournament
const WALLET = process.env.MR_WALLET || newest?.[1].snaps.at(-1).users[14]?.walletAddress || '';

/* the small tournament files say the same as the full ones: every wallet, place, pick and creator of every update */
{
  const src = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8'), a = src.indexOf('function unpackTour(d){'), b = src.indexOf('async function tourDoc(id, fresh){'), unpack = new Function(src.slice(a, b) + ';return unpackTour')();
  for (const [t, d] of docs){
    const f = path.join(ROOT, 'data/tournaments/small', t.tournamentId + '.json'); if (!fs.existsSync(f)){ if (d.snaps.length) fail(t.label + ': no small file'); continue; }   // none before the first update
    const s = unpack(JSON.parse(fs.readFileSync(f))), r = x => Math.round((x || 0) * 1e5);
    const key = e => JSON.stringify(e.snaps.map(q => [q.asOf, (q.users || []).map(u => [u.walletAddress, u.lineupTournamentRank, r(u.lineupFinalScore), u.lineup.map(p => [p.talentId, r(p.talentFinalScore)])]), (q.talents || []).map(c => [c.talentId, c.talentName, c.rank, r(c.talentBaseScore)])]));
    const A = JSON.parse(key(d)), B = JSON.parse(key(s)), near = (x, y) => typeof x === 'number' && typeof y === 'number' ? Math.abs(x - y) <= 1 : Array.isArray(x) ? Array.isArray(y) && x.length === y.length && x.every((v, i) => near(v, y[i])) : x === y;
    if (!near(A, B)) fail(t.label + ': the small file differs from the full one');
  }
}
/* the pictures are cached for a year, so their address has to change with the file */
const html = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8'), pv = crypto.createHash('md5').update(fs.readFileSync(path.join(ROOT, 'portraits.js'))).digest('hex').slice(0, 8);
if (!html.includes(`/portraits.js?v=${pv}"`)) fail(`portraits.js changed: its address in index.html needs ?v=${pv}`);
/* what each creator cost at the lock of a tournament, read straight from the saved updates */
function starsAtLock(t){
  if (t.frozen?.s){  for (const m of Object.keys(json('index.json').months)){ const d = json(m + '.json'); d.ids.forEach((id, i) => { (starsAtLock.n ??= {})[id] = d.names[i]; }); } const E = Object.entries(t.frozen.s); return {s: {rows: E.map(([id, v], i) => [i, 0, 0, 0, 0, v])}, names: E.map(([id]) => starsAtLock.n[id])}; }   // Motion's own fixed prices
  const ix = json('index.json'), ms = Date.parse(t.lineupLocksAt); let best = null;
  for (const m of Object.keys(ix.months)) for (const s of json(m + '.json').snapshots) if (Date.parse(s.asOf) <= ms && (!best || s.asOf > best.s.asOf)) best = {s, names: json(m + '.json').names};
  return best;
}

/* the site */
const server = http.createServer((req, res) => {
  const u = decodeURIComponent(new URL(req.url, 'http://x').pathname), f = path.join(ROOT, u === '/' ? 'index.html' : u);
  if (!f.startsWith(ROOT) || !fs.existsSync(f) || fs.statSync(f).isDirectory()){ res.writeHead(404); res.end('{}'); return; }
  res.writeHead(200, {'Content-Type': TYPES[path.extname(f)] || 'application/octet-stream'}); fs.createReadStream(f).pipe(res);
});
await new Promise(r => server.listen(PORT, r));
const browser = await chromium.launch(process.env.MR_CHROME ? {executablePath: process.env.MR_CHROME} : {});
async function open(width){
  const phone = width < 500, ctx = await browser.newContext({viewport: {width, height: phone ? 800 : 900}, isMobile: phone, hasTouch: phone});
  await ctx.addInitScript(w => { try { localStorage.setItem('mr-anw', w); } catch (e) {} }, WALLET);
  if (process.env.MR_LWC) await ctx.route('https://cdn.jsdelivr.net/npm/lightweight-charts@*/**', r => r.fulfill({path: process.env.MR_LWC, headers: {'Access-Control-Allow-Origin': '*', 'Content-Type': 'text/javascript'}}));
  const page = await ctx.newPage(), errors = []; page.on('pageerror', e => errors.push(String(e).slice(0, 300)));
  await page.goto(`http://localhost:${PORT}/#home`);
  await page.waitForFunction('typeof DATA !== "undefined" && DATA', null, {timeout: 120000}); await page.waitForTimeout(3000);
  return {ctx, page, errors};
}
/* layout: a word broken over two lines, or a button that sticks out of its panel */
const LAYOUT = () => {
  const out = new Set(), seen = e => { const r = e.getBoundingClientRect(); return r.width > 1 && r.height > 1 && getComputedStyle(e).visibility !== 'hidden'; };
  const main = document.querySelector('main') || document.body, w = document.createTreeWalker(main, NodeFilter.SHOW_TEXT);
  for (let n; (n = w.nextNode());){
    const e = n.parentElement; if (!e || !n.data.trim() || e.closest('svg,script,style,dialog:not([open]),textarea') || !seen(e)) continue;
    for (const m of n.data.matchAll(/[A-Za-z]{4,14}(?![\w.…-])/g)){
      const r = document.createRange(); r.setStart(n, m.index); r.setEnd(n, m.index + m[0].length);
      const t = [...r.getClientRects()].filter(q => q.width > 1).map(q => Math.round(q.top)); if (t.length > 1 && Math.max(...t) - Math.min(...t) > 6){ out.add(`"${m[0]}" is broken over ${t.length} lines`); break; }
    }
  }
  for (const b of main.querySelectorAll('button,select,input,[class*="Row"]')){
    const p = b.closest('section.nxBox,article.panel'); if (!p || !seen(b)) continue;
    let s = b.parentElement, scroll = false; while (s && s !== p){ if (/auto|scroll|hidden|clip/.test(getComputedStyle(s).overflowX)) scroll = true; s = s.parentElement; }
    const q = b.getBoundingClientRect(), r = p.getBoundingClientRect(); if (!scroll && (q.right > r.right + 1 || q.left < r.left - 1)) out.add(`"${(b.textContent || b.id).trim().slice(0, 30)}" sticks out of its panel`);
  }
  return [...out].slice(0, 6);
};
const VIEWS = ['home', 'creators', 'cards', 'lab', 'media', 'draft', 'draft/mine', 'charts', 'radar', 'packs', 'wallets', 'tournaments', 'tournaments/lineup', 'tournaments/standings', 'tournaments/chart', 'tournaments/analytics', 'tournaments/field', 'tournaments/history'];

/* 2. pages */
for (const width of [1344, 390]){
  const {ctx, page, errors} = await open(width);
  for (const v of VIEWS){
    await page.evaluate(h => { location.hash = h; }, v); await page.waitForTimeout(1800);
    const q = await page.evaluate(() => ({over: document.documentElement.scrollWidth - document.documentElement.clientWidth, len: document.body.innerText.length, bad: document.body.innerText.match(/\bNaN\b|\bundefined\b|\bInfinity\b|\[object/g)}));
    if (q.over > 1) fail(`${v} at ${width}px scrolls sideways by ${q.over}px`);
    if (q.bad) fail(`${v} at ${width}px shows ${[...new Set(q.bad)].join(', ')}`);
    if (q.len < 200) fail(`${v} at ${width}px is nearly empty`);
    for (const m of await page.evaluate(LAYOUT)) fail(`${v} at ${width}px: ${m}`);
    for (const [sub, sel] of Object.entries(v === 'lab' ? Object.fromEntries(['scatter', 'heatmap', 'rank', 'star', 'consistency', 'activity'].map(k => [k, k])) : v === 'draft' ? {backtest: 'backtest'} : {})){
      const ok = await page.evaluate(k => { const b = [...document.querySelectorAll('#nx button')].find(b => b.offsetParent && b.textContent.trim().toLowerCase().startsWith(k)); b?.click(); return !!b; }, sel);
      if (!ok){ fail(`${v}: no ${sub} tab`); continue; }
      await page.waitForTimeout(1500);
      for (const m of await page.evaluate(LAYOUT)) fail(`${v} › ${sub} at ${width}px: ${m}`);
      if (sub === 'backtest') await page.evaluate(() => document.querySelector('[data-nx="mode"][data-arg="build"]').click());
    }
    if (v === 'draft'){   // the panel of a picked creator is part of the page: take the best lineup of all creators when the wallet's cards did not load (no chain access)
      const shown = await page.evaluate(async () => { const w = ms => new Promise(r => setTimeout(r, ms)); if (!document.querySelector('.luWho')){ const hit = q => [...document.querySelectorAll(q)].find(b => b.offsetParent && !b.disabled)?.click(); hit('[data-nx="mode"][data-arg="build"]'); await w(800); hit('[data-nx="pool"][data-arg="all"]'); await w(2000); } return !!document.querySelector('.luWho'); });
      if (!shown) fail(`draft at ${width}px: the picked creator's panel is not shown`);
    }
    {
      await page.evaluate(AXE);
      const ax = await page.evaluate(async () => (await axe.run(document, {resultTypes: ['violations'], runOnly: {type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']}}))
        .violations.filter(x => x.impact === 'critical' || x.impact === 'serious').map(x => `${x.id} (${x.impact}) x${x.nodes.length}: ${x.nodes[0].target.join(' ')}`));
      ax.forEach(a => fail(`accessibility, ${v} at ${width}px: ${a}`));
    }
  }
  /* every dotted title inside a creator window opens its explanation on top of the window */
  await page.evaluate(() => { location.hash = '#creators'; }); await page.waitForTimeout(1500);
  for (const m of await page.evaluate(async () => {
    const wait = ms => new Promise(r => setTimeout(r, ms)), out = [];
    [...document.querySelectorAll('[data-nx=creator]')].find(e => e.getClientRects().length).click(); await wait(1200);
    const D = document.querySelector('dialog[open]'); if (!D) return ['did not open'];
    for (const t of ['form', 'events', 'social', 'activity']){
      D.querySelector('[data-nx=prTab][data-arg=' + t + ']').click(); await wait(900);
      const b = D.querySelector('#prPane .info'); if (!b){ out.push(t + ': no explanation'); continue; }
      b.scrollIntoView({block: 'center'}); await wait(300); b.click(); await wait(200);
      const p = document.getElementById('itip'), r = p.getBoundingClientRect();
      if (!r.width || !p.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2))) out.push(t + ': the explanation is hidden');
      b.click();
    }
    D.close(); return out;
  })) fail(`creator window at ${width}px, ${m}`);
  /* tournament analytics count with the stars at the lock, not with today's */
  if (newest){
    const L = starsAtLock(newest[0]), st = new Map(L.s.rows.map(r => [L.names[r[0]], r[5]]));
    await page.evaluate(id => { TOUR.sel = id; location.hash = '#tournaments/analytics'; }, newest[0].tournamentId); await page.waitForTimeout(2500);
    const seen = await page.evaluate(() => [...document.querySelectorAll('#taBody .ta-l li')].map(e => [e.querySelector('.nx1').textContent, +(e.querySelector('.tc-st')?.textContent.replace(/\D/g, '') || 0)]));
    if (seen.length < 10) fail(`analytics at ${width}px list only ${seen.length} creators`);
    for (const [n, s] of seen) if (st.has(n) && st.get(n) !== s) fail(`analytics at ${width}px: ${n} shows ${s} stars, ${st.get(n)} at the lock`);
  }
  /* while Motion keeps star prices frozen, every tab shows those prices */
  const ice = list.filter(t => t.frozen?.s && Date.now() < Date.parse(t.lineupLocksAt)).sort((x, y) => Date.parse(x.startsAt) - Date.parse(y.startsAt))[0];
  if (ice) for (const m of await page.evaluate(async Z => { await tourLoad(); render(); const out = []; for (const r of DATA.rows) if (Z[r.id] && r.stars !== Z[r.id]) out.push(`${r.name}: ${r.stars} stars, Motion froze ${Z[r.id]}`);
    location.hash = '#draft'; await new Promise(r => setTimeout(r, 1500)); document.querySelector('[data-nx="pool"][data-arg="all"]')?.click(); await new Promise(r => setTimeout(r, 1200)); let seen = 0;
    for (const e of document.querySelectorAll('#nx article')){ const r = DATA.rows.find(r => e.innerText.split('\n').some(x => x.trim() === r.name)), x = e.innerText.match(/(?<![\d.,])([1-8]) ?★/); if (r && x){ seen++; if (+x[1] !== Z[r.id]) out.push(`Lineup Studio: ${r.name} shows ${x[0]}, Motion froze ${Z[r.id]}`); } }
    // the suggested five was made with other prices: it has to follow the frozen ones and stay within the cap
    const w = ms => new Promise(r => setTimeout(r, ms)), T = TOUR.list.filter(t => t.frozen), keep = T.map(t => t.frozen);
    T.forEach((t, i) => { t.frozen = {at: keep[i].at, s: Object.fromEntries(Object.keys(keep[i].s).map(k => [k, 1]))}; }); render(); NX.refresh(); await w(700); T.forEach((t, i) => { t.frozen = keep[i]; }); render(); NX.refresh(); await w(700);
    const used = document.querySelector('.lineNumbers')?.innerText.match(/Stars used\s+(\d+) \/ (\d+)/); if (!used || +used[1] > +used[2]) out.push('Lineup Studio: the suggested five uses ' + (used ? used[0].replace(/\s+/g, ' ') : 'nothing') + ' after a price change');
    if (seen < 5) out.push('Lineup Studio: only ' + seen + ' star prices found');
    return out.slice(0, 5); }, ice.frozen.s)) fail(`stars at ${width}px: ${m}`);
  /* Must include: every suggested five holds the required creators, stays within the stars, and is never better than without them */
  for (const m of await page.evaluate(async () => { const w = ms => new Promise(r => setTimeout(r, ms)), $ = q => document.querySelector(q), out = [], num = e => +(e?.innerText || '').replace(/[^\d.]/g, '');
    location.hash = '#draft'; await w(1500); $('[data-nx="mode"][data-arg="build"]')?.click(); await w(400); $('[data-nx="pool"][data-arg="all"]')?.click(); await w(900); $('[data-nx="optimize"]')?.click(); await w(500); const free = num($('.optMain strong'));
    const add = async n => { const s = $('[data-change="must"]'), o = [...s.options].filter(o => o.value).sort((a, b) => +b.text.match(/(\d) ★/)[1] - +a.text.match(/(\d) ★/)[1])[n]; s.value = o.value; const name = o.text.replace(/ · \d ★$/, ''); s.dispatchEvent(new Event('change', {bubbles: true})); await w(500); return name; };
    const N = [await add(70), await add(40)], L = [...document.querySelectorAll('.optMatch')]; if (!L.length) out.push('no lineup with ' + N.join(' and '));
    for (const e of L){ const names = [...e.querySelectorAll('.optName')].map(x => x.innerText), st = e.innerText.match(/(\d+) \/ (\d+)/); if (names.length !== 5 || N.some(n => !names.includes(n))) out.push('a lineup without ' + N.join(' and ') + ': ' + names.join(', ')); if (+st[1] > +st[2]) out.push('over the star limit: ' + st[0]); }
    if (num($('.optMain strong')) > free + .1) out.push('better with required creators than without'); $('[data-nx="mustClear"]')?.click(); await w(400); if ($('.mustChip')) out.push('Clear leaves creators'); return out; })) fail(`must include at ${width}px: ${m}`);
  /* a creator in the lineup builder: the panel follows the pick, and its tournament figures are the ones in Motion's saved standings */
  await page.evaluate(() => { location.hash = '#draft'; }); await page.waitForTimeout(1500);
  for (const m of await page.evaluate(async () => {
    const wait = ms => new Promise(r => setTimeout(r, ms)), out = [], $$ = s => [...document.querySelectorAll(s)];
    $$('[data-nx=pool][data-arg=all]')[0]?.click(); await wait(900);
    const picks = $$('.studioPick [data-nx=luPick]'); if (picks.length !== 5) return ['no best lineup to look at'];
    picks[2].click(); await wait(400);
    if (document.querySelector('.studioPick.luOn')?.dataset.pick !== picks[2].dataset.arg) out.push('the picked creator is not marked');
    for (const s of ['gen', 'event']){
      $$('#luBox [data-nx=luScope][data-arg=' + s + ']')[0].click(); await wait(s === 'event' ? 3000 : 500);
      if (!document.querySelector('#luChart svg path')) out.push(s + ': no chart');
      if ($$('#luBox .luStats strong').length !== 6) out.push(s + ': not six figures');
      if (/NaN|undefined|Infinity/.test(document.getElementById('luBox').innerText)) out.push(s + ': broken value');
    }
    $$('#luBox [data-nx=luFull].flat')[0].click(); await wait(900);
    for (const b of $$('#nxDialog [data-nx=cEvent]').map(b => b.dataset.arg)){
      $$('#nxDialog [data-nx=cEvent]').find(x => x.dataset.arg === b).click(); await wait(300); const D = document.getElementById('nxDialog');
      if (!D.querySelector('#prChart svg path') || /NaN|undefined|Infinity/.test(D.innerText)) out.push('window, ' + b.slice(0, 8) + ': no chart or a broken value');
      if (D.scrollWidth > D.clientWidth + 1) out.push('window, ' + b.slice(0, 8) + ': scrolls sideways');
    }
    document.getElementById('nxDialog').close(); return out;
  })) fail(`creator in the lineup at ${width}px: ${m}`);
  for (const [t, d] of docs.filter(([, d]) => d.snaps.some(s => (s.talents || []).some(c => c.talentBaseScore > 0)))){
    const s = d.snaps.at(-1), U = s.users.slice().sort((a, b) => b.lineupFinalScore - a.lineupFinalScore);
    const seen = await page.evaluate(([id, L]) => L.map(c => NX.creatorEvent(c, id)), [t.tournamentId, s.talents.map(c => c.talentId)]);
    s.talents.forEach((c, i) => { const q = seen[i], has = u => u.lineup.some(p => p.talentId === c.talentId);
      if (q && (Math.abs(q.v - c.talentBaseScore) > .01 || q.place !== c.rank || q.picks !== U.filter(has).length || q.top !== U.slice(0, 25).filter(has).length)) fail(`creator in the lineup at ${width}px: ${c.talentName} in ${t.label || t.tournamentId.slice(0, 8)} differs from the saved standings`); });
  }
  /* a creator in Standings opens its window on the tournament that is picked, and the page stays where it is */
  for (const m of await page.evaluate(async ids => {
    const wait = ms => new Promise(r => setTimeout(r, ms)), out = [], $$ = s => [...document.querySelectorAll(s)], D = document.getElementById('nxDialog');
    location.hash = '#tournaments/standings'; await wait(1500);
    const look = async (what, el, id) => {
      if (!el || !el.getClientRects().length){ out.push(what + ': no creator to click'); return; }
      const name = el.querySelector('.nm').firstChild.textContent.trim(); el.click(); await wait(700);
      const on = D.querySelector('[data-nx=cEvent].on')?.dataset.arg || D.querySelector('select[data-change=cEvent]')?.value;
      if (!D.open) out.push(what + ': the window did not open');
      else if (!D.innerText.includes(name) || on !== id || !D.querySelector('#prChart svg path')) out.push(what + ': shows ' + on + ', wanted ' + name + ' in ' + id);
      if (D.open) D.close(); await wait(100);
      if (location.hash !== '#tournaments/standings') out.push(what + ': left for ' + location.hash);
    };
    for (const id of ids){
      const p = document.getElementById('tvPick'); p.value = id; p.dispatchEvent(new Event('change')); await wait(1500);
      $$('#tvStV [data-v=last]')[0].click(); $$('#tvStK [data-k=C]')[0].click(); await wait(500);
      await look('creators', $$('#ttable tr[data-tvc]')[3], id);
      $$('#tvStV [data-v=all]')[0].click(); await wait(500);
      await look('every update', $$('#tvEvT td[data-tvc]')[3], id);
      $$('#tvStV [data-v=last]')[0].click(); $$('#tvStK [data-k=L]')[0].click(); await wait(500);
      if (!$$('#tvTable [data-tvc]').length){ $$('#tvTable tr.an-row')[1].click(); await wait(500); }
      await look('opened lineup', $$('#tvTable [data-tvc]')[1], id);
    }
    return out;
  }, docs.filter(([, d]) => d.snaps.some(s => (s.talents || []).some(c => c.talentBaseScore > 0))).map(([t]) => t.tournamentId))) fail(`standings at ${width}px: ${m}`);
  /* best lineup by Expected: five creators inside the star cap, the sum of its parts, and never below the Score now lineup by the same measure */
  {
    const bad = await page.evaluate(async () => { const wait = ms => new Promise(r => setTimeout(r, ms)), num = s => +s.replace(/[^0-9.]/g, ''), out = [];
      location.hash = '#draft'; await wait(1500); const get = async g => { document.querySelector('[data-nx=basis][data-arg=' + g + ']').click(); await wait(400); const m = document.querySelector('.optMatch');
        return m && {v: num(m.querySelector('.optMain strong').textContent), parts: [...m.querySelectorAll('.optPts b')].map(b => num(b.textContent)), stars: m.querySelector('.optFacts').innerText.match(/(\d+) \/ (\d+)/)}; };
      for (const g of ['score', 'exp']){ const m = await get(g); if (!m) { out.push(g + ': no lineup'); continue; }
        if (m.parts.length !== 5 || Math.abs(m.parts.reduce((a, b) => a + b, 0) - m.v) > 1 || +m.stars[1] > +m.stars[2]) out.push(g + ' ' + JSON.stringify(m)); }
      return out; });
    if (bad.length) fail(`best lineup by goal at ${width}px: ${bad}`);
  }
  /* Refresh brings back the newest update of every running tournament, not only the main one */
  {
    const miss = await page.evaluate(async () => { const run = tourRunning(), was = {}; for (const t of run){ const d = await tourDoc(t.tournamentId); was[t.tournamentId] = tourSeen(t); if (d.snaps.length > 1) TOUR.docs[t.tournamentId] = {...d, snaps: d.snaps.slice(0, -1)}; }
      await tourScores(true); return run.filter(t => tourSeen(t) < was[t.tournamentId]).map(tourName); });
    if (miss.length) fail(`refresh at ${width}px leaves out ${miss}`);
  }
  /* two tournaments can run in one week: Overview must read the entered lineups of whichever is open, the Commons one too */
  {
    const bad = await page.evaluate(() => { if (!ANRAW || !AN) return null; const I0 = TOUR.info, out = [];
      for (const t of TOUR.list.filter(t => Date.parse(t.endsAt) > Date.now())){ const n = Object.keys(tourEnt(t.tournamentId)).length; if (!n) continue;
        TOUR.info = {t, src: 'none'}; const D = tiersData(); if (!D || Math.abs(D.n - n) > 1 || D.cap !== t.constraints.starCap) out.push(tourName(t) + ' ' + n + ' entered, shown ' + (D ? D.n + ' at ' + D.cap + ' stars' : 'none')); }
      TOUR.info = I0; return out; });
    if (bad && bad.length) fail(`Overview at ${width}px misses entered lineups: ${bad}`);
  }
  /* the best and the perfect lineup of "My lineup vs the best" must fit the star cap at the prices of that tournament, frozen ones included */
  for (const m of await page.evaluate(async () => {
    const out = []; if (!ALL_LOADED) await loadAll(); let n = 0, fz = 0;
    for (const t of TOUR.list){
      const doc = await tourDoc(t.tournamentId).catch(() => null); if (!doc || !doc.snaps.some(s => (s.talents || []).some(c => c.talentBaseScore > 0))) continue;
      const base = NX.eventFacts(t, doc), me = base && base.f && base.f.rows[0]; if (!me) continue;
      let q = NX.versus({...base, me, pos: 1}); for (let i = 0; q.state === 'wait' && i < 40; i++){ await new Promise(r => setTimeout(r, 500)); q = NX.versus({...base, me, pos: 1}); }   // the lock block's time is read from the chain
      const st = lockStars(t), get = id => t.frozen ? st.get(id) : DATA.pts[id].filter(p => !p.d && p.t === q.when).at(-1)?.st;   // before prices were frozen, a lineup had to fit when it was entered
      if (q.state !== 'ok') continue; n++; if (t.frozen) fz++;
      for (const r of q.rows) if (r.k !== 'me'){ const cost = r.picks.reduce((a, p) => a + (get(p.id) || 0), 0); if (cost > t.constraints.starCap) out.push(tourName(t) + ' ' + r.name + ' costs ' + cost + ' of ' + t.constraints.starCap); }
    }
    if (!n) out.push('nothing compared'); if (TOUR.list.some(t => t.frozen && Date.parse(t.startsAt) < Date.now()) && !fz) out.push('no tournament with frozen prices compared'); return out;
  })) fail(`my lineup vs the best at ${width}px: ${m}`);
  /* "why my place moved": for every lineup of the newest tournament my five add up to the lineup's change, whoever passed me gained more, and the panel is drawn */
  if (newest){
    const why = await page.evaluate(async id => {
      const t = TOUR.list.find(x => x.tournamentId === id), base = NX.eventFacts(t, await tourDoc(id)); let n = 0; const wrong = [];
      base.f.rows.forEach((me, i) => { for (const v of ['last', 'day', 'start']){ const q = NX.whyFacts({...base, me, pos: i + 1}, v); if (!q) continue; n++;
        const k = q.five.every(x => x.v != null); if (k && Math.abs(q.five.reduce((a, x) => a + x.v, 0) - q.gain) > 1 || q.iPassed.length - q.passedMe.length !== q.move || q.passedMe.some(p => p.gain < q.gain - 1e-6) || q.iPassed.some(p => p.gain > q.gain + 1e-6)) wrong.push(me.w + ' ' + v); } });
      return {n, wrong: wrong.slice(0, 3)};
    }, newest[0].tournamentId);
    if (why.wrong.length) fail(`why my place moved at ${width}px does not add up: ${why.wrong}`);
    if (!why.n && newest[1].snaps.length > 2) fail(`why my place moved at ${width}px explains nothing`);
  }
  /* a full lineup offers swaps: the five stay legal and the points move by the number on the button */
  await page.evaluate(() => { location.hash = '#draft'; }); await page.waitForTimeout(1800);
  await page.evaluate(() => document.querySelector('[data-nx=pool][data-arg=all]')?.click()); await page.waitForTimeout(900);
  const sw = await page.evaluate(async () => {
    const pts = () => +document.querySelector('.lineNumbers strong').textContent.replace(/[^\d.]/g, ''), b = [...document.querySelectorAll('[data-nx=swapIn]')][3];
    if (!b) return 'no swap buttons';
    const d = +b.querySelector('small').textContent.replace('−', '-').replace(/[^\d.-]/g, ''), was = pts(); b.click(); await new Promise(r => setTimeout(r, 500));
    if (document.querySelectorAll('.studioPick').length !== 5) return 'the lineup lost a pick';
    if (!/Within tournament limits/.test(document.querySelector('.lineupPanel').innerText)) return 'the lineup is no longer legal';
    return Math.abs(pts() - was - d) > 1.1 ? `points moved by ${(pts() - was).toFixed(1)}, the button said ${d}` : '';
  });
  if (sw) fail(`swap at ${width}px: ${sw}`);
  errors.forEach(e => fail(`script error at ${width}px: ${e}`));

  /* 3. pictures */
  if (width > 500 && newest) for (const [view, ids] of Object.entries({tournaments: ['ovSave', 'tiSave'], 'tournaments/standings': ['tvTop', 'tvRaceL', 'tvRaceC'], 'tournaments/chart': ['tvSave'], 'tournaments/analytics': ['taSave'], radar: ['saveR']})){
    await page.evaluate(h => { location.hash = h; }, view); await page.waitForTimeout(1500);
    for (const id of ids){
      const r = await page.evaluate(async id => {
        const b = document.getElementById(id); if (!b || b.disabled || b.hidden) return 'skip';
        b.click(); for (let i = 0; i < 40 && !document.getElementById('ig').open; i++) await new Promise(r => setTimeout(r, 100));
        if (!document.getElementById('ig').open) return 'the window did not open';
        const out = [];
        for (const f of ['wide', 'square', 'tall']){ if (!igCan(f)) continue; const c = document.createElement('canvas'); const o = IGF; IGF = f; igDraw(c, f, 1, igDur()); IGF = o;
          const d = c.getContext('2d').getImageData(0, Math.round(c.height * .35), c.width, Math.round(c.height * .4)).data; let bright = 0; for (let i = 0; i < d.length; i += 40) if (d[i] + d[i + 1] + d[i + 2] > 480) bright++; if (bright < 40) out.push(f + ' is empty'); }
        document.getElementById('ig').close(); return out.join(', ');
      }, id);
      if (r && r !== 'skip') fail(`picture ${id}: ${r}`);
    }
  }
  await ctx.close();
}
await browser.close(); server.close();
console.log(fails.length ? `${fails.length} problem(s)` : `All checks passed: ${docs.length} tournaments, ${VIEWS.length} views at 2 widths`);
process.exit(fails.length ? 1 : 0);
