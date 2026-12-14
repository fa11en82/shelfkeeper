"""Find a book for the wanted list: search Audible's public catalog by title, author or series.

Nothing is downloaded. The Wanted page shows the results with what the library already has and what is
already on the list, and Want adds a result to the wanted list (wanted.add).

  title   Audible's title search, best match first
  author  the author's books, newest first (Audible mixes every language in; up to 500 are read)
  series  the series whose name matches (up to 3), every book of each in series order

Region and language come from the library's watch: or missing: section (audible_region, language);
the defaults are us and english. Podcasts, abridged editions (when the unabridged one is there too) and
other languages are left out. The library's books are fetched from Audiobookshelf once and kept for
CACHE_SECONDS, so searching again is quick.
"""
import re
import time

from . import wanted
from .intake import ROLE_RE, norm_person, norm_text
from .series import SITES, _series_key
from .watch import SKIP_TYPES, WatchCatalog

KINDS = ("title", "author", "series")
GROUPS = "product_desc,product_attrs,contributors,series"
CACHE_SECONDS = 600
MAX_SERIES = 3
_books_cache = {}                      # library name -> (time, asins, titles)


def library_settings(lc):
    """(region, language) for a library config."""
    srcs = [lc.watch or {}, lc.missing if isinstance(lc.missing, dict) else {}]
    region = next((s["audible_region"] for s in srcs if s.get("audible_region")), "us")
    lang = next((str(s["language"]).lower() for s in srcs if s.get("language")), "english")
    return region, lang


def owned(lib_name, load_books, now=None):
    """(asins, titles) of the library, cached; load_books() -> [Book]."""
    now = now or time.time()
    hit = _books_cache.get(lib_name)
    if hit and now - hit[0] < CACHE_SECONDS:
        return hit[1], hit[2]
    asins, titles = wanted._owned(load_books())
    _books_cache[lib_name] = (now, asins, titles)
    return asins, titles


def forget(lib_name=None):
    if lib_name:
        _books_cache.pop(lib_name, None)
    else:
        _books_cache.clear()


def _product(p, site):
    series = [{"title": s.get("title") or "", "sequence": str(s.get("sequence") or ""), "asin": s.get("asin") or ""}
              for s in p.get("series") or []]
    return {"asin": p["asin"], "title": p["title"],
            "authors": [a for a in (ROLE_RE.sub("", a.get("name", "")).strip() for a in p.get("authors") or []) if a],
            "narrators": [n.get("name") for n in p.get("narrators") or [] if n.get("name")],
            "release_date": p.get("release_date") or p.get("issue_date") or "",
            "runtime": p.get("runtime_length_min"),
            "language": (p.get("language") or "").lower(),
            "format": (p.get("format_type") or "").lower(),
            "kind": p.get("content_delivery_type") or "",
            "series_all": series,
            "series": series[0]["title"] if series else "",
            "series_asin": series[0]["asin"] if series else "",
            "series_list": [{"title": s["title"], "asin": s["asin"], "sequence": s["sequence"]} for s in series if s["asin"]],
            "sequence": series[0]["sequence"] if series else "",
            "url": f"https://www.{site}/pd/{p['asin']}"}


def _clean(products, lang):
    """Drop podcasts and other languages; one edition per title and first author (unabridged first)."""
    out, seen = [], {}
    for p in products:
        if p["kind"] in SKIP_TYPES or (lang and p["language"] and p["language"] != lang):
            continue
        k = (norm_text(p["title"]), norm_person(p["authors"][0]) if p["authors"] else "")
        if k in seen:
            i = seen[k]
            if out[i]["format"] == "abridged" and p["format"] != "abridged":
                out[i] = p
            continue
        seen[k] = len(out)
        out.append(p)
    return out


def _seq_key(s):
    m = re.match(r"(\d+(?:\.\d+)?)", s or "")
    return (0, float(m.group(1)), s) if m else (1, 0.0, s or "")


def _series_rows(cat, site, sasin, stitle, lang):
    """Every book of one Audible series, in series order."""
    kids = cat.series_books(sasin)
    seqs = {k["asin"]: k["sequence"] for k in kids}
    asins = list(seqs)
    prods = []
    for i in range(0, len(asins), 50):
        chunk = asins[i:i + 50]
        dd = cat._get(asins=",".join(chunk), num_results=len(chunk), response_groups=GROUPS)
        prods += [p for p in dd.get("products") or [] if p.get("asin") and p.get("title")]
    rows = []
    for p in prods:
        r = _product(p, site)
        r["series"], r["sequence"], r["series_asin"] = stitle, seqs.get(p["asin"], ""), sasin
        rows.append(r)
    rows = _clean(rows, lang)
    rows.sort(key=lambda r: _seq_key(r["sequence"]))
    return rows


def search(kind, q, region="us", lang="english", cat=None, series_asin=""):
    """-> (results, note). Results are dicts (see _product); note explains an empty or partial answer.
    kind "series" with series_asin: that one series (Want series on a search result), q is its name."""
    q = (q or "").strip()
    if kind not in KINDS:
        raise ValueError(f"search by one of {', '.join(KINDS)}")
    if kind == "series" and series_asin:
        if not re.fullmatch(r"[A-Z0-9]{10}", series_asin):
            raise ValueError("not an Audible series id")
        cat = cat or WatchCatalog(region)
        rows = _series_rows(cat, SITES.get(region, "audible.com"), series_asin, q, lang)
        return rows, "" if rows else "Audible lists no books in this series"
    if len(q) < 2:
        raise ValueError("type at least 2 characters")
    cat = cat or WatchCatalog(region)
    site = SITES.get(region, "audible.com")
    if kind == "title":
        d = cat._get(title=q, num_results=50, products_sort_by="Relevance", response_groups=GROUPS)
        return _clean([_product(p, site) for p in d.get("products") or [] if p.get("asin") and p.get("title")], lang), ""
    if kind == "author":
        raw = []
        for page in range(10):
            d = cat._get(author=q, num_results=50, page=page, products_sort_by="-ReleaseDate", response_groups=GROUPS)
            ps = d.get("products") or []
            raw += [p for p in ps if p.get("asin") and p.get("title")]
            if len(ps) < 50:
                break
        res = [_product(p, site) for p in raw]
        key = norm_person(q)                 # Audible's author search also finds narrators and co-authors' books
        mine = [r for r in res if any(key in norm_person(a) or norm_person(a) in key for a in r["authors"])]
        return _clean(mine or res, lang), "" if mine or not res else "no author by exactly that name; showing everything Audible found"
    # series: find the series in a keyword search, then list each one's books in order
    d = cat._get(keywords=q, num_results=50, products_sort_by="Relevance", response_groups=GROUPS)
    loose = _series_key(q)
    found = {}
    for p in d.get("products") or []:
        for s in p.get("series") or []:
            sk = _series_key(s.get("title") or "")
            if s.get("asin") and sk and (sk == loose or f" {loose} " in f" {sk} " or f" {sk} " in f" {loose} "):
                found.setdefault(s["asin"], [s["title"], 0, sk == loose])[1] += 1
    if not found:
        return [], "no series by that name on Audible; try a title or author search"
    picks = sorted(found.items(), key=lambda kv: (not kv[1][2], -kv[1][1]))[:MAX_SERIES]
    out = []
    for sasin, (stitle, _, _) in picks:
        out += _series_rows(cat, site, sasin, stitle, lang)
    out = _clean(out, lang)               # a book in two matching series (e.g. a dramatized set) once only
    more = len(found) - len(picks)
    return out, f"{more} more series matched; type more of the name to narrow it" if more > 0 else ""


def mark(results, state, lib, asins, titles):
    """Add in_library / on_list / upcoming to each result (in place) and return them."""
    w = wanted.entries(state, lib)
    listed_titles = {norm_text(e.get("title") or "") for e in w.values()}
    today = time.strftime("%Y-%m-%d")
    for r in results:
        r["in_library"] = wanted.have(r, asins, titles)
        r["on_list"] = wanted.key_for(r) in w or norm_text(r["title"]) in listed_titles
        r["upcoming"] = bool(r["release_date"] and r["release_date"] > today)
        r.pop("series_all", None)
        r.pop("kind", None)
    return results
