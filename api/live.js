// Motion Radar: current stars and Motion Scores, read from Motion's own leaderboard at the moment you ask.
// Browsers can't read Motion's API from another site, so this small function reads it on the server and passes
// it on. Answers are cached for 60 seconds (15 seconds after a Refresh click), so many visitors at once still mean few requests.
// With ?t=<tournament id> it also passes on that tournament's lineup rules (star cap, rarity limits, lock time).
const BOARDS = ['https://api.motion.game/analytics/leaderboards/global', 'https://motion.game/api/analytics/leaderboards/global'];
const TOURNAMENT = 'https://motion.game/api/tournaments/';
// Motion's public creator leaderboard: each creator's portrait (Motion's own picture, and their X picture as a backup)
const PICS = 'https://leaderboard.motion.game/api/leaderboard';
const PIC_HOST = 'https://leaderboard.motion.game';
const okUrl = u => typeof u === 'string' && /^https:\/\/[a-z0-9.-]+\/[\w\/.~%-]+$/i.test(u) ? u : null;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const num = v => (typeof v === 'number' && Number.isFinite(v) ? v : null);

async function getJSON(url){
  const r = await fetch(url, {headers: {accept: 'application/json', 'user-agent': 'motion-radar (fan site)'}, signal: AbortSignal.timeout(8000)});
  if (!r.ok) throw new Error(url + ' ' + r.status);
  return r.json();
}

async function board(){
  let last;
  for (const base of BOARDS){
    try {
      const rows = []; let asOf = null;
      for (let off = 0; off < 2000; off += 200){
        const j = await getJSON(base + '?limit=200&offset=' + off);
        asOf = asOf || j.asOf;
        for (const r of j.results || []) if (UUID.test(r.talentId) && num(r.starScore) != null)
          rows.push({id: r.talentId, rank: num(r.rank), score: num(r.score), stars: num(r.starScore), cov: num(r.coverageScore)});
        if (!j.pagination || j.pagination.nextOffset == null || !(j.results || []).length) break;
      }
      if (rows.length) return {asOf, rows};
    } catch (e) { last = e; }
  }
  throw last || new Error('no leaderboard');
}

async function rules(t){
  try {
    const j = await getJSON(TOURNAMENT + t), c = j.constraints || {};
    return {starCap: num(c.starCap), rare: num(c.rareCardCap), epic: num(c.epicCardCap), legendary: num(c.legendaryCardCap),
      locksAt: typeof j.lineupLocksAt === 'string' ? j.lineupLocksAt : null, endsAt: typeof j.endsAt === 'string' ? j.endsAt : null};
  } catch (e) { return null; }
}

async function pics(){
  try {
    const j = await getJSON(PICS), out = {};
    for (const r of Array.isArray(j.rows) ? j.rows : []){
      if (!r || !UUID.test(r.id)) continue;
      const a = typeof r.image === 'string' && /^\/[\w\/.-]+\.(jpg|jpeg|png|webp)$/i.test(r.image) ? PIC_HOST + r.image : okUrl(r.image), b = okUrl(r.fallbackImage);
      if (a || b) out[r.id] = [a, b];
    }
    return out;
  } catch (e) { return null; }
}

module.exports = async (req, res) => {
  const t = typeof req.query.t === 'string' && /^0x[0-9a-f]{64}$/i.test(req.query.t) ? req.query.t.toLowerCase() : null;
  // ?n=<15-second slot> is a Refresh click: it gets its own copy, at most 15 seconds old. Only slots within 2 minutes of
  // now are accepted (room for a phone clock that is a little off), so made-up values can't be used to send extra requests to Motion.
  let fresh = false;
  if (req.query.n != null){
    const n = Number(req.query.n), now = Math.floor(Date.now() / 15000);
    if (!Number.isInteger(n) || Math.abs(n - now) > 8){ res.setHeader('Cache-Control', 'no-store'); return res.status(400).json({error: 'Refresh slot out of date; reload the page'}); }
    fresh = true;
  }
  try {
    const [b, r, p] = await Promise.all([board(), t ? rules(t) : null, pics()]);
    res.setHeader('Cache-Control', fresh ? 'public, s-maxage=15' : 'public, s-maxage=60, stale-while-revalidate=60');
    res.status(200).json({at: new Date().toISOString(), asOf: b.asOf, rows: b.rows, rules: r, pics: p});
  } catch (e) {
    res.setHeader('Cache-Control', 'no-store');
    res.status(502).json({error: 'Could not read Motion just now'});
  }
};
