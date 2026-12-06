// Motion Radar: which creator and rarity a card shows, for cards newer than the site's saved list (data/cards.json,
// refreshed every 4 hours). Reads each card's public metadata from Motion's CDN, because browsers can't read it from
// another site. ?ids=<card id>,<card id> takes up to 40 card ids, each 64 hex characters. Card designs never change,
// so answers are cached for a day; a card the CDN doesn't know yet is cached for a minute only.
const META = 'https://cdn.motion.game/metadata/cards/';
const RARITIES = new Set(['Common', 'Rare', 'Epic', 'Legendary']);

async function one(id){
  try {
    const r = await fetch(META + id + '.json', {headers: {accept: 'application/json', 'user-agent': 'motion-radar (fan site)'}, signal: AbortSignal.timeout(6000)});
    if (!r.ok) return null;
    const j = await r.json(), a = {};
    for (const x of Array.isArray(j.attributes) ? j.attributes : []) if (x && typeof x.trait_type === 'string') a[x.trait_type] = x.value;
    const name = typeof a.Creator === 'string' ? a.Creator.replace(/[\u0000-\u001f\u007f]/g, '').slice(0, 80) : '';
    return name && RARITIES.has(a.Rarity) ? [name, a.Rarity] : null;
  } catch (e) { return null; }
}

module.exports = async (req, res) => {
  const raw = typeof req.query.ids === 'string' ? req.query.ids.toLowerCase().split(',') : [];
  const ids = [...new Set(raw)].filter(s => /^[0-9a-f]{64}$/.test(s));
  if (!ids.length || ids.length > 40 || ids.length !== raw.length){
    res.setHeader('Cache-Control', 'no-store');
    return res.status(400).json({error: 'Give 1 to 40 card ids, each 64 hex characters'});
  }
  const got = await Promise.all(ids.map(one)), out = {};
  ids.forEach((id, i) => { if (got[i]) out[id] = got[i]; });
  res.setHeader('Cache-Control', Object.keys(out).length === ids.length ? 'public, s-maxage=86400' : 'public, s-maxage=60');
  res.status(200).json({cards: out});
};
