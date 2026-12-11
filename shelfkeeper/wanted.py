"""The wanted list: books to get, and the search step that looks for them on Prowlarr.

Every source of "get this book" ends up here, in state.json under wanted -> library -> key
(the ASIN, or the folded title when there is none): books added by hand on the Wanted tab
or from Missing books, every missing book when search.want_missing is on, and (watch.py)
new books of watched series and authors, which the search step adds before it searches.

Statuses:
  waiting   not out yet (release date in the future); becomes wanted on that day
  wanted    searched on the search step's schedule, less often each time nothing is found
  grabbed   sent to the download client (grabs in state.json has the download)
  imported  intake filed it, or the library has it now
  skipped   you said not to get it

The search step grabs on its own only with search.auto_grab: true and a release that
scores at least search.min_score. A grab that isn't imported within grab_timeout_days
counts as failed: that release is blocked and the book is searched for again.
"""
import logging
import time

from . import clients, prowlarr
from .intake import DEFAULTS as INTAKE_DEFAULTS, client_config, norm_person, norm_text
from .notify import Notifier

log = logging.getLogger("shelfkeeper.wanted")

STATUSES = ("waiting", "wanted", "grabbed", "imported", "skipped")
BACKOFF_DAYS = (1, 3, 7)            # after the 1st, 2nd, 3rd empty search; weekly after that
STEP_DEFAULTS = {"auto_grab": False, "min_score": 70, "want_missing": False, "max_searches_per_run": 10,
                 "max_grabs_per_run": 5, "grab_timeout_days": 3}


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


def mark_grabbed(state, lib, book, did, rel):
    """A grab (by hand or by the step) for a book on the wanted list."""
    e = entries(state, lib).get(key_for(book))
    if e is not None and e["status"] in ("wanted", "waiting"):
        e.update(status="grabbed", grab_id=did, grabbed_at=time.time(), release=rel["title"], guid=rel["guid"])


def set_status(state, lib, key, action):
    """skip | unskip | remove | search (search again on the next search step)."""
    w = entries(state, lib)
    e = w.get(key)
    if e is None:
        raise KeyError("not on the wanted list")
    if action == "remove":
        del w[key]
    elif action == "skip":
        e["status"] = "skipped"
    elif action in ("unskip", "search"):
        if action == "unskip" or e["status"] in ("wanted", "skipped"):
            e["status"] = "wanted"
        e["next_search"] = 0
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
    grabs = state.data.get("grabs") or {}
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
            log.info("[%s] wanted: '%s' is out today; searching for it", lib, e["title"])
        if e["status"] == "grabbed":
            g = grabs.get(e.get("grab_id") or "") or {}
            if g.get("status") == "imported":
                e.update(status="imported", imported_at=g.get("imported_at") or time.time())
            elif time.time() - (e.get("grabbed_at") or 0) > float(st["grab_timeout_days"]) * 86400:
                log.warning("[%s] wanted: '%s' wasn't imported within %s days of the grab; blocking '%s' and "
                            "searching again", lib, e["title"], st["grab_timeout_days"], e.get("release"))
                if e.get("guid"):
                    e["blocked"] = list(dict.fromkeys((e.get("blocked") or []) + [e["guid"]]))
                e.update(status="wanted", next_search=0, note="last grab never arrived")


def _next(e):
    n = e["searches"]
    days = BACKOFF_DAYS[n - 1] if 0 < n <= len(BACKOFF_DAYS) else 7
    return time.time() + days * 86400


def do_grab(cfg, lib, book, rel, state, notifier=None, how_started=""):
    """Send one release for a book to the library's intake client and remember it. -> (id, how).
    Raises prowlarr.ProwlarrError. The caller saves the state."""
    lc = cfg.libraries[lib]
    ic = {**INTAKE_DEFAULTS, **lc.intake}
    cc = client_config(ic)
    pr = prowlarr.Prowlarr(cfg.settings["prowlarr"])
    try:
        dc = None if cc["type"] == "folder" else clients.make(cc)
    except clients.IntakeError as e:
        raise prowlarr.ProwlarrError(str(e)) from None
    did, how = prowlarr.send(pr, dc, cc["type"], rel, ic["category"], rel["title"])
    state.data.setdefault("grabs", {})[did or f"prowlarr:{rel['guid']}"] = \
        prowlarr.grab_record(lib, book, rel, "prowlarr" if cc["type"] == "folder" else "shelfkeeper")
    mark_grabbed(state, lib, book, did or f"prowlarr:{rel['guid']}", rel)
    log.info("[%s] prowlarr: '%s' -> %s, %s (for '%s'%s%s)", lib, rel["title"], rel["indexer"], how, book["title"],
             f", {book['asin']}" if book.get("asin") else "", f"; {how_started}" if how_started else "")
    n = notifier or Notifier(cfg.settings.get("notifications") or [])
    n.send("grab", [f"⬇️ **{book['title']}**"
                    + (f" ({book['series']} #{book['sequence']})" if book.get("series") and book.get("sequence") else "")
                    + f": `{rel['title']}` from {rel['indexer']}" + (f" ({how_started})" if how_started else "")],
           title=f"shelfkeeper: {lib}: sent to download")
    return did, how


def run_search(cfg, library, books, state, dry, notifier=None):
    """The search step for one library. Returns how many books were searched."""
    lib = library["name"]
    lc = cfg.libraries[lib]
    pc = cfg.settings.get("prowlarr")
    if lc.watch:
        from .watch import run_watch
        run_watch(library, books, lc.watch, lc.missing, state, dry, notifier)
    sync(state, lib, books, lc.search, dry)
    w = entries(state, lib)
    if not pc or not lc.intake:
        if any(e["status"] == "wanted" for e in w.values()):
            log.info("[%s] wanted: %s, so nothing is searched", lib,
                     "settings.prowlarr isn't set" if not pc else "the library has no intake: section")
        return 0
    st = settings(lc.search)
    due = sorted((k for k, e in w.items() if e["status"] == "wanted" and e.get("next_search", 0) <= time.time()),
                 key=lambda k: (w[k].get("next_search", 0), w[k].get("added", 0)))
    if not due:
        log.debug("[%s] wanted: nothing due for a search", lib)
        return 0
    limit = int(st["max_searches_per_run"])
    log.info("[%s] wanted: searching for %d book(s)%s", lib, min(len(due), limit),
             f" ({len(due) - limit} more next time)" if len(due) > limit else "")
    pr = prowlarr.Prowlarr(pc)
    ctype = client_config({**INTAKE_DEFAULTS, **lc.intake})["type"]
    grabbed = searched = 0
    for k in due[:limit]:
        e = w[k]
        book = book_of(e)
        q = prowlarr.query_for(book)
        try:
            found = pr.search(q)
        except prowlarr.ProwlarrError as ex:
            log.warning("[%s] wanted: search for '%s' failed (tried again next time): %s", lib, e["title"], ex)
            break                                         # Prowlarr is down: don't hammer it
        searched += 1
        blocked = set(e.get("blocked") or [])
        ranked = [r for r in prowlarr.rank(found, book, lc.search, ctype, pr.indexer_names) if r["guid"] not in blocked]
        usable = [r for r in ranked if not r["rejected"]]
        e["searches"] += 1
        e["last_search"] = time.time()
        e["results"] = [{k2: r[k2] for k2 in ("guid", "title", "indexer", "protocol", "size", "seeders", "score", "rejected")}
                        for r in ranked[:5]]
        best = usable[0] if usable else None
        if best and st["auto_grab"] and best["score"] >= st["min_score"] and grabbed < int(st["max_grabs_per_run"]):
            if dry:
                log.info("[dry-run] [%s] wanted: would grab '%s' (score %d) for '%s'", lib, best["title"], best["score"],
                         e["title"])
            else:
                try:
                    do_grab(cfg, lib, book, best, state, notifier, "auto grab")
                    grabbed += 1
                    continue
                except prowlarr.ProwlarrError as ex:
                    log.warning("[%s] wanted: grab of '%s' failed: %s", lib, best["title"], ex)
                    e["blocked"] = list(blocked | {best["guid"]})
        e["next_search"] = _next(e)
        log.info("[%s] wanted: '%s': %d release(s), %s", lib, e["title"], len(found),
                 f"best scores {best['score']} ('{best['title']}')" if best else "none usable")
    if not dry:
        state.save()
    return searched


def rows(state_data):
    """Rows for the web UI."""
    out = []
    for lib, w in (state_data.get("wanted") or {}).items():
        for k, e in w.items():
            out.append({"library": lib, "key": k, **e})
    order = {s: i for i, s in enumerate(("wanted", "grabbed", "waiting", "imported", "skipped"))}
    return sorted(out, key=lambda r: (order.get(r["status"], 9), (r.get("series") or r["title"]).lower(),
                                      r.get("sequence") or ""))
