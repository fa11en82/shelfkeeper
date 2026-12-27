"""Watched series and authors: their new books go on the wanted list.

libraries.<name>.watch:
  series:  Audible series ASINs or links, or names of series the library has a book of
           (with an ASIN). Every numbered book of the series you don't have goes on the
           wanted list, including ones not out yet (they wait for their release date).
  authors: names. The first check only notes the author's books (unless min_release_year
           is set: then books from that year on are wanted too); books that turn up after
           that, and books not out yet, go on the wanted list.

Uses Audible's public catalog (the region of missing:, or watch.audible_region), and checks
each series and author again every refresh_days. What was seen is kept in state.json under
watch -> library.
"""
import logging
import re
import time

import requests

from . import wanted
from .intake import AUDIBLE_HOSTS, ROLE_RE, norm_person, norm_text
from .items import ConfigError
from .series import SEQ_RE, Catalog, _seq_num, _series_key, pick_series

log = logging.getLogger("shelfkeeper.watch")

KEYS = {"series", "authors", "min_release_year", "audible_region", "language", "refresh_days", "include_unreleased"}
ASIN_RE = re.compile(r"\b(B0[0-9A-Z]{8}|\d{9}[\dX])\b")
SKIP_TYPES = {"PodcastParent", "PodcastEpisode", "PodcastSeason", "Periodical", "Newspaper / Magazine"}


def check_config(wc, where):
    if not isinstance(wc, dict):
        raise ConfigError(f"{where}: expected series: [...] and/or authors: [...]")
    extra = set(wc) - KEYS
    if extra:
        raise ConfigError(f"{where}: unknown key(s) {sorted(extra)}; allowed: {sorted(KEYS)}")
    for k in ("series", "authors"):
        if not isinstance(wc.get(k, []), list):
            raise ConfigError(f"{where}.{k}: expected a list")
    if wc.get("audible_region", "us") not in AUDIBLE_HOSTS:
        raise ConfigError(f"{where}.audible_region must be one of {sorted(AUDIBLE_HOSTS)}")
    y = wc.get("min_release_year")
    if y is not None and (not isinstance(y, int) or not 1900 < y < 2100):
        raise ConfigError(f"{where}.min_release_year must be a year, like 2020")


class WatchCatalog(Catalog):
    def author_books(self, name, pages=4):
        """[{asin, title, authors, release_date, language, series: [{title, sequence}], kind}] newest first."""
        out = []
        for page in range(pages):
            d = self._get(author=name, num_results=50, page=page, products_sort_by="-ReleaseDate",
                          response_groups="product_desc,product_attrs,contributors,series")
            ps = d.get("products") or []
            out += [_product(p) for p in ps if p.get("asin") and p.get("title")]
            if len(ps) < 50:
                break
        return out

    def series_title(self, series_asin):
        p = self._get(f"/{series_asin}", response_groups="product_desc").get("product") or {}
        return p.get("title") or ""


def _product(p):
    return {"asin": p["asin"], "title": p["title"],
            "authors": [ROLE_RE.sub("", a.get("name", "")).strip() for a in p.get("authors") or []],
            "release_date": p.get("release_date") or p.get("issue_date") or "",
            "language": (p.get("language") or "").lower(),
            "series": [{"title": s.get("title") or "", "sequence": str(s.get("sequence") or "")} for s in p.get("series") or []],
            "kind": p.get("content_delivery_type") or "", "format": (p.get("format_type") or "").lower()}


def _series_asin(entry, books, cat):
    """An Audible series ASIN from an ASIN, a link, or the name of a series in the library."""
    m = ASIN_RE.search(str(entry))
    if m:
        return m.group(1)
    key = norm_text(str(entry))
    for b in books:
        if b.asin and any(norm_text(s.name or "") == key for s in b.series):
            pick = pick_series(cat.book_series(b.asin), str(entry))
            if pick:
                return pick["asin"]
    return None


def run_watch(library, books, wc, missing_cfg, state, dry, notifier=None):
    """Add new books of watched series and authors to the wanted list. Returns how many were added."""
    lib = library["name"]
    region = wc.get("audible_region") or (missing_cfg.get("audible_region") if isinstance(missing_cfg, dict) else None)
    cat = WatchCatalog(region or "us")
    mem = state.data.setdefault("watch", {}).setdefault(lib, {"series": {}, "authors": {}})
    refresh = float(wc.get("refresh_days", 3)) * 86400
    lang = (wc.get("language") or "").lower()
    unreleased = wc.get("include_unreleased", True)
    today = time.strftime("%Y-%m-%d")
    min_year = wc.get("min_release_year")
    asins, titles = wanted._owned(books)
    added, lines = 0, []

    def want(book, source):
        nonlocal added
        if wanted.have(book, asins, titles):
            return
        upcoming = bool(book.get("release_date")) and book["release_date"] > today
        if upcoming and not unreleased:
            return
        if dry:
            if wanted.key_for(book) not in wanted.entries(state, lib):
                log.info("[dry-run] [%s] watch: would want '%s' (%s)", lib, book["title"], source)
            return
        k, e, new = wanted.add(state, lib, book, source)
        if new:
            added += 1
            log.info("[%s] watch: wanted '%s'%s (%s)", lib, book["title"],
                     f", out {book['release_date']}" if upcoming else "", source)
            lines.append(f"📚 **{book['title']}**" + (f" ({book['series']} #{book['sequence']})" if book.get("series") else "")
                         + f", {source}" + (f", out {book['release_date']}" if upcoming else ""))

    for entry in wc.get("series") or []:
        name = str(entry)
        m = mem["series"].get(name) or {}
        if time.time() - m.get("checked", 0) < refresh:
            continue
        try:
            sa = m.get("asin") or _series_asin(entry, books, cat)
            if not sa:
                log.warning("[%s] watch: can't find the series '%s' on Audible: give its ASIN or Audible link", lib, name)
                continue
            title = m.get("title") or cat.series_title(sa) or name
            kids = [k for k in cat.series_books(sa) if SEQ_RE.match(k["sequence"])]
            info = cat.products([k["asin"] for k in kids]) if kids else {}
        except (requests.RequestException, ValueError) as e:
            log.warning("[%s] watch: Audible lookup for series '%s' failed (tried again next time): %s", lib, name, e)
            continue
        seen_seq = set()
        for k in sorted(kids, key=lambda k: float(k["sequence"])):
            p = info.get(k["asin"])
            if not p or (lang and p["language"] and p["language"] != lang) or k["sequence"] in seen_seq:
                continue
            seen_seq.add(k["sequence"])
            want({"asin": k["asin"], "title": p["title"], "authors": p["authors"], "series": title,
                  "sequence": k["sequence"], "release_date": p["release_date"]}, f"series: {title}")
        if not dry:
            mem["series"][name] = {"asin": sa, "title": title, "checked": time.time()}

    for name in wc.get("authors") or []:
        name = str(name)
        m = mem["authors"].get(name) or {}
        if time.time() - m.get("checked", 0) < refresh:
            continue
        try:
            found = cat.author_books(name)
        except (requests.RequestException, ValueError) as e:
            log.warning("[%s] watch: Audible lookup for author '%s' failed (tried again next time): %s", lib, name, e)
            continue
        who = norm_person(name)
        found = [p for p in found if who in {norm_person(a) for a in p["authors"]} and p["kind"] not in SKIP_TYPES
                 and p["format"] != "abridged" and (not lang or not p["language"] or p["language"] == lang)]
        first = "seen" not in m
        seen = set(m.get("seen") or [])
        for p in found:
            if p["asin"] in seen:
                continue
            year = int(p["release_date"][:4]) if re.match(r"\d{4}", p["release_date"]) else None
            upcoming = bool(p["release_date"]) and p["release_date"] > today
            if first and not upcoming and not (min_year and year and year >= min_year):
                continue                                   # the back catalog, noted on the first check
            s = p["series"][0] if p["series"] else {}
            want({"asin": p["asin"], "title": p["title"], "authors": p["authors"], "series": s.get("title", ""),
                  "sequence": s.get("sequence", ""), "release_date": p["release_date"]}, f"author: {name}")
        if not dry:
            mem["authors"][name] = {"seen": sorted(seen | {p["asin"] for p in found}), "checked": time.time()}
        if first:
            log.info("[%s] watch: noted %d book(s) by %s; new ones go on the wanted list", lib, len(found), name)
    if lines and notifier is not None:
        notifier.send("missing", lines, title=f"shelfkeeper: {lib}: new books you watch")
    return added


# --------------------------------------------------------------- followed series (web UI)
# Series followed from the web UI (Want series, the Suggestions page): only their *future* books go on
# the wanted list: released on or after the day you followed the series, or not out yet. Kept in
# state.json under follow -> library -> series ASIN: {title, since, source, checked}.

FOLLOW_REFRESH_S = 3 * 86400
FOLLOW_MAX_PER_RUN = 400        # series looked up per run, longest unchecked first
FOLLOW_PAUSE_S = 0.5            # between catalog calls: Audible answers 503 for a while when asked too fast
FOLLOW_GIVE_UP = 3              # failed series in a row: leave the rest for the next run


def follows(state_data, lib):
    return (state_data.get("follow") or {}).get(lib) or {}


def follow(state, lib, asin, title, source="web", unnumbered=None):
    """Follow a series. unnumbered: also want its books without a number, on unless turned off
    for the series (None = leave as it is)."""
    if not ASIN_RE.fullmatch(str(asin or "")):
        raise ValueError("not an Audible series id")
    f = state.data.setdefault("follow", {}).setdefault(lib, {})
    if asin not in f:
        f[asin] = {"title": str(title or asin), "since": time.strftime("%Y-%m-%d"), "source": source, "added": time.time()}
    if unnumbered is not None and bool(unnumbered) != f[asin].get("unnumbered", True):
        f[asin]["unnumbered"] = bool(unnumbered)
        f[asin].pop("checked", None)                         # looked up again on the next run
    return f[asin]


def unfollow(state, lib, asin):
    (state.data.get("follow") or {}).get(lib, {}).pop(asin, None)


def follow_rows(state_data):
    rows = [{"library": lib, "asin": a, **v} for lib, f in (state_data.get("follow") or {}).items() for a, v in f.items()]
    return sorted(rows, key=lambda r: r["title"].lower())


BRACKETS_RE = re.compile(r"\s*[\[(][^\])]*[\])]")


def _short_titles(title, series=()):
    """A title without its (edition) and subtitle: 'Dark Journey: Star Wars Legends (The New Jedi Order)' ->
    'dark journey'. The part before the colon is left out when it's only the name of the series."""
    t = BRACKETS_RE.sub("", title or "").strip()
    out = {norm_text(t)}
    if ":" in t:
        head, tail = (x.strip() for x in t.split(":", 1))
        names = {_series_key(x) for x in series}
        if _series_key(head) in names or any(n.startswith(_series_key(head) + " ") for n in names):
            out |= {norm_text(tail), norm_text(tail.rsplit(":", 1)[-1])}    # 'Dune: Hunters of Dune', 'Star Wars: The New Jedi Order: Traitor'
        else:
            out.add(norm_text(head))
    return out - {""}


def _whole_title(title, series=()):
    """The title without its (edition), and without a subtitle that's only the series: 'Outbound Flight: Star Wars Legends'."""
    t = BRACKETS_RE.sub("", title or "").strip()
    head, _, tail = t.rpartition(":")
    if head and _series_key(tail) in {_series_key(x) for x in series}:
        t = head
    return norm_text(t)


def _owned_editions(books):
    """({whole title: folded authors}, {any short title: folded authors}) of the library."""
    whole, short = {}, {}
    for b in books:
        by = {norm_person(a) for a in b.authors}
        whole.setdefault(_whole_title(b.title, [s.name for s in b.series]), set()).update(by)
        for t in _short_titles(b.title, [s.name for s in b.series]):
            short.setdefault(t, set()).update(by)
    return whole, short


def _other_edition(p, series, editions):
    """The library has this book by the same author under a longer or shorter title. One of the two titles must
    match whole: 'Four: The Transfer' isn't 'Four: The Loot'."""
    whole, short = editions
    by = {norm_person(a) for a in p["authors"]}
    if short.get(_whole_title(p["title"], [series]), set()) & by:
        return True
    return any(whole.get(t, set()) & by for t in _short_titles(p["title"], [series]))


def _owned_numbers(books, kids, title):
    """{number: the titles you have for it} of a followed series: the library's series with the same name, or with other names when the
    books they share have the same numbers. '1-3' counts as 1, 2 and 3."""
    num = {k["asin"]: _seq_num(k["sequence"]) for k in kids if SEQ_RE.match(k["sequence"])}
    groups = {}
    for b in books:
        for s in b.series:
            if s.name:
                groups.setdefault(s.name, []).append((b.asin, str(s.sequence or "").strip(), b.title))
    have = {}
    for name, members in groups.items():
        shared = [(num[a], _seq_num(q)) for a, q, _ in members if a in num and SEQ_RE.match(q)]
        if _series_key(name) != _series_key(title) and not (shared and all(x == y for x, y in shared)):
            continue
        for _, q, t in members:
            m = re.fullmatch(r"(\d+)\s*[-–]\s*(\d+)", q)
            if m and 0 <= int(m[2]) - int(m[1]) < 60:
                for x in range(int(m[1]), int(m[2]) + 1):
                    have.setdefault(_seq_num(str(x)), []).append(t)
            elif SEQ_RE.match(q):
                have.setdefault(_seq_num(q), []).append(t)
    return have


def _same_number(p, seq, numbers):
    """You have this number of the series. A dated book must share a word of its title too: a new book sometimes gets
    a number the library uses for another one."""
    mine = numbers.get(_seq_num(seq)) if seq else None
    if not mine or p["release_date"] >= "2100":
        return bool(mine)
    words = lambda t: {w for w in norm_text(BRACKETS_RE.sub("", t)).split() if len(w) > 3}
    return any(words(p["title"]) & words(t) for t in mine)


def run_follow(library, books, state, dry, region="us", lang="english", notifier=None, now=None):
    """Put the new books of followed series on the wanted list. Returns how many were added."""
    lib = library["name"]
    now = now or time.time()
    today = time.strftime("%Y-%m-%d", time.localtime(now))
    cat = WatchCatalog(region)
    asins, titles = wanted._owned(books)
    editions = _owned_editions(books)
    added, lines = 0, []
    due = sorted(((sa, f) for sa, f in follows(state.data, lib).items() if now - f.get("checked", 0) >= FOLLOW_REFRESH_S),
                 key=lambda x: x[1].get("checked", 0))
    if len(due) > FOLLOW_MAX_PER_RUN:
        log.info("[%s] follow: checking %d series (%d more next run)", lib, FOLLOW_MAX_PER_RUN, len(due) - FOLLOW_MAX_PER_RUN)
    failed = 0
    for n, (sa, f) in enumerate(due[:FOLLOW_MAX_PER_RUN]):
        if n:
            time.sleep(FOLLOW_PAUSE_S)
        try:
            kids = [k for k in cat.series_books(sa)
                    if SEQ_RE.match(k["sequence"]) or (f.get("unnumbered", True) and not k["sequence"].strip())]
            time.sleep(FOLLOW_PAUSE_S if kids else 0)
            info = cat.products([k["asin"] for k in kids]) if kids else {}
        except (requests.RequestException, ValueError) as e:
            log.warning("[%s] follow: Audible lookup for series '%s' failed (tried again next time): %s", lib, f["title"], e)
            failed += 1
            if failed >= FOLLOW_GIVE_UP:
                log.warning("[%s] follow: Audible isn't answering; the other series are checked next run", lib)
                break
            continue
        failed = 0
        seen_seq = set()
        numbers = _owned_numbers(books, kids, f["title"])
        for k in sorted(kids, key=lambda k: float(k["sequence"] or "inf")):
            p = info.get(k["asin"])
            if not p or (lang and p["language"] and p["language"] != lang) or (k["sequence"] or norm_text(p["title"])) in seen_seq:
                continue
            seen_seq.add(k["sequence"] or norm_text(p["title"]))
            rd = p["release_date"] or ""
            if not rd or rd < f["since"]:
                continue                                     # out before you followed it: not a new release
            if not k["sequence"] and rd >= "2100":
                continue                                     # Audible's undated placeholder, often an old book: wait for a date
            book = {"asin": k["asin"], "title": p["title"], "authors": p["authors"], "series": f["title"],
                    "sequence": k["sequence"], "release_date": rd}
            where = f"{f['title']} #{k['sequence']}" if k["sequence"] else f["title"]
            if wanted.have(book, asins, titles) or _same_number(p, k["sequence"], numbers):
                continue
            if _other_edition(p, f["title"], editions):
                continue                                     # another edition of a book you have
            if dry:
                if wanted.key_for(book) not in wanted.entries(state, lib):
                    log.info("[dry-run] [%s] follow: would want '%s' (%s, out %s)", lib, p["title"], where, rd)
                continue
            _, _, new = wanted.add(state, lib, book, f"follow: {f['title']}")
            if new:
                added += 1
                log.info("[%s] follow: wanted '%s' (%s)%s", lib, p["title"], where,
                         f", out {rd}" if rd > today else "")
                lines.append(f"📚 **{p['title']}** ({where})"
                             + (", announced, no date yet" if rd >= "2100" else f", out {rd}" if rd > today else ""))
        if not dry:
            f["checked"] = now
    if lines and notifier is not None:
        notifier.send("missing", lines, title=f"shelfkeeper: {lib}: new in series you follow")
    return added
