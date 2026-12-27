"""Ebooks: a Calibre library run by Calibre-Web Automated (CWA).

CWA stays the only program that writes the library. shelfkeeper

  * reads metadata.db from a read-only snapshot (it never opens the live file for writing),
  * runs library checks: entries whose files are gone, book files Calibre doesn't list,
    duplicates, books without an author and titles that are really file names,
  * hands finished ebook downloads to CWA by placing the file in CWA's ingest folder
    (written as "<name>.part" and renamed when complete, which CWA ignores until then).
    A download of a book the library already has is not imported twice: if it brings a
    format the book doesn't have yet (say an EPUB for a book that is only a PDF) it is added
    to that book through CWA's add_format sidecar; otherwise it waits for review.

Downloads are hardlinked into the ingest folder by default (copied across file systems).
CWA deletes its copy after the import and converts or fixes books in its own temporary
folder, so the file your download client seeds is never changed.
"""
import json
import logging
import os
import re
import shutil
import sqlite3
import time
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict

from . import clients
from .clients import IntakeError
from .folders import PathMap, path_exists
from .notify import Notifier

log = logging.getLogger("shelfkeeper.ebooks")

# what CWA's ingest service accepts (its SUPPORTED_EXT_REGEX), minus audio
EBOOK_EXT = ("epub", "kepub", "azw3", "azw", "mobi", "kfx", "pdf", "fb2", "fbz", "lit", "lrf", "prc", "pdb",
             "cbz", "cbr", "cb7", "cbc", "docx", "odt", "rtf", "txt", "txtz", "htmlz", "html", "pml", "rb", "snb", "tcr")
DEFAULT_FORMATS = ["epub", "kepub", "azw3", "mobi", "azw", "pdf", "fb2", "cbz", "cbr", "docx", "rtf", "txt"]
INTAKE_DEFAULTS = {
    "enabled": True,
    "category": "ebooks",
    "interval_minutes": 10,
    "settle_minutes": 5,
    "mode": "hardlink",              # hardlink (copies across file systems) | copy
    "formats": DEFAULT_FORMATS,      # handed over in this order of preference; one file per book
    "add_formats": True,             # a book already in the library gets a format it lacks
    "max_per_run": 20,
}
INTAKE_KEYS = set(INTAKE_DEFAULTS) | {"client", "path_map", "after_import"}
EBOOK_KEYS = {"library", "ingest_folder", "cwa_url", "cwa_username", "cwa_password", "cwa_verify_ssl", "checks", "intake"}
CHECK_KEYS = {"enabled", "ignore_folders"}
FINAL = {"imported", "format_added", "review", "kept", "ignored"}
LIMIT = 500                          # rows kept per check list
SKIP_DIRS = {".caltrash", ".calnotes", "@eaDir", ".stfolder", "#recycle"}
JUNK_TITLE = re.compile(r"(^file:|%20|^microsoft word ?- |\.(pdf|docx?|rtf|txt|html?|lit|epub|mobi|prc)$|^[^ ]+_[^ ]+_[^ ]+$)", re.I)
TEMP_RE = re.compile(r"(^\.syncthing\..*\.tmp$|^~syncthing~.*\.tmp$|\.!qB$|\.part$)", re.I)
SKIP_RE = re.compile(r"(^\.syncthing\..*\.tmp$|^~syncthing~.*\.tmp$|^\.stfolder$|^@eaDir$|^\.DS_Store$|^Thumbs\.db$|\.!qB$|\.part$)", re.I)


def check_config(ec, config_error):
    """Validate the top-level ebooks: section; raises config_error."""
    if not isinstance(ec, dict):
        raise config_error("ebooks: expected a mapping")
    extra = set(ec) - EBOOK_KEYS
    if extra:
        raise config_error(f"ebooks: unknown key(s) {sorted(extra)}; allowed: {sorted(EBOOK_KEYS)}")
    if not ec.get("library"):
        raise config_error("ebooks.library: the Calibre library folder (the one with metadata.db), as mounted in the container")
    ch = ec.get("checks")
    if ch is not None and not isinstance(ch, bool):
        if not isinstance(ch, dict) or set(ch) - CHECK_KEYS:
            raise config_error(f"ebooks.checks: true/false, or settings {sorted(CHECK_KEYS)}")
    ic = ec.get("intake")
    if ic is None:
        return
    if not isinstance(ic, dict):
        raise config_error("ebooks.intake: expected a mapping")
    if set(ic) - INTAKE_KEYS:
        raise config_error(f"ebooks.intake: unknown key(s) {sorted(set(ic) - INTAKE_KEYS)}; allowed: {sorted(INTAKE_KEYS)}")
    if not ec.get("ingest_folder"):
        raise config_error("ebooks.ingest_folder: CWA's ingest folder, as mounted in the container (intake puts books there)")
    if "client" not in ic:
        raise config_error(f"ebooks.intake.client: set type ({' | '.join(clients.TYPES)}) and how to reach it")
    clients.check_client(ic["client"], "ebooks.intake.client", config_error)
    if ic.get("mode", "hardlink") not in ("hardlink", "copy"):
        raise config_error("ebooks.intake.mode: hardlink or copy (CWA removes what it imports, so move isn't offered)")
    fm = ic.get("formats")
    if fm is not None:
        bad = [f for f in (fm if isinstance(fm, list) else [fm]) if str(f).lower().lstrip(".") not in EBOOK_EXT]
        if bad or not fm:
            raise config_error(f"ebooks.intake.formats: unknown {bad}; use any of {' '.join(EBOOK_EXT)}")
    if ic.get("path_map") is not None and not isinstance(ic["path_map"], dict):
        raise config_error("ebooks.intake.path_map: expected 'download client path: container path' pairs")
    ai = ic.get("after_import")
    if ai is not None and (not isinstance(ai, dict) or set(ai) - {"category", "tags", "tracker_tags"}):
        raise config_error("ebooks.intake.after_import: allowed keys category, tags, tracker_tags")
    for k in ("interval_minutes", "settle_minutes", "max_per_run"):
        if k in ic and (not isinstance(ic[k], int) or ic[k] < 0):
            raise config_error(f"ebooks.intake.{k} must be a whole number")


# ------------------------------------------------------------ the library --
def fold(s):
    s = unicodedata.normalize("NFKD", str(s or ""))
    s = "".join(" " if unicodedata.category(c)[0] in "PS" else c for c in s)     # ’ — : & ... count as spaces
    s = s.encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def title_key(t):
    """Brackets without a number are dropped ('(very rare)', '[retail]'); '(Part 3 of 4)' stays."""
    t = fold(re.sub(r"\s*[(\[][^)\]\d]*[)\]]", "", t or ""))
    return re.sub(r"^(the|a|an) ", "", t)


def person_key(name):
    """Order-free key for a person: 'Tolkien, J.R.R.' = 'J. R. R. Tolkien' = 'JRR Tolkien'."""
    n = str(name or "").replace("|", ",")
    if "," in n:
        last, first = n.split(",", 1)
        n = f"{first} {last}"
    toks = fold(n).split()
    out, run = [], ""
    for t in toks:                              # join runs of initials: j r r -> jrr
        if len(t) == 1:
            run += t
            continue
        if run:
            out.append(run)
            run = ""
        out.append(t)
    if run:
        out.append(run)
    return " ".join(sorted(out))


def display_name(name):
    return str(name or "").replace("|", ",")


def snapshot(library):
    """A private in-memory copy of metadata.db: the live file is opened read-only, once, for the copy."""
    src = os.path.join(library, "metadata.db")
    if not os.path.exists(src):
        raise IntakeError(f"no metadata.db in '{library}' (is ebooks.library the Calibre library folder, mounted?)")
    s = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=30)
    con = sqlite3.connect(":memory:")
    try:
        s.backup(con)
    finally:
        s.close()
    con.row_factory = sqlite3.Row
    return con


def load_books(library):
    """Every book: id, title, authors, series, index, path, formats [{format, file, exists, size}], identifiers, added."""
    con = snapshot(library)
    try:
        authors = defaultdict(list)
        for b, n in con.execute("select l.book, a.name from books_authors_link l join authors a on a.id=l.author order by l.id"):
            authors[b].append(display_name(n))
        series = {b: n for b, n in con.execute("select l.book, s.name from books_series_link l join series s on s.id=l.series")}
        fmts = defaultdict(list)
        for b, fmt, name, size in con.execute("select book, format, name, uncompressed_size from data"):
            fmts[b].append((fmt, name, size))
        ids = defaultdict(dict)
        for b, typ, val in con.execute("select book, type, val from identifiers"):
            ids[b][typ] = val
        books = []
        for r in con.execute("select id, title, path, series_index, timestamp, has_cover from books"):
            fl = []
            for fmt, name, size in fmts.get(r["id"], []):
                f = os.path.join(r["path"], f"{name}.{fmt.lower()}")
                fl.append({"format": fmt.lower(), "file": f, "size": size, "exists": os.path.exists(os.path.join(library, f))})
            books.append({"id": r["id"], "title": r["title"], "authors": authors.get(r["id"], []),
                          "series": series.get(r["id"]), "index": r["series_index"] if r["id"] in series else None,
                          "path": r["path"], "formats": fl, "identifiers": ids.get(r["id"], {}), "added": r["timestamp"],
                          "cover": bool(r["has_cover"])})
        return books
    finally:
        con.close()


class Index:
    """Find a book in the library by title and author."""

    def __init__(self, books):
        self.by_title = defaultdict(list)
        self.by_author = defaultdict(list)
        for b in books:
            self.add(b)

    def add(self, b):
        """Also used for books handed to CWA in this check (id None), so a second copy isn't handed over too."""
        self.by_title[title_key(b["title"])].append(b)
        for a in b["authors"]:
            self.by_author[person_key(a)].append(b)

    @property
    def authors(self):
        return set(self.by_author)

    def find(self, title, authors):
        cands = self.by_title.get(title_key(title), [])
        if not authors:
            return cands[0] if len(cands) == 1 else None
        want = {person_key(a) for a in authors}
        wtok = {t for a in want for t in a.split() if len(t) > 2}
        for b in cands:
            have = {person_key(a) for a in b["authors"]}
            if want & have or wtok & {t for a in have for t in a.split() if len(t) > 2}:
                return b
        # a cut-off title (file names are often shortened): a prefix of 12+ characters, same author
        tk = title_key(title)
        if len(tk) >= 12:
            for a in want:
                for b in self.by_author.get(a, []):
                    bk = title_key(b["title"])
                    if len(bk) >= 12 and (bk.startswith(tk) or tk.startswith(bk)):
                        return b
        return None


# ------------------------------------------------------------ the checks --
def run_checks(ec, state):
    """Library checks; saved in state under ebooks.checks. Read-only."""
    library = ec["library"]
    cc = ec.get("checks") if isinstance(ec.get("checks"), dict) else {}
    ignore = set(cc.get("ignore_folders") or []) | SKIP_DIRS
    t0 = time.time()
    books = load_books(library)
    known = set()
    dead, partial, no_author, junk = [], [], [], []
    for b in books:
        for f in b["formats"]:
            known.add(os.path.normcase(f["file"]))
        row = {"id": b["id"], "title": b["title"], "authors": b["authors"], "path": b["path"]}
        missing = [f for f in b["formats"] if not f["exists"]]
        if b["formats"] and len(missing) == len(b["formats"]):
            dead.append({**row, "files": [f["file"] for f in missing]})
        elif missing:
            partial.append({**row, "files": [f["file"] for f in missing]})
        if not b["authors"] or all(a.strip().casefold() in ("unknown", "") for a in b["authors"]):
            no_author.append(row)
        if JUNK_TITLE.search(b["title"] or ""):
            junk.append(row)
    groups = defaultdict(list)
    for b in books:
        groups[(title_key(b["title"]), person_key(b["authors"][0]) if b["authors"] else "")].append(b)
    dups = [{"title": g[0]["title"], "authors": g[0]["authors"],
             "books": [{"id": b["id"], "formats": [f["format"] for f in b["formats"]], "path": b["path"]} for b in g]}
            for k, g in groups.items() if len(g) > 1 and k[0]]
    unlisted = []
    exts = tuple("." + e for e in EBOOK_EXT)
    for d, dirs, files in os.walk(library):
        dirs[:] = [x for x in dirs if x not in ignore and not x.startswith(".")]
        for fn in files:
            if fn.lower().endswith(exts):
                rel = os.path.relpath(os.path.join(d, fn), library)
                if os.path.normcase(rel) not in known:
                    unlisted.append({"file": rel, "size": os.path.getsize(os.path.join(d, fn))})
    unlisted.sort(key=lambda r: r["file"].lower())
    fmt_count = Counter(f["format"] for b in books for f in b["formats"])
    result = {
        "at": time.time(), "seconds": round(time.time() - t0, 1),
        "books": len(books), "authors": len({a for b in books for a in b["authors"]}),
        "formats": dict(fmt_count.most_common()),
        "counts": {"dead": len(dead), "missing_files": len(partial), "unlisted": len(unlisted),
                   "duplicates": len(dups), "no_author": len(no_author), "junk_titles": len(junk)},
        "dead": dead[:LIMIT], "missing_files": partial[:LIMIT], "unlisted": unlisted[:LIMIT],
        "duplicates": sorted(dups, key=lambda r: r["title"].lower())[:LIMIT],
        "no_author": no_author[:LIMIT], "junk_titles": junk[:LIMIT],
    }
    state.data.setdefault("ebooks", {})["checks"] = result
    c = result["counts"]
    log.info("ebooks: %d books, %d authors; %d dead entries, %d with missing files, %d files not in Calibre, "
             "%d duplicates, %d without author, %d file-name titles (%.1fs)", result["books"], result["authors"],
             c["dead"], c["missing_files"], c["unlisted"], c["duplicates"], c["no_author"], c["junk_titles"], result["seconds"])
    return result


# ------------------------------------------------------------- intake --
OPF_NS = {"dc": "http://purl.org/dc/elements/1.1/", "opf": "http://www.idpf.org/2007/opf"}


def epub_meta(path):
    """(title, [authors]) from an EPUB's own metadata, or (None, [])."""
    try:
        with zipfile.ZipFile(path) as z:
            cont = ET.fromstring(z.read("META-INF/container.xml"))
            rootfile = next(e.get("full-path") for e in cont.iter() if e.tag.endswith("rootfile"))
            opf = ET.fromstring(z.read(rootfile))
    except (OSError, KeyError, zipfile.BadZipFile, ET.ParseError, StopIteration):
        return None, []
    title = next((e.text.strip() for e in opf.iter(f"{{{OPF_NS['dc']}}}title") if e.text and e.text.strip()), None)
    authors = []
    for e in opf.iter(f"{{{OPF_NS['dc']}}}creator"):
        role = e.get(f"{{{OPF_NS['opf']}}}role") or e.get("role") or "aut"
        if e.text and e.text.strip() and role in ("aut", ""):
            authors.append(e.text.strip())
    return title, authors


def split_authors(a):
    a = a.strip()
    if a.count(",") == 1 and not re.search(r"\s(&|and)\s", a):          # "Last, First"
        last, first = a.split(",")
        a = f"{first.strip()} {last.strip()}"
    return [x.strip() for x in re.split(r"\s*(?:&|\band\b|;)\s*", a) if x.strip()]


def name_parts(stem):
    """The parts of a file name split at ' - ', without release tags like '(retail)'."""
    s = re.sub(r"[._]+" if " " not in stem else r"_+", " ", stem)
    s = re.sub(r"\s*[(\[][^)\]]*(retail|epub|mobi|pdf|v\d|ebook|scan|ocr)[^)\]]*[)\]]", "", s, flags=re.I).strip()
    return [x.strip() for x in re.split(r"\s+[-\u2013]\s+", s) if x.strip()]


def name_meta(stem, index=None):
    """(title, [authors]) from a file name: 'Author - Title', 'Author - Series 02 - Title', 'Title - Author' or
    'Title - Subtitle - Author'. The end that is an author in the library, or looks like a person's name while
    the other end doesn't, is the author; otherwise the first part."""
    parts = name_parts(stem)
    if len(parts) < 2:
        return (parts[0] if parts else stem), []
    known = index.authors if index else set()

    def is_known(side):
        return any(person_key(x) in known for x in split_authors(side))
    first, last = parts[0], parts[-1]
    fk, lk = is_known(first), is_known(last)
    if (lk and not fk) or (not fk and not lk and looks_person(last) and not looks_person(first)):
        return " - ".join(parts[:-1]), split_authors(last)
    if len(parts) >= 3 and re.search(r"\d+(\.\d+)?$", parts[1]):         # Author - Series 02 - Title
        return " - ".join(parts[2:]), split_authors(first)
    return " - ".join(parts[1:]), split_authors(first)


STOP = {"the", "a", "an", "of", "and", "in", "on", "to", "for", "with", "at", "from", "book", "part", "vol", "volume"}


def looks_person(s):
    """'Patricia A McKillip', 'J. R. R. Tolkien', 'Terry Pratchett and Neil Gaiman' - not 'The Spear of the Sun'."""
    parts = split_authors(str(s or ""))
    if not parts:
        return False
    for p in parts:
        w = p.replace(".", ". ").split()
        if not 2 <= len(w) <= 5 or not all(x[:1].isupper() for x in w):
            return False
        if w[0] in ("A", "An", "The"):
            return False
        if {x.lower().strip(".,") for x in w if len(x.strip(".,")) > 1} & STOP:
            return False
    return True


def identify(path, index=None):
    """(title, authors, source) for one ebook file: the EPUB's own metadata, otherwise the file name."""
    if path.lower().endswith((".epub", ".kepub")):
        t, a = epub_meta(path)
        if t and a:
            return t, a, "epub"
    t, a = name_meta(os.path.splitext(os.path.basename(path))[0], index)
    return t, a, "file name"


def _walk(path):
    if os.path.isfile(path):
        yield path
        return
    for d, dirs, files in os.walk(path):
        dirs[:] = [x for x in dirs if not SKIP_RE.search(x)]
        for f in files:
            yield os.path.join(d, f)


def ebook_files(local, formats):
    """{book stem key: best file} - one file per book, by the preferred formats order."""
    order = [f.lower().lstrip(".") for f in formats]
    groups = defaultdict(list)
    for f in _walk(local):
        ext = os.path.splitext(f)[1].lower().lstrip(".")
        if ext in order and not SKIP_RE.search(os.path.basename(f)):
            groups[fold(os.path.splitext(os.path.basename(f))[0])].append(f)
    return {k: sorted(v, key=lambda f: order.index(os.path.splitext(f)[1].lower().lstrip(".")))
            for k, v in groups.items()}


def ready(local, item, settle):
    if not path_exists(local):
        return False, "not in the download folder yet"
    size, newest = 0, 0.0
    for f in _walk(local):
        n = os.path.basename(f)
        if TEMP_RE.search(n):
            return False, "still syncing (temporary files present)"
        if SKIP_RE.search(n):
            continue
        st = os.stat(f)
        size += st.st_size
        newest = max(newest, st.st_mtime)
    want = int(item.get("size") or 0)
    if size < want:
        return False, f"still syncing ({size / 2**20:.0f} of {want / 2**20:.0f} MB)"
    if time.time() - newest < settle * 60:
        return False, "files changed in the last few minutes"
    return True, ""


def hand_over(src, ingest, mode, add_to=None):
    """Put one file in CWA's ingest folder: written as .part, then renamed (CWA ignores .part files).
    add_to: a book id to add the file to as a new format (CWA's .cwa.json add_format sidecar)."""
    name = os.path.basename(src)
    dst = os.path.join(ingest, name)
    n = 1
    while os.path.exists(dst) or os.path.exists(dst + ".part"):
        stem, ext = os.path.splitext(name)
        dst = os.path.join(ingest, f"{stem} ({n}){ext}")
        n += 1
    tmp = dst + ".part"
    linked = False
    try:
        if mode == "hardlink":
            try:
                os.link(src, tmp)
                linked = True
            except OSError:
                shutil.copyfile(src, tmp)
        else:
            shutil.copyfile(src, tmp)
        if os.path.getsize(tmp) != os.path.getsize(src):
            raise IntakeError("copy incomplete")
        if add_to is not None:                  # the sidecar must be there before CWA sees the book
            with open(dst + ".cwa.json", "w", encoding="utf-8") as f:
                json.dump({"action": "add_format", "book_id": int(add_to)}, f)
        os.rename(tmp, dst)
    except BaseException:
        for p in (tmp, dst + ".cwa.json"):
            if os.path.exists(p):
                os.remove(p)
        raise
    return os.path.basename(dst), linked


def after_import(dc, item, ic, rec, dry=False):
    ai = ic.get("after_import") or {}
    if not ai:
        return
    tags = list(ai.get("tags") or [])
    tracker = item.get("tracker") or ""
    tags += [tag for dom, tag in (ai.get("tracker_tags") or {}).items() if dom.lower() in tracker.lower()]
    tags = [x for x in dict.fromkeys(tags) if x not in set(item.get("tags") or [])]
    cat = ai.get("category") if item.get("category") != ai.get("category") else None
    if dry:
        if tags or cat:
            log.info("[dry-run] ebooks: %s: '%s'%s%s", dc.label, item.get("name"), f" tag {', '.join(tags)}" if tags else "",
                     f", category -> {cat}" if cat else "")
        return
    try:
        dc.finish(item, tags, cat)
        rec["after_import"] = "done"
    except IntakeError as e:
        rec["after_import"] = "pending"
        log.warning("ebooks: %s update for '%s' failed (retried next check): %s", dc.label, item.get("name"), e)


def run_intake(ec, state, dry, notifier=None):
    """Hand finished ebook downloads to CWA. Returns how many books were handed over."""
    ic = {**INTAKE_DEFAULTS, **(ec.get("intake") or {})}
    if not ic.get("enabled", True):
        return 0
    ingest = ec["ingest_folder"]
    if not os.path.isdir(ingest):
        raise IntakeError(f"CWA's ingest folder '{ingest}' isn't visible in the container (mount it)")
    done = state.data.setdefault("ebook_intake", {})
    dc = clients.make(ic["client"])
    items = dc.items(ic["category"])
    for it in items:
        if done.get(it["id"], {}).get("after_import") == "pending" and not dry:
            after_import(dc, it, ic, done[it["id"]])
    todo = [it for it in items if it["done"] and done.get(it["id"], {}).get("status") not in FINAL]
    if not todo:
        return 0
    pm = PathMap(ic.get("path_map"))
    index = Index(load_books(ec["library"]))
    placed, lines = 0, {"import": [], "review": []}
    for it in todo:
        if placed >= ic["max_per_run"]:
            log.info("ebooks: max_per_run reached; the rest next time")
            break
        label, h = it.get("name") or it["id"], it["id"]
        local = pm.local(it["path"])
        ok, why = ready(local, it, ic["settle_minutes"])
        if not ok:
            if done.get(h, {}).get("detail") != why:
                log.info("ebooks: waiting for '%s': %s", label, why)
                if not dry:
                    done[h] = {"name": label, "status": "waiting", "detail": why, "at": time.time()}
            continue
        groups = ebook_files(local, ic["formats"])
        if not groups:
            log.info("ebooks: '%s' has no ebook files in the formats you take: needs review", label)
            if not dry:
                done[h] = {"name": label, "status": "review", "detail": "no ebook files in the formats you take",
                           "at": time.time()}
                lines["review"].append(f"🔎 **{label}** has no ebook files. Review it in shelfkeeper (Ebooks).")
            continue
        books, review = [], []
        for files in groups.values():
            best = files[0]
            title, authors, source = identify(best, index)
            have = index.find(title, authors)
            if not have and source == "file name" and len(authors) == 1:     # "Title - Author", as Calibre names files
                have = index.find(authors[0], [title])
                if have:
                    title, authors = have["title"], have["authors"]
            entry = {"file": os.path.relpath(best, local) if os.path.isdir(local) else os.path.basename(best),
                     "title": title, "authors": authors, "source": source}
            if have and have["id"] is None:
                entry.update(action="review", book_id=None, book=f"{have['title']} (handed to CWA in this check)")
                review.append(entry)
            elif have:
                own = {f["format"] for f in have["formats"]}
                new = next((f for f in files if os.path.splitext(f)[1].lower().lstrip(".") not in own), None)
                if new and ic["add_formats"]:
                    entry.update(file=os.path.relpath(new, local) if os.path.isdir(local) else os.path.basename(new),
                                 action="add_format", book_id=have["id"], book=have["title"])
                    books.append((new, entry, have))
                else:
                    entry.update(action="review", book_id=have["id"], book=have["title"])
                    review.append(entry)
            else:
                entry["action"] = "new"
                books.append((best, entry, None))
        if not books:
            detail = "already in the library" if review else "nothing to import"
            log.warning("ebooks: '%s' is already in the library (%s): needs review", label,
                        "; ".join(f"book {e['book_id']} {e['book']}" for e in review))
            if not dry:
                done[h] = {"name": label, "status": "review", "detail": detail, "books": review, "at": time.time()}
                lines["review"].append(f"🔎 **{label}** is already in the library. Nothing was handed to CWA; "
                                       "review it in shelfkeeper (Ebooks).")
            continue
        for src, e, have in books:
            ext = os.path.splitext(src)[1].lower().lstrip(".")
            if have is not None:
                have["formats"].append({"format": ext, "file": src, "size": 0, "exists": True})
            else:
                index.add({"id": None, "title": e["title"], "authors": e["authors"], "formats": [{"format": ext}]})
        if dry:
            for src, e, _ in books:
                log.info("[dry-run] ebooks: %s -> CWA ingest: %s%s", label, os.path.basename(src),
                         f" (adds {os.path.splitext(src)[1].lstrip('.').upper()} to book {e['book_id']} {e['book']})"
                         if e["action"] == "add_format" else f" ({e['title']} / {', '.join(e['authors']) or 'author unknown'})")
            after_import(dc, it, ic, {}, dry=True)
            placed += len(books)
            continue
        try:
            for src, e, _ in books:
                e["ingest_name"], e["linked"] = hand_over(src, ingest, ic["mode"],
                                                          e["book_id"] if e["action"] == "add_format" else None)
        except (OSError, IntakeError) as err:
            log.error("ebooks: '%s' failed: %s", label, err)
            done[h] = {"name": label, "status": "error", "detail": str(err)[:200], "at": time.time()}
            continue
        status = "format_added" if all(e["action"] == "add_format" for _, e, _ in books) else "imported"
        done[h] = {"name": label, "status": status, "books": [e for _, e, _ in books] + review, "at": time.time()}
        after_import(dc, it, ic, done[h])
        state.save()
        for src, e, _ in books:
            what = (f"adds {os.path.splitext(src)[1].lstrip('.').upper()} to *{e['book']}*" if e["action"] == "add_format"
                    else f"*{e['title']}*" + (f" by {', '.join(e['authors'])}" if e["authors"] else ""))
            log.info("ebooks: %s -> CWA: %s", label, what.replace("*", ""))
            lines["import"].append(f"📚 **{label}** → CWA: {what}")
        placed += len(books)
    n = notifier or Notifier(None, dry)
    for event, ls in lines.items():
        n.send(event, ls, title=f"shelfkeeper: ebooks: {'imported' if event == 'import' else 'needs review'}")
    return placed


def resolve(cfg, state, h, action):
    """Settle an ebook download waiting for review: keep | retry | ignore."""
    done = state.data.setdefault("ebook_intake", {})
    rec = done.get(h)
    if not rec or rec.get("status") != "review":
        raise IntakeError("that download isn't waiting for review")
    if action == "retry":
        del done[h]
    elif action == "ignore":
        rec.update(status="ignored", at=time.time())
    elif action == "keep":
        ic = {**INTAKE_DEFAULTS, **((cfg.ebooks or {}).get("intake") or {})}
        if "client" not in ic:
            raise IntakeError("ebooks.intake has no client")
        dc = clients.make(ic["client"])
        it = next((x for x in dc.items(ic["category"]) if x["id"] == h), None)
        if it is None:
            raise IntakeError(f"the download is no longer in category '{ic['category']}'")
        after_import(dc, it, ic, rec)
        if rec.get("after_import") == "pending":
            raise IntakeError(f"{dc.label} couldn't be updated; try again")
        rec.update(status="kept", at=time.time())
    else:
        raise IntakeError(f"unknown action '{action}'")
    log.info("ebooks: '%s' reviewed: %s", rec.get("name"), action)
    state.save()


def pending(ec, state):
    """What the client has in the ebook category that isn't handed over yet."""
    ic = {**INTAKE_DEFAULTS, **(ec.get("intake") or {})}
    done = state.data.get("ebook_intake") or {}
    rows = []
    for it in clients.make(ic["client"]).items(ic["category"]):
        if (done.get(it["id"]) or {}).get("status") in FINAL:
            continue
        rows.append({"name": it.get("name"), "done": it["done"], "progress": it.get("progress"),
                     "state": it.get("state"), "size": it.get("size"), "detail": (done.get(it["id"]) or {}).get("detail")})
    return rows


def history(state_data):
    rows = [{"id": h, **v} for h, v in (state_data.get("ebook_intake") or {}).items()]
    return sorted(rows, key=lambda r: -(r.get("at") or 0))
