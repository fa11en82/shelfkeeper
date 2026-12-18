"""Suggestions: books you might want next, from Audible's public catalog, based on your library and
what you've downloaded lately. Kept in state.json under suggestions -> library.

  because   "Listeners also enjoyed" for your recent downloads and newest books (Audible's similar
            titles), scored by how many of your books point at it, recent downloads counting more,
            plus a bonus for the genres and authors you collect most
  authors   more books by the authors you have the most of
  follow    your series that are still going (a book out in the last few years, or one announced), to
            follow: their future books then go on the wanted list by themselves (watch.run_follow)
  (series)  continuing your series is the missing-books report (series.py), shown with these

Books you have, have on the wanted list, or dismissed are left out; so are other languages, podcasts and
abridged editions. Nothing here touches ABS or a download client: it only reads Audible's catalog.
"""
import collections
import logging
import re
import time

import requests

from . import wanted
from .intake import ROLE_RE, norm_person, norm_text
from .series import SEQ_RE, SITES, pick_series
from .watch import SKIP_TYPES, WatchCatalog, follows

log = logging.getLogger("shelfkeeper.series")      # shown with missing books (same function on the Overview)

REFRESH_S = 20 * 3600          # rebuilt by the missing step at most this often
RECENT_DAYS = 90               # downloads (intake) and books added this recently weigh more
MAX_SEEDS = 24                 # books whose similar titles are asked for
MAX_AUTHORS = 10               # authors in "more from your authors"
PER_AUTHOR = 6
MAX_BECAUSE = 40
NO_DATE = "2100"               # Audible's 2200-01-01: announced, no date yet
MAX_FOLLOW_CHECK = 25          # of your series, looked up on Audible per build (3 requests each)
MAX_SERIES_LOOKUPS = 150      # series looked up on Audible per build for universes (cached for good)
ACTIVE_YEARS = 4               # a series with a book out this recently counts as still going
GROUPS = "product_desc,product_attrs,contributors,series,category_ladders,media"


def _product(p, site):
    series = [s for s in p.get("series") or [] if s.get("title")]
    genres = []
    for lad in p.get("category_ladders") or []:
        for step in lad.get("ladder") or []:
            if step.get("name") and step["name"] not in genres:
                genres.append(step["name"])
    imgs = p.get("product_images") or {}
    return {"asin": p["asin"], "title": p.get("title") or "",
            "authors": [a for a in (ROLE_RE.sub("", a.get("name", "")).strip() for a in p.get("authors") or []) if a],
            "credits": [a.get("name", "") for a in p.get("authors") or [] if a.get("name")],   # with roles ("X - introduction")
            "narrators": [n.get("name") for n in p.get("narrators") or [] if n.get("name")][:2],
            "series": series[0]["title"] if series else "", "sequence": str(series[0].get("sequence") or "") if series else "",
            "release_date": p.get("release_date") or p.get("issue_date") or "",
            "runtime": p.get("runtime_length_min"), "genres": genres[:6],
            "cover": imgs.get("500") or imgs.get("252") or next(iter(imgs.values()), ""),
            "language": (p.get("language") or "").lower(), "format": (p.get("format_type") or "").lower(),
            "kind": p.get("content_delivery_type") or "", "url": f"https://www.{site}/pd/{p['asin']}"}


def _sims(cat, asin, kind, n):
    try:
        d = cat._get(f"/{asin}/sims", similarity_type=kind, num_results=n, response_groups=GROUPS)
    except requests.RequestException as e:
        log.debug("suggestions: similar titles for %s failed: %s", asin, e)
        return []
    return [p for p in d.get("similar_products") or [] if p.get("asin") and p.get("title")]


def _their_book(name, credits):
    """The author wrote it: first author, or one of two, and not only credited for a role (introduction,
    translator...). Anthologies with a story of theirs are left out."""
    plain = [c for c in credits if c == ROLE_RE.sub("", c).strip()]
    k = norm_person(name)
    return bool(plain) and (norm_person(plain[0]) == k or (len(credits) <= 2 and any(norm_person(c) == k for c in plain)))


def profile(books, intake_rows, lib, now=None):
    """What the library is about: top genres and authors, and the seed books (recent downloads first)."""
    now = now or time.time()
    recent = now - RECENT_DAYS * 86400
    genres, authors = collections.Counter(), collections.Counter()
    by_path = {b.rel_path.strip("/"): b for b in books if b.rel_path}
    downloaded = {}                                     # book id -> when intake filed it
    for r in intake_rows:
        if r.get("library") == lib and r.get("status") == "imported" and r.get("dest"):
            b = by_path.get(r["dest"].strip("/"))
            if b:
                downloaded.setdefault(b.id, r.get("at") or 0)
    for b in books:
        w = 3 if downloaded.get(b.id, 0) >= recent else 2 if b.id in downloaded or (b.added_at or 0) / 1000 >= recent else 1
        for g in b.genres:
            genres[g.strip()] += w
        for a in b.authors[:2]:
            authors[a.strip()] += w
    with_asin = [b for b in books if b.asin]
    seeds = sorted((b for b in with_asin if b.id in downloaded), key=lambda b: -downloaded[b.id])[:MAX_SEEDS // 2]
    seen = {b.id for b in seeds}
    for b in sorted(with_asin, key=lambda b: -(b.added_at or 0)):
        if len(seeds) >= MAX_SEEDS:
            break
        if b.id not in seen:
            seeds.append(b); seen.add(b.id)
    return {"genres": genres, "authors": authors, "seeds": seeds,
            "seed_weight": {b.id: (3 if downloaded.get(b.id, 0) >= recent else 2 if b.id in downloaded else 1) for b in seeds}}


def build(state, lib, books, region="us", lang="english", cat=None, now=None):
    """Rebuild the suggestions for one library (about MAX_SEEDS + MAX_AUTHORS catalog requests)."""
    from .intake import history
    now = now or time.time()
    cat = cat or WatchCatalog(region)
    site = SITES.get(region, "audible.com")
    prof = profile(books, history(state.data), lib, now)
    asins, titles = wanted._owned(books)
    top_genres = [g for g, _ in prof["genres"].most_common(12)]
    gw = {norm_text(g): 1 - i / 15 for i, g in enumerate(top_genres)}
    author_rank = {norm_person(a): n for a, n in prof["authors"].most_common(50)}

    def usable(p):
        return not (p["kind"] in SKIP_TYPES or p["format"] == "abridged" or (lang and p["language"] and p["language"] != lang)
                    or wanted.have(p, asins, titles))

    # listeners also enjoyed
    cand, why, seen_title = {}, collections.defaultdict(list), {}
    for b in prof["seeds"]:
        w = prof["seed_weight"][b.id]
        for raw in _sims(cat, b.asin, "RawSimilarities", 20):
            p = _product(raw, site)
            if not usable(p):
                continue
            k = (norm_text(p["title"]), norm_person(p["authors"][0]) if p["authors"] else "")
            a = seen_title.setdefault(k, p["asin"])     # one edition per title and author
            if a not in cand:
                cand[a] = {**p, "score": 0.0}
            cand[a]["score"] += w
            if b.title not in why[a]:
                why[a].append(b.title)
    for a, p in cand.items():
        g = sum(gw.get(norm_text(x), 0) for x in p["genres"])
        p["score"] = round(p["score"] + min(g, 2.5) + (1.5 if any(norm_person(x) in author_rank for x in p["authors"]) else 0), 2)
        p["because"] = why[a][:3]
        p["match_genres"] = [x for x in p["genres"] if norm_text(x) in gw][:3]
    because = sorted(cand.values(), key=lambda p: (-p["score"], p["title"].lower()))[:MAX_BECAUSE]

    # more from your authors: one of their books -> Audible's "by the same author"
    first_book = {}
    for b in books:
        for x in b.authors[:1]:
            if b.asin:
                first_book.setdefault(norm_person(x), b)
    authors_out = []
    for name, n in prof["authors"].most_common(MAX_AUTHORS * 2):
        if len(authors_out) >= MAX_AUTHORS:
            break
        b = first_book.get(norm_person(name))
        if not b:
            continue
        found = []
        for raw in _sims(cat, b.asin, "ByTheSameAuthor", 30):
            p = _product(raw, site)
            if usable(p) and _their_book(name, p["credits"]) \
                    and norm_text(p["title"]) not in {norm_text(f["title"]) for f in found}:
                found.append(p)
        if found:
            found.sort(key=lambda p: p["release_date"] or "", reverse=True)
            authors_out.append({"author": name, "owned": n, "books": found[:PER_AUTHOR]})

    follow_out, series_ids = _follow_candidates(state, lib, books, prof, cat, lang, now)
    universes, series_aud = _universes(state, lib, books, cat)

    data = {"built": now, "region": region, "genres": top_genres[:8],
            "authors_top": [a for a, _ in prof["authors"].most_common(8)],
            "seeds": len(prof["seeds"]), "because": because, "authors": authors_out, "follow": follow_out,
            "series_ids": series_ids, "universes": universes, "series_aud": series_aud}
    state.data.setdefault("suggestions", {})[lib] = {**data, "dismissed": (state.data.get("suggestions", {}).get(lib) or {}).get("dismissed", [])}
    log.info("[%s] suggestions: %d similar books from %d of your books, %d of your authors with more books",
             lib, len(because), len(prof["seeds"]), len(authors_out))
    return data


def _follow_candidates(state, lib, books, prof, cat, lang, now):
    """Your series that are still going and that you don't follow yet, newest news first."""
    old = (state.data.get("suggestions", {}).get(lib) or {})
    ids = dict(old.get("series_ids") or {})                 # series name -> Audible series ASIN ("" = not found)
    followed = set(follows(state.data, lib))
    dismissed = set(old.get("dismissed") or [])
    recent = now - RECENT_DAYS * 86400
    score, owned, sample = collections.Counter(), collections.Counter(), {}
    for b in books:
        w = 3 if (b.added_at or 0) / 1000 >= recent else 1
        for s in b.series:
            if s.name:
                score[s.name] += w
                owned[s.name] += 1
                if b.asin:
                    sample.setdefault(s.name, b)
    today = time.strftime("%Y-%m-%d", time.localtime(now))
    active_from = time.strftime("%Y-%m-%d", time.localtime(now - ACTIVE_YEARS * 365 * 86400))
    out, looked = [], 0
    for name, _ in score.most_common():
        if looked >= MAX_FOLLOW_CHECK:
            break
        b = sample.get(name)
        if not b or ids.get(name) == "":
            continue
        try:
            sa = ids.get(name)
            if not sa:
                pick = pick_series(cat.book_series(b.asin), name)
                sa = ids[name] = (pick or {}).get("asin", "")
            if not sa or sa in followed or sa in dismissed or any(r["asin"] == sa for r in out):
                continue
            looked += 1
            kids = [k for k in cat.series_books(sa) if SEQ_RE.match(k["sequence"])]
            kids.sort(key=lambda k: float(k["sequence"]))
            last = [k for k in kids if float(k["sequence"]) >= float(kids[-1]["sequence"]) - 3] if kids else []
            info = cat.products([k["asin"] for k in last[-12:]]) if last else {}
        except requests.RequestException as e:
            log.debug("suggestions: series '%s' failed: %s", name, e)
            continue
        first = {}                                         # sequence -> its first edition (re-releases don't count)
        for k in last:
            p = info.get(k["asin"])
            if p and p["release_date"] and not (lang and p["language"] not in ("", lang)):
                if k["sequence"] not in first or p["release_date"] < first[k["sequence"]][0]:
                    first[k["sequence"]] = (p["release_date"], k, p)
        dated = list(first.values())
        kids = list({k["sequence"]: k for k in kids}.values())
        if not dated:
            continue
        latest = max((d for d in dated if d[0] <= today), default=None, key=lambda d: d[0])
        coming = min((d for d in dated if d[0] > today), default=None, key=lambda d: d[0])
        if not coming and not (latest and latest[0] >= active_from):
            continue                                       # finished, or quiet for years
        pack = lambda d: {"title": d[2]["title"], "sequence": d[1]["sequence"], "release_date": d[0],
                          "no_date": d[0] >= NO_DATE} if d else None
        out.append({"series": name, "asin": sa, "owned": owned[name], "books": len(kids),
                    "authors": (b.authors or [])[:2], "latest": pack(latest), "next": pack(coming)})
    coming = sorted((r for r in out if r["next"]), key=lambda r: r["next"]["release_date"])
    rest = sorted((r for r in out if not r["next"]), key=lambda r: r["latest"]["release_date"], reverse=True)
    return coming + rest, ids


def _bare(name):
    return norm_text(re.sub(r"\s*[\[(][^\])]*[\])]", "", name or ""))


def _universes(state, lib, books, cat):
    """Series universes: an Audible series (or a series in your library) that takes in two or more of your
    series, like The Cosmere for Mistborn and The Stormlight Archive. -> (suggestions, cache)"""
    from .collections import part_of, universe_rules
    old = state.data.get("suggestions", {}).get(lib) or {}
    aud = dict(old.get("series_aud") or {})                 # library series -> Audible series of one of its books
    count, sample = collections.Counter(), {}
    for b in books:
        for x in b.series:
            if x.name:
                count[x.name] += 1
                if b.asin:
                    sample.setdefault(x.name, b)
    looked = 0
    for name, _ in count.most_common():
        if looked >= MAX_SERIES_LOOKUPS:
            break
        if name in aud or name not in sample:
            continue
        try:
            aud[name] = [{"asin": x["asin"], "title": x.get("title") or ""} for x in cat.book_series(sample[name].asin)]
            looked += 1
        except requests.RequestException as e:
            log.debug("suggestions: series of '%s' failed: %s", name, e)
            break
    groups = {}                                             # universe key -> {title, asin, members: set}
    for name, found in aud.items():
        if name not in count:
            continue
        mine = pick_series(found, name)
        for x in found:
            if mine and x["asin"] == mine["asin"] or not x["title"]:
                continue
            g = groups.setdefault(x["asin"], {"title": x["title"], "asin": x["asin"], "members": set()})
            g["members"].add(name)
    by_title = {norm_text(g["title"]): g for g in groups.values()}
    for b in books:                                         # and from your own metadata: a book in two series
        names = [x.name for x in b.series if x.name]
        if len(names) < 2:
            continue
        for n in names:
            g = by_title.get(norm_text(n))
            if g is None:
                g = by_title[norm_text(n)] = groups.setdefault("name:" + norm_text(n), {"title": n, "asin": "", "members": set()})
            g["members"].update(o for o in names if o != n)
    made = universe_rules(state.data, lib)
    made_keys = {norm_text(k) for k in made} | {u.get("asin") for u in made.values() if u.get("asin")}
    made_keys |= {norm_text(k) for k in ((state.data.get("lists") or {}).get(lib) or {})}   # your own collections
    dismissed = set(old.get("dismissed") or [])
    for g in groups.values():                               # "Pern [chronological order]" is Pern
        g["members"] = {m for m in g["members"] if _bare(m) != _bare(g["title"])}
    size = {_bare(g["title"]): len(g["members"]) for g in groups.values()}
    out = []
    for key, g in groups.items():
        if any(size.get(_bare(m), 0) > len(g["members"]) for m in g["members"]):
            continue                                        # a part of a bigger universe ("Discworld: For Kids")
        members = sorted(g["members"])
        title = g["title"]
        if norm_text(title) in made_keys or g["asin"] in made_keys or key in dismissed:
            continue
        if len(members) < 2:
            continue
        if any(part_of(title, {"series": members}, k, u) for k, u in made.items()):
            continue                                        # already in a collection you made ("Realms of ...")
        n = sum(1 for b in books if any(x.name in members or norm_text(x.name or "") == norm_text(title) for x in b.series))
        out.append({"key": key, "title": title, "asin": g["asin"], "series": members,
                    "counts": {m: count[m] for m in members}, "books": n})
    # universes you made take in series found later (a new Cosmere series, say); kept by the collections step
    for name, u in made.items():
        g = groups.get(u.get("asin") or "") or by_title.get(norm_text(name))
        new = sorted(m for m in (g["members"] if g else ()) if m not in (u.get("series") or []) and norm_text(m) != norm_text(name))
        if new:
            u["series"] = sorted(set(u.get("series") or []) | set(new))
            log.info("[%s] collection '%s' now also takes in %s", lib, name, ", ".join(new))
    out.sort(key=lambda u: (-len(u["series"]), -u["books"], u["title"].lower()))
    return out[:40], aud


def stale(state, lib, now=None):
    s = (state.data.get("suggestions") or {}).get(lib) or {}
    return (now or time.time()) - (s.get("built") or 0) > REFRESH_S


def dismiss(state, lib, asin):
    s = state.data.setdefault("suggestions", {}).setdefault(lib, {})
    d = s.setdefault("dismissed", [])
    if asin not in d:
        d.append(asin)


def view(state_data, missing_rows):
    """What the Suggestions page shows: per library, without books listed or dismissed since the build."""
    out = {}
    w_all = state_data.get("wanted") or {}
    for lib, s in (state_data.get("suggestions") or {}).items():
        w = w_all.get(lib) or {}
        listed = set(w) | {norm_text(e.get("title") or "") for e in w.values()}
        gone = set(s.get("dismissed") or [])
        keep = lambda p: p["asin"] not in gone and p["asin"] not in listed and norm_text(p["title"]) not in listed
        out[lib] = {k: s.get(k) for k in ("built", "genres", "authors_top", "seeds")}
        out[lib]["because"] = [p for p in s.get("because") or [] if keep(p)]
        out[lib]["authors"] = [{**a, "books": [p for p in a["books"] if keep(p)]} for a in s.get("authors") or []]
        out[lib]["authors"] = [a for a in out[lib]["authors"] if a["books"]]
        fol = set(follows(state_data, lib))
        out[lib]["follow"] = [r for r in s.get("follow") or [] if r["asin"] not in fol and r["asin"] not in gone]
        from .collections import universe_rules
        made = universe_rules(state_data, lib)
        made_keys = {norm_text(k) for k in made} | {u.get("asin") for u in made.values() if u.get("asin")}
        out[lib]["universes"] = [u for u in s.get("universes") or [] if u["key"] not in gone
                                 and norm_text(u["title"]) not in made_keys and (not u["asin"] or u["asin"] not in made_keys)]
        out[lib]["universes_made"] = [{"name": k, **v} for k, v in sorted(made.items())]
        out[lib]["dismissed"] = len(gone)
    series = []
    for r in missing_rows:
        w = w_all.get(r["library"]) or {}
        left = [m for m in r["missing"] if wanted.key_for(m) not in w]
        if left:
            series.append({**r, "missing": left})
    return {"libraries": out, "series": series}
