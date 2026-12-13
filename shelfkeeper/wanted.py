"""The wanted list: books you want, kept in state.json under wanted -> library -> key
(the ASIN, or the folded title when there is none). Books come from the Wanted tab, from
Want on Missing books, from every missing book when search.want_missing is on, and (watch.py)
from new books of watched series and authors.

Statuses:
  waiting   not out yet (release date in the future); becomes wanted on that day
  wanted    you want it; get it however you like, and it's marked imported once it's in the library
  imported  the library has it now
  skipped   you said not to get it

shelfkeeper doesn't search for or download wanted books: Prowlarr support was removed in 1.7.0
(see the CHANGELOG). The "search" step only keeps this list up to date.
"""
import logging
import time

from .intake import norm_person, norm_text, split_authors

log = logging.getLogger("shelfkeeper.wanted")

STATUSES = ("waiting", "wanted", "imported", "skipped")
STEP_DEFAULTS = {"want_missing": False}
SEARCH_KEYS = {"want_missing"}
# Prowlarr search settings, removed in 1.7.0: a config that still has them is refused with this note.
REMOVED_SEARCH_KEYS = {"prefer_formats", "prefer_protocol", "min_seeders", "reject_words", "min_size_mb",
                       "auto_grab", "min_score", "max_searches_per_run", "max_grabs_per_run", "grab_timeout_days"}
REMOVED_NOTE = ("Prowlarr search and grabbing were removed in shelfkeeper 1.7.0, so that shelfkeeper never "
                "reaches indexers or trackers whose rules don't allow AI-written tools (see the CHANGELOG)")


def check_search(sc, where, config_error):
    """libraries.<name>.search: only want_missing is left."""
    if sc is None:
        return
    if not isinstance(sc, dict):
        raise config_error(f"{where}: expected a mapping")
    old = set(sc) & REMOVED_SEARCH_KEYS
    if old:
        raise config_error(f"{where}: {', '.join(sorted(old))}: {REMOVED_NOTE}. Delete these settings.")
    extra = set(sc) - SEARCH_KEYS
    if extra:
        raise config_error(f"{where}: unknown key(s) {sorted(extra)}; allowed: {sorted(SEARCH_KEYS)}")
    if "want_missing" in sc and not isinstance(sc["want_missing"], bool):
        raise config_error(f"{where}.want_missing must be true or false")


def book_authors(book):
    a = book.get("authors") or []
    return a if isinstance(a, list) else split_authors(str(a))


def settings(sc):
    return {**STEP_DEFAULTS, **(sc or {})}


def key_for(book):
    return book.get("asin") or "title:" + norm_text(book.get("title") or "")


def entries(state, lib):
    return state.data.setdefault("wanted", {}).setdefault(lib, {})


def add(state, lib, book, source, status=None):
    """Put a book on the wanted list (no change when it's already there). -> (key, entry, new?)"""
    w = entries(state, lib)
    k = key_for(book)
    if k in w:
        return k, w[k], False
    today = time.strftime("%Y-%m-%d")
    rd = book.get("release_date") or ""
    w[k] = {"asin": book.get("asin") or "", "title": book.get("title") or "",
            "authors": list(book.get("authors") or []), "series": book.get("series") or "",
            "sequence": str(book.get("sequence") or ""), "release_date": rd, "source": source,
            "status": status or ("waiting" if rd and rd > today else "wanted"),
            "added": time.time(), "searches": 0, "next_search": 0, "blocked": [], "results": []}
    return k, w[k], True


def book_of(e):
    return {k: e.get(k) for k in ("asin", "title", "authors", "series", "sequence")}


def set_status(state, lib, key, action):
    """skip | unskip | remove."""
    w = entries(state, lib)
    e = w.get(key)
    if e is None:
        raise KeyError("not on the wanted list")
    if action == "remove":
        del w[key]
    elif action == "skip":
        e["status"] = "skipped"
    elif action == "unskip":
        e["status"] = "wanted"
    else:
        raise ValueError(f"unknown action '{action}'")


def _owned(books):
    asins = {b.asin for b in books if b.asin}
    titles = {}                                  # folded title -> folded authors
    for b in books:
        titles.setdefault(norm_text(b.title), set()).update(norm_person(a) for a in b.authors)
    return asins, titles


def have(e, asins, titles):
    """The library has this book: same ASIN, or same title by the same author."""
    if e.get("asin") and e["asin"] in asins:
        return True
    by = titles.get(norm_text(e.get("title") or ""))
    return by is not None and (not e.get("authors") or bool(by & {norm_person(a) for a in e["authors"]}))


def sync(state, lib, books, sc, dry):
    """Statuses that follow from the library, the calendar and intake. -> lines for the log."""
    w = entries(state, lib)
    st = settings(sc)
    asins, titles = _owned(books)
    today = time.strftime("%Y-%m-%d")
    if st["want_missing"]:
        for series, v in ((state.data.get("missing") or {}).get(lib) or {}).items():
            for m in v.get("missing") or []:
                k, e, new = add(state, lib, {**m, "series": series}, "missing")
                if new:
                    log.info("[%s] wanted: added '%s' (%s #%s) from missing books", lib, m["title"], series, m["sequence"])
    for k, e in w.items():
        if e["status"] in ("imported", "skipped"):
            continue
        if have(e, asins, titles):
            e.update(status="imported", imported_at=time.time())
            log.info("[%s] wanted: '%s' is in the library now", lib, e["title"])
            continue
        if e["status"] == "waiting" and (not e.get("release_date") or e["release_date"] <= today):
            e["status"] = "wanted"
            e["next_search"] = 0
            log.info("[%s] wanted: '%s' is out today", lib, e["title"])
        if e["status"] == "grabbed":                   # sent by Prowlarr before 1.7.0
            e["status"] = "wanted"


def run_search(cfg, library, books, state, dry, notifier=None):
    """The search step for one library: add watched series' and authors' new books (and, with
    want_missing, missing books) to the wanted list and mark what's arrived. Nothing is searched for
    or downloaded."""
    lib = library["name"]
    lc = cfg.libraries[lib]
    if lc.watch:
        from .watch import run_watch
        run_watch(library, books, lc.watch, lc.missing, state, dry, notifier)
    sync(state, lib, books, lc.search, dry)
    if not dry:
        state.save()
    return 0


def rows(state_data):
    """Rows for the web UI."""
    out = []
    for lib, w in (state_data.get("wanted") or {}).items():
        for k, e in w.items():
            out.append({"library": lib, "key": k, **e})
    order = {s: i for i, s in enumerate(("wanted", "waiting", "imported", "skipped"))}
    return sorted(out, key=lambda r: (order.get(r["status"], 9), (r.get("series") or r["title"]).lower(),
                                      r.get("sequence") or ""))
