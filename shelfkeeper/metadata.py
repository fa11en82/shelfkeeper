"""Metadata: match books with ABS's own providers, then clean fields up with rules.

By default (metadata.scope: selected) only the books you point it at are touched: --book PATH, the
Dashboard's Fix metadata box, or "books" in POST /api/run. scope: library checks every book.

Everything is written through the Audiobookshelf API (ABS then rewrites its own
metadata.json), so a later library scan won't undo the changes.
"""
import logging
import re
import time

from .api import ABSError
from .artwork import make_square, sha
from .items import Book, matches, _as_list
from .lengths import (audible_runtimes, best_edition, hm, length_cfg, load_suggestions, save_suggestions,
                      suggestion, verdict)

log = logging.getLogger("shelfkeeper.metadata")

MISSING_CHECKS = {
    "asin": lambda b: not b.asin,
    "isbn": lambda b: not b.isbn,
    "description": lambda b: not b.description,
    "narrator": lambda b: not b.narrators,
    "author": lambda b: not b.authors,
    "genres": lambda b: not b.genres,
    "series": lambda b: not b.series,
    "year": lambda b: not b.year,
    "publisher": lambda b: not b.publisher,
    "cover": lambda b: not b.cover_path,
}


# ------------------------------------------------------------- matching --
def run_matching(api, books, mcfg, state, dry, chosen=False, library=""):
    """Quick-match books that are missing data. Returns how many were updated.
    chosen=True: these are books you pointed at - match them even if nothing is missing or they were
    matched before (override_details / override_cover still decide what may be replaced)."""
    if not mcfg or not mcfg.get("enabled", True):
        return 0
    providers = _as_list(mcfg.get("providers", ["audible"]))
    missing = _as_list(mcfg.get("when_missing", ["asin"]))
    retry = float(mcfg.get("retry_unmatched_days", 30)) * 86400
    now = time.time()

    lc = length_cfg(mcfg)
    cand = books if chosen else [b for b in books if matches(b, mcfg.get("filter"))]
    runtimes = audible_runtimes([b.asin for b in cand if b.asin], lc["regions"],
                                getattr(state, "dir", None)) if lc else {}
    verdicts = {b.id: verdict(b, runtimes, lc) for b in cand} if lc else {}

    sdir = getattr(state, "dir", None)
    sugg = load_suggestions(sdir) if (lc and sdir) else {}
    suggested = 0

    todo = []
    for b in cand:
        v, why = verdicts.get(b.id, (None, ""))
        if v != "off" and b.id in sugg:
            sugg.pop(b.id)                          # fixed in the meantime (by hand, or applied elsewhere)
        if v == "off" and not chosen and b.id in sugg:
            continue                                # already suggested, or dismissed
        if chosen:
            # a book you point at is matched again only when its match is wrong or missing (length_check)
            if v == "ok":
                log.info("match: '%s' kept: its match is right (%s)", b.title, why)
                continue
            if v == "unknown":
                log.info("match: '%s' kept: Audible gives no length for its ASIN to check it against", b.title)
                continue
            todo.append(b)
            continue
        wrong = v == "off" or (v == "unmatched" and "asin" in missing)
        if not wrong and not (missing and any(MISSING_CHECKS[m](b) for m in missing)):
            continue
        st = state.matches.get(b.id)
        if st and st["result"] == "matched" and not mcfg.get("rematch") and v != "off":
            continue  # already matched once; don't loop on fields the provider lacks
        if st and st["result"] in ("unmatched", "kept") and now - st["at"] < retry:
            continue  # tried lately (no match, or no Audible edition of the right length)
        todo.append(b)

    limit = int(mcfg.get("max_per_run", 100))
    log.info("match: %d books need matching%s", len(todo),
             f" (doing {limit} this run)" if len(todo) > limit else "")
    updated = unmatched = 0
    square = mcfg.get("square_covers", "pad")
    for b in todo[:limit]:
        result, used = "unmatched", None
        before = None
        if square and not dry and b.cover_path:
            try:
                before = sha(api.get_cover_raw(b.id))
            except ABSError:
                before = "unknown"
        v, why = verdicts.get(b.id, (None, ""))
        asin, details = b.asin or None, bool(mcfg.get("override_details", False))
        if lc and v in ("off", "unmatched"):
            # the Audible edition whose length fits the files, so ABS doesn't take the first search hit
            # (or the same wrong ASIN again)
            fit = best_edition(b, lc)
            if fit and v == "off":
                # a book that has a match is never re-matched on its own: suggest it, you decide (Dashboard)
                sugg[b.id] = suggestion(b, library, runtimes, fit)
                suggested += 1
                log.info("match: '%s': %s; suggested: Audible %s '%s' (%s, narrated by %s) - apply it on the "
                         "Dashboard", b.title, why, fit["asin"], fit["title"], hm(fit.get("runtime") or 0),
                         ", ".join(fit.get("narrators") or []) or "?")
                continue
            if fit:
                log.info("match: '%s': %s -> Audible edition %s fits", b.title, why, fit["asin"])
                asin = fit["asin"]
            elif v == "off":
                log.info("match: '%s' left as is: %s, and no Audible edition is within %s of the files",
                         b.title, why, hm(lc["tol"]))
                if not dry:
                    state.matches[b.id] = {"result": "kept", "at": now, "provider": None, "title": b.title,
                                           "author": ", ".join(b.authors), "why": why}
                continue
            else:
                asin = None                         # an unknown ASIN is no help: let ABS search
        ask = providers
        if lc and v == "unmatched" and not asin and b.duration:
            # no edition is as long as the files: ABS's own search would take the first hit, whatever its length
            ask = [p for p in providers if not p.startswith("audible")]
            log.info("match: '%s': no Audible edition is within %s of the files (%s), so it gets no ASIN",
                     b.title, hm(lc["tol"]), hm(b.duration / 60))
        for prov in ask:
            try:
                r = api.match_item(
                    b.id, b.title, prov,
                    title=b.title,
                    author=b.authors[0] if b.authors else None,
                    asin=asin if prov == "audible" else (b.asin or None),
                    isbn=b.isbn or None,
                    override_cover=bool(mcfg.get("override_cover", False)),
                    override_details=details,
                )
            except ABSError as e:
                log.warning("match '%s' via %s failed: %s", b.title, prov, e)
                continue
            if r.get("dry_run"):
                result = None
                break
            if r.get("libraryItem") is not None:
                result, used = "matched", prov
                if r.get("updated"):
                    updated += 1
                    log.info("matched '%s' via %s", b.title, prov)
                    if square and before != "unknown":
                        _square_new_cover(api, b, before, square)
                break
        if result == "unmatched":
            unmatched += 1
            log.info("no match for '%s' (tried %s)", b.title, ", ".join(providers if ask else ["Audible's editions by length"]))
        if result and not dry:
            state.matches[b.id] = {"result": result, "at": now, "provider": used,
                                   "title": b.title, "author": ", ".join(b.authors)}
    if lc and sdir:
        save_suggestions(sdir, sugg)
    log.info("match: %d updated, %d unmatched%s", updated, unmatched,
             f", {suggested} new suggestion(s) on the Dashboard" if suggested else "")
    return updated


def _square_new_cover(api, b, before, mode):
    """The match brought a new cover: make it square (Audible's are; book covers from other providers aren't)."""
    try:
        data = api.get_cover_raw(b.id)
    except ABSError as e:
        log.warning("square cover '%s': %s", b.title, e)
        return
    if not data or sha(data) == before:
        return                                      # no cover, or the match kept the old one
    sq = make_square(data, mode)
    if sq:
        try:
            api.upload_cover(b.id, sq[0], "cover" + sq[1], b.title)
            log.info("made the new cover of '%s' square (%s)", b.title, mode)
        except ABSError as e:
            log.warning("square cover '%s': %s", b.title, e)


# -------------------------------------------------------------- cleanup --
def normalize_initials(name):
    """'J R R Tolkien' / 'J. R. R. Tolkien' / 'J.R.R.Tolkien' -> 'J.R.R. Tolkien'."""
    name = re.sub(r"(?<=[A-Z]\.)(?=[A-Z][a-z])", " ", name.strip())  # 'J.R.R.Tolkien'
    out, buf = [], ""
    for tok in name.split():
        if re.fullmatch(r"(?:[A-Z]\.?)+", tok) and (len(tok) == 1 or "." in tok):
            buf += "".join(c + "." for c in tok if c != ".")
            continue
        if buf:
            out.append(buf)
            buf = ""
        out.append(tok)
    if buf:
        out.append(buf)
    return " ".join(out)


def _smart_title(s):
    return " ".join(w[:1].upper() + w[1:] if w.islower() else w for w in s.split(" "))


def _lower_map(m):
    return {str(k).lower(): v for k, v in (m or {}).items()}


def _dedupe(seq):
    seen, out = set(), []
    for x in seq:
        if x and x.lower() not in seen:
            seen.add(x.lower())
            out.append(x)
    return out


class Cleaner:
    def __init__(self, c, rules=None):
        self.rules = rules if rules is not None and rules.active else None
        self.genre_map = {k: _as_list(v) for k, v in _lower_map(c.get("genre_map")).items()}
        self.drop_genres = {x.lower() for x in _as_list(c.get("drop_genres") or [])}
        self.split_genres = bool(c.get("split_genres", False))
        self.genre_case = c.get("genre_case", "none")
        self.max_genres = c.get("max_genres")
        self.tag_map = {k: _as_list(v) for k, v in _lower_map(c.get("tag_map")).items()}
        self.drop_tags = {x.lower() for x in _as_list(c.get("drop_tags") or [])}
        self.add_tags = _as_list(c.get("add_tags") or [])
        self.author_map = _lower_map(c.get("author_map"))
        self.narrator_map = _lower_map(c.get("narrator_map"))
        self.series_map = _lower_map(c.get("series_map"))
        self.publisher_map = _lower_map(c.get("publisher_map"))
        self.language_map = _lower_map(c.get("language_map"))
        self.initials = bool(c.get("normalize_initials", False))
        self.title_patterns = [re.compile(p) for p in _as_list(c.get("strip_title_patterns") or [])]

    def _person(self, name, mapping):
        name = " ".join(name.split())
        if self.initials:
            name = normalize_initials(name)
        return str(mapping.get(name.lower(), name))

    def _genres(self, genres):
        out = []
        for g in genres:
            g = " ".join(str(g).split())
            if g.lower() in self.genre_map:
                out += self.genre_map[g.lower()]
                continue
            parts = re.split(r"\s*(?:&|/|;)\s*", g) if self.split_genres else [g]
            for p in parts:
                out += self.genre_map.get(p.lower(), [p])
        if self.genre_case == "title":
            out = [_smart_title(g) for g in out]
        out = [g for g in _dedupe(out) if g.lower() not in self.drop_genres]
        return out[: int(self.max_genres)] if self.max_genres else out

    def _tags(self, tags):
        out = []
        for t in tags:
            out += self.tag_map.get(str(t).lower(), [t])
        out = [t for t in _dedupe(out + self.add_tags) if t.lower() not in self.drop_tags]
        return out

    def clean(self, b):
        """Return (metadata changes dict, new tags list or None)."""
        meta = {}
        title = b.title
        for p in self.title_patterns:
            title = p.sub("", title)
        title = " ".join(title.split())
        if title and title != b.title:
            meta["title"] = title

        authors = _dedupe([self._person(a, self.author_map) for a in b.authors])
        if self.rules:
            authors = self.rules.for_book(b).order(authors)     # roles out, main author first (libraries.<name>.authors)
        if authors != b.authors:
            meta["authors"] = [{"name": a} for a in authors]

        narrators = _dedupe([self._person(n, self.narrator_map) for n in b.narrators])
        if narrators != b.narrators:
            meta["narrators"] = narrators

        series = [(str(self.series_map.get(s.name.lower(), s.name)), s.sequence) for s in b.series]
        if [n for n, _ in series] != [s.name for s in b.series]:
            seen, out = set(), []
            for n, seq in series:
                if n.lower() not in seen:
                    seen.add(n.lower())
                    out.append({"name": n, "sequence": seq or None})
            meta["series"] = out

        genres = self._genres(b.genres)
        if genres != b.genres:
            meta["genres"] = genres

        if b.publisher and b.publisher.lower() in self.publisher_map:
            v = str(self.publisher_map[b.publisher.lower()])
            if v != b.publisher:
                meta["publisher"] = v
        if b.language and b.language.lower() in self.language_map:
            v = str(self.language_map[b.language.lower()])
            if v != b.language:
                meta["language"] = v

        tags = self._tags(b.tags)
        return meta, (tags if tags != b.tags else None)


def run_cleanup(api, books, ccfg, dry, rules=None):
    if rules is not None and not rules.active:
        rules = None
    if (not ccfg and not rules) or (ccfg and not ccfg.get("enabled", True)):
        return 0
    ccfg = ccfg or {}
    cleaner = Cleaner(ccfg, rules)
    changed = 0
    for b in books:
        if not matches(b, ccfg.get("filter")):
            continue
        meta, tags = cleaner.clean(b)
        if not meta and tags is None:
            continue
        try:
            if "authors" in meta or "narrators" in meta or "series" in meta:
                # list results join names with commas; re-check against the full item
                full = Book.from_api(api.get_item(b.id))
                meta, tags = cleaner.clean(full)
                if not meta and tags is None:
                    continue
            api.update_media(b.id, b.title, meta or None, tags)
            if not dry:
                log.info("cleaned '%s': %s", b.title,
                         ", ".join(list(meta) + (["tags"] if tags is not None else [])))
            changed += 1
        except ABSError as e:
            log.error("cleanup '%s': %s", b.title, e)
    log.info("cleanup: %d books %s", changed, "would change" if dry else "changed")
    return changed
