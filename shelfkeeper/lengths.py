"""Is a book matched to the right Audible edition? Compare the length Audible gives for its ASIN with the length
of the book's files. Used by metadata matching (metadata.match.length_check):

  - a book with an ASIN whose Audible length is within tolerance_minutes (5) of its files is left alone, even
    when you point shelfkeeper at it: its match is right;
  - a book whose Audible length is further off is never changed on its own: the Audible edition whose length
    fits is saved as a suggestion (state/match-suggestions.json), to apply or dismiss on the Dashboard, one by
    one or in bulk. If none fits, it is left as it is and the log says so;
  - a book with no ASIN, or one Audible doesn't know in any region, counts as not matched.

Audible's public catalog (no login) gives up to 50 ASINs per request; lengths are kept in state/runtimes.json for
30 days, so a whole library costs about one request per 50 books once a month.
"""
import json
import logging
import os
import time

import requests

from .intake import AUDIBLE_HOSTS, Audible, _overlap, _same_title, same_short_title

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


LANGS = {"en": "english", "eng": "english", "de": "german", "ger": "german", "deu": "german", "fr": "french",
         "fre": "french", "fra": "french", "es": "spanish", "spa": "spanish", "it": "italian", "ita": "italian",
         "ja": "japanese", "jpn": "japanese"}


def _lang(s):
    s = (s or "english").strip().lower()
    return LANGS.get(s, s)


def best_edition(b, lc, timeout=20):
    """The Audible edition of this book whose length is closest to the files', within tolerance, as
    {asin, title, authors, narrators, runtime, region}; None when there is none."""
    want = b.duration / 60 if b.duration else None
    if not want:
        return None
    # the same language as the book (English when ABS has none): Audible's UK store also sells German,
    # Italian and Spanish editions of English books (2026-12-13: Sharpe's Siege, Fourth Wing, Carrie)
    lang = _lang(b.language)
    best = None
    titles = [b.title] + ([b.title.split(":")[0].strip()] if ":" in b.title else [])
    for region in lc["regions"]:
        aud = Audible(region, timeout)
        for t in titles:
            for p in aud.search(t, b.authors[0] if b.authors else None):
                if not p.get("runtime") or not (_same_title(p["title"], b.title) or same_short_title(p["title"], b.title)):
                    continue
                if b.authors and not _overlap(p["authors"], b.authors):
                    continue
                if p.get("language") and _lang(p["language"]) != lang:
                    continue
                off = abs(p["runtime"] - want)
                if p.get("asin") and p["asin"] != b.asin and off <= lc["tol"] and (best is None or off < best[0]):
                    best = (off, dict(p, region=region))
        if best:
            break
    return best[1] if best else None


# --------------------------------------------------------- suggestions --
PROVIDER = {"us": "audible", "uk": "audible.uk", "ca": "audible.ca", "au": "audible.au"}


def _sugg_path(state_dir):
    return os.path.join(state_dir, "match-suggestions.json")


def load_suggestions(state_dir):
    """{book id: suggestion}. Its own file: suggestions are kept even on a dry run (finding one changes
    nothing in Audiobookshelf)."""
    try:
        with open(_sugg_path(state_dir)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_suggestions(state_dir, data):
    path = _sugg_path(state_dir)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)


def suggestion(b, library, runtimes, edition):
    aud = runtimes.get(b.asin) or 0
    return {"library": library, "path": b.rel_path, "title": b.title, "author": ", ".join(b.authors),
            "narrators": ", ".join(b.narrators), "asin": b.asin, "minutes": aud, "file_minutes": file_minutes(b),
            "new_asin": edition["asin"], "new_title": edition.get("title") or "",
            "new_authors": ", ".join(edition.get("authors") or []),
            "new_narrators": ", ".join(edition.get("narrators") or []),
            "new_minutes": edition.get("runtime") or 0, "region": edition.get("region") or "us", "at": time.time()}


def apply_suggestions(api, state_dir, ids, dry, override_cover=False):
    """Match each book to its suggested edition (details replaced: the old ones belong to another edition).
    Returns (applied, failed). Applied suggestions leave the list; failed ones stay."""
    sugg = load_suggestions(state_dir)
    applied = failed = 0
    for i in ids:
        s = sugg.get(i)
        if not s:
            continue
        try:
            r = api.match_item(i, s["title"], PROVIDER.get(s.get("region"), "audible"), title=s["title"],
                               author=(s.get("author") or "").split(", ")[0] or None, asin=s["new_asin"],
                               override_cover=override_cover, override_details=True)
        except Exception as e:  # noqa: BLE001 - one book failing mustn't stop the rest
            log.warning("suggestion for '%s' not applied: %s", s["title"], e)
            failed += 1
            continue
        if r.get("dry_run"):
            log.info("[dry-run] would match '%s' to Audible %s (%s, %s)", s["title"], s["new_asin"],
                     s["new_title"], hm(s["new_minutes"]))
            continue
        if r.get("libraryItem") is not None:
            log.info("'%s' matched to Audible %s (%s, %s; was %s, %s)", s["title"], s["new_asin"], s["new_title"],
                     hm(s["new_minutes"]), s["asin"], hm(s["minutes"]))
            sugg.pop(i, None)
            applied += 1
        else:
            log.warning("suggestion for '%s' not applied: %s", s["title"], r.get("warning") or "no match")
            failed += 1
    if not dry:
        save_suggestions(state_dir, sugg)
    return applied, failed


def dismiss_suggestions(state_dir, ids):
    """Take suggestions off the list for good: the book's match is kept and not suggested again (until you
    point shelfkeeper at the book)."""
    sugg = load_suggestions(state_dir)
    n = 0
    for i in ids:
        if i in sugg:
            sugg[i] = {"dismissed": True, "title": sugg[i].get("title"), "at": time.time()}
            n += 1
    save_suggestions(state_dir, sugg)
    return n
