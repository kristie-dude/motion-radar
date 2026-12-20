// Motion Radar: reads a creator's public posting activity for the site's collector. GitHub's servers are often refused
// by these sites, so the collector asks through here. Only public pages are read, one creator and platform per request:
//   ?p=yt&h=@handle   YouTube: channel id from the public channel page, then its public video feed (last 15 uploads:
//                     publish time, views, likes)
//   ?p=tt&h=@handle   TikTok: public profile totals (videos, likes, followers)
//   ?p=x&h=handle     X: the public embed timeline (recent posts with time, likes, reposts, replies), when X allows it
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
async function x(h){
  const page = await get('https://syndication.twitter.com/srv/timeline-profile/screen-name/' + encodeURIComponent(h));
  const m = page.body.match(/<script id="__NEXT_DATA__"[^>]*>([\s\S]*?)<\/script>/);
  if (!m) return {ok: false, why: page.status === 200 ? 'no data' : 'refused', status: page.status};
  let d; try { d = JSON.parse(m[1]); } catch (e) { return {ok: false, why: 'unreadable'}; }
  const E = (((d.props || {}).pageProps || {}).timeline || {}).entries || [];
  const posts = E.map(e => e.content && e.content.tweet).filter(Boolean).map(t => ({id: t.id_str, t: t.created_at, likes: num(t.favorite_count), reposts: num(t.retweet_count), replies: num(t.reply_count), quotes: num(t.quote_count)}));
  return {ok: posts.length > 0, posts};
}

module.exports = async (req, res) => {
  const p = String(req.query.p || ''), h = String(req.query.h || '');
  const okH = /^@?[A-Za-z0-9_.-]{1,40}$/.test(h);
  if (!okH || !['yt', 'tt', 'x'].includes(p)){ res.setHeader('Cache-Control', 'no-store'); return res.status(400).json({error: 'Ask for p=yt|tt|x and a handle'}); }
  try {
    const out = await ({yt: youtube, tt: tiktok, x})[p](p === 'x' ? h.replace(/^@/, '') : (h[0] === '@' ? h : '@' + h));
    res.setHeader('Cache-Control', out.ok ? 'public, s-maxage=600, stale-while-revalidate=600' : 'no-store');
    return res.status(200).json(Object.assign({p, h, at: new Date().toISOString()}, out));
  } catch (e) {
    res.setHeader('Cache-Control', 'no-store');
    return res.status(502).json({p, h, ok: false, why: 'could not read just now'});
  }
};
