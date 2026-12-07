"""Motion Radar: records every Motion tournament as it runs.

Each run reads Motion's public tournament endpoints and, while a tournament is locked, live or just finished, saves its
lineup standings and its creators' tournament Motion Scores whenever they change, to data/tournaments/<id>.json.
That history is what the Tournaments tab and the end-of-week race videos are drawn from. Run every 30 minutes by
.github/workflows/tournament.yml, separately from the leaderboard watcher in snap.py.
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
import urllib.request

HOSTS = os.environ.get("TOUR_SRC", "https://api.motion.game https://motion.game/api").split()
DATA = os.path.join(os.environ.get("DATA_DIR", "data"), "tournaments")
INDEX = os.path.join(DATA, "index.json")
PUSH = os.environ.get("PUSH", "1") == "1"
TID = re.compile(r"^0x[0-9a-f]{64}$")
UA = "motion-radar (github.com/kristie-dude/motion-radar)"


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
                req = urllib.request.Request(host + path, headers={"User-Agent": UA, "Accept": "application/json", "Accept-Encoding": "gzip"})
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


def record(t):
    """Save one tournament's standings if they changed since the last saved snapshot. Returns a label for the commit, or None."""
    tid = t["tournamentId"].lower()
    path = os.path.join(DATA, tid + ".json")
    doc = read(path, {"v": 1, "id": tid, "snaps": []})
    doc["meta"] = t
    if "multipliers" not in doc:
        m = get("/tournaments/%s/rarity-multipliers" % tid)
        if isinstance(m, dict) and isinstance(m.get("multipliers"), list):
            doc["multipliers"] = m["multipliers"]
    c = get("/tournaments/%s/entrant-count" % tid)
    if isinstance(c, dict) and isinstance(c.get("entrantCount"), int):
        doc["entrants"] = c["entrantCount"]
    uh, users = pages("/tournaments/%s/user-leaderboard" % tid)
    th, talents = pages("/analytics/tournaments/%s/talent-leaderboard" % tid)
    snap = {"users": users, "talents": talents}
    key = digest(snap)
    last = doc["snaps"][-1] if doc["snaps"] else None
    doc["status"] = {"users": uh.get("calculationStatus"), "talents": th.get("calculationStatus"), "reason": th.get("pendingReason")}
    if not users and not talents or last and last.get("key") == key:
        write(path, doc)   # meta, status and entrant count; git only commits it if one of them changed
        return None
    snap.update({"key": key, "at": iso(now()), "asOf": th.get("asOf") or uh.get("asOf"), "mode": th.get("calculationMode"),
                 "userStatus": uh.get("calculationStatus"), "talentStatus": th.get("calculationStatus")})
    doc["snaps"].append(snap)
    write(path, doc)
    return "%s %s" % (t.get("label") or tid[:10], snap["asOf"] or snap["at"])


def push(message):
    if not PUSH:
        return
    git = lambda *a: subprocess.run(["git", *a], check=True)
    git("add", "-A", DATA)
    if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode == 0:
        return
    git("commit", "-q", "-m", message)
    for attempt in range(4):
        try:
            git("pull", "--rebase", "-q")
            git("push", "-q")
            return
        except subprocess.CalledProcessError:
            time.sleep(15)
    raise SystemExit("push failed")


def main():
    os.makedirs(DATA, exist_ok=True)
    allt = get("/tournaments/all")
    if not isinstance(allt, list):
        raise SystemExit("no tournament list")
    t0, saved, index = now(), [], []
    for t in allt:
        if not isinstance(t, dict) or not TID.match(str(t.get("tournamentId", "")).lower()):
            continue
        lock, end = when(t.get("lineupLocksAt")), when(t.get("endsAt"))
        index.append({k: t.get(k) for k in ("tournamentId", "label", "status", "lineupOpensAt", "lineupLocksAt", "startsAt", "endsAt", "constraints")})
        # from a day before the lock until two days after the end: standings settle after the last update
        if lock and end and lock - dt.timedelta(days=1) <= t0 <= end + dt.timedelta(days=2):
            try:
                got = record(t)
            except IOError as e:
                print("tournament", t.get("label"), "not read:", e)
                continue
            if got:
                saved.append(got)
    write(INDEX, {"v": 1, "tournaments": index})
    push("tournament " + "; ".join(saved) if saved else "tournament details")   # commits only when a file changed


if __name__ == "__main__":
    main()
