// Motion Radar: one creator's picture, served from the site itself so share images and videos can draw it.
// Only creators on Motion's public leaderboard: the id is looked up there, so this can't be used to fetch any other address.
// Motion's own portrait first, the X picture if that fails. Cached for a day.
const LIST = 'https://leaderboard.motion.game/api/leaderboard';
const HOST = 'https://leaderboard.motion.game';
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const okUrl = u => typeof u === 'string' && /^https:\/\/[a-z0-9.-]+\/[\w\/.~%-]+$/i.test(u) ? u : null;
let cache = null, cachedAt = 0;

async function urls(){
  if (cache && Date.now() - cachedAt < 36e5) return cache;
  const r = await fetch(LIST, {headers: {accept: 'application/json', 'user-agent': 'motion-radar (fan site)'}, signal: AbortSignal.timeout(8000)});
  if (!r.ok) throw new Error('list ' + r.status);
  const j = await r.json(), out = {};
  for (const x of Array.isArray(j.rows) ? j.rows : []){
    if (!x || !UUID.test(x.id)) continue;
    const a = typeof x.image === 'string' && /^\/[\w\/.-]+\.(jpg|jpeg|png|webp)$/i.test(x.image) ? HOST + x.image : okUrl(x.image);
    out[x.id.toLowerCase()] = [a, okUrl(x.fallbackImage)].filter(Boolean);
  }
  cache = out; cachedAt = Date.now(); return out;
}

module.exports = async (req, res) => {
  const id = typeof req.query.id === 'string' && UUID.test(req.query.id) ? req.query.id.toLowerCase() : null;
  if (!id){ res.setHeader('Cache-Control', 'no-store'); return res.status(400).end(); }
  try {
    for (const u of (await urls())[id] || []){
      try {
        const r = await fetch(u, {headers: {'user-agent': 'motion-radar (fan site)'}, signal: AbortSignal.timeout(8000)});
        const type = r.headers.get('content-type') || '';
        if (!r.ok || !/^image\/(jpeg|png|webp|gif)$/.test(type.split(';')[0].trim())) continue;
        const buf = Buffer.from(await r.arrayBuffer());
        if (buf.length > 2e6) continue;
        res.setHeader('Content-Type', type.split(';')[0].trim());
        res.setHeader('Cache-Control', 'public, max-age=86400, s-maxage=86400, stale-while-revalidate=86400');
        return res.status(200).send(buf);
      } catch (e) {}
    }
    res.setHeader('Cache-Control', 'public, s-maxage=600'); res.status(404).end();
  } catch (e) { res.setHeader('Cache-Control', 'no-store'); res.status(502).end(); }
};
