// Motion Radar: passes on Motion's public tournament standings and creator leaderboard, for the site and for the
// collectors that save them. Browsers can't read Motion's API from another site, and Motion refuses requests from
// GitHub's servers (tournaments since 9 Dec 2026, the creator leaderboard since 10 Dec 2026), so they read through this
// small function. Only the paths the site uses are passed on, with only limit, offset and asOf; answers are cached for
// 60 seconds, so many visitors at once still mean few requests to Motion.
const HOSTS = ['https://motion.game/api', 'https://api.motion.game'];
const PATHS = [
  /^\/tournaments\/all$/,
  /^\/tournaments\/0x[0-9a-f]{64}(\/(rarity-multipliers|entrant-count|user-leaderboard))?$/,
  /^\/analytics\/tournaments\/0x[0-9a-f]{64}\/talent-leaderboard-public$/,
  /^\/analytics\/leaderboards\/global$/,
  /^\/analytics\/talents\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/summary$/,
  /^\/talents\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/card-details$/   // the creator's social handles (back of the card)
];

function target(raw){
  if (typeof raw !== 'string' || raw[0] !== '/' || raw[1] === '/' || raw.length > 300) return null;
  let u; try { u = new URL(raw, 'https://motion.invalid'); } catch (e) { return null; }
  const path = u.pathname.toLowerCase();
  if (!PATHS.some(re => re.test(path))) return null;
  const q = [];
  for (const [k, v] of u.searchParams){
    if (k === 'asOf' && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,3})?Z$/.test(v)){ q.push('asOf=' + v); continue; }
    if (!/^\d{1,6}$/.test(v)) return null;
    if (k === 'cardVersion' && +v >= 1 && +v <= 9) q.push('cardVersion=' + +v);
    else if (k === 'limit' && +v >= 1 && +v <= 200) q.push('limit=' + +v);
    else if (k === 'offset' && +v <= 100000) q.push('offset=' + +v);
    else return null;
  }
  return path + (q.length ? '?' + q.join('&') : '');
}

module.exports = async (req, res) => {
  const p = target(req.query.path);
  if (!p){ res.setHeader('Cache-Control', 'no-store'); return res.status(400).json({error: 'Not a Motion path this site reads'}); }
  let notFound = false;
  for (const host of HOSTS){
    try {
      const r = await fetch(host + p, {headers: {accept: 'application/json', 'user-agent': 'motion-radar (fan site)'}, signal: AbortSignal.timeout(8000)});
      if (r.status === 404){ notFound = true; continue; }
      if (!r.ok) continue;
      const body = await r.json();   // motion.game/api sometimes answers with the web page: then try the next host
      res.setHeader('Cache-Control', 'public, s-maxage=60, stale-while-revalidate=60');
      return res.status(200).json(body);
    } catch (e) { /* next host */ }
  }
  res.setHeader('Cache-Control', 'no-store');
  return notFound ? res.status(404).json({error: 'Motion has no such page'}) : res.status(502).json({error: 'Could not read Motion just now'});
};
