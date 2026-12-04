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
  data/history.json   the old single-file format; moved into month files and removed.
"""
import datetime as dt, glob, gzip, json, os, subprocess, sys, time, urllib.error, urllib.request

# the game's API host first; motion.game/api is the same API behind the website, which sometimes answers with the web page instead
GAMES = os.environ.get("SRC", "https://api.motion.game/analytics/leaderboards/global https://motion.game/api/analytics/leaderboards/global").split()
SUMMARIES = os.environ.get("SUMMARY_SRC", "https://api.motion.game/analytics/talents/%s/summary https://motion.game/api/analytics/talents/%s/summary").split()
URL = os.environ.get("OLD_SRC", "https://leaderboard.motion.game/api/leaderboard")
CREATORS = os.path.join(os.environ.get("DATA_DIR", "data"), "creators.json")
STEP = 4 * 3600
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
    for u in urls:
        try:
            d = get(u, tries)
        except IOError as e:
            err = e
            continue
        if d is not None:
            return d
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


def rows_of(d):
    return [[r["id"], r["name"], r["position"], r["delta"], r.get("isNew", False), r.get("score"), r.get("stars"), r.get("cov")] for r in d["rows"]]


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
        add(index, a, rows_of(d), cache, src="g", replace=True)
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


def metric(x):
    if not x or not x.get("available"):
        return None
    p = x.get("percentChangeVsPriorWindow")
    return [x.get("metricSum"), round(x.get("rollingAverage") or 0), None if p is None else round(p, 3)]


def summaries(ids, as_of):
    """Per-creator details for the hover cards, written to data/creators.json."""
    old = read(CREATORS, {"c": {}}).get("c", {})
    out, failed, at = {}, 0, None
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
        plat = ((d.get("metricRollingStats") or {}).get("platform")) or {}
        out[cid] = {"t20": (d.get("placements") or {}).get("top20"),
                    "cv": [cov.get("coveredPlatformCount"), cov.get("eligiblePlatformCount")],
                    "m": {p: {k: metric(v) for k, v in (ms or {}).items()} for p, ms in plat.items()}}
        time.sleep(0.25)
    write(CREATORS, {"asOf": as_of, "at": at, "c": out})
    print("summaries: %d creators, %d failed" % (len(ids), failed))
    if failed > len(ids) / 2:
        problem("creator summaries failed for %d of %d creators" % (failed, len(ids)))


def save(index, d):
    rows = rows_of(d)
    if not add(index, d["asOf"], rows, src=d.get("src")):
        print("already saved", d["asOf"])
        return False
    write(INDEX, index)
    print("saved", d["asOf"], len(rows), "creators")
    return True


def push(message):
    if not PUSH:
        return
    git = lambda *a: subprocess.run(["git", *a], check=True)
    git("add", "-A", DATA)
    git("commit", "-q", "-m", message)
    for attempt in range(3):
        try:
            git("pull", "--rebase", "-q")
            git("push", "-q")
            return
        except subprocess.CalledProcessError:
            time.sleep(15)
    raise SystemExit("push failed")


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
        if d and save(index, d):
            if d.get("src") == "g":
                summaries([r["id"] for r in d["rows"]], d["asOf"])
            push("snapshot " + d["asOf"])
        elif d and d.get("src") == "g" and read(CREATORS, {}).get("asOf") != d["asOf"]:
            summaries([r["id"] for r in d["rows"]], d["asOf"])
            push("creator details " + d["asOf"])
        left = deadline - time.time()
        if left <= 60:
            break
        wait = 300
        if d and d.get("src") != "g":
            wait = 1200   # the game's feed failed: try it again soon, and fill this update in from it then
        elif d:
            nxt = dt.datetime.fromisoformat(d["asOf"].replace("Z", "+00:00")).timestamp() + 4 * 3600 + 90
            if nxt > time.time():
                wait = nxt - time.time()
        time.sleep(min(wait, left))
    if BAD:
        sys.exit("\n".join(BAD))
    if not ever_ok:
        sys.exit("could not fetch leaderboard")


if __name__ == "__main__":
    main()
