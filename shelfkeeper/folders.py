"""Folder correction: move book folders into a consistent layout such as
Author/Series/01 - Title.

By default (folders.scope: selected) only the folders you point it at are touched: --folder PATH, the
Dashboard's Fix folders box, or "folders" in POST /api/run. scope: library checks every book.

Folders are *renamed* (never copied), so they keep their inode and
Audiobookshelf keeps the same book, id, progress and collections after its
rescan. Every move is written to state/moves.jsonl and can be undone with
--undo-moves.
"""
import errno
import json
import logging
import os
import posixpath
import re
import time

from .api import ABSError
from .items import SafeDict, matches

log = logging.getLogger("shelfkeeper.folders")

INVALID = re.compile(r'[<>:"|?*\x00-\x1f]')

DEFAULT_TEMPLATES = {
    "template": "{author}/{series}/{series_sequence_padded} - {title}",
    "template_no_sequence": "{author}/{series}/{title}",
    "template_no_series": "{author}/{title}",
}


def _clean_value(v):
    v = str(v).replace(": ", " - ").replace("/", "-").replace("\\", "-")
    return INVALID.sub("", v)


def _clean_component(s, maxlen=150):
    s = " ".join(INVALID.sub("", s).split()).strip(" .-_")
    return s[:maxlen].rstrip(" .-_")


REVIEW_FOLDER = "_unorganized"


def review_reason(book, rules=None):
    """Why this book can't be filed without you, or None."""
    if not book.authors:
        return "no author"
    if rules is not None and rules.franchise_of(book):
        return None
    if rules is not None and rules.active and rules.for_book(book).folder_author(book.authors) is None:
        return "co-authors: unclear which one leads"
    return None


def target_parts(book, fcfg, rules=None, tops=None):
    """tops: the library's author folders by authors.folder_key (default: the rules' own), so an author
    keeps the folder spelling the library already has ('J. N. Chaney' stays 'J. N. Chaney')."""
    if rules is not None and rules.franchise_of(book):
        # a franchise folder (authors.franchises) keeps its books where they are, inside it too
        return [p for p in (book.rel_path or "").strip("/").split("/") if p]
    vars_ = {k: _clean_value(v) for k, v in book.template_vars().items()}
    review = fcfg.get("review_folder", REVIEW_FOLDER)
    if review_reason(book, rules):
        # wait in the review folder (flat, under the book's own folder name) until you decide
        name = _clean_component(posixpath.basename((book.rel_path or book.path or book.title).rstrip("/")))
        return [" ".join(INVALID.sub("", str(review)).split()).strip(" ./") or REVIEW_FOLDER,
                name or _clean_component(vars_["title"])]
    if rules is not None and rules.active and book.authors:
        vars_["author"] = _clean_value(rules.for_book(book).folder_author(book.authors))   # libraries.<name>.authors
    tops = tops if tops is not None else (rules.tops if rules is not None else None)
    if tops and vars_.get("author"):
        from .authors import folder_key
        vars_["author"] = tops.get(folder_key(vars_["author"]), vars_["author"])
    s = book.series[0] if book.series else None
    if s and s.sequence:
        key = "template"
    elif s:
        key = "template_no_sequence"
    else:
        key = "template_no_series"
    tpl = fcfg.get(key) or DEFAULT_TEMPLATES[key]
    rendered = str(tpl).format_map(SafeDict(vars_))
    parts = [_clean_component(p) for p in rendered.replace("\\", "/").split("/")]
    return [p for p in parts if p]


class PathMap:
    """Translate between paths as ABS sees them and paths inside this container."""

    def __init__(self, mapping):
        self.pairs = sorted(((a.rstrip("/"), l.rstrip("/")) for a, l in (mapping or {}).items()),
                            key=lambda p: -len(p[0]))

    def local(self, abs_path):
        for a, l in self.pairs:
            if abs_path == a or abs_path.startswith(a + "/"):
                return l + abs_path[len(a):]
        return abs_path


def path_exists(path):
    """os.path.exists, but not fooled by a stale network share. An NFS or SMB client can keep answering "no such
    file" for hours when a folder appeared just after it was last looked for. Listing the folder above it makes the
    client look again, so when a path seems missing, list down to it from the nearest folder that is there."""
    if os.path.exists(path):
        return True
    top, below = os.path.normpath(path), []
    while not os.path.isdir(top):
        parent, name = os.path.split(top)
        if parent == top or not name:
            return False
        below.append(name)
        top = parent
    for name in reversed(below):
        try:
            if name not in os.listdir(top):
                return False
        except OSError:
            return False
        top = os.path.join(top, name)
    return os.path.exists(path)


def _prune_empty(d, stop):
    stop = os.path.normpath(stop)
    d = os.path.normpath(d)
    while d != stop and d.startswith(stop + os.sep) and os.path.isdir(d) and not os.listdir(d):
        os.rmdir(d)
        log.debug("removed empty folder %s", d)
        d = os.path.dirname(d)


def _norm_target(t):
    t = posixpath.normpath(str(t).strip().replace("\\", "/"))
    return "" if t in (".", "/") else t


def pick_targets(books, targets, pm, lib_name, what="folders"):
    """The books inside the folders given (paths relative to the library folder, or full paths as ABS or
    this container sees them). Logs the folders that hold no book."""
    targets = [t for t in (_norm_target(x) for x in targets or []) if t]
    hits, picked = {t: 0 for t in targets}, []
    for b in books:
        paths = {posixpath.normpath(b.path), posixpath.normpath(pm.local(b.path))}
        rel = posixpath.normpath(b.rel_path) if b.rel_path else None
        for t in targets:
            cands = paths if t.startswith("/") else ({rel} if rel else set())
            if any(p == t or p.startswith(t.rstrip("/") + "/") for p in cands):
                hits[t] += 1
                picked.append(b)
                break
    for t, n in hits.items():
        if not n:
            log.warning("[%s] %s: no book found in '%s' (give it relative to the library folder, "
                        "or as a full path)", lib_name, what, t)
    return picked


def run_folders(api, library, books, fcfg, state, dry, targets=None, rules=None):
    """Returns the number of folders moved (or that would move in a dry run).
    With scope 'selected' (the default) only books inside `targets` are considered."""
    review = fcfg.get("review_folder", REVIEW_FOLDER) if fcfg else REVIEW_FOLDER
    if not fcfg or not fcfg.get("enabled", True):
        return 0
    from .authors import existing_tops
    tops = existing_tops(books)              # the whole library's author folders, before narrowing down
    pm = PathMap(fcfg.get("path_map"))
    if fcfg.get("scope", "selected") == "selected":
        if not targets:
            log.info("[%s] folders: nothing to do - point it at the folders to fix (Dashboard > Fix folders, "
                     "or --folder PATH)", library["name"])
            return 0
        books = pick_targets(books, targets, pm, library["name"])
        log.info("[%s] folders: %d book(s) in the %d folder(s) given", library["name"], len(books), len(targets))
    lib_folders = {f["id"]: f["fullPath"].rstrip("/")
                   for f in api.get_library(library["id"]).get("folders", [])}
    limit = int(fcfg.get("max_moves_per_run", 50))
    run_id = time.strftime("%Y%m%d-%H%M%S")
    planned, moved, conflicts, unreachable, singles = set(), 0, 0, 0, 0
    done = []                                # what moved, to check in ABS afterwards

    for b in books:
        if not matches(b, fcfg.get("filter")):
            continue
        if b.is_file:
            singles += 1  # loose single-file books are left where they are
            continue
        root = lib_folders.get(b.folder_id) or max(
            (r for r in lib_folders.values() if b.path.startswith(r + "/")), key=len, default=None)
        if not root:
            continue
        parts = target_parts(b, fcfg, rules, tops)
        if not parts:
            continue
        tgt_abs = posixpath.join(root, *parts)
        if posixpath.normpath(b.path) == posixpath.normpath(tgt_abs):
            continue
        if moved >= limit:
            log.info("reached max_moves_per_run (%d); the rest move on the next folders run", limit)
            break

        cur, tgt, local_root = pm.local(b.path), pm.local(tgt_abs), pm.local(root)
        if not os.path.isdir(cur):
            unreachable += 1
            if unreachable <= 3:
                log.warning("can't see '%s' inside the container - check the library volume "
                            "and folders.path_map", cur)
            continue
        reason = review_reason(b, rules)
        wanted = None
        if cur.lower() != tgt.lower() and (tgt in planned or os.path.exists(tgt)):
            conflicts += 1
            wanted = os.path.relpath(tgt, local_root)
            in_review = os.path.relpath(cur, local_root).split(os.sep)[0] == review
            if in_review:
                log.warning("'%s' stays in %s: %s is still taken", b.title, review, wanted)
                continue
            # someone else has that folder: wait in the review folder until you decide
            base = os.path.join(local_root, review, os.path.basename(cur))
            tgt, n = base, 2
            while tgt in planned or os.path.exists(tgt):
                tgt, n = f"{base} ({n})", n + 1
            reason = f"target taken: {wanted}"
            log.warning("'%s': %s already exists - moving it to %s for review", b.title, wanted, review)
        # a book folder named after its author ('Douglas Adams' -> 'Douglas Adams/Last Chance to See'):
        # step aside to a temp name, then move into the new folder of the same name
        nest = os.path.dirname(tgt) == cur
        if (tgt.startswith(cur + "/") and not nest) or cur.startswith(tgt + "/"):
            log.warning("skip '%s': target is inside the current folder: %s", b.title, tgt)
            continue

        planned.add(tgt)
        rel_from = os.path.relpath(cur, local_root)
        rel_to = os.path.relpath(tgt, local_root)
        if dry:
            log.info("[dry-run] move  %s  ->  %s%s", rel_from, rel_to, f"  (for review: {reason})" if reason else "")
            moved += 1
            continue
        try:
            if nest:
                # only the book's own files go into the new folder; sub-folders (other books, which
                # ABS can't see while they sit inside a book's folder) stay where they are
                os.makedirs(tgt)
                done_names = []
                try:
                    for n in sorted(os.listdir(cur)):
                        p = os.path.join(cur, n)
                        if p == tgt or (os.path.isdir(p) and n != "@eaDir"):
                            continue
                        os.rename(p, os.path.join(tgt, n))
                        done_names.append(n)
                except OSError:
                    for n in done_names:          # put it back as it was
                        os.rename(os.path.join(tgt, n), os.path.join(cur, n))
                    os.rmdir(tgt)
                    raise
                left = [n for n in os.listdir(cur) if n != os.path.basename(tgt)]
                if left:
                    log.info("'%s': %d sub-folder(s) of %s stay where they are (books of their own)",
                             b.title, len(left), rel_from)
            elif cur.lower() == tgt.lower():  # case-only rename: go via a temp name
                tmp = cur + ".shelfkeeper-tmp"
                os.rename(cur, tmp)
                os.rename(tmp, tgt)
            else:
                os.makedirs(os.path.dirname(tgt), exist_ok=True)
                os.rename(cur, tgt)
        except OSError as e:
            if e.errno == errno.EXDEV:
                log.error("can't move '%s': source and target are on different filesystems "
                          "(copying would lose ABS progress) - skipped", b.title)
            else:
                log.error("move '%s' failed: %s", b.title, e)
            continue
        with open(state.moves_log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"run": run_id, "item": b.id, "title": b.title, "from": cur,
                                "to": tgt, "root": local_root, "at": time.time()}) + "\n")
        _prune_empty(os.path.dirname(cur), local_root)
        done.append({"id": b.id, "title": b.title, "to": posixpath.join(root, *rel_to.split(os.sep))})
        log.info("moved  %s  ->  %s%s", rel_from, rel_to, f"  (for review: {reason})" if reason else "")
        reviews = state.data.setdefault("folder_review", {})
        if reason:
            reviews[b.id] = {"title": b.title, "library": library["name"], "path": rel_to, "from": rel_from,
                             "reason": reason, "at": time.time(), "root": root}
            if wanted:
                reviews[b.id]["target"] = wanted     # a conflict: compare the two copies (conflicts.py)
        else:
            reviews.pop(b.id, None)          # filed properly now
        moved += 1

    if unreachable > 3:
        log.warning("... %d book folders in total were not visible in the container", unreachable)
    log.info("[%s] folders: %d %s, %d conflicts, %d single-file books left in place",
             library["name"], moved, "would move" if dry else "moved", conflicts, singles)
    if moved and not dry:
        api.scan_library(library["id"], library["name"])
        settle_moves(api, library, done, float(fcfg.get("verify_minutes", 30)) * 60)
    return moved


def _norm(p):
    return posixpath.normpath(p or "").rstrip("/").lower()


def _scanning(api, library_id):
    try:
        return any(t.get("action") == "library-scan" and not t.get("isFinished")
                   and (t.get("data") or {}).get("libraryId") == library_id for t in api.tasks())
    except ABSError:
        return False


def settle_moves(api, library, done, timeout):
    """After moving folders: wait for ABS's library scan to finish, check that every moved book is at its
    new folder in ABS, and clear the entries left behind as missing.

    ABS normally recognises a moved folder and updates the same entry (progress, collections and all
    kept). When it instead adds the book again as a new entry, the old entry is left as "missing": once
    the new one is confirmed at the new path, the old entry is removed (the files are never touched)."""
    if not done:
        return
    name, lid = library["name"], library["id"]
    deadline = time.time() + timeout
    log.info("[%s] waiting for the ABS library scan to pick up %d moved book(s)", name, len(done))
    t0 = time.time()
    while time.time() - t0 < 30 and time.time() < deadline and not _scanning(api, lid):   # let ABS start
        time.sleep(3)
    while _scanning(api, lid) and time.time() < deadline:
        time.sleep(10)
    pending, ok, cleared = list(done), 0, 0
    while True:
        items = api.items(lid)
        by_id = {it["id"]: it for it in items}
        here = {}
        for it in items:
            if not (it.get("isMissing") or it.get("isInvalid")):
                here.setdefault(_norm(it.get("path")), it)
        left = []
        for m in pending:
            it, to = by_id.get(m["id"]), _norm(m["to"])
            gone = not it or it.get("isMissing") or it.get("isInvalid")
            if it and not gone and _norm(it.get("path")) == to:
                ok += 1                                  # same entry, new path: progress etc. kept
                continue
            new = here.get(to)
            if new and new["id"] != m["id"] and gone:
                if it:
                    try:
                        api.delete_item(m["id"], m["title"])
                        cleared += 1
                        log.warning("[%s] '%s': ABS added it again at %s; removed the old entry left as missing "
                                    "(files untouched; listening progress on the old entry doesn't carry over)",
                                    name, m["title"], new.get("relPath") or m["to"])
                    except ABSError as e:
                        log.error("[%s] couldn't remove the missing entry of '%s': %s", name, m["title"], e)
                ok += 1
                continue
            left.append(m)
        pending = left
        if not pending or time.time() >= deadline:
            break
        time.sleep(20)
    for m in pending:
        log.warning("[%s] '%s' isn't at its new folder in ABS yet (%s) - nothing was removed; check after the "
                    "next library scan", name, m["title"], m["to"])
    log.info("[%s] folders: %d of %d moved book(s) confirmed in ABS%s", name, ok, len(done),
             f", {cleared} missing entr{'y' if cleared == 1 else 'ies'} cleared" if cleared else "")


def undo_moves(state, dry):
    """Reverse the most recent run's moves. Returns how many were undone."""
    if not os.path.exists(state.moves_log):
        log.info("no moves recorded")
        return 0
    with open(state.moves_log, encoding="utf-8") as f:
        entries = [json.loads(line) for line in f if line.strip()]
    if not entries:
        log.info("no moves recorded")
        return 0
    last = entries[-1]["run"]
    batch = [e for e in entries if e["run"] == last]
    keep = [e for e in entries if e["run"] != last]
    undone = 0
    for e in reversed(batch):
        nest = os.path.dirname(e["to"]) == e["from"]        # 'Douglas Adams' -> 'Douglas Adams/Last Chance...'
        if nest and os.path.isdir(e["to"]):
            if dry:
                log.info("[dry-run] move back  %s  ->  %s", e["to"], e["from"])
            else:
                try:
                    for n in os.listdir(e["to"]):
                        if os.path.exists(os.path.join(e["from"], n)):
                            raise OSError(f"{n} exists in {e['from']}")
                    for n in os.listdir(e["to"]):
                        os.rename(os.path.join(e["to"], n), os.path.join(e["from"], n))
                    os.rmdir(e["to"])
                    log.info("moved back  %s  ->  %s", e["to"], e["from"])
                except OSError as err:
                    log.error("undo '%s' failed: %s", e["title"], err)
                    keep.append(e)
                    continue
            undone += 1
            continue
        if not os.path.isdir(e["to"]) or os.path.exists(e["from"]):
            log.warning("can't undo '%s': %s is gone or %s exists", e["title"], e["to"], e["from"])
            keep.append(e)
            continue
        if dry:
            log.info("[dry-run] move back  %s  ->  %s", e["to"], e["from"])
            undone += 1
            continue
        try:
            os.makedirs(os.path.dirname(e["from"]), exist_ok=True)
            os.rename(e["to"], e["from"])
            _prune_empty(os.path.dirname(e["to"]), e["root"])
            log.info("moved back  %s  ->  %s", e["to"], e["from"])
            undone += 1
        except OSError as err:
            log.error("undo '%s' failed: %s", e["title"], err)
            keep.append(e)
    if not dry:
        keep.sort(key=lambda e: e["at"])
        tmp = state.moves_log + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.writelines(json.dumps(e) + "\n" for e in keep)
        os.replace(tmp, state.moves_log)
    log.info("undid %d moves from run %s", undone, last)
    return undone
