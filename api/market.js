// Motion Radar: Motion cards for sale on Motion's marketplace right now.
// It reads the same marketplace listings that motion.game/marketplace shows, on the server (browsers can't read Motion's API
// from another site), and passes on only the active listings of Motion cards: for each card, how many are for sale, at what
// price in USDnr, and whether Motion itself is the seller. Answers are cached for 2 minutes.
const BASE = 'https://motion.game/api/marketplace/union/orders/sell?blockchains=FLUENT&size=100';
const CARDS = 'fluent:0xba02b13aea8930af9f49d1dad8c3ac2615ff6778';
const MOTION = '0x6fd2705066f76c834814ce23018fd403cc95d0c9';

async function getJSON(url){
  const r = await fetch(url, {headers: {accept: 'application/json', 'user-agent': 'motion-radar (fan site)'}, signal: AbortSignal.timeout(8000)});
  if (!r.ok) throw new Error(url + ' ' + r.status);
  return r.json();
}

module.exports = async (req, res) => {
  try {
    const tokens = {};
    let cont = null, pages = 0, orders = 0;
    do {
      const j = await getJSON(BASE + (cont ? '&continuation=' + encodeURIComponent(cont) : ''));
      for (const o of Array.isArray(j.orders) ? j.orders : []){
        const t = o && o.make && o.make.type;
        if (!t || o.status !== 'ACTIVE' || String(t.contract || '').toLowerCase() !== CARDS || !/^\d{1,80}$/.test(String(t.tokenId))) continue;
        const stock = Number(o.makeStock), price = Number(o.makePrice);
        if (!(stock > 0) || !(price >= 0)) continue;
        const id = BigInt(t.tokenId).toString(16).padStart(64, '0'), maker = String(o.maker || '').split(':').pop().toLowerCase();
        (tokens[id] || (tokens[id] = [])).push([stock, Math.round(price * 100) / 100, maker === MOTION ? 1 : 0]);
        orders++;
      }
      cont = typeof j.continuation === 'string' && j.continuation ? j.continuation : null;
      pages++;
    } while (cont && pages < 80);
    res.setHeader('Cache-Control', 'public, s-maxage=1800, stale-while-revalidate=1800');
    res.status(200).json({at: new Date().toISOString(), orders, tokens});
  } catch (e) {
    res.setHeader('Cache-Control', 'no-store');
    res.status(502).json({error: 'Could not read the marketplace just now'});
  }
};
