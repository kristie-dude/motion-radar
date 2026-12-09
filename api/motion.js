// Motion Radar: passes on Motion's public tournament standings, for the site and for the recorder that saves them.
// Browsers can't read Motion's API from another site, and since 9 Dec 2026 Motion refuses requests from GitHub's servers,
// so both read through this small function. Only the tournament paths the site uses are passed on, with only limit and
// offset; answers are cached for 60 seconds, so many visitors at once still mean few requests to Motion.
const HOSTS = ['https://motion.game/api', 'https://api.motion.game'];
const PATHS = [
  /^\/tournaments\/all$/,
  /^\/tournaments\/0x[0-9a-f]{64}(\/(rarity-multipliers|entrant-count|user-leaderboard))?$/,
  /^\/analytics\/tournaments\/0x[0-9a-f]{64}\/talent-leaderboard$/
];

function target(raw){
  if (typeof raw !== 'string' || raw[0] !== '/' || raw[1] === '/' || raw.length > 300) return null;
  let u; try { u = new URL(raw, 'https://motion.invalid'); } catch (e) { return null; }
  const path = u.pathname.toLowerCase();
  if (!PATHS.some(re => re.test(path))) return null;
  const q = [];
  for (const [k, v] of u.searchParams){
    if (!/^\d{1,6}$/.test(v)) return null;
    if (k === 'limit' && +v >= 1 && +v <= 200) q.push('limit=' + +v);
    else if (k === 'offset' && +v <= 100000) q.push('offset=' + +v);
    else return null;
  }
  return path + (q.length ? '?' + q.join('&') : '');
}

module.exports = async (req, res) => {
  const p = target(req.query.path);
  if (!p){ res.setHeader('Cache-Control', 'no-store'); return res.status(400).json({error: 'Not a tournament path this site reads'}); }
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
  return notFound ? res.status(404).json({error: 'Motion has no such tournament'}) : res.status(502).json({error: 'Could not read Motion just now'});
};
