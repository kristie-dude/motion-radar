"""Creators' public posting activity, every 2 hours.

Motion's card details come through the site's CDN; YouTube and TikTok are read directly (no server function, they use up the site's free CPU):
  handles   Motion's card details (back of the card): each creator's X, Instagram, TikTok and YouTube handle, once a day
  YouTube   the channel's public video feed: the last 15 uploads with publish time, views and likes
  TikTok    the public profile: total videos, likes and followers. A rise in videos between two reads is a new post.
X and Instagram give no free public post data; Motion's own daily per-platform numbers (private/activity) cover them.

Saved, in the private repo (checked out at ./private):
  social/handles.json           {creator id: {name, x, ig, tt, yt, at}}
  social/youtube.json           {video id: [creator id, published, title, [[seen, views, likes], ...]]}  every read of each video
  social/tiktok/YYYY-MM.json    {time read: {creator id: [videos, likes, followers]}}
  social/state.json             when each part last ran
And in this public repo, a summary for the site (no raw history):
  data/social.json              per creator: handles, posting days and hours, posts per week, recent YouTube posts
"""
import datetime as dt, html, json, os, re, subprocess, time, urllib.parse, urllib.request

SITE = os.environ.get("SOCIAL_SITE", "https://motionradar.top")
PRIVATE = os.environ.get("PRIVATE_DIR", "private")
DIR = os.path.join(PRIVATE, "social")
PUBLIC = os.path.join(os.environ.get("DATA_DIR", "data"), "social.json")
EVERY = int(os.environ.get("SOCIAL_EVERY_MIN", "120")) * 60
KEEP_OBS = 60          # reads kept per video (2-hourly at first, then thinned to daily)
KEEP_READ = 21         # days an X or Instagram read stays on the site, marked with its age
WINDOW = 30 * 86400    # posting rhythm counted over the last 30 days


def now():
    return dt.datetime.now(dt.timezone.utc)


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def read(path, default):
    try:
        return json.load(open(path))
    except (OSError, ValueError):
        return default


def write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    json.dump(obj, open(tmp, "w"), separators=(",", ":"), ensure_ascii=False)
    os.replace(tmp, path)


def get(url, tries=2):
    for k in range(tries):
        try:
            r = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "motion-radar (github.com/kristie-dude/motion-radar)", "Accept": "application/json"}), timeout=40)
            return json.loads(r.read())
        except Exception as e:
            err = e
            time.sleep(3)
    print("social: no answer", url.split("?")[0], err)
    return None


BROWSER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36", "Accept-Language": "en-US,en;q=0.9"}
ERR = {}


def page(url):
    """A public page as text, "" when it is refused."""
    try:
        return urllib.request.urlopen(urllib.request.Request(url, headers=BROWSER), timeout=20).read().decode("utf-8", "replace")
    except Exception as e:
        k = urllib.parse.urlsplit(url).netloc + " " + str(e)[:60]
        ERR[k] = ERR.get(k, 0) + 1
        return ""


def read_youtube(h):
    """The channel's public video feed: last 15 uploads. The channel id is looked up once and kept with the handles."""
    if not h.get("yid"):
        # externalId is the channel of this page; the first "channelId" on it is often another channel it features
        m = re.search(r'"externalId":"(UC[\w-]{22})"', page("https://www.youtube.com/@" + urllib.parse.quote(h["yt"].lstrip("@"))))
        if not m:
            return None
        h["yid"] = m.group(1)
    feed = page("https://www.youtube.com/feeds/videos.xml?channel_id=" + h["yid"])
    if not feed:
        return None
    one = lambda e, r: (re.search(r, e) or [None, None])[1]
    num = lambda v: int(v) if v is not None else None
    return {"ok": True, "posts": [{"id": one(e, r"<yt:videoId>([\w-]+)<"), "t": one(e, r"<published>([^<]+)<"), "views": num(one(e, r'<media:statistics views="(\d+)"')),
                                   "likes": num(one(e, r'<media:starRating count="(\d+)"')), "title": html.unescape(one(e, r"<title>([^<]*)<") or "")[:140]} for e in feed.split("<entry>")[1:]]}


def read_tiktok(handle):
    m = re.search(r'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>', page("https://www.tiktok.com/@" + urllib.parse.quote(handle.lstrip("@"))), re.S)
    try:
        u = json.loads(m.group(1))["__DEFAULT_SCOPE__"]["webapp.user-detail"]["userInfo"]
        s = u.get("statsV2") or u["stats"]
        return {"ok": True, "videos": int(s["videoCount"]), "likes": int(s.get("heartCount") or s.get("heart") or 0), "followers": int(s["followerCount"])}
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def ts(s):
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def handles(ids, names, state, force=False):
    path = os.path.join(DIR, "handles.json")
    H = read(path, {})
    if not force and time.time() - state.get("handles", 0) < 86400 and all(i in H for i in ids):
        return H
    got = 0
    for cid in ids:
        d = get(SITE + "/m/talents/%s/card-details?cardVersion=1" % cid)
        if not d or d.get("talentId") != cid:
            continue
        clean = lambda v: (str(v).strip() or None) if v else None
        was = H.get(cid) or {}
        H[cid] = {"yid": was.get("yid") if was.get("yt") == clean(d.get("youtubeId")) else None, "name": d.get("talentName") or names.get(cid), "x": clean(d.get("xId")), "ig": clean(d.get("instagramId")),
                  "tt": clean(d.get("tiktokId")), "yt": clean(d.get("youtubeId")), "at": iso(now())}
        got += 1
        time.sleep(0.2)
    write(path, H)
    state["handles"] = time.time()
    print("social: handles for %d of %d creators" % (got, len(ids)))
    return H


def fill(H):
    """Accounts whose posts Motion counts but whose handle is blank on its card: found and checked by hand on 2 Jan 2027
    (scripts/accounts.json). Motion's own handle, once it is there, wins. "found" names the fields that came from us."""
    for cid, x in read(os.path.join(os.path.dirname(os.path.abspath(__file__)), "accounts.json"), {}).items():
        h = H.get(cid)
        if not h:
            continue
        h["found"] = [k for k in ("ig", "tt", "yt") if x.get(k) and (not h.get(k) or k in h.get("found", []) and h[k] == x[k])]
        for k in h["found"]:
            h[k] = x[k]
        if "yt" in h["found"] and x.get("yid"):
            h["yid"] = x["yid"]
    return H


def youtube(H, t0):
    path = os.path.join(DIR, "youtube.json")
    Y = read(path, {})
    seen = 0
    for cid, h in H.items():
        if not h.get("yt"):
            continue
        d = read_youtube(h)
        if not d or not d.get("ok"):
            continue
        for p in d.get("posts") or []:
            vid = p.get("id")
            if not vid or not p.get("t"):
                continue
            row = Y.setdefault(vid, [cid, p["t"], p.get("title") or "", []])
            row[0], row[1], row[2] = cid, p["t"], p.get("title") or row[2]
            obs = row[3]
            if p.get("views") is not None:
                if not obs or obs[-1][1:] != [p["views"], p.get("likes")]:
                    obs.append([t0, p["views"], p.get("likes")])
                if len(obs) > KEEP_OBS:   # thin the middle, keep the first reads (growth) and the newest
                    del obs[10:len(obs) - (KEEP_OBS - 10)]
            seen += 1
        time.sleep(0.3)
    write(path, Y)
    print("social: youtube, %d videos read, %d kept" % (seen, len(Y)))
    return Y


def tiktok(H, t0):
    path = os.path.join(DIR, "tiktok", t0[:7] + ".json")
    T = read(path, {})
    row = {}
    for cid, h in H.items():
        if not h.get("tt"):
            continue
        d = read_tiktok(h["tt"])
        if d and d.get("ok") and d.get("videos") is not None:
            row[cid] = [d["videos"], d.get("likes"), d.get("followers")]
        time.sleep(0.3)
    if row:
        T[t0] = row
        write(path, T)
    print("social: tiktok, %d profiles" % len(row))


def tiktok_reads(months=2):
    """Every saved TikTok read, oldest first: [(time, {creator id: [videos, likes, followers]})]."""
    out = {}
    d = os.path.join(DIR, "tiktok")
    if os.path.isdir(d):
        for f in sorted(os.listdir(d))[-months:]:
            out.update(read(os.path.join(d, f), {}))
    return sorted(out.items())


def rhythm(times):
    """Posting days (Mon..Sun) and hours (UTC) for a list of unix times."""
    days, hours = [0] * 7, [0] * 24
    for t in times:
        u = dt.datetime.fromtimestamp(t, dt.timezone.utc)
        days[u.weekday()] += 1
        hours[u.hour] += 1
    return days, hours


def summary(H, Y, t0):
    end = ts(t0)
    out = {}
    by = {}
    for vid, (cid, pub, title, obs) in Y.items():
        by.setdefault(cid, []).append((ts(pub), vid, title, obs))
    reads = tiktok_reads()
    for cid, h in H.items():
        c = {"name": h.get("name"), "h": {k: h.get(k) for k in ("x", "ig", "tt", "yt") if h.get(k)}}
        V = sorted([v for v in by.get(cid, []) if v[0]], reverse=True)
        if h.get("yt") and V:
            recent = [v for v in V if v[0] >= end - WINDOW]
            days, hours = rhythm([v[0] for v in recent])
            last = [[iso(dt.datetime.fromtimestamp(v[0], dt.timezone.utc)), v[1], html.unescape(v[2])[:90], v[3][-1][1] if v[3] else None, v[3][-1][2] if v[3] else None] for v in V[:8]]
            # the feed shows the last 15 uploads only: while saved history is younger than 30 days, a busy channel's count is a minimum
            first = min((o[0][0] for v in V for o in [v[3]] if o), default=t0)
            more = len(recent) == len(V) and ts(first) > end - WINDOW
            c["yt"] = {"n30": len(recent), "more": more, "days": days, "hours": hours, "last": last, "lastAt": last[0][0],
                       "since": iso(dt.datetime.fromtimestamp(V[-1][0], dt.timezone.utc))}
        if h.get("tt"):
            pts = [(ts(t), r[cid]) for t, r in reads if cid in r and ts(t)]
            posts, likes7, follow = [], None, None
            for (ta, a), (tb, b) in zip(pts, pts[1:]):
                n = (b[0] or 0) - (a[0] or 0)
                if 0 < n <= 30 and tb - ta <= 6 * 3600 + 900 and tb >= end - WINDOW:
                    posts += [ta + (tb - ta) / 2] * n   # a new post somewhere in this window: count it at the middle
            if pts:
                last = pts[-1][1]
                week = [p for p in pts if p[0] >= end - 7 * 86400]
                if len(week) > 1 and week[0][1][1] is not None and last[1] is not None:
                    likes7 = last[1] - week[0][1][1]
                days, hours = rhythm(posts)
                c["tt"] = {"videos": last[0], "followers": last[2], "n30": len(posts), "days": days, "hours": hours,
                           "likes7": likes7, "since": iso(dt.datetime.fromtimestamp(pts[0][0], dt.timezone.utc)), "reads": len(pts), "t": [int(x) for x in posts]}
        out[cid] = c
    # X: read in a browser now and then (social/x/YYYY-MM-DD.json). The newest read stays on the site until the next
    # one, with its own time ("at") shown; after KEEP_READ days it is dropped
    xd = os.path.join(DIR, "x")
    xf = sorted(f for f in os.listdir(xd) if f.endswith(".json"))[-1:] if os.path.isdir(xd) else []
    if xf:
        X = read(os.path.join(xd, xf[0]), {})
        if ts(X.get("at") or "") and end - ts(X["at"]) < KEEP_READ * 86400:
            for cid, x in (X.get("c") or {}).items():
                if cid in out:
                    out[cid]["x"] = {k: x.get(k) for k in ("at", "n", "span", "days", "hours", "avg", "views", "last", "t", "lk", "vw")}
    # Instagram: read in a browser (social/instagram/YYYY-MM-DD.json); post times come from the post ids
    gd = os.path.join(DIR, "instagram")
    gf = sorted(f for f in os.listdir(gd) if f.endswith(".json"))[-1:] if os.path.isdir(gd) else []
    if gf:
        G = read(os.path.join(gd, gf[0]), {})
        if ts(G.get("at") or "") and end - ts(G["at"]) < KEEP_READ * 86400:
            for cid, g in (G.get("c") or {}).items():
                if cid not in out:
                    continue
                ga = ts(g["at"])
                T = sorted(((ts(t), r) for t, r in g.get("t") or [] if ts(t)), reverse=True)
                recent = [p for p in T if p[0] >= ga - WINDOW]
                # the grid shows the newest posts only: when the oldest one read is under 30 days old, the count is a minimum
                more = len(T) >= 50 and T[-4][0] >= ga - WINDOW   # up to 3 pinned posts can be older
                span = round((ga - sorted(p[0] for p in recent)[min(3, len(recent) - 1)]) / 86400, 1) if more else 30
                days, hours = rhythm([p[0] for p in recent])
                out[cid]["ig"] = {"at": g["at"], "n30": len(recent), "more": more, "span": span, "reels": sum(r for _, r in recent),
                                  "days": days, "hours": hours, "followers": g.get("followers"), "posts": g.get("posts"),
                                  "last": [iso(dt.datetime.fromtimestamp(p[0], dt.timezone.utc)) for p in T[:8]], "t": [int(p[0]) for p in recent],
                                  "lastAt": iso(dt.datetime.fromtimestamp(T[0][0], dt.timezone.utc)) if T else None}
    write(PUBLIC, {"v": 1, "at": t0, "window": 30, "c": out})
    print("social: summary for %d creators" % len(out))


def refresh():
    """Gets the newest private data first, so an X or Instagram read added by hand is used at once. Never stops a round."""
    git = lambda *a: subprocess.run(["git", "-C", PRIVATE, "-c", "user.name=motion-radar-bot",
                                     "-c", "user.email=actions@users.noreply.github.com", *a], timeout=120).returncode
    try:
        if git("pull", "--rebase", "--autostash", "-X", "theirs", "-q"):
            print("social: private data not refreshed, using the copy at hand")
            if any(os.path.isdir(os.path.join(PRIVATE, ".git", d)) for d in ("rebase-merge", "rebase-apply")):
                git("rebase", "--abort")
    except (OSError, subprocess.SubprocessError) as e:
        print("social: private data not refreshed:", e.__class__.__name__)


def new_read():
    """True when an X or Instagram read is newer than what the site shows."""
    shown = ts(read(PUBLIC, {}).get("at") or "") or 0
    for d in ("x", "instagram"):
        p = os.path.join(DIR, d)
        f = sorted(n for n in os.listdir(p) if n.endswith(".json"))[-1:] if os.path.isdir(p) else []
        at = ts(read(os.path.join(p, f[0]), {}).get("at") or "") if f else None
        site = max([ts((c.get("x" if d == "x" else "ig") or {}).get("at") or "") or 0 for c in read(PUBLIC, {}).get("c", {}).values()] or [0])
        if at and at > site + 1 and time.time() - at < KEEP_READ * 86400 and shown:
            return True
    return False


def run(ids, names=None, force=False):
    """One collection round, at most every EVERY seconds. Returns True when something was saved."""
    if not os.path.isdir(os.path.join(PRIVATE, ".git")):
        print("social: not saved, the private data repo is not checked out at", PRIVATE)
        return False
    refresh()
    state = read(os.path.join(DIR, "state.json"), {})
    last = state.get("run", 0)
    # a read added by hand goes out in the next look, but at least 10 minutes after the round before
    if not force and time.time() - last < (600 if new_read() else EVERY):
        return False
    t0 = iso(now())
    H = fill(handles(ids, names or {}, state))
    H = {k: v for k, v in H.items() if k in set(ids)}
    Y = youtube(H, t0)
    tiktok(H, t0)
    write(os.path.join(DIR, "handles.json"), {**read(os.path.join(DIR, "handles.json"), {}), **H})   # with the channel ids found just now
    for k, n in ERR.items():
        print("social: refused %d times: %s" % (n, k))
    ERR.clear()
    summary(H, Y, t0)
    state["run"] = time.time()
    write(os.path.join(DIR, "state.json"), state)
    return True


if __name__ == "__main__":
    import sys
    cr = read(os.path.join(os.environ.get("DATA_DIR", "data"), "creators.json"), {}).get("c", {})
    run(sys.argv[1:] or list(cr), force=True)
