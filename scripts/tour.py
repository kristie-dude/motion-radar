"""Motion Radar: records every Motion tournament as it runs.

Each run reads Motion's public tournament endpoints and, while a tournament is locked, live or just finished, saves its
lineup standings and its creators' tournament Motion Scores whenever they change, to data/tournaments/<id>.json.
That history is what the Tournaments tab and the end-of-week race videos are drawn from. Run every 15 minutes by
.github/workflows/tournament.yml, separately from the leaderboard watcher in snap.py.

It keeps reading for two days after a tournament ends, and saves the standings again when Motion marks them final,
even if no number changed. If no new update has been saved for 4 h 15 min while a tournament runs, it opens a GitHub
issue (which notifies the repo owner) and closes it again once updates come back.

Since 9 Dec 2026 Motion refuses requests from GitHub's servers (403, or the web page instead of JSON), so it reads
through the site's own api/motion.js first, which passes the same endpoints on, and falls back to Motion directly.
"""
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

HOSTS = os.environ.get("TOUR_SRC", "https://motionradar.top/m https://motionradar.top/m2 https://motionradar.top/api/motion?path= https://api.motion.game https://motion.game/api").split()
DATA = os.path.join(os.environ.get("DATA_DIR", "data"), "tournaments")
INDEX = os.path.join(DATA, "index.json")
PUSH = os.environ.get("PUSH", "1") == "1"
TID = re.compile(r"^0x[0-9a-f]{64}$")
UA = "motion-radar (github.com/kristie-dude/motion-radar)"
STEP = dt.timedelta(hours=4)          # Motion updates tournament scores every 4 hours from the start
LATE = dt.timedelta(minutes=255)      # 4 h 15 min without a new update counts as missed
ALERT = "Tournament update missing"   # title prefix of the GitHub issue the recorder opens


def now():
    return dt.datetime.now(dt.timezone.utc)


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def when(s):
    try:
        return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None


def read(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, separators=(",", ":"), ensure_ascii=False)
    os.replace(tmp, path)


def get(path, tries=3):
    """JSON from the first host that answers; None for a 404 everywhere."""
    err = None
    for host in HOSTS:
        for attempt in range(tries):
            try:
                # a host ending in "=" is the site's pass-through, which takes the whole path as one query value
                url = host + (urllib.parse.quote(path, safe="") if host.endswith("=") else path)
                req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json", "Accept-Encoding": "gzip"})
                resp = urllib.request.urlopen(req, timeout=30)
                body = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip" or body[:2] == b"\x1f\x8b":
                    body = gzip.decompress(body)
                return json.loads(body)
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    err = None
                    break
                err = e
            except Exception as e:  # network, JSON
                err = e
            if attempt < tries - 1:
                time.sleep(10)
        print("no answer from", host + path.split("?")[0], err or "404")
    if err:
        raise IOError(str(err))
    return None


def pages(path, key="results"):
    """Every row of a paged endpoint (limit/offset; the next offset is in nextOffset or pagination.nextOffset)."""
    rows, off, head = [], 0, None
    for _ in range(50):
        sep = "&" if "?" in path else "?"
        d = get(path + sep + "limit=200&offset=%d" % off)
        if not isinstance(d, dict):
            break
        head = head or {k: v for k, v in d.items() if k not in (key, "pagination")}
        got = d.get(key) or []
        if not isinstance(got, list):
            break
        rows += got
        nxt = d.get("nextOffset", (d.get("pagination") or {}).get("nextOffset"))
        if nxt is None or not got or nxt <= off:
            break
        off = nxt
    return head or {}, rows


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()[:16]


# Motion asked on 11 Dec 2026 that per-platform points are no longer shown. The public talent leaderboard leaves them
# out; these remove them from the updates saved before that (a copy of them is kept in the private data repo).
PLATFORM = ("xScore", "instagramScore", "tiktokScore", "youtubeScore")


def scrub(doc):
    """Drop per-platform points from every saved update; their key is worked out again, so an unchanged update
    read from the public endpoint still counts as the same."""
    changed = False
    for s in doc.get("snaps") or []:
        hit = False
        for t in s.get("talents") or []:
            for k in PLATFORM:
                if k in t:
                    del t[k]
                    hit = True
        if hit:
            s["key"] = digest({"users": s.get("users"), "talents": s.get("talents")})
            changed = True
    return changed


def record(t):
    """Save one tournament's standings if they changed since the last saved snapshot. Returns a label for the commit, or None."""
    tid = t["tournamentId"].lower()
    path = os.path.join(DATA, tid + ".json")
    doc = read(path, {"v": 1, "id": tid, "snaps": []})
    scrub(doc)
    doc["meta"] = t
    if "multipliers" not in doc:
        m = get("/tournaments/%s/rarity-multipliers" % tid)
        if isinstance(m, dict) and isinstance(m.get("multipliers"), list):
            doc["multipliers"] = m["multipliers"]
    c = get("/tournaments/%s/entrant-count" % tid)
    if isinstance(c, dict) and isinstance(c.get("entrantCount"), int):
        doc["entrants"] = c["entrantCount"]
    uh, users = pages("/tournaments/%s/user-leaderboard" % tid)
    th, talents = pages("/analytics/tournaments/%s/talent-leaderboard-public" % tid)   # public version since 11 Dec 2026: no per-platform points
    snap = {"users": users, "talents": talents}
    key = digest(snap)
    last = doc["snaps"][-1] if doc["snaps"] else None
    doc["status"] = {"users": uh.get("calculationStatus"), "talents": th.get("calculationStatus"), "reason": th.get("pendingReason")}
    # standings Motion marks final are saved again even when no number changed
    same = last and last.get("key") == key and last.get("userStatus") == uh.get("calculationStatus") and last.get("talentStatus") == th.get("calculationStatus")
    if not users and not talents or same:
        write(path, doc)   # meta, status and entrant count; git only commits it if one of them changed
        return None
    snap.update({"key": key, "at": iso(now()), "asOf": th.get("asOf") or uh.get("asOf"), "mode": th.get("calculationMode"),
                 "userStatus": uh.get("calculationStatus"), "talentStatus": th.get("calculationStatus")})
    doc["snaps"].append(snap)
    write(path, doc)
    return "%s %s" % (t.get("label") or tid[:10], snap["asOf"] or snap["at"])


def results(t):
    """One small file per finished tournament, data/tournaments/results/<id>.json: only the last standings, in the same
    shape as a saved update, with the fields the History tab reads. The full file holds every update and is far bigger."""
    tid = t["tournamentId"].lower()
    doc = read(os.path.join(DATA, tid + ".json"), {})
    s = next((x for x in reversed(doc.get("snaps") or []) if x.get("users") and x.get("talents")), None)
    if not s:
        return
    pick = lambda o, ks: {k: o.get(k) for k in ks}
    out = {"v": 1, "id": tid, "snaps": [dict(pick(s, ("asOf", "at", "mode", "userStatus", "talentStatus")),
           users=[dict(pick(u, ("walletAddress", "lineupTournamentRank", "lineupFinalScore")),
                       lineup=[pick(q, ("talentId", "talentFinalScore")) for q in u.get("lineup") or []]) for u in s["users"]],
           talents=[pick(c, ("talentId", "talentName", "rank", "talentBaseScore")) for c in s["talents"]])]}
    path = os.path.join(DATA, "results", tid + ".json")
    if read(path, None) != out:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        write(path, out)


def small(tid):
    """data/tournaments/small/<id>.json: every update of one tournament in about a twentieth of the size. Names, wallets and
    lineups are listed once; a lineup's points are its creators' points times the boosts. Read back and compared with the
    full file before it is kept; when anything differs there is no small file and the site reads the full one."""
    doc = read(os.path.join(DATA, tid + ".json"), {})
    path = os.path.join(DATA, "small", tid + ".json")
    S = doc.get("snaps") or []
    if not S:
        return
    C, W, L, boost = {}, {}, {}, {}
    names, B = {}, []
    for s in S:
        b = {}
        for c in s.get("talents") or []:
            C.setdefault(c["talentId"], len(C))
            names[c["talentId"]] = c.get("talentName") or names.get(c["talentId"]) or ""
            b[c["talentId"]] = round(c.get("talentBaseScore") or 0, 8)
        B.append(b)
        for u in s.get("users") or []:
            for q in u.get("lineup") or []:
                k = u["walletAddress"], q["talentId"]
                if b.get(k[1], 0) > boost.get(k, (0,))[0]:   # read where the points are highest, so rounding cannot blur it
                    boost[k] = b[k[1]], round((q.get("talentFinalScore") or 0) / b[k[1]], 2)
    out = []
    for s, b in zip(S, B):
        rows = []
        for u in s.get("users") or []:
            pick = tuple((C.get(q["talentId"], -1), boost.get((u["walletAddress"], q["talentId"]), (0, 1))[1]) for q in u.get("lineup") or [])
            v = sum(b.get(q["talentId"], 0) * m for q, (_, m) in zip(u.get("lineup") or [], pick))
            row = [W.setdefault(u["walletAddress"], len(W)), u.get("lineupTournamentRank"), L.setdefault(pick, len(L))]
            if abs(v - (u.get("lineupFinalScore") or 0)) > .000001:
                row.append(round(u.get("lineupFinalScore") or 0, 8))
            for q, (i, m) in zip(u.get("lineup") or [], pick):
                if i < 0 or abs(b.get(q["talentId"], 0) * m - (q.get("talentFinalScore") or 0)) > .0001:
                    print("no small file for", tid[:10], "- a pick does not add up at", s.get("asOf"))
                    if os.path.exists(path):
                        os.remove(path)
                    return
            rows.append(row)
        out.append(dict({k: s.get(k) for k in ("asOf", "at", "mode", "userStatus", "talentStatus")}, u=rows,
                        t=[[C[c["talentId"]], b[c["talentId"]], c.get("rank"), c.get("previousRank")] for c in s.get("talents") or []]))
    new = {"v": 2, "id": tid, "meta": doc.get("meta"), "multipliers": doc.get("multipliers"), "entrants": doc.get("entrants"), "status": doc.get("status"),
           "c": [[i, names[i]] for i in C], "w": list(W), "l": [[x for q in p for x in q] for p in L], "s": out}
    if read(path, None) != new:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        write(path, new)


def lock_scores(lock):
    """Each creator's newest Motion Score (7-day) on the general leaderboard at the lock, from the saved months."""
    out = {}
    for month in (lock.strftime("%Y-%m"), (lock.replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m")):
        doc = read(os.path.join(os.path.dirname(DATA), month + ".json"), {})
        ids = doc.get("ids") or []
        for s in reversed(doc.get("snapshots") or []):
            if when(s.get("asOf")) and when(s["asOf"]) <= lock:
                for r in s.get("rows") or []:
                    if r[4] is not None:
                        out.setdefault(ids[r[0]], r[4])
    return out


def creators_of(S, lock):
    now_ = [{c["talentId"]: c.get("talentBaseScore") or 0 for c in s.get("talents") or []} for s in S]
    score = lock_scores(lock)
    ids = sorted(now_[-1], key=lambda i: -now_[-1][i])
    return {"l": [round(score.get(i, 0), 1) for i in ids], "b": [[round(n.get(i, 0), 1) for n in now_] for i in ids]}


def paths(index, t0):
    """data/tournaments/paths.json: the place of every lineup at every update of the finished tournaments, without wallets.
    The site's finish forecast reads it. One entry per tournament: h = hours since the start, r = one row of places per
    lineup in the same order (0 = not placed yet). The last column is the final place.
    c holds the creators, without names: l = Motion Score (7-day) at the lock, b = points at every update, one row each."""
    path = os.path.join(DATA, "paths.json")
    have = {x["id"]: x for x in read(path, {}).get("t", [])}
    out = []
    for t in sorted(index, key=lambda x: x.get("startsAt") or ""):
        tid, start, end = t["tournamentId"].lower(), when(t.get("startsAt")), when(t.get("endsAt"))
        if not start or not end or t0 < end:
            continue
        if tid in have and "c" in have[tid] and t0 > end + dt.timedelta(days=3):
            out.append(have[tid])
            continue
        doc = read(os.path.join(DATA, tid + ".json"), {})
        S = [s for s in doc.get("snaps") or [] if any((u.get("lineupFinalScore") or 0) > 0 for u in s.get("users") or [])]
        if len(S) < 6:
            continue
        H = [round((when(s.get("asOf") or s["at"]) - start).total_seconds() / 3600, 1) for s in S]
        P = [{u["walletAddress"]: u.get("lineupTournamentRank") or 0 for u in s["users"]} for s in S]
        out.append({"id": tid, "n": len(P[-1]), "h": H, "r": sorted(([p.get(w, 0) for p in P] for w in P[-1]), key=lambda r: r[-1]), "c": creators_of(S, when(t.get("lineupLocksAt")) or start)})
    if out and read(path, {}).get("t") != out:
        write(path, {"v": 1, "t": out})


def late(t, t0):
    """A message when a running tournament has had no new update saved for too long, else None."""
    start, end = when(t.get("startsAt")), when(t.get("endsAt"))
    if not start or not end or not (start + LATE <= t0 <= end + dt.timedelta(hours=1)):
        return None
    doc = read(os.path.join(DATA, t["tournamentId"].lower() + ".json"), {})
    times = [when(s.get("asOf") or s.get("at")) for s in doc.get("snaps") or []]
    times = [x for x in times if x]
    lastu = max(times) if times else start
    if t0 - lastu < LATE:
        return None
    return "%s: %s. The last saved update is %s; Motion updates every 4 hours, so at least one update was not saved. " \
           "Check the tournament workflow's runs, and whether Motion's tournament endpoints answer." % (
               ALERT, t.get("label") or t["tournamentId"][:10], iso(lastu) if times else "none since the start (" + iso(start) + ")")


def gh(*a):
    """GitHub CLI, if it and a token are there (in the workflow); quiet no-op otherwise."""
    if not os.environ.get("GH_TOKEN"):
        return None
    try:
        return subprocess.run(["gh", *a], check=True, capture_output=True, text=True).stdout
    except (OSError, subprocess.CalledProcessError) as e:
        print("gh", a[:2], "failed:", getattr(e, "stderr", e))
        return None


def alerts(lates):
    """One open issue per late tournament; close the ones whose tournament is on time again."""
    out = gh("issue", "list", "--state", "open", "--search", ALERT + " in:title", "--json", "number,title")
    if out is None:
        for m in lates:
            print("ALERT", m)
        return
    try:
        open_ = json.loads(out)
    except ValueError:
        open_ = []
    titles = {i["title"]: i["number"] for i in open_ if i.get("title", "").startswith(ALERT)}
    want = {m.split(". ")[0]: m for m in lates}
    for title, body in want.items():
        if title not in titles:
            gh("issue", "create", "--title", title, "--body", body)
            print("opened issue:", title)
    for title, num in titles.items():
        if title not in want:
            gh("issue", "close", str(num), "--comment", "Updates are being saved again.")
            print("closed issue:", title)


def rebasing():
    return os.path.isdir(".git/rebase-merge") or os.path.isdir(".git/rebase-apply")


def sync():
    """Start every pass from GitHub's latest copy. A run waits in the queue with the commit it was queued at, so its
    copy can miss updates another run saved meanwhile; recording on top of that copy saves them twice and the push
    then conflicts. Anything not pushed yet is read again from Motion, which still serves the current update."""
    if not PUSH:
        return
    if rebasing():
        subprocess.run(["git", "rebase", "--abort"])
    subprocess.run(["git", "fetch", "-q", "origin"])
    up = subprocess.run(["git", "rev-parse", "--abbrev-ref", "@{u}"], capture_output=True, text=True).stdout.strip() or "origin/main"
    subprocess.run(["git", "reset", "-q", "--hard", up], check=True)


def push(message):
    if not PUSH:
        return
    git = lambda *a: subprocess.run(["git", *a], check=True)
    if rebasing():   # a rebase left half-done by an earlier failed push would block every later commit
        subprocess.run(["git", "rebase", "--abort"])
    git("add", "-A", DATA)
    if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode != 0:
        git("commit", "-q", "-m", message)
    # push whenever this copy is ahead of GitHub: also a commit an earlier, failed push left behind
    subprocess.run(["git", "fetch", "-q", "origin"])
    r = subprocess.run(["git", "rev-list", "--count", "@{u}..HEAD"], capture_output=True, text=True)
    if r.returncode == 0 and r.stdout.strip() == "0":
        return
    for attempt in range(4):
        try:
            git("pull", "--rebase", "-q")
            git("push", "-q")
            return
        except subprocess.CalledProcessError:
            if rebasing():   # the same file changed on GitHub: drop this copy, the next pass starts from GitHub's
                subprocess.run(["git", "rebase", "--abort"])
                sync()
                raise SystemExit("push conflicted; the next pass reads the update again")
            time.sleep(15)
    raise SystemExit("push failed")

USDNR, BLEND = "0xd48e565561416de59da1050ed70b8d75e8ef28f9", "0x1385b8f55a84f2bda13eed4099d29eae03d553b2"   # 6 and 18 decimals


def prizes(tid, known):
    """Motion's prize schedule for one tournament, as [first place, last place, USDnr each, BLEND each] rows. Kept once read."""
    if known:
        return known
    d = get("/tournaments/%s" % tid)
    rows = []
    for r in (d or {}).get("prizeSchedule") or []:
        amt = {str(p.get("asset", "")).lower(): int(p.get("amount") or 0) for p in r.get("prizesPerPosition") or []}
        rows.append([int(r["fromPosition"]), int(r["toPosition"]), round(amt.get(USDNR, 0) / 1e6, 2), round(amt.get(BLEND, 0) / 1e18, 2)])
    return rows or None


SELL = os.environ.get("SELL_SRC", "https://motionradar.top/ms/sell https://motion.game/api/marketplace/union/orders/sell").split()
CARDS = "fluent:0xba02b13aea8930af9f49d1dad8c3ac2615ff6778"
MOTION = "0x6fd2705066f76c834814ce23018fd403cc95d0c9"


def market():
    """Motion cards for sale on Motion's marketplace: per card [[how many, price in USDnr, 1 when Motion sells it], ...].
    Saved about every 15 minutes as market.json on the branch "live", which holds only the newest file (no history) and never
    starts a deployment. The site reads it through its CDN, so no server function has to read the marketplace."""
    whole = lambda v: int(v) if float(v).is_integer() else float(v)
    err = None
    for base in SELL:
        tokens, cont, orders, n = {}, None, 0, 0
        try:
            while n < 80:
                url = base + "?blockchains=FLUENT&size=100" + ("&continuation=" + urllib.parse.quote(cont, safe="") if cont else "")
                req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json", "Accept-Encoding": "gzip"})
                resp = urllib.request.urlopen(req, timeout=30)
                body = resp.read()
                d = json.loads(gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body)
                for o in d.get("orders") or []:
                    k = (o.get("make") or {}).get("type") or {}
                    if o.get("status") != "ACTIVE" or str(k.get("contract", "")).lower() != CARDS or not re.match(r"^\d{1,80}$", str(k.get("tokenId", ""))):
                        continue
                    stock, price = float(o.get("makeStock") or 0), float(o.get("makePrice") if o.get("makePrice") is not None else -1)
                    if stock > 0 and price >= 0:
                        tokens.setdefault("%064x" % int(k["tokenId"]), []).append([whole(stock), whole(round(price, 2)), int(str(o.get("maker", "")).split(":")[-1].lower() == MOTION)])
                        orders += 1
                cont, n = d.get("continuation"), n + 1
                if not cont:
                    break
            break
        except Exception as e:
            err = "%s: %s" % (base, e)
            print("marketplace not read from", err)
    else:
        return print("marketplace not saved")
    out = json.dumps({"at": iso(now()), "orders": orders, "tokens": tokens}, separators=(",", ":"))
    print("marketplace: %d listings of %d cards on %d pages" % (orders, len(tokens), n))
    if PUSH:
        g = lambda *a, **k: subprocess.run(["git", *a], check=True, capture_output=True, text=True, **k).stdout.strip()
        a = g("hash-object", "-w", "--stdin", input=out)
        b = g("hash-object", "-w", "--stdin", input='{"git": {"deploymentEnabled": false}}\n')
        tree = g("mktree", input="100644 blob %s\tmarket.json\n100644 blob %s\tvercel.json\n" % (a, b))
        g("push", "-q", "-f", "origin", g("commit-tree", tree, "-m", "marketplace " + iso(now())) + ":refs/heads/live")


def frozen(t, t0, had):
    """The star prices Motion fixed for this tournament ({at, s: {creator id: stars}}), or None while they are live. Read until lineups
    lock, then kept: a lineup's cost is decided by these, not by the leaderboard's stars."""
    lock, opens = when(t.get("lineupLocksAt")), when(t.get("lineupOpensAt"))
    if not t.get("freezeStars") or not lock or not opens or t0 < opens - dt.timedelta(days=2) or (had and t0 > lock):
        return had
    try:
        d = get("/tournaments/%s/lineup-stars" % t["tournamentId"].lower(), 1) or {}
    except IOError as e:
        print("star prices for", t.get("label"), "not read:", e)
        return had
    s = {k: v for k, v in (d.get("scoresByTalentId") or {}).items() if isinstance(v, int) and 1 <= v <= 8}
    return {"at": d.get("starsAsOf"), "s": s} if d.get("mode") == "frozen" and s else had


def main():
    sync()
    os.makedirs(DATA, exist_ok=True)
    allt = get("/tournaments/all")
    if not isinstance(allt, list):
        raise SystemExit("no tournament list")
    t0, saved, index, lates = now(), [], [], []
    ice = {x.get("tournamentId"): x.get("frozen") for x in read(INDEX, {}).get("tournaments", [])}
    old = {x.get("tournamentId"): x.get("prizes") for x in read(INDEX, {}).get("tournaments", [])}
    for t in allt:
        if not isinstance(t, dict) or not TID.match(str(t.get("tournamentId", "")).lower()):
            continue
        lock, end = when(t.get("lineupLocksAt")), when(t.get("endsAt"))
        index.append({k: t.get(k) for k in ("tournamentId", "label", "status", "lineupOpensAt", "lineupLocksAt", "startsAt", "endsAt", "constraints")})
        z = frozen(t, t0, ice.get(t["tournamentId"]))
        if z:
            index[-1]["frozen"] = z
        try:
            index[-1]["prizes"] = prizes(t["tournamentId"].lower(), old.get(t["tournamentId"]) if lock and t0 > lock else None)   # re-read until lineups lock
        except IOError as e:
            index[-1]["prizes"] = old.get(t["tournamentId"])
            print("prizes for", t.get("label"), "not read:", e)
        # from a day before the lock until two days after the end: standings settle after the last update
        if lock and end and lock - dt.timedelta(days=1) <= t0 <= end + dt.timedelta(days=2):
            try:
                got = record(t)
            except IOError as e:
                print("tournament", t.get("label"), "not read:", e)
                continue
            if got:
                saved.append(got)
            m = late(t, t0)
            if m:
                lates.append(m)
    for t in index:
        end = when(t.get("endsAt"))
        if end and end < t0 and (t0 < end + dt.timedelta(days=3) or not os.path.exists(os.path.join(DATA, "results", t["tournamentId"].lower() + ".json"))):
            results(t)
    for t in index:   # small copies of the running tournament and of any that has none yet
        tid, end = t["tournamentId"].lower(), when(t.get("endsAt"))
        if os.path.exists(os.path.join(DATA, tid + ".json")) and (end and t0 < end + dt.timedelta(days=3) or not os.path.exists(os.path.join(DATA, "small", tid + ".json"))):
            try:
                small(tid)
            except (KeyError, TypeError, ValueError, IndexError) as e:
                print("small file not written:", e)
                if os.path.exists(os.path.join(DATA, "small", tid + ".json")):
                    os.remove(os.path.join(DATA, "small", tid + ".json"))   # never an old one: the site reads the full file then
    try:
        paths(index, t0)
    except (KeyError, TypeError, ValueError) as e:
        print("paths.json not written:", e)   # never stops the standings from being saved
    write(INDEX, {"v": 1, "tournaments": index})
    alerts(lates)
    try:
        market()
    except Exception as e:
        print("marketplace not saved:", e)   # never stops the standings from being saved
    push("tournament " + "; ".join(saved) if saved else "tournament details")   # commits only when a file changed


if __name__ == "__main__":
    main()
