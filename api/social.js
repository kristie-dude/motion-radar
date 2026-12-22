// Motion Radar: reads a creator's public posting activity for the site's collector. GitHub's servers are often refused
// by these sites, so the collector asks through here. Only public pages are read, one creator and platform per request:
//   ?p=yt&h=@handle   YouTube: channel id from the public channel page, then its public video feed (last 15 uploads:
//                     publish time, views, likes)
//   ?p=tt&h=@handle   TikTok: public profile totals (videos, likes, followers)
// Only handles of Motion's creators are answered.
// Answers are cached for 10 minutes.
const UA = {'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36', 'accept-language': 'en-US,en;q=0.9'};
const get = async u => { const r = await fetch(u, {headers: UA, signal: AbortSignal.timeout(9000)}); return {status: r.status, body: r.ok ? await r.text() : ''}; };
const unent = t => t.replace(/&(amp|lt|gt|quot|#39|apos);/g, (m, k) => ({amp: '&', lt: '<', gt: '>', quot: '"', '#39': "'", apos: "'"})[k]).replace(/&#(\d+);/g, (m, n) => String.fromCodePoint(+n));
const num = v => { const n = Number(v); return Number.isFinite(n) ? n : null; };

async function youtube(h){
  const page = await get('https://www.youtube.com/' + encodeURIComponent(h).replace('%40', '@'));
  const id = (page.body.match(/"externalId":"(UC[\w-]{22})"/) || page.body.match(/"channelId":"(UC[\w-]{22})"/) || [])[1];
  if (!id) return {ok: false, why: 'channel not found', status: page.status};
  const feed = await get('https://www.youtube.com/feeds/videos.xml?channel_id=' + id);
  const posts = feed.body.split('<entry>').slice(1).map(e => ({
    id: (e.match(/<yt:videoId>([\w-]+)</) || [])[1],
    t: (e.match(/<published>([^<]+)</) || [])[1],
    views: num((e.match(/<media:statistics views="(\d+)"/) || [])[1]),
    likes: num((e.match(/<media:starRating count="(\d+)"/) || [])[1]),
    title: unent((e.match(/<title>([^<]*)</) || [])[1] || '').slice(0, 140)
  })).filter(p => p.id && p.t);
  return {ok: feed.status === 200, channel: id, posts};
}
async function tiktok(h){
  const page = await get('https://www.tiktok.com/' + encodeURIComponent(h).replace('%40', '@'));
  const m = page.body.match(/<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>([\s\S]*?)<\/script>/);
  if (!m) return {ok: false, why: 'no profile data', status: page.status};
  let d; try { d = JSON.parse(m[1]); } catch (e) { return {ok: false, why: 'unreadable'}; }
  const u = d.__DEFAULT_SCOPE__ && d.__DEFAULT_SCOPE__['webapp.user-detail'], s = u && u.userInfo && (u.userInfo.statsV2 || u.userInfo.stats);
  if (!s) return {ok: false, why: 'no stats', status: page.status};
  return {ok: true, videos: num(s.videoCount), likes: num(s.heartCount || s.heart), followers: num(s.followerCount)};
}
// only Motion's own creators are read: the handles saved in the site's public data (data/social.json), checked again every hour
let KNOWN = null, KNOWN_AT = 0;
async function known(){
  if (KNOWN && Date.now() - KNOWN_AT < 3600e3) return KNOWN;
  try {
    const r = await fetch('https://raw.githubusercontent.com/kristie-dude/motion-radar/main/data/social.json', {signal: AbortSignal.timeout(6000)});
    const d = await r.json(), s = new Set();
    for (const c of Object.values(d.c || {})) for (const k of ['yt', 'tt']) if (c.h && c.h[k]) s.add(k + ':' + String(c.h[k]).replace(/^@/, '').toLowerCase());
    if (s.size){ KNOWN = s; KNOWN_AT = Date.now(); }
  } catch (e) {}
  return KNOWN;
}

module.exports = async (req, res) => {
  const p = String(req.query.p || ''), h = String(req.query.h || '');
  const okH = /^@?[A-Za-z0-9_.-]{1,40}$/.test(h);
  if (!okH || !['yt', 'tt'].includes(p)){ res.setHeader('Cache-Control', 'no-store'); return res.status(400).json({error: 'Ask for p=yt|tt and a handle'}); }
  const K = await known();
  if (!K || !K.has(p + ':' + h.replace(/^@/, '').toLowerCase())){ res.setHeader('Cache-Control', K ? 'public, s-maxage=600' : 'no-store'); return res.status(K ? 404 : 503).json({p, h, ok: false, why: K ? 'not a Motion creator' : 'could not check the handle just now'}); }
  try {
    const out = await ({yt: youtube, tt: tiktok})[p](h[0] === '@' ? h : '@' + h);
    res.setHeader('Cache-Control', out.ok ? 'public, s-maxage=600, stale-while-revalidate=600' : 'no-store');
    return res.status(200).json(Object.assign({p, h, at: new Date().toISOString()}, out));
  } catch (e) {
    res.setHeader('Cache-Control', 'no-store');
    return res.status(502).json({p, h, ok: false, why: 'could not read just now'});
  }
};
