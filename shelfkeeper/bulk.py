"""Bulk import: scan a folder of audiobooks, show where each would go, import the ones you pick.

Uses intake's author matching, edition matching (editions.py) and folder naming (the library's intake: settings
when it has them, intake's defaults otherwise). Nothing is ever overwritten:
books already in the library are shown and can't be picked.
"""
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import convert, editions, finish
from .intake import (AUDIO_EXT, DEFAULTS, SKIP_RE, Audible, IntakeError, LibraryStyle, _audio_files, _meta_for,
                     place, place_converted, plan_book, plan_convert)
from .folders import PathMap

log = logging.getLogger("shelfkeeper.bulk")

DISC_RE = re.compile(r"^(cd|dis[ck]|part|pt|vol(ume)?)[\s._-]*\d+\b|^\d{1,2}$", re.I)
MAX_BOOKS = 1000
MODES = ("copy", "hardlink", "move")
PICKABLE = ("ready", "unknown")
FINISH_WAIT = 180                   # seconds an import waits for ABS to scan the new books, to finish them
SCAN_WORKERS = 3                    # books looked up at the same time: quick, but gentle on Audible and the disk


class BulkImport:
    """The last scan and its results, kept in memory for the web UI."""

    def __init__(self):
        self.lock = threading.Lock()
        self.scan = None          # {"library", "path", "root", "rows", "at"}
        self.error = None         # why the last scan failed
        self.progress = None      # [books checked, books found] while a scan runs

    def snapshot(self):
        with self.lock:
            return None if self.scan is None else {**self.scan, "rows": [dict(r) for r in self.scan["rows"]]}


BULK = BulkImport()


def key_of(scan, row):
    """The book's key in the import history and in the saved artwork choices (finish.py)."""
    return f"bulk:{os.path.join(scan['path'], row['path'])}"


def find_row(key):
    """(scan, row) of a book in the last scan that can still be imported, else (None, None)."""
    scan = BULK.snapshot()
    row = next((r for r in scan["rows"] if key_of(scan, r) == key and r["status"] in PICKABLE), None) if scan else None
    return (scan, row) if row else (None, None)


def _has_audio(names):
    return any(os.path.splitext(n)[1].lower() in AUDIO_EXT for n in names)


def find_books(path):
    """Book folders (and loose audio files) under path. A folder with audio files in it is a book; so is a
    folder whose only audio is in disc subfolders (CD1, Disc 2, Part 3...). Otherwise look deeper."""
    out = []

    def visit(d, depth):
        if len(out) >= MAX_BOOKS or depth > 6:
            return
        try:
            entries = sorted(os.scandir(d), key=lambda e: e.name.lower())
        except OSError:
            return
        entries = [e for e in entries if not e.name.startswith((".", "@", "#")) and not SKIP_RE.search(e.name)]
        files = [e.name for e in entries if e.is_file()]
        dirs = [e for e in entries if e.is_dir()]
        if depth > 0 and _has_audio(files):
            out.append(d)
            return
        if depth > 0 and dirs and not _has_audio(files):
            audio_dirs = [x for x in dirs if _audio_files(x.path)]
            if audio_dirs and all(DISC_RE.match(x.name) for x in audio_dirs):
                out.append(d)
                return
        if depth == 0:              # loose audio files in the folder itself: one book each
            out.extend(os.path.join(d, f) for f in files if os.path.splitext(f)[1].lower() in AUDIO_EXT)
        for x in dirs:
            visit(x.path, depth + 1)

    visit(path, 0)
    return out[:MAX_BOOKS]


def _settings(lib_cfg):
    ic = {**DEFAULTS, **(lib_cfg.intake or {})}
    ic["replace"] = {**DEFAULTS["replace"], **((lib_cfg.intake or {}).get("replace") or {})}
    return ic


def library_root(api, library, lib_cfg):
    ic = lib_cfg.intake or {}
    if ic.get("library_path"):
        return ic["library_path"]
    pm = PathMap(lib_cfg.folders.get("path_map") if lib_cfg.folders else None)
    folders = [pm.local(f["fullPath"].rstrip("/")) for f in api.get_library(library["id"]).get("folders", [])]
    return folders[0] if folders else None


def run_scan(api, cfg, lib_name, path):
    """Scan `path` (inside the container) and plan every book. Stores the result in BULK."""
    lib_cfg = cfg.libraries.get(lib_name)
    if lib_cfg is None:
        raise IntakeError(f"library '{lib_name}' isn't in the config")
    if not path or not os.path.isdir(path):
        raise IntakeError(f"folder '{path}' isn't visible in the container (mount it in docker-compose.yml)")
    library = next((x for x in api.libraries() if x["name"] == lib_name), None)
    if library is None:
        raise IntakeError(f"library '{lib_name}' not found in Audiobookshelf")
    root = library_root(api, library, lib_cfg)
    if not root or not os.path.isdir(root):
        raise IntakeError(f"library folder '{root}' isn't visible in the container "
                          f"(mount it, or set intake.library_path)")
    if os.path.realpath(path).startswith(os.path.realpath(root) + os.sep) or \
            os.path.realpath(path) == os.path.realpath(root):
        raise IntakeError("that folder is inside the library already; pick a folder outside it")
    ic = _settings(lib_cfg)
    style = LibraryStyle(root, ic)
    if lib_cfg.authors:
        from .authors import AuthorRules
        style.rules = AuthorRules(lib_cfg.authors, folders=style.single.values())
    mc = editions.settings(ic.get("match"))
    use_finder = mc["enabled"] and bool(ic.get("audible_region"))
    plain = Audible(ic["audible_region"]) if ic.get("audible_region") else None
    local_ = threading.local()
    first = editions.Finder(api, mc) if use_finder else None

    def look(local):
        """(audio files, plan, match, error) of one book. Each thread has its own Finder; what they looked up is shared."""
        label, afiles, finder = os.path.basename(local), _audio_files(local), None
        try:
            if use_finder:
                finder = getattr(local_, "finder", None)
                if finder is None:
                    finder = local_.finder = editions.Finder(api, mc)
                    finder.seen, finder.lists = first.seen, first.lists
                try:
                    fx = finish.facts(local, afiles)
                except convert.ConvertError as e:
                    log.warning("[%s] bulk import: '%s': length unknown (%s)", lib_name, label, e)
                    fx = {"minutes": None}
                finder.prepare(label, **fx)
            p = plan_book(local, label, style, ic, finder or plain, strip_author=True)
            return afiles, p, finder.result if finder else None, None
        except Exception as e:  # noqa: BLE001  (unreadable tags and the like)
            return afiles, None, None, str(e)[:200]
        finally:
            with BULK.lock:
                if BULK.progress:
                    BULK.progress[0] += 1

    books = find_books(path)
    log.info("[%s] bulk import: %d books in '%s'; matching authors%s", lib_name, len(books), path,
             f" and editions (Audible {', '.join(r.upper() for r in mc['regions'])})" if use_finder else "")
    BULK.progress = [0, len(books)]
    try:
        with ThreadPoolExecutor(SCAN_WORKERS) as pool:
            looked = list(pool.map(look, books))
    finally:
        BULK.progress = None
    rows, planned = [], set()
    for i, (local, (afiles, p, match, err)) in enumerate(zip(books, looked)):
        label = os.path.basename(local)
        row = {"id": str(i), "path": os.path.relpath(local, path), "files": len(afiles),
               "convert": convert.needed(afiles)}
        if p is None:
            row.update(status="error", detail=err)
            rows.append(row)
            continue
        if use_finder:
            row.update(match=match, match_text=editions.describe(match), sure=bool(match and match["sure"]))
            if match and not match["sure"]:
                p["details"].pop("Audible ASIN", None)       # the closest edition isn't this recording
        row.update(dest=p["rel"], how=p["how"], authors=p["authors"], source=p["source"], new_author=p["new_author"],
                   title=p["title"], asin=p["details"].get("Audible ASIN"),
                   region=(match or {}).get("region") or ic.get("audible_region") or "us", sources={k: v for k, v in p["details"].items()})
        # to search artwork and name the image: a title that is only the folder's name goes without its 'Author - '
        row["art_title"] = os.path.basename(p["rel"]) if p["title"] in (None, "", label, os.path.splitext(label)[0]) else p["title"]
        if os.path.exists(p["dest"]) or p["dup"]:
            row.update(status="exists", dest=p["dup"] or p["rel"], detail="already in the library")
        elif p["rel"] in planned:
            row.update(status="exists", detail="another book in this scan goes to the same folder")
        else:
            row["status"] = "unknown" if p["unknown"] else "ready"
            planned.add(p["rel"])
        rows.append(row)
    with BULK.lock:
        BULK.scan = {"library": lib_name, "path": path, "root": root, "rows": rows, "at": time.time()}
    counts = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    log.info("[%s] bulk import: scan done: %s", lib_name, ", ".join(f"{v} {k}" for k, v in counts.items()) or "nothing found")
    return rows


def scan_job(api, cfg, lib_name, path):
    BULK.error = None
    try:
        return run_scan(api, cfg, lib_name, path)
    except IntakeError as e:
        BULK.error = str(e)
        raise


class _NoClean:
    """The scan already cleaned the folder names; the m4b's file name only needs what folders allow."""
    @staticmethod
    def clean(name):
        return "".join(c for c in name if c >= " " and c not in '/\\:*?"<>|').strip()


def _plan_of(row):
    """What intake's converter needs to know about a scanned book."""
    return {"title": row.get("title") or os.path.basename(row["dest"]), "authors": row.get("authors") or [],
            "parts": row["dest"].split("/"), "details": {"Audible ASIN": row.get("asin")} if row.get("asin") else {}}


def _finish(api, cfg, library, lib_cfg, state, n):
    """ASIN, chapter names and your artwork as soon as ABS has scanned the new books; a later run does the rest."""
    log.info("[%s] bulk import: waiting for Audiobookshelf's scan to finish %d book(s) (ASIN, chapter names, artwork)",
             library["name"], n)
    end = time.time() + FINISH_WAIT
    while True:
        time.sleep(10)
        finish.finish_imports(api, cfg, library, (lib_cfg.intake if lib_cfg else None) or {}, state, False)
        if not finish.unfinished(state, library["name"]):
            return
        if time.time() > end:
            log.info("[%s] bulk import: Audiobookshelf is still scanning; the next run finishes the rest",
                     library["name"])
            return


def run_import(api, cfg, state, ids, mode, dry, notifier=None, to_m4b=False):
    """Import the picked rows of the last scan. Returns how many were imported.
    to_m4b: books that aren't one .m4b become one m4b with chapters, as in intake (intake.convert
    settings of the library, switched on for this import)."""
    if mode not in MODES:
        raise IntakeError(f"mode must be one of {list(MODES)}")
    scan = BULK.snapshot()
    if not scan:
        raise IntakeError("scan a folder first")
    lib_name, base, root = scan["library"], scan["path"], scan["root"]
    library = next((x for x in api.libraries() if x["name"] == lib_name), None)
    if library is None:
        raise IntakeError(f"library '{lib_name}' not found in Audiobookshelf")
    want = set(ids)
    lib_cfg = cfg.libraries.get(lib_name)
    cc = convert.settings(((lib_cfg.intake if lib_cfg else None) or {}).get("convert"))
    conv_ic = {"convert": {**cc, "enabled": True}}
    done = state.data.setdefault("intake", {})
    imported, notes, to_finish = 0, [], 0
    for row in scan["rows"]:
        if row["id"] not in want or row["status"] not in ("ready", "unknown"):
            continue
        local = os.path.join(base, row["path"])
        dest = os.path.join(root, row["dest"])
        key = key_of(scan, row)
        art = finish.answers(state.dir).get(key, {}).get("choice") == "image"
        status, detail = None, None
        if not os.path.exists(local):
            status, detail = "error", "no longer in the folder"
        elif os.path.exists(dest):
            status, detail = "exists", "already in the library"
        elif dry:
            pl = plan_convert(local, _plan_of(row), conv_ic, api, lib_name, row["path"]) if to_m4b else None
            log.info("[dry-run] [%s] bulk import: %s  ->  %s  (%s)%s", lib_name, row["path"], row["dest"], row["how"],
                     (f"; would convert: {pl['summary']}" if pl else "") + ("; with your artwork" if art else "")
                     + (f"; {row['match_text']}" if row.get("match_text") else ""))
            status = "would import"
        else:
            try:
                pl = plan_convert(local, _plan_of(row), conv_ic, api, lib_name, row["path"]) if to_m4b else None
                converted = conv_note = None
                if pl:
                    meta, fname = _meta_for(_plan_of(row), _NoClean)
                    log.info("[%s] bulk import: '%s': converting %s", lib_name, row["path"], pl["summary"])
                    try:
                        linked = place_converted(local, dest, mode, pl, meta, fname, pl["timeout"])
                        converted = pl["summary"]
                    except convert.ConvertError as e:
                        conv_note = f"not converted to m4b: {e}"
                        log.warning("[%s] bulk import: '%s' %s; importing it as it is", lib_name, row["path"], conv_note)
                        linked = place(local, dest, mode)
                else:
                    linked = place(local, dest, mode)
                status = "imported"
                detail = conv_note or ("one m4b" if converted else None)
                imported += 1
                art = finish.answers(state.dir).get(key, {}).get("choice") == "image"     # chosen during the conversion counts too
                to_finish += bool(art or row.get("match_text"))
                done[key] = {"name": row["path"], "status": "imported" if row["status"] == "ready" else "unorganized",
                             "library": lib_name, "dest": row["dest"], "author_source": row.get("source"),
                             "new_author": row.get("new_author", False),
                             "sources": row.get("sources"), "at": time.time(), "bulk": True, "linked": linked,
                             **({"match": row["match"]} if row.get("match") else {}),
                             **({"finish": "pending"} if art or row.get("match_text") else {}),
                             **({"converted": converted} if converted else {}),
                             **({"detail": conv_note} if conv_note else {})}
                state.save()
                log.info("[%s] bulk import: %s  ->  %s  (%s, %s)", lib_name, row["path"], row["dest"], row["how"], mode)
                notes.append(("📥" if row["status"] == "ready" else "❓") + f" **{row['path']}** → `{row['dest']}`"
                             + (" as one m4b" if converted else "") + (", with your artwork" if art else "")
                             + (f" ⚠️ {row['match_text']}" if row.get("match_text") and not row.get("sure") else "") + (f" ⚠️ {conv_note}" if conv_note else ""))
            except (OSError, IntakeError) as e:
                status, detail = "error", str(e)[:200]
                log.error("[%s] bulk import: '%s' failed: %s", lib_name, row["path"], e)
        with BULK.lock:
            if BULK.scan and BULK.scan["path"] == base:
                for r in BULK.scan["rows"]:
                    if r["id"] == row["id"]:
                        r["status"] = status if status != "would import" else r["status"]
                        r["detail"] = detail if status != "would import" else "dry run: would import"
    if imported and not dry:
        api.scan_library(library["id"], lib_name)
        if to_finish and not api.dry_run:
            _finish(api, cfg, library, lib_cfg, state, to_finish)
    if notifier is not None and notes:
        notifier.send("import", notes, title=f"shelfkeeper: {lib_name}: bulk import")
    log.info("[%s] bulk import: %s %d books", lib_name, "would import" if dry else "imported",
             sum(1 for r in scan["rows"] if r["id"] in want and r["status"] in ("ready", "unknown")) if dry else imported)
    return imported
