"""Save Motion creator-leaderboard snapshots, one compact file per month.

Source: the leaderboard the game itself shows (motion.game/api/analytics/leaderboards/global),
with Motion Score, stars and platform coverage. It can also be read at an earlier update
(asOf=...), which is how older snapshots are filled in. If it fails, the older public
feed (leaderboard.motion.game, ranks only) is used for that update instead.

Run once:            python3 scripts/snap.py
Watch for N minutes: WATCH_MIN=330 python3 scripts/snap.py
In watch mode it commits and pushes each new snapshot as soon as it appears.

Files
  data/index.json     every month on file, plus every creator ever seen
                      {"v":2,"months":{"2026-11":{"first","last","count"}},
                       "creators":{id:{"n":name,"f":first asOf,"l":last asOf}}}
  data/YYYY-MM.json   {"ids":[...],"names":[...],
                       "snapshots":[{"asOf","n","src","rows":[[i,position,delta,isNew,score,stars,cov],...]}]}
                      i points into ids/names, isNew is 0 or 1. src "g" means the game's own
                      leaderboard; those rows also carry Motion Score, stars (1-8) and coverage (0-1).
                      Rows from the older feed have only the first four values. Tied creators share a position.
  data/creators.json  the latest per-creator summary: Top 20 finishes, platforms covered, and
                      3-day views and engagement per platform with the change against the 3 days before.
  private/activity/YYYY-MM.json  (in the private repo, not here) one row per creator per day of platform activity, kept for good (creators.json
                      only holds the latest). Motion refreshes these numbers once a day, at 00:00 UTC.
                      {"v":1,"cols":["top20","covered","eligible","x.impressions","x.impressions%",...],
                       "days":{"2026-12-10":{"at":summary asOf,"c":{id:[...one value per col...]}}}}
                      Each metric is the 3-day total ending that day; "%" is its change against the 3 days
                      before (0.5 = +50%). null means Motion has no number for that platform.
  data/history.json   the old single-file format; moved into month files and removed.
"""
import datetime as dt, glob, gzip, json, os, re, subprocess, sys, time, urllib.error, urllib.parse, urllib.request

# the game's API host first; motion.game/api is the same API behind the website, which sometimes answers with the web page instead
GAMES = os.environ.get("SRC", "https://api.motion.game/analytics/leaderboards/global https://motion.game/api/analytics/leaderboards/global").split()
SUMMARIES = os.environ.get("SUMMARY_SRC", "https://api.motion.game/analytics/talents/%s/summary https://motion.game/api/analytics/talents/%s/summary").split()
URL = os.environ.get("OLD_SRC", "https://leaderboard.motion.game/api/leaderboard")
# since 10 Dec 2026 Motion refuses requests from GitHub's servers, so every api.motion.game address is first asked
# through the site's CDN (rewrites in the site's vercel.json, no server function), then directly; RELAY="" turns the relay off
# more than one relay can be given (space-separated); the next one is used when one does not answer
RELAY = os.environ.get("RELAY", "https://motionradar.top/m https://motionradar.top/m2 https://motionradar.top/api/motion?path=").split()
API = "https://api.motion.game"
CREATORS = os.path.join(os.environ.get("DATA_DIR", "data"), "creators.json")
# the daily activity log goes to a private repo (kristie-dude/motion-radar-data), checked out at ./private by the
# workflow; without that checkout it is not saved at all, so it never lands in this public repo
PRIVATE = os.environ.get("PRIVATE_DIR", "private")
ACTIVITY = os.path.join(PRIVATE, "activity")
ACT_COLS = ["top20", "covered", "eligible"] + ["%s.%s%s" % (p, m, e) for p, m in (
    ("x", "impressions"), ("x", "likes"), ("instagram", "views"), ("instagram", "engagements"),
    ("youtube", "views"), ("youtube", "engagements"), ("tiktok", "views"), ("tiktok", "engagements")) for e in ("", "%")]
# Motion's contracts on Fluent (docs.motion.game, Technical): cards, and the registry where lineups are entered
RPC = os.environ.get("RPC", "https://rpc.fluent.xyz")
CARDS = "0xbA02b13aEA8930af9F49d1dAD8c3aC2615FF6778"
LINEUPS = "0x9a9256355D69E0dB16771a8F34E5eA8cF52BA8E6"
MOTION_WALLET = "0x6fd2705066f76c834814ce23018fd403cc95d0c9"   # "Motion Official" marketplace listings
CARD_META = os.environ.get("CARD_META", "https://cdn.motion.game/metadata/cards/%s.json")
CHAIN = os.path.join(os.environ.get("DATA_DIR", "data"), "chain.json")
CARD_NAMES = os.path.join(os.environ.get("DATA_DIR", "data"), "cards.json")
TOURS = os.path.join(os.environ.get("DATA_DIR", "data"), "tournaments", "index.json")   # written by tour.py
T_SINGLE = "0xc3d58168c5ae7397731d063d5bbf3d657854427343f4c083240f7aacaa2d0f62"
T_BATCH = "0x4a39dc06d4c0dbc64b70af90fd698a233a518aa5d07e595d983b8c0526c8f7fb"
T_LINEUP = "0x45a0b6dabeebf675c1d564df79875f2b396a68b5db56796d2a7413f88f9d54b4"
T_PICK = "0xa092efd5bc44aa1ac34ab4a2e82a72ea45322e6976ee169cd86d22cb2e6f9b19"
CARDS_FROM, LINEUPS_FROM = 20_000_000, 22_600_000
CHAIN_V = 2   # raise to make the next run read cards and lineups again
STEP = 4 * 3600
LIVE_EVERY = int(os.environ.get("LIVE_MIN", "15")) * 60   # how often to recheck the latest update's stars
DATA = os.environ.get("DATA_DIR", "data")
LEGACY = os.path.join(DATA, "history.json")
INDEX = os.path.join(DATA, "index.json")
PUSH = os.environ.get("PUSH", "1") == "1"
BAD = []  # problems worth failing the run for, so GitHub emails the owner


def read(path, default):
    return json.load(open(path)) if os.path.exists(path) else default


def write(path, obj):
    tmp = path + ".tmp"
    json.dump(obj, open(tmp, "w"), separators=(",", ":"), ensure_ascii=False)
    os.replace(tmp, path)


def check(d):
    """Return None if the payload is a complete leaderboard, else the reason."""
    rows = d.get("rows") or []
    if not d.get("asOf") or not rows:
        return "no asOf or rows"
    ids = [r.get("id") for r in rows]
    if len(set(ids)) != len(ids) or not all(ids):
        return "missing or repeated creator ids"
    pos = sorted(r.get("position", 0) for r in rows)
    if len(set(pos)) < len(pos) / 2:
        return "most creators share a place (%d places for %d creators), so it isn't a real ranking" % (len(set(pos)), len(pos))
    # tied creators share a place; Motion has used both 1, 2, 2, 4 and 1, 2, 2, 3. Each place repeats the one before,
    # is one more than it, or is its own row number
    for k, p in enumerate(pos):
        if not (p == k + 1 or (k and p in (pos[k - 1], pos[k - 1] + 1))):
            return "positions don't form a ranking (got %d rows, place %s at row %d)" % (len(rows), p, k + 1)
    if d.get("total") is not None and d["total"] != len(rows):
        return "only %d of %d creators came back" % (len(rows), d["total"])
    return None


def get(url, tries=3):
    """JSON from url. None when the server says there is no such update (404)."""
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "motion-radar (github.com/kristie-dude/motion-radar)", "Accept": "application/json", "Accept-Encoding": "gzip"})
            resp = urllib.request.urlopen(req, timeout=30)
            body = resp.read()
            if resp.headers.get("Content-Encoding") == "gzip" or body[:2] == b"\x1f\x8b":
                body = gzip.decompress(body)
            try:
                return json.loads(body)
            except ValueError:
                print("not JSON:", url.split("?")[0], resp.status, resp.headers.get("Content-Type"), resp.headers.get("Content-Encoding"), body[:160])
                raise
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            print("fetch failed:", url.split("?")[0], e)
        except Exception as e:
            print("fetch failed:", url.split("?")[0], e)
        if attempt < tries - 1:
            time.sleep(20)
    raise IOError("no answer from " + url.split("?")[0])


def first_of(urls, tries=3):
    """The first address that answers with data. None if they all say there is no such update; IOError if none answers."""
    err = None
    seq = []
    for u in urls:
        if u.startswith(API + "/"):
            seq += [r + (urllib.parse.quote(u[len(API):], safe="") if r.endswith("=") else u[len(API):]) for r in RELAY]
        seq.append(u)
    for u in seq:
        try:
            d = get(u, tries)
        except IOError as e:
            err = e
            continue
        if d is not None:
            return d
        if RELAY and u.startswith(tuple(RELAY)):
            return None   # the relay reached Motion, and Motion has no such update
        err = None
    if err:
        raise err
    return None


def game(as_of=None):
    """The game's leaderboard, now or at an earlier update, in the shape save() expects. None if Motion has no such update."""
    res, off, first = [], 0, None
    while True:   # Motion serves at most 200 creators a page
        q = "?limit=200&offset=%d" % off + ("&asOf=" + as_of if as_of else "")
        d = first_of([g + q for g in GAMES])
        if d is None:
            return None
        first = first or d
        res += d.get("results") or []
        nxt = (d.get("pagination") or {}).get("nextOffset")
        if not nxt or nxt <= off:
            break
        off = nxt
    rows = [{"id": r.get("talentId"), "name": r.get("talentName"), "position": r.get("rank"),
             "delta": r.get("rankDelta") or 0, "isNew": r.get("previousRank") is None,
             "score": r.get("score"), "stars": r.get("starScore"), "cov": r.get("coverageScore")} for r in res]
    return {"asOf": first.get("asOf"), "rows": rows, "src": "g", "total": (first.get("pagination") or {}).get("total")}


def problem(msg, fatal=True):
    print(("::error::" if fatal else "::warning::") + msg)
    if fatal and msg not in BAD:
        BAD.append(msg)


def fetch():
    """The latest leaderboard: the game's own, or the older feed if that fails."""
    for name, read_it in (("game", game), ("older feed", lambda: get(URL))):
        last = name != "game"
        try:
            d = read_it()
        except Exception as e:
            problem("could not read the %s: %s" % (name, e), last)
            continue
        if not d:
            problem("the %s returned nothing" % name, last)
            continue
        why = check(d)
        if why is None:
            return d
        problem("incomplete leaderboard from the %s for %s: %s. Not saved." % (name, d.get("asOf"), why), last)
    return None


def month_path(as_of):
    return os.path.join(DATA, as_of[:7] + ".json")


def add(index, as_of, rows, cache=None, src=None, replace=False):
    """rows: [[id, name, position, delta, isNew, (score, stars, cov)], ...]. Returns True if new.
    replace=True swaps out an update that is already on file.
    With a cache dict, month files are kept in memory; call flush(cache) afterwards."""
    path = month_path(as_of)
    if cache is not None and path in cache:
        m = cache[path]
    else:
        m = read(path, {"ids": [], "names": [], "snapshots": []})
        if cache is not None:
            cache[path] = m
    if any(s["asOf"] == as_of for s in m["snapshots"]):
        if not replace:
            return False
        m["snapshots"] = [s for s in m["snapshots"] if s["asOf"] != as_of]
    where = {cid: i for i, cid in enumerate(m["ids"])}
    out = []
    for cid, name, pos, delta, new, *extra in rows:
        i = where.get(cid)
        if i is None:
            i = where[cid] = len(m["ids"])
            m["ids"].append(cid)
            m["names"].append(name)
        else:
            m["names"][i] = name  # keep the newest spelling
        row = [i, int(pos), int(delta), 1 if new else 0]
        if extra and extra[0] is not None:
            score, stars, cov = (extra + [None, None])[:3]
            row += [round(float(score), 1), int(stars or 0), round(float(cov or 0), 2)]
        out.append(row)
        c = index["creators"].setdefault(cid, {"n": name, "f": as_of, "l": as_of})
        if as_of >= c["l"]:
            c["l"], c["n"] = as_of, name
        if as_of < c["f"]:
            c["f"] = as_of
    snap = {"asOf": as_of, "n": len(rows), "rows": out}
    if src:
        snap["src"] = src
    m["snapshots"].append(snap)
    m["snapshots"].sort(key=lambda s: s["asOf"])
    if cache is None:
        write(path, m)
    snaps = m["snapshots"]
    index["months"][as_of[:7]] = {"first": snaps[0]["asOf"], "last": snaps[-1]["asOf"], "count": len(snaps)}
    return True


def load_index():
    idx = read(INDEX, None)
    return idx if idx is not None else rebuild_index()


def rebuild_index():
    """The index built from the month files."""
    idx = {"v": 2, "months": {}, "creators": {}}
    for path in sorted(glob.glob(os.path.join(DATA, "[0-9][0-9][0-9][0-9]-[0-9][0-9].json"))):
        m = read(path, {"snapshots": []})
        for s in m["snapshots"]:
            for i, *_ in s["rows"]:
                cid, name = m["ids"][i], m["names"][i]
                c = idx["creators"].setdefault(cid, {"n": name, "f": s["asOf"], "l": s["asOf"]})
                c["f"], c["l"] = min(c["f"], s["asOf"]), max(c["l"], s["asOf"])
        if m["snapshots"]:
            idx["months"][os.path.basename(path)[:7]] = {"first": m["snapshots"][0]["asOf"], "last": m["snapshots"][-1]["asOf"], "count": len(m["snapshots"])}
    return idx


def migrate(index):
    """Move the old data/history.json into month files. Returns True if anything changed."""
    if not os.path.exists(LEGACY):
        return False
    old = read(LEGACY, {"snapshots": []})
    cache = {}
    n = sum(add(index, s["asOf"], s["rows"], cache) for s in sorted(old["snapshots"], key=lambda s: s["asOf"]))
    for path, m in cache.items():
        write(path, m)
    write(INDEX, index)
    os.remove(LEGACY)
    print("migrated %d snapshots from history.json" % n)
    return True


UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)


def num(v):
    """A number from the API, or None: anything else (text, lists) is not saved."""
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def rows_of(d):
    """Only well-formed rows are saved: a real creator id, a plain-text name and numbers where numbers belong,
    so nothing odd from the API can reach the data files the site reads."""
    out = []
    for r in d["rows"]:
        if not isinstance(r.get("id"), str) or not UUID.match(r["id"]) or num(r.get("position")) is None:
            continue
        name = re.sub(r"[\x00-\x1f\x7f]", "", str(r.get("name") or ""))[:80]
        out.append([r["id"], name, r["position"], num(r.get("delta")) or 0, bool(r.get("isNew", False)), num(r.get("score")), num(r.get("stars")), num(r.get("cov"))])
    return out


def iso(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ts(as_of):
    return dt.datetime.fromisoformat(as_of.replace("Z", "+00:00")).timestamp()


def backfill(index):
    """Read every saved update again from the game's own leaderboard, so the whole history has
    Motion Score and stars and ranks exactly as the game showed them. Also fills gaps and reaches
    back past the first saved update. Only updates not yet read from the game are asked for."""
    cache, have, pruned = {}, {}, 0
    for path in sorted(glob.glob(os.path.join(DATA, "[0-9][0-9][0-9][0-9]-[0-9][0-9].json"))):
        cache[path] = m = read(path, {"ids": [], "names": [], "snapshots": []})
        # drop updates where nearly everyone shares a place (the game's placeholder board before launch)
        keep = [s for s in m["snapshots"] if len({r[1] for r in s["rows"]}) >= len(s["rows"]) / 2]
        pruned += len(m["snapshots"]) - len(keep)
        m["snapshots"] = keep
        for s in m["snapshots"]:
            have[s["asOf"]] = s.get("src")
    if not have:
        return 0
    first, last = min(map(ts, have)), max(map(ts, have))
    want = [iso(t) for t in range(int(first), int(last) + 1, STEP)]
    todo = [a for a in want if have.get(a) != "g"]
    done = misses = 0

    def one(a):
        d = game(a)
        if d is None or d.get("asOf") != a:
            return False
        why = check(d)
        if why:
            print("skipped %s: %s" % (a, why))
            return False
        rows = rows_of(d)
        if len(rows) < len(d["rows"]) / 2:
            print("skipped %s: most rows were malformed" % a)
            return False
        add(index, a, rows, cache, src="g", replace=True)
        return True
    try:
        for a in todo:
            done += one(a)
            time.sleep(0.5)
        # earlier than our first saved update, until Motion has nothing three times running
        t = first - STEP
        while misses < 3 and t > first - 60 * 86400:
            if one(iso(t)):
                done, misses = done + 1, 0
            else:
                misses += 1
            t -= STEP
            time.sleep(0.5)
    except IOError as e:
        print("backfill stopped:", e)
    if done or pruned:
        for path, m in cache.items():
            write(path, m)
        if pruned:
            # first-seen times and month ranges may have moved: build the index again from the month files
            fresh = rebuild_index()
            index.clear()
            index.update(fresh)
        write(INDEX, index)
        print("backfill: dropped %d placeholder updates" % pruned)
    print("backfill: %d updates read from the game (%d asked)" % (done, len(todo)))
    return done + pruned


def rpc(method, params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    for attempt in range(3):
        try:
            req = urllib.request.Request(RPC, body, {"Content-Type": "application/json", "User-Agent": "motion-radar"})
            d = json.load(urllib.request.urlopen(req, timeout=60))
            if "error" in d:
                raise IOError(d["error"].get("message"))
            return d["result"]
        except Exception as e:
            print("rpc failed:", method, e)
            time.sleep(10)
    raise IOError("Fluent RPC did not answer " + method)


def logs(address, topics, start, end, step=100_000):
    out = []
    for a in range(start, end + 1, step):
        out += rpc("eth_getLogs", [{"address": address, "topics": topics, "fromBlock": hex(a), "toBlock": hex(min(end, a + step - 1))}])
    return out


def words(data):
    h = data[2:]
    return [int(h[i:i + 64], 16) for i in range(0, len(h), 64)]


def talent_id(topic):
    """A creator's id is packed into the first 16 bytes of a log topic."""
    h = topic[2:34]
    return "%s-%s-%s-%s-%s" % (h[:8], h[8:12], h[12:16], h[16:20], h[20:32])


def current_tournament(entries, known):
    """The tournament lineups are counted for: the one with the newest lineup. When that is a Commons tournament (no Rare,
    Epic or Legendary card allowed) and the main one of the same week has lineups too, the main one."""
    newest = max(entries, key=lambda e: (int(e["blockNumber"], 16), int(e["logIndex"], 16)))["topics"][2].lower()
    commons = lambda t: all((t.get("constraints") or {}).get(k) == 0 for k in ("rareCardCap", "epicCardCap", "legendaryCardCap"))
    by = {str(t.get("tournamentId")).lower(): t for t in known if isinstance(t, dict)}
    if newest in by and commons(by[newest]):
        has = {e["topics"][2].lower() for e in entries}
        for tid, t in by.items():
            if tid in has and not commons(t) and t.get("startsAt") == by[newest].get("startsAt"):
                return tid
    return newest


def chain(names, as_of):
    """Who holds which cards, and which creators players put in their lineups, from Motion's contracts on Fluent.
    Only totals are saved: cards per creator and how many lineups include each creator, never single wallets."""
    head = int(rpc("eth_blockNumber", []), 16)
    # card balances from every transfer since the contract started
    bal = {}
    for x in logs(CARDS, [[T_SINGLE, T_BATCH]], CARDS_FROM, head):
        frm, to = "0x" + x["topics"][2][26:], "0x" + x["topics"][3][26:]
        w = words(x["data"])
        if x["topics"][0] == T_SINGLE:
            pairs = [(w[0], w[1])]
        else:
            o1, o2 = w[0] // 32, w[1] // 32
            ids, vals = w[o1 + 1:o1 + 1 + w[o1]], w[o2 + 1:o2 + 1 + w[o2]]
            pairs = list(zip(ids, vals))
        for tok, v in pairs:
            b = bal.setdefault(tok, {})
            b[to] = b.get(to, 0) + v
            b[frm] = b.get(frm, 0) - v
    # which creator each card shows, from its public metadata (kept in cards.json so each card is looked up once)
    known = read(CARD_NAMES, {})
    by_name = {n: cid for cid, n in names.items()}
    for tok in bal:
        key = "%064x" % tok
        if key not in known:
            try:
                meta = get(CARD_META % key, tries=2) or {}
                attrs = {a.get("trait_type"): a.get("value") for a in meta.get("attributes", [])}
                if attrs.get("Creator"):
                    known[key] = [attrs.get("Creator"), attrs.get("Rarity")]
            except IOError:
                pass
            time.sleep(0.1)
    write(CARD_NAMES, known)
    zero = "0x" + "0" * 40
    cards = {}
    for tok, b in bal.items():
        meta = known.get("%064x" % tok)
        cid = meta and by_name.get(meta[0])
        if not cid:
            continue
        c = cards.setdefault(cid, {"total": 0, "motion": 0, "players": 0, "w": set()})
        for who, v in b.items():
            if who == zero or v <= 0:
                continue
            c["total"] += v
            if who == MOTION_WALLET:
                c["motion"] += v
            else:
                c["players"] += v
                c["w"].add(who)
    # lineup entries: topics are [event, lineup, tournament, wallet]; each pick names its lineup in topic 1.
    # Each wallet counts once, with its latest lineup.
    entries = logs(LINEUPS, [T_LINEUP], LINEUPS_FROM, head, 50_000)
    picks = {"n": 0, "c": {}}
    if entries:
        key = lambda e: (int(e["blockNumber"], 16), int(e["logIndex"], 16))
        tour = current_tournament(entries, read(TOURS, {}).get("tournaments") or [])
        latest = {}
        for e in entries:
            if e["topics"][2].lower() == tour and (e["topics"][3] not in latest or key(e) > key(latest[e["topics"][3]])):
                latest[e["topics"][3]] = e
        ids = {e["topics"][1] for e in latest.values()}
        for p in logs(LINEUPS, [T_PICK], LINEUPS_FROM, head, 50_000):
            if p["topics"][1] in ids:
                cid = talent_id(p["topics"][3])
                picks["c"][cid] = picks["c"].get(cid, 0) + 1
        picks.update({"n": len(latest), "tournament": tour})
    write(CHAIN, {"v": CHAIN_V, "asOf": as_of, "block": head,
                  "cards": {cid: [c["total"], c["motion"], c["players"], len(c["w"])] for cid, c in cards.items()},
                  "lineups": picks})
    print("chain: %d creators with cards, %d lineups" % (len(cards), picks["n"]))


def metric(x):
    if not x or not x.get("available"):
        return None
    p = x.get("percentChangeVsPriorWindow")
    return [x.get("metricSum"), round(x.get("rollingAverage") or 0), None if p is None else round(p, 3)]


def activity(day, at, rows):
    """Adds one day of per-creator platform numbers to private/activity/YYYY-MM.json.
    rows: {id: creators.json entry}. A metric Motion starts sending later gets a new column."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day or "") or not rows:
        return
    if not os.path.isdir(os.path.join(PRIVATE, ".git")):
        print("activity: not saved, the private data repo is not checked out at", PRIVATE)
        return
    os.makedirs(ACTIVITY, exist_ok=True)
    path = os.path.join(ACTIVITY, day[:7] + ".json")
    a = read(path, {"v": 1, "cols": list(ACT_COLS), "days": {}})
    for r in rows.values():
        for p, ms in (r.get("m") or {}).items():
            for k in (ms or {}):
                for e in ("", "%"):
                    if "%s.%s%s" % (p, k, e) not in a["cols"]:
                        a["cols"].append("%s.%s%s" % (p, k, e))
    d = a["days"].setdefault(day, {"at": at, "c": {}})
    d["at"] = at or d.get("at")
    for cid, r in rows.items():
        cv = r.get("cv") or [None, None]
        row = []
        for col in a["cols"]:
            if col == "top20":
                row.append(r.get("t20"))
            elif col in ("covered", "eligible"):
                row.append(cv[0] if col == "covered" else cv[1])
            else:
                p, k = col.rstrip("%").split(".", 1)
                v = ((r.get("m") or {}).get(p) or {}).get(k)
                row.append(None if v is None else (v[2] if col.endswith("%") else v[0]))
        d["c"][cid] = row
    a["days"] = dict(sorted(a["days"].items()))
    write(path, a)
    print("activity: %s, %d creators" % (day, len(rows)))


def summaries(ids, as_of):
    """Per-creator details for the hover cards, written to data/creators.json."""
    old = read(CREATORS, {"c": {}}).get("c", {})
    out, failed, at, stats, by_day = {}, 0, None, None, {}
    for cid in ids:
        try:
            d = first_of([u % cid for u in SUMMARIES], tries=2)
        except IOError:
            d = None
        if not d:
            failed += 1
            if cid in old:
                out[cid] = old[cid]
            continue
        at = d.get("asOf") or at
        cov = d.get("coverage") or {}
        mrs = d.get("metricRollingStats") or {}
        plat = mrs.get("platform") or {}
        stats = max(stats or "", mrs.get("asOf") or "") or None   # when Motion's 3-day numbers end (renewed daily at 00:00 UTC)
        if mrs.get("windowSize") not in (None, "3d"):
            problem("Motion changed the window of its platform numbers to %s: the site says 3 days" % mrs.get("windowSize"), False)
        out[cid] = {"t20": (d.get("placements") or {}).get("top20"),
                    "cv": [cov.get("coveredPlatformCount"), cov.get("eligiblePlatformCount")],
                    "m": {p: {k: metric(v) for k, v in (ms or {}).items()} for p, ms in plat.items()}}
        by_day.setdefault((mrs.get("asOf") or "")[:10], {})[cid] = out[cid]   # the day Motion's numbers are for
        time.sleep(0.25)
    write(CREATORS, {"asOf": as_of, "at": at, "stats": stats, "c": out})
    for day, rows in by_day.items():
        try:
            activity(day, at, rows)
        except Exception as e:
            problem("daily activity not saved: %s" % e, False)
    print("summaries: %d creators, %d failed" % (len(ids), failed))
    if failed > len(ids) / 2:
        problem("creator summaries failed for %d of %d creators" % (failed, len(ids)))


def on_chain(d):
    """chain(), without ever stopping the leaderboard work if Fluent can't be reached."""
    try:
        chain({r["id"]: r["name"] for r in d["rows"]}, d["asOf"])
        return True
    except Exception as e:
        problem("cards and lineups not read: %s" % e, False)
        return False


def stored_stars(as_of):
    """Stars per creator id in the saved update, or None if that update is not on file."""
    m = read(month_path(as_of), {"ids": [], "snapshots": []})
    s = next((s for s in m["snapshots"] if s["asOf"] == as_of), None)
    if s is None:
        return None
    return {m["ids"][r[0]]: (r[5] if len(r) > 5 else None) for r in s["rows"]}


def save(index, d):
    """Returns "new" for a new update, "updated" when Motion changed the stars of an update already on file, else False.
    Motion recalculates stars live, so the same update can show different stars an hour later, and the stars at
    the moment a lineup is checked are the ones that count."""
    rows = rows_of(d)
    if len(rows) < len(d["rows"]) / 2:
        print("skipped", d["asOf"], "- most rows were malformed")
        return False
    if add(index, d["asOf"], rows, src=d.get("src")):
        write(INDEX, index)
        print("saved", d["asOf"], len(rows), "creators")
        return "new"
    old = stored_stars(d["asOf"]) if d.get("src") == "g" else None
    moved = [r[1] for r in rows if old is not None and r[6] is not None and old.get(r[0]) is not None and int(r[6]) != old[r[0]]]
    if not moved:
        print("already saved", d["asOf"])
        return False
    add(index, d["asOf"], rows, src=d.get("src"), replace=True)
    write(INDEX, index)
    print("stars changed in", d["asOf"], "for", ", ".join(moved))
    return "updated"


def push(message):
    if not PUSH:
        return
    git = lambda *a: subprocess.run(["git", *a], check=True)
    git("add", "-A", DATA)
    git("commit", "-q", "-m", message)
    for attempt in range(4):
        # a rebase left half-done by an earlier try would block every later one
        if os.path.isdir(".git/rebase-merge") or os.path.isdir(".git/rebase-apply"):
            subprocess.run(["git", "rebase", "--abort"])
        try:
            # when the same file also changed on GitHub, this run's newer copy of the data file is kept
            git("pull", "--rebase", "-X", "theirs", "-q")
            git("push", "-q")
            break
        except subprocess.CalledProcessError:
            time.sleep(15)
    else:
        raise SystemExit("push failed")
    push_private(message)


def push_private(message):
    """Commits and pushes the private data repo, if it is checked out and anything in it changed."""
    if not os.path.isdir(os.path.join(PRIVATE, ".git")):
        return
    git = lambda *a: subprocess.run(["git", "-C", PRIVATE, "-c", "user.name=motion-radar-bot",
                                     "-c", "user.email=actions@users.noreply.github.com", *a], check=True)
    try:
        git("add", "-A")
        if subprocess.run(["git", "-C", PRIVATE, "diff", "--cached", "--quiet"]).returncode == 0:
            return
        git("commit", "-q", "-m", message)
        for attempt in range(4):
            if any(os.path.isdir(os.path.join(PRIVATE, ".git", d)) for d in ("rebase-merge", "rebase-apply")):
                subprocess.run(["git", "-C", PRIVATE, "rebase", "--abort"])
            try:
                git("pull", "--rebase", "-X", "theirs", "-q")
                git("push", "-q")
                return
            except subprocess.CalledProcessError:
                time.sleep(15)
        problem("private data repo: push failed", False)
    except subprocess.CalledProcessError as e:
        problem("private data repo: %s" % e, False)


def main():
    os.makedirs(DATA, exist_ok=True)
    index = load_index()
    if migrate(index):
        push("Move history into monthly files")
    if os.environ.get("BACKFILL", "1") == "1" and backfill(index):
        push("Read saved history again from the game's own leaderboard")
    deadline = time.time() + int(os.environ.get("WATCH_MIN", "0")) * 60
    ever_ok = False
    while True:
        if os.environ.get("BACKFILL", "1") == "1" and ever_ok and backfill(index):
            push("Read saved history again from the game's own leaderboard")
        d = fetch()
        ever_ok = ever_ok or d is not None
        got = save(index, d) if d else False
        if got == "updated":
            push("live stars " + d["asOf"])
        elif got:
            if d.get("src") == "g":
                summaries([r["id"] for r in d["rows"]], d["asOf"])
            on_chain(d)
            push("snapshot " + d["asOf"])
        elif d and d.get("src") == "g" and read(CREATORS, {}).get("asOf") != d["asOf"]:
            summaries([r["id"] for r in d["rows"]], d["asOf"])
            on_chain(d)
            push("creator details " + d["asOf"])
        elif d and (read(CHAIN, {}).get("asOf") != d["asOf"] or read(CHAIN, {}).get("v") != CHAIN_V):
            if on_chain(d):
                push("cards and lineups " + d["asOf"])
        if d and d.get("rows"):
            try:   # creators' public posting activity, every 2 hours (scripts/social.py)
                import social
                if social.run([r["id"] for r in d["rows"]], {r["id"]: r.get("name") for r in d["rows"]}):
                    push("creator activity " + social.iso(social.now()))
            except Exception as e:
                problem("creator activity not saved: %s" % e, False)
        left = deadline - time.time()
        if left <= 60:
            break
        wait = 300
        if d and d.get("src") != "g":
            wait = 1200   # the game's feed failed: try it again soon, and fill this update in from it then
        elif d:
            nxt = dt.datetime.fromisoformat(d["asOf"].replace("Z", "+00:00")).timestamp() + 4 * 3600 + 90
            if nxt > time.time():
                wait = min(nxt - time.time(), LIVE_EVERY)   # look again before the next update: stars can change in between
        time.sleep(min(wait, left))
    if BAD:
        sys.exit("\n".join(BAD))
    if not ever_ok:
        sys.exit("could not fetch leaderboard")


if __name__ == "__main__":
    main()
