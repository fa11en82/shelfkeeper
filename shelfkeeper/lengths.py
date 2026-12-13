"""Is a book matched to the right Audible edition? Compare the length Audible gives for its ASIN with the length
of the book's files. Used by metadata matching (metadata.match.length_check):

  - a book with an ASIN whose Audible length is within tolerance_minutes (5) of its files is left alone, even
    when you point shelfkeeper at it: its match is right;
  - a book whose Audible length is further off is matched again, to an Audible edition whose length fits;
    if none fits, it is left as it is and the log says so;
  - a book with no ASIN, or one Audible doesn't know in any region, counts as not matched.

Audible's public catalog (no login) gives up to 50 ASINs per request; lengths are kept in state/runtimes.json for
30 days, so a whole library costs about one request per 50 books once a month.
"""
import json
import logging
import os
import time

import requests

from .intake import AUDIBLE_HOSTS, Audible, _overlap, _same_title

log = logging.getLogger("shelfkeeper.lengths")

DEFAULT_REGIONS = ["us", "ca", "uk", "au"]
MAX_AGE = 30 * 86400
BATCH = 50


def length_cfg(mcfg):
    """{tol, regions} from metadata.match.length_check, or None when it's turned off. On by default."""
    lc = (mcfg or {}).get("length_check", True)
    if lc is False or lc is None:
        return None
    lc = lc if isinstance(lc, dict) else {}
    tol = float(lc.get("tolerance_minutes", 5))
    if tol <= 0:
        return None
    regions = lc.get("regions") or DEFAULT_REGIONS
    return {"tol": tol, "regions": [regions] if isinstance(regions, str) else list(regions)}


def check_config(lc, where):
    """Problems with a length_check block (a list of strings)."""
    if lc in (None, True, False):
        return []
    if not isinstance(lc, dict):
        return [f"{where}: true, false or {{tolerance_minutes, regions}}"]
    out = []
    try:
        if float(lc.get("tolerance_minutes", 5)) < 0:
            out.append(f"{where}.tolerance_minutes: 0 or more")
    except (TypeError, ValueError):
        out.append(f"{where}.tolerance_minutes: a number of minutes")
    regions = lc.get("regions") or []
    bad = [r for r in ([regions] if isinstance(regions, str) else regions) if r not in AUDIBLE_HOSTS]
    if bad:
        out.append(f"{where}.regions: unknown {bad} (use {' '.join(AUDIBLE_HOSTS)})")
    return out


def _cache_path(state_dir):
    return os.path.join(state_dir, "runtimes.json") if state_dir else None


def audible_runtimes(asins, regions, state_dir=None, timeout=20):
    """{asin: minutes} for the ASINs Audible knows (0 when it knows the ASIN but gives no length); ASINs that
    no region knows are left out. Cached in state_dir/runtimes.json (its own file, so the web page and a run
    never overwrite each other's state)."""
    path, cache = _cache_path(state_dir), {}
    if path and os.path.exists(path):
        try:
            with open(path) as f:
                cache = json.load(f)
        except (OSError, ValueError):
            cache = {}
    now = time.time()
    out, todo = {}, []
    for a in dict.fromkeys(x for x in asins if x):
        hit = cache.get(a)
        if hit and now - hit[1] < MAX_AGE:
            if hit[0] is not None:
                out[a] = hit[0]
        else:
            todo.append(a)
    for region in regions:
        if not todo:
            break
        base = f"https://{AUDIBLE_HOSTS[region]}/1.0/catalog/products"
        left = []
        for i in range(0, len(todo), BATCH):
            chunk = todo[i:i + BATCH]
            try:
                r = requests.get(base, params={"asins": ",".join(chunk), "response_groups": "product_attrs"},
                                 timeout=timeout)
                prods = (r.json().get("products") or []) if r.status_code == 200 else None
            except (requests.RequestException, ValueError):
                prods = None
            if prods is None:                       # Audible didn't answer: don't decide anything about these
                log.warning("length check: Audible %s didn't answer; %d book(s) not checked", region, len(chunk))
                continue
            got = {p.get("asin"): p for p in prods}
            for a in chunk:
                p = got.get(a) or {}
                # an ASIN a region doesn't sell comes back bare (no title, no length): try the next region
                if p.get("title") or p.get("runtime_length_min"):
                    out[a] = int(p.get("runtime_length_min") or 0)
                    cache[a] = [out[a], now]
                else:
                    left.append(a)
        todo = left
    for a in todo:                                  # no region knows it
        cache[a] = [None, now]
    if path:
        try:
            tmp = path + ".tmp"
            with open(tmp, "w") as f:
                json.dump({k: v for k, v in cache.items() if now - v[1] < MAX_AGE}, f)
            os.replace(tmp, path)
        except OSError as e:
            log.warning("length check: can't save %s: %s", path, e)
    return out


def file_minutes(b):
    return round((b.duration or 0) / 60)


def hm(minutes):
    h, m = divmod(int(round(minutes)), 60)
    return f"{h}h {m:02d}m" if h else f"{m}m"


def verdict(b, runtimes, lc):
    """'ok', 'unknown' (Audible gives no length), 'off' (more than tol minutes apart) or 'unmatched'
    (no ASIN, or no region knows it), with a reason for people."""
    if not b.asin:
        return "unmatched", "no ASIN"
    if b.asin not in runtimes:
        return "unmatched", f"Audible doesn't know its ASIN {b.asin}"
    aud = runtimes[b.asin]
    if not aud or not b.duration:
        return "unknown", "no length to compare"
    off = abs(aud - b.duration / 60)
    if off > lc["tol"]:
        return "off", f"matched to an edition of {hm(aud)}; the files are {hm(file_minutes(b))}"
    return "ok", f"Audible {hm(aud)}, files {hm(file_minutes(b))}"


def best_edition(b, lc, timeout=20):
    """The ASIN of the Audible edition of this book whose length is closest to the files', within tolerance;
    None when there is none."""
    want = b.duration / 60 if b.duration else None
    if not want:
        return None
    best = None
    titles = [b.title] + ([b.title.split(":")[0].strip()] if ":" in b.title else [])
    for region in lc["regions"]:
        aud = Audible(region, timeout)
        for t in titles:
            for p in aud.search(t, b.authors[0] if b.authors else None):
                if not p.get("runtime") or not _same_title(p["title"], t):
                    continue
                if b.authors and not _overlap(p["authors"], b.authors):
                    continue
                off = abs(p["runtime"] - want)
                if off <= lc["tol"] and (best is None or off < best[0]):
                    best = (off, p["asin"], region)
        if best:
            break
    return best[1] if best else None
