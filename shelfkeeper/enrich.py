"""Enrich: fill in what Audible doesn't have (ISBN, original publication year, series) from other sources.

Runs after matching, on the same books (the ones you point it at, or every book with scope: library).
It only fills empty fields; the original year goes into a tag unless you ask for the year itself.

Sources, used within their own rules:
  hardcover    https://hardcover.app - needs your own API token (Settings > Hardcover API). Free plan:
               60 requests a minute, 5,000 a day. Public book data only.
  openlibrary  https://openlibrary.org - no key, but its guidelines ask for a User-Agent with a contact
               email (contact_email), at most 1 request a second, and no bulk downloading: so it is only
               used for books you point at, never with scope: library.
Google Books isn't offered: its terms forbid keeping permanent copies of what the API returns.
"""
import logging
import re
import time

import requests

from . import __version__
from .api import ABSError
from .intake import _overlap, norm_text, split_authors
from .items import Book, matches, _as_list

log = logging.getLogger("shelfkeeper.enrich")

FIELDS = ("isbn", "original_year", "series")
SOURCES = ("hardcover", "openlibrary")
UA = f"shelfkeeper/{__version__} (self-hosted Audiobookshelf helper; https://github.com/fa11en82/shelfkeeper)"


def _short_titles(title):
    """'The End of All Things: Old Man's War, Book 6 (Unabridged)' -> [full, 'The End of All Things']"""
    out = [title]
    t = re.sub(r"\s*[\[(][^\])]*[\])]\s*", " ", title).strip()       # (Unabridged), [Dramatized Adaptation]
    t2 = re.split(r"\s*:\s*|\s+-\s+", t)[0].strip()
    for x in (t, t2):
        if x and x not in out:
            out.append(x)
    return out


def _title_ok(hit_title, book_title):
    """Is this search result the same book? Full title (with or without bracketed notes) close enough, or the
    result is just the book's main title ('Aftermath' for 'Aftermath: Star Wars'), or it shares the part before
    the colon AND its own subtitle is in the book's title. 'Star Wars: Die letzte Prophezeiung' is not
    'Star Wars: New Jedi Order: ... Rebirth' just because both start with 'Star Wars'."""
    from difflib import SequenceMatcher
    h = norm_text(hit_title)
    if not h:
        return False
    full = _short_titles(book_title)
    for t in full[:2]:
        n = norm_text(t)
        if n and (h == n or SequenceMatcher(None, h, n).ratio() >= 0.9):
            return True
    plain = re.sub(r"\s*[\[(][^\])]*[\])]\s*", " ", book_title).strip()    # without (Unabridged) etc.
    main = norm_text(re.split(r"\s*:\s*|\s+-\s+", plain)[0])
    if h == main:
        return True
    parts = re.split(r"\s*:\s*|\s+-\s+", hit_title, maxsplit=1)
    if len(parts) == 2 and norm_text(parts[0]) == main:
        rest = norm_text(parts[1])
        return bool(rest) and rest in norm_text(plain)
    return False


def _foreign_only(isbns):
    """True when a result lists ISBN-13s and none of them is from an English-language group: a translation."""
    clean = [re.sub(r"[^0-9Xx]", "", str(i)) for i in isbns or []]
    thirteen = [i for i in clean if len(i) == 13 and i[:3] in ("978", "979")]
    return bool(thirteen) and not any(i[:4] in ("9780", "9781", "9798") for i in thirteen)


def _isbn13(isbns, english=True):
    """An ISBN-13 from the list: for English books one from an English-language group (978-0, 978-1,
    979-8) first, as sources list every translation's ISBNs too. Else the first ISBN-13, then ISBN-10."""
    clean = [re.sub(r"[^0-9Xx]", "", str(i)) for i in isbns or []]
    thirteen = [i for i in clean if len(i) == 13 and i[:3] in ("978", "979")]
    if english:
        en = [i for i in thirteen if i[:4] in ("9780", "9781", "9798")]
        if en:
            return en[0]
        # an English book never gets a translation's ISBN (2026-12-13: a German one was picked)
        return next((i.upper() for i in clean if len(i) == 10 and i[0] in "01"), None)
    return (thirteen[0] if thirteen else None) or next((i.upper() for i in clean if len(i) == 10), None)


def _pos(p):
    """6.0 -> '6', 1.5 -> '1.5', None -> None"""
    if p in (None, ""):
        return None
    try:
        f = float(p)
        return str(int(f)) if f.is_integer() else str(f)
    except (TypeError, ValueError):
        return str(p)


def _year(v):
    m = re.search(r"\d{4}", str(v or ""))
    return int(m.group()) if m else None


class Source:
    name = ""
    min_gap = 1.0                       # seconds between requests

    def __init__(self, timeout=30):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = UA
        self.timeout = timeout
        self.last = 0.0
        self.dead = None                # reason it stopped working this run

    def _wait(self):
        d = self.min_gap - (time.time() - self.last)
        if d > 0:
            time.sleep(d)
        self.last = time.time()

    def lookup(self, book):
        """-> {"isbn", "year", "series": (name, position)} for this book, or None if not found."""
        if self.dead:
            return None
        try:
            author = book.authors[0] if book.authors else ""
            for title in _short_titles(book.title):
                # title + author first; then the title alone, as popular books drown in summaries
                # and study guides when the author's name is in the query
                for a in ([author, ""] if author else [""]):
                    english = (book.language or "English").lower() in ("english", "en", "eng")
                    ok = [h for h in self._search(title, a)
                          if _title_ok(h["title"], book.title)
                          and (not book.authors or _overlap(h["authors"], book.authors))
                          and not (english and _foreign_only(h["isbns"]))]
                    if ok:
                        # the book itself before a retelling that lists the author further down
                        # (Wishbone's 'The Legend of Sleepy Hollow' credits Washington Irving third)
                        lead = [h for h in ok if book.authors and h["authors"]
                                and _overlap(h["authors"][:1], book.authors[:1])]
                        return (lead or ok)[0]
        except requests.HTTPError as e:
            code = e.response.status_code if e.response is not None else 0
            if code in (401, 403, 429):
                self.dead = f"HTTP {code}" + (" (rate limit reached)" if code == 429 else " (token refused?)")
                log.warning("enrich: %s stopped for this run: %s", self.name, self.dead)
            else:
                log.warning("enrich: %s lookup of '%s' failed: HTTP %s", self.name, book.title, code)
        except (requests.RequestException, ValueError) as e:
            self.dead = str(e)[:120]
            log.warning("enrich: %s stopped for this run: %s", self.name, self.dead)
        return None


class Hardcover(Source):
    name = "hardcover"
    min_gap = 1.1                       # free plan: 60 a minute
    URL = "https://api.hardcover.app/v1/graphql"
    QUERY = """query Find($q: String!) {
  search(query: $q, query_type: "Book", per_page: 10) { results }
}"""

    def __init__(self, token, timeout=30):
        super().__init__(timeout)
        token = str(token).strip()
        self.s.headers["authorization"] = token if token.lower().startswith("bearer ") else f"Bearer {token}"

    def _search(self, title, author):
        self._wait()
        r = self.s.post(self.URL, json={"query": self.QUERY, "variables": {"q": f"{title} {author}".strip()}},
                        timeout=self.timeout)
        r.raise_for_status()
        d = r.json()
        if d.get("errors"):
            raise ValueError(f"Hardcover: {d['errors'][0].get('message', d['errors'][0])}")
        res = ((d.get("data") or {}).get("search") or {}).get("results") or {}
        out = []
        for h in res.get("hits") or []:
            doc = h.get("document") or {}
            series = None
            fs = doc.get("featured_series")
            if isinstance(fs, dict):
                name = (fs.get("series") or {}).get("name") if isinstance(fs.get("series"), dict) else fs.get("name")
                if name:
                    series = (name, fs.get("position") or doc.get("featured_series_position"))
            elif doc.get("series_names"):
                series = (doc["series_names"][0], doc.get("featured_series_position"))
            out.append({"title": doc.get("title") or "", "authors": doc.get("author_names") or [],
                        "isbns": doc.get("isbns") or [], "year": _year(doc.get("release_year")),
                        "series": series, "source": self.name})
        return out


class OpenLibrary(Source):
    name = "openlibrary"
    min_gap = 1.0                       # their guideline: 1 a second (3 when identified; we stay at 1)
    URL = "https://openlibrary.org/search.json"

    def __init__(self, contact_email, timeout=30):
        super().__init__(timeout)
        self.s.headers["User-Agent"] = f"{UA[:-1]}; {contact_email})"

    def _search(self, title, author):
        self._wait()
        r = self.s.get(self.URL, params={"title": title, "author": author, "limit": 5,
                                         "fields": "title,author_name,first_publish_year,isbn"},
                       timeout=self.timeout)
        r.raise_for_status()
        return [{"title": d.get("title") or "", "authors": d.get("author_name") or [],
                 "isbns": d.get("isbn") or [], "year": _year(d.get("first_publish_year")),
                 "series": None, "source": self.name} for d in r.json().get("docs") or []]


def make_sources(ecfg, chosen):
    out = []
    for name in _as_list(ecfg.get("sources", ["hardcover"])):
        if name == "hardcover":
            if ecfg.get("hardcover_token"):
                out.append(Hardcover(ecfg["hardcover_token"]))
            else:
                log.warning("enrich: hardcover needs hardcover_token (hardcover.app > Settings > Hardcover API)")
        elif name == "openlibrary":
            if not ecfg.get("contact_email"):
                log.warning("enrich: openlibrary needs contact_email (Open Library asks apps to identify themselves)")
            elif not chosen:
                log.info("enrich: openlibrary is used only for books you point at (its rules: no bulk lookups)")
            else:
                out.append(OpenLibrary(ecfg["contact_email"]))
    return out


def _wanted(b, fields, ecfg):
    want = []
    # an ISBN only for books with no ASIN: a book Audible knows is already identified (isbn_with_asin: true
    # looks one up for those too)
    if "isbn" in fields and not b.isbn and (not b.asin or ecfg.get("isbn_with_asin", False)):
        want.append("isbn")
    if "series" in fields and not b.series:
        want.append("series")
    if "original_year" in fields:
        prefix = str(ecfg.get("original_year_tag", "First published {year}")).split("{year}")[0]
        if ecfg.get("original_year", "tag") == "year" or not any(t.startswith(prefix) for t in b.tags):
            want.append("original_year")
    return want


def _year_tag(ecfg, year):
    return str(ecfg.get("original_year_tag", "First published {year}")).format(year=year)


def run_enrich(api, books, ecfg, state, dry, chosen=False):
    """Fill empty ISBN / series and add the original year. Returns how many books were changed."""
    if not ecfg or not ecfg.get("enabled", True):
        return 0
    fields = [f for f in _as_list(ecfg.get("fields", list(FIELDS)))]
    retry = float(ecfg.get("retry_days", 30)) * 86400
    now = time.time()
    tried = state.data.setdefault("enrich", {})
    todo = []
    for b in books:
        if not _wanted(b, fields, ecfg):
            continue
        if not chosen:
            if not matches(b, ecfg.get("filter")):
                continue
            if b.id in tried and now - tried[b.id]["at"] < retry:
                continue
        todo.append(b)
    sources = make_sources(ecfg, chosen)
    if not todo or not sources:
        log.info("enrich: %d books to look up%s", len(todo), "" if sources else " but no source is set up")
        return 0
    limit = int(ecfg.get("max_per_run", 100))
    log.info("enrich: %d books to look up via %s%s", len(todo), ", ".join(s.name for s in sources),
             f" (doing {limit} this run)" if len(todo) > limit else "")
    changed = 0
    for b in todo[:limit]:
        want = _wanted(b, fields, ecfg)
        if "series" in want:            # the list view can hide series; check the full item
            try:
                full = Book.from_api(api.get_item(b.id))
                if full.series:
                    want.remove("series")
            except ABSError:
                pass
        found = {}
        for src in sources:
            if not want or all(k in found for k in want):
                break
            hit = src.lookup(b)
            if not hit:
                continue
            isbn = _isbn13(hit.get("isbns"), english=(b.language or "English").lower() in ("english", "en", "eng"))
            if "isbn" in want and "isbn" not in found and isbn:
                found["isbn"] = (isbn, src.name)
            if "series" in want and "series" not in found and hit["series"] and \
                    norm_text(hit["series"][0]) != norm_text(_short_titles(b.title)[-1]):
                # a "series" named after the book itself ('David Copperfield #1') is just how a site
                # groups its editions
                found["series"] = (hit["series"], src.name)
            y = hit["year"]
            if "original_year" in want and "original_year" not in found and y and 1400 <= y <= time.gmtime().tm_year \
                    and (not b.year or y <= b.year):
                found["original_year"] = (y, src.name)
        meta, tags = {}, None
        if "isbn" in found:
            meta["isbn"] = found["isbn"][0]
        if "series" in found:
            (name, pos), _ = found["series"]
            meta["series"] = [{"name": name, "sequence": _pos(pos)}]
        if "original_year" in found:
            y = found["original_year"][0]
            if ecfg.get("original_year", "tag") == "year":
                if b.year and y < b.year:
                    meta["publishedYear"] = str(y)
            elif not b.year or y < b.year:      # same year as the audiobook: nothing new to say
                tags = b.tags + [_year_tag(ecfg, y)]
        if not dry:
            tried[b.id] = {"at": now, "found": sorted(found), "title": b.title}
        if not meta and tags is None:
            log.info("enrich: nothing found for '%s' (%s)", b.title, ", ".join(want))
            continue
        what = [f"{k} {v[0] if k != 'series' else '%s #%s' % (v[0][0], _pos(v[0][1]))} ({v[1]})" for k, v in found.items()
                if k in meta or (k == "original_year" and (tags is not None or "publishedYear" in meta))]
        try:
            api.update_media(b.id, b.title, meta or None, tags)
            log.info("enrich: %s'%s': %s", "[dry-run] " if dry else "", b.title, "; ".join(what))
            changed += 1
        except ABSError as e:
            log.error("enrich '%s': %s", b.title, e)
    log.info("enrich: %d books %s", changed, "would change" if dry else "changed")
    return changed
