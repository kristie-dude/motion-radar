// Motion Radar: each creator's picture address (Motion's own portrait, and their X picture as a backup),
// read from Motion's public creator leaderboard. Pictures change rarely, so the answer is kept at the edge for an hour
// and served stale for up to a day while a fresh copy is fetched: the page gets it at once, before anything else loads.
const PICS = 'https://leaderboard.motion.game/api/leaderboard';
const PIC_HOST = 'https://leaderboard.motion.game';
const okUrl = u => typeof u === 'string' && /^https:\/\/[a-z0-9.-]+\/[\w\/.~%-]+$/i.test(u) ? u : null;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

module.exports = async (req, res) => {
  try {
    const r = await fetch(PICS, {headers: {accept: 'application/json', 'user-agent': 'motion-radar (fan site)'}, signal: AbortSignal.timeout(8000)});
    if (!r.ok) throw new Error('pics ' + r.status);
    const j = await r.json(), out = {};
    for (const x of Array.isArray(j.rows) ? j.rows : []){
      if (!x || !UUID.test(x.id)) continue;
      const a = typeof x.image === 'string' && /^\/[\w\/.-]+\.(jpg|jpeg|png|webp)$/i.test(x.image) ? PIC_HOST + x.image : okUrl(x.image), b = okUrl(x.fallbackImage);
      if (a || b) out[x.id] = [a, b];
    }
    if (!Object.keys(out).length) throw new Error('no pictures');
    res.setHeader('Cache-Control', 'public, s-maxage=3600, stale-while-revalidate=86400');
    res.status(200).json(out);
  } catch (e) {
    res.setHeader('Cache-Control', 'no-store');
    res.status(502).json({error: 'Could not read the pictures just now'});
  }
};
