"""Intake: put finished audiobook downloads into the library.

Watches one category of a download client (qBittorrent, Transmission, Deluge, rTorrent,
SABnzbd, NZBGet; see clients.py) or a plain watch folder. When a download there has
finished and its files are
complete in the download folder this container can see (for example after a sync tool
has copied them from a seedbox), the book is copied into

    <library>/<Author>/<download folder name>

using the naming style the library already has:
  * an existing author folder is reused when the name matches loosely
    ("J.N. Chaney" = "J. N. Chaney" = "jn chaney"), including multi-author folders;
  * a new author folder follows the library's style for several authors ("A, B" or the
    first author only), for initials ("A.B." or "A. B."), and for characters that can't
    be used in file names (":" -> "꞉", "?" -> "_" by default);
  * if the author folder already has a subfolder for the book's series, the book goes in it;
  * books whose author can't be worked out go to an "unknown" folder (default "_unorganized").

The author is reconciled from two sources: Audible's public catalog (looked up by ASIN or
title, and accepted only when it agrees with the files) and the download itself
(.opf / metadata.json, audio tags). An author folder that already exists for either wins;
otherwise a new folder takes the most trusted spelling (Audible, then the files).
(MyAnonamouse support was removed in 1.6.0: MAM's rule 1.7 doesn't allow AI-written tools.) Last resort: the download name matched against the
authors already in the library.

Downloads are copied (default), so seeding and syncing are not disturbed; mode: move
renames instead. Every import is recorded in state.json under "intake" and is never
repeated, even if you later move or delete the book.
"""
import json
import logging
import os
import re
import shutil
import time
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter
from difflib import SequenceMatcher

import requests

from . import clients, convert
from .clients import IntakeError
from .folders import PathMap, path_exists
from .notify import Notifier, TITLES

log = logging.getLogger("shelfkeeper.intake")

AUDIO_EXT = {".m4b", ".mp3", ".m4a", ".aac", ".flac", ".opus", ".ogg", ".oga", ".wma", ".mp4", ".wav"}
SKIP_RE = re.compile(r"(^\.syncthing\..*\.tmp$|^~syncthing~.*\.tmp$|^\.stfolder$|^@eaDir$|^\.DS_Store$|"
                     r"^Thumbs\.db$|\.!qB$|\.part$|\.parts$)", re.I)
TEMP_RE = re.compile(r"(^\.syncthing\..*\.tmp$|^~syncthing~.*\.tmp$|\.!qB$|\.part$)", re.I)
DEFAULTS = {
    "enabled": True,
    "category": "audiobooks",
    "interval_minutes": 10,
    "settle_minutes": 5,
    "mode": "hardlink",              # hardlink (default; copies across file systems) | copy | move
    "unknown_author_folder": "_unorganized",
    "multi_author": "auto",          # auto (library's majority) | combined | first
    "initials": "auto",              # auto | compact ("J.R.R.") | spaced ("J. R. R.") | keep
    "nest_series": True,
    "folder_name": "title",          # title (Audible's, else the files' album tag, else the cleaned download name)
                                     #   | download (the download's own name, as before 1.9.6)
    "audible_region": "us",          # Audible catalog used to confirm authors and series; null = off
    "max_per_run": 20,
    "match": True,                   # check volume, length and other regions before trusting Audible (editions.py)
    "ask_artwork": False,            # wait for your choice of custom artwork before importing (finish.py)
    "replace": {":": "꞉", "?": "_", "*": "_", '"': "'", "<": "_", ">": "_", "|": "_", "\\": "-", "/": "-"},
}
INTAKE_KEYS = set(DEFAULTS) | {"client", "qbittorrent", "path_map", "library_path", "discord_webhook", "mam", "after_import",
                               "convert"}
AFTER_KEYS = {"category", "tags", "tracker_tags"}
AUDIBLE_HOSTS = {"us": "api.audible.com", "uk": "api.audible.co.uk", "ca": "api.audible.ca", "au": "api.audible.com.au",
                 "de": "api.audible.de", "fr": "api.audible.fr", "it": "api.audible.it", "es": "api.audible.es",
                 "jp": "api.audible.co.jp", "in": "api.audible.in"}
FINAL = {"imported", "unorganized", "review", "kept", "ignored"}   # not looked at again by the check


def check_config(ic, where, config_error):
    """Validate libraries.<name>.intake; raises config_error."""
    if not isinstance(ic, dict):
        raise config_error(f"{where}: expected a mapping")
    extra = set(ic) - INTAKE_KEYS
    if extra:
        raise config_error(f"{where}: unknown key(s) {sorted(extra)}; allowed: {sorted(INTAKE_KEYS)}")
    if ("client" in ic) == ("qbittorrent" in ic):
        raise config_error(f"{where}: set client (type: {' | '.join(clients.TYPES)}, ...); "
                           "qbittorrent: {...} still works for qBittorrent")
    if "qbittorrent" in ic:
        if not isinstance(ic["qbittorrent"], dict) or "type" in ic["qbittorrent"]:
            raise config_error(f"{where}.qbittorrent: expected url and api_key (or username and password)")
        clients.check_client({"type": "qbittorrent", **ic["qbittorrent"]}, f"{where}.qbittorrent", config_error)
    else:
        clients.check_client(ic["client"], f"{where}.client", config_error)
    if ic.get("path_map") is not None and not isinstance(ic["path_map"], dict):
        raise config_error(f"{where}.path_map: expected 'download client path: container path' pairs")
    ai = ic.get("after_import")
    if ai is not None:
        if not isinstance(ai, dict) or set(ai) - AFTER_KEYS:
            raise config_error(f"{where}.after_import: allowed keys {sorted(AFTER_KEYS)}")
        if ai.get("tracker_tags") is not None and not isinstance(ai["tracker_tags"], dict):
            raise config_error(f"{where}.after_import.tracker_tags: expected 'tracker domain: tag' pairs")
    choices = {"mode": ("copy", "hardlink", "move"), "multi_author": ("auto", "combined", "first"),
               "initials": ("auto", "compact", "spaced", "keep"), "folder_name": ("title", "download")}
    for k, allowed in choices.items():
        if k in ic and ic[k] not in allowed:
            raise config_error(f"{where}.{k} must be one of {list(allowed)}")
    if ic.get("audible_region") not in (None, *AUDIBLE_HOSTS):
        raise config_error(f"{where}.audible_region must be one of {sorted(AUDIBLE_HOSTS)} or null")
    convert.check_config(ic.get("convert"), f"{where}.convert", config_error)
    from . import editions, finish                                   # late: they import this module
    editions.check_config(ic.get("match"), f"{where}.match", config_error)
    finish.check_ask(ic.get("ask_artwork"), f"{where}.ask_artwork", config_error)
    if ic.get("mam") is not None:
        raise config_error(f"{where}.mam: MyAnonamouse support was removed in shelfkeeper 1.6.0 - MAM's rule 1.7 "
                           "doesn't allow AI-written tools to use its site or API. Delete the mam setting "
                           "(and MAM_ID from .env).")
    for k in ("interval_minutes", "settle_minutes", "max_per_run"):
        if k in ic and (not isinstance(ic[k], int) or ic[k] < 0):
            raise config_error(f"{where}.{k} must be a whole number")
    if "replace" in ic and not isinstance(ic["replace"], dict):
        raise config_error(f"{where}.replace: expected 'character: replacement' pairs")


def client_config(ic):
    """intake.client, or the older intake.qbittorrent written as a client."""
    return ic["client"] if "client" in ic else {"type": "qbittorrent", **ic["qbittorrent"]}


# ------------------------------------------------------------- Audible --
ROLE_RE = re.compile(r"\s*[-–(,]\s*(translator|translated by|editor|edited by|foreword|introduction|illustrator|"
                     r"adaptation|adapted by|contributor|afterword)\b.*$", re.I)


class Audible:
    """Audible's public catalog (no login): authors, narrators and series for a title or an ASIN."""

    def __init__(self, region="us", timeout=20):
        self.base = f"https://{AUDIBLE_HOSTS[region]}/1.0/catalog/products"
        self.timeout = timeout
        self.groups = "contributors,series,product_desc,product_attrs"

    @staticmethod
    def _parse(p):
        if not p or not p.get("title"):
            return None
        authors = [ROLE_RE.sub("", a.get("name", "")).strip() for a in p.get("authors") or []]
        series = [s.get("title") for s in p.get("series") or [] if s.get("title")]
        seq = next((s.get("sequence") for s in p.get("series") or [] if s.get("title")), None)
        return {"asin": p.get("asin"), "title": p["title"], "authors": [a for a in authors if a],
                "narrators": [n.get("name") for n in p.get("narrators") or [] if n.get("name")],
                "series": series[0] if series else None, "sequence": seq, "runtime": p.get("runtime_length_min"),
                "language": (p.get("language") or "").lower()}

    def by_asin(self, asin):
        try:
            r = requests.get(f"{self.base}/{asin}", params={"response_groups": self.groups}, timeout=self.timeout)
            return self._parse(r.json().get("product")) if r.status_code == 200 else None
        except (requests.RequestException, ValueError):
            return None

    def search(self, title, author=None, num=10):
        params = {"title": title, "num_results": num, "response_groups": self.groups}
        if author:
            params["author"] = author
        try:
            r = requests.get(self.base, params=params, timeout=self.timeout)
            return [x for x in (self._parse(p) for p in r.json().get("products") or []) if x] if r.status_code == 200 else []
        except (requests.RequestException, ValueError):
            return []


# ------------------------------------------------------------- names --
def _fold(s):
    s = unicodedata.normalize("NFKD", s.replace("꞉", ":"))
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def norm_person(name):
    """Loose key for one person: case, accents, dots and initial spacing don't matter."""
    s = re.sub(r"[^a-z0-9 ]+", " ", _fold(name).replace("&", " and "))
    words = s.split()
    out, run = [], ""
    for w in words:                    # "j r r tolkien" -> "jrr tolkien"
        if len(w) == 1:
            run += w
        else:
            if run:
                out.append(run)
                run = ""
            out.append(w)
    if run:
        out.append(run)
    return " ".join(out)


def split_authors(s):
    s = (s or "").strip()
    if not s:
        return []
    parts = [p.strip() for p in re.split(r"\s*(?:;|/|\s&\s|\band\b|,)\s*", s) if p.strip()]
    if "," in s and len(parts) == 2 and " " not in parts[0] and len(parts[1].split()) <= 2 \
            and ";" not in s and "&" not in s:
        parts = [f"{parts[1]} {parts[0]}"]          # "Sanderson, Brandon" -> "Brandon Sanderson"
    seen, out = set(), []
    for p in parts:
        k = norm_person(p)
        if k and k not in seen and k not in ("various", "various authors", "unknown", "unknown author"):
            seen.add(k)
            out.append(p)
    return out


def norm_text(s):
    return " ".join(re.sub(r"[^a-z0-9]+", " ", _fold(s)).split())


class LibraryStyle:
    """The author folders already in the library, and the naming habits they show."""

    def __init__(self, root, ic):
        self.root = root
        self.unknown = ic["unknown_author_folder"]
        self.single, self.combined = {}, {}
        compact = spaced = multi = 0
        names = []
        for d in sorted(os.listdir(root)):
            p = os.path.join(root, d)
            if not os.path.isdir(p) or d.startswith((".", "_", "@", "#")) or d in ("metadata",):
                continue
            names.append(d)
            people = split_authors(d)
            if not people:
                continue
            if len(people) == 1:
                self.single.setdefault(norm_person(people[0]), d)
            else:
                multi += 1
                self.combined.setdefault(frozenset(norm_person(a) for a in people), d)
            compact += len(re.findall(r"\b[A-Z]\.[A-Z]\.", d))
            spaced += len(re.findall(r"\b[A-Z]\. [A-Z]\.", d))
        self.count = len(names)
        self.initials = ic["initials"] if ic["initials"] != "auto" else ("spaced" if spaced > compact else "compact")
        self.multi = ic["multi_author"] if ic["multi_author"] != "auto" else ("combined" if multi >= 5 else "first")
        self.replace = ic["replace"]
        self._known = sorted(((k, v) for k, v in self.single.items() if len(k) >= 6),
                             key=lambda kv: -len(kv[0]))

    def find(self, authors):
        keys = [norm_person(a) for a in authors]
        if len(keys) > 1 and frozenset(keys) in self.combined:
            return self.combined[frozenset(keys)]
        if len(keys) == 1 and keys[0] in self.single:
            return self.single[keys[0]]
        if len(keys) > 1 and self.multi == "first" and keys[0] in self.single:
            return self.single[keys[0]]
        return None

    def known_in(self, text):
        """An existing author whose name appears in text (longest first)."""
        t = f" {norm_person(text)} "
        for k, folder in self._known:
            if f" {k} " in t:
                return folder
        return None

    def clean(self, name):
        for a, b in self.replace.items():
            name = name.replace(a, b)
        name = "".join(c for c in name if c >= " ")
        return " ".join(name.split()).strip(" .")[:180].rstrip(" .")

    def person(self, name):
        name = " ".join(name.split())
        if self.initials == "keep":
            return name
        # "J R R Tolkien" / "J.R.R. Tolkien" / "J. R. R. Tolkien" -> one style
        m = re.match(r"^((?:[A-Z]\.?\s*){1,4})(?=[A-Z][a-z])", name)
        if not m or not re.search(r"[A-Z]", m.group(1)):
            return name
        letters = re.findall(r"[A-Z]", m.group(1))
        if len(letters) == 1 and "." not in m.group(1):
            return name
        lead = ("".join(f"{c}." for c in letters) if self.initials == "compact"
                else " ".join(f"{c}." for c in letters))
        return f"{lead} {name[m.end():].strip()}"

    def folder_for(self, authors):
        """(folder name, existed)."""
        f = self.find(authors)
        if f:
            return f, True
        people = [self.person(a) for a in authors]
        name = ", ".join(people) if self.multi == "combined" else people[0]
        return self.clean(name), False

    def existing_copy(self, author_folder, book):
        """A folder with this book's name anywhere in the author folder (two levels deep), or None."""
        top = os.path.join(self.root, author_folder)
        key = norm_text(book)
        if not key or not os.path.isdir(top):
            return None
        for d in os.listdir(top):
            p = os.path.join(top, d)
            if not os.path.isdir(p) or d.startswith("@"):
                continue
            if norm_text(d) == key:
                return os.path.join(author_folder, d)
            for d2 in os.listdir(p):
                if norm_text(d2) == key and os.path.isdir(os.path.join(p, d2)):
                    return os.path.join(author_folder, d, d2)
        return None

    def series_folder(self, author_folder, series):
        """The series' folder in the author folder, or None. A folder with audio files (or CD 1, CD 2) right in it is a book (book 1 often
        has the series' name): a book put inside it would become part of that book in Audiobookshelf."""
        if not series:
            return None
        p = os.path.join(self.root, author_folder)
        if not os.path.isdir(p):
            return None
        key = norm_text(series)
        for d in os.listdir(p):
            f = os.path.join(p, d)
            if norm_text(d) == key and os.path.isdir(f) and \
                    not any(os.path.splitext(x)[1].lower() in AUDIO_EXT or re.match(r"(cd|dis[ck]) ?\d+$", x, re.I)
                            for x in os.listdir(f)):
                return d
        return None


# ------------------------------------------------- reading the download --
def _audio_files(path):
    if os.path.isfile(path):
        return [path] if os.path.splitext(path)[1].lower() in AUDIO_EXT else []
    out = []
    for d, dirs, files in os.walk(path):
        dirs[:] = sorted(x for x in dirs if not SKIP_RE.search(x))
        out += [os.path.join(d, f) for f in sorted(files) if os.path.splitext(f)[1].lower() in AUDIO_EXT]
    return out


def _from_opf(path):
    if not os.path.isdir(path):
        return [], None
    for d, _, files in os.walk(path):
        for f in files:
            if f.lower().endswith(".opf"):
                try:
                    root = ET.parse(os.path.join(d, f)).getroot()
                except (ET.ParseError, OSError):
                    continue
                authors, series = [], None
                for el in root.iter():
                    tag = el.tag.rsplit("}", 1)[-1]
                    role = next((v for k, v in el.attrib.items() if k.endswith("role")), "aut")
                    if tag == "creator" and (el.text or "").strip() and role == "aut":
                        authors.append(el.text.strip())
                    if tag == "meta" and el.attrib.get("name") == "calibre:series":
                        series = el.attrib.get("content")
                if authors:
                    return authors, series
        break
    return [], None


def _from_abs_json(path):
    p = os.path.join(path, "metadata.json") if os.path.isdir(path) else None
    if not p or not os.path.isfile(p):
        return [], None
    try:
        with open(p, encoding="utf-8") as f:
            m = json.load(f)
    except (OSError, ValueError):
        return [], None
    authors = [a if isinstance(a, str) else a.get("name", "") for a in m.get("authors") or []]
    series = m.get("series") or []
    s = series[0] if series else None
    if isinstance(s, dict):
        s = s.get("name")
    elif isinstance(s, str):
        s = re.sub(r"\s*#\s*[\d.]+$", "", s)
    return [a for a in authors if a], s


def _tags(path):
    """(authors, narrators, series, album) from the first audio file's tags."""
    try:
        import mutagen
    except ImportError:
        return [], [], None, None
    for f in _audio_files(path)[:3]:
        try:
            m = mutagen.File(f, easy=True)
        except Exception:  # noqa: BLE001  - broken files just have no tags
            m = None
        if not m or not m.tags:
            continue

        def first(*keys):
            for k in keys:
                v = m.tags.get(k)
                if v:
                    return str(v[0]).strip()
            return ""
        narr = split_authors(first("composer", "performer"))
        raw = first("albumartist") or first("artist")
        nk = {norm_person(n) for n in narr}
        authors = [a for a in split_authors(raw) if norm_person(a) not in nk] or split_authors(raw)
        series = None
        try:                              # series is in a free-form tag, not in the "easy" set
            full = mutagen.File(f)
            for k in ("----:com.apple.iTunes:SERIES", "TXXX:SERIES", "TXXX:MVNM", "\xa9mvn", "series", "SERIES"):
                if full and full.tags and k in full.tags:
                    v = full.tags[k]
                    v = v[0] if isinstance(v, list) else getattr(v, "text", [v])[0]
                    series = v.decode() if isinstance(v, bytes) else str(v)
                    break
        except Exception:  # noqa: BLE001
            pass
        return authors, narr, series, first("album")
    return [], [], None, None


JUNK = re.compile(r"\[[^\]]*\]|\([^)]*\)|\{[^}]*\}|\b(m4b|mp3|aac|flac|unabridged|abridged|audiobook|retail|"
                  r"\d{2,3}k(bps)?|\d{3,4}p)\b", re.I)


def _from_name(name, style):
    m = re.search(r"\bby\s+(.+?)\s*(?:[\[({]|-|$)", name, re.I)
    if m:
        f = style.find(split_authors(m.group(1)))
        if f:
            return f
    for seg in re.split(r"\s+-\s+|\s*-(?=\d{4}-)", name):
        f = style.find(split_authors(seg))
        if f:
            return f
    return style.known_in(name)


def title_candidates(name):
    """Possible titles in a download name: each ' - ' part, and the part before ' by '."""
    s = os.path.splitext(name)[0] if re.search(r"\.(m4b|mp3|m4a)$", name, re.I) else name
    if " " not in s:
        s = s.replace("_", " ").replace(".", " ")
    s = re.sub(r"\s+by\s+.*$", "", JUNK.sub(" ", s), flags=re.I)
    parts = [" ".join(p.split()) for p in re.split(r"\s+-\s+|\s*-(?=\d{4}-)|(?<=\d{4})-", s)]
    parts = [re.sub(r"\s+\d{4}$", "", p) for p in parts if len(p) >= 3 and not re.fullmatch(r"\d{4}", p)]
    return sorted(set(parts), key=lambda p: parts.index(p))[:3]


def _same_title(a, b):
    a, b = norm_text(a), norm_text(b)
    return bool(a and b) and (a == b or a.startswith(b + " ") or b.startswith(a + " ")
                               or SequenceMatcher(None, a, b).ratio() >= 0.85)


GENERIC = set("a an the of and in to by for with book books volume volumes vol part parts novel novella story stories series "
              "saga trilogy cycle litrpg gamelit unabridged abridged audiobook edition".split())


def same_short_title(a, b):
    """Same words before the ':' ('Vortena' and 'Vortena: Everybody Loves Large Chests, Vol. 5'). When both go on after
    it, they must share a word there: 'Star Wars: Choices of One' isn't 'Star Wars: Specter of the Past'."""
    def cut(t):
        head, _, rest = (t or "").replace("\ua789", ":").partition(":")
        return norm_text(head), {w for w in norm_text(rest).split() if w not in GENERIC and not w.isdigit()}
    (ha, ra), (hb, rb) = cut(a), cut(b)
    return bool(ha) and ha == hb and (not ra or not rb or bool(ra & rb))


def _overlap(a, b):
    return bool({norm_person(x) for x in a} & {norm_person(x) for x in b})


def audible_match(aud, titles, authors=(), asins=()):
    """The Audible product for this book, or None. With known authors, it must share one."""
    if aud is None:
        return None
    if hasattr(aud, "match"):                              # editions.Finder: volume, length and region are checked too
        return aud.match([t for t in titles if t], list(authors), [a for a in asins if a])
    for asin in [a for a in asins if a]:
        p = aud.by_asin(asin)
        if p and (not authors or _overlap(p["authors"], authors)):
            return p
    for title in [t for t in titles if t][:3]:
        for p in aud.search(title, authors[0] if authors else None)[:10]:
            if _same_title(p["title"], title) and (not authors or _overlap(p["authors"], authors)):
                return p
    return None


def identify(path, name, style, ic, aud=None):
    """Reconcile the author from Audible and the files.
    -> (author folder or None, source, authors, series, details)"""
    found = {}                                          # source -> authors, in order of trust
    series, titles, asins = None, [], []
    for src, fn in (("opf", _from_opf), ("metadata.json", _from_abs_json)):
        a, s_ = fn(path)
        if a:
            found.setdefault("files", [p for x in a for p in split_authors(x)])
        series = series or s_
    tag_authors, _, s_, album = _tags(path)
    if tag_authors:
        found.setdefault("files", tag_authors)
    series = series or s_
    titles += [album] + title_candidates(name)
    known = next((v for v in found.values() if v), [])
    a = audible_match(aud, titles, known, asins)
    if a and not known and not (getattr(aud, "result", None) or {"sure": True})["sure"]:
        a = None                                       # nobody to confirm the author with, and the length doesn't fit
    if a and a["authors"]:
        found = {"Audible": a["authors"], **found}
        series = a["series"] or series
    details = {k: v for k, v in found.items() if v}
    if album:
        details["Album tag"] = album
    if a:
        details["Audible ASIN"] = a["asin"]
        if a.get("title"):
            details["Audible title"] = a["title"]
    rules = getattr(style, "rules", None)
    if rules is not None and rules.active:
        # libraries.<name>.authors: roles out, main author first; teams and anthologies get their folder
        found = {k: rules.order(v) for k, v in found.items() if v}
        rules.here = rules.here_name = None                   # a new book: no folder of its own yet
        fr = rules.franchise_for([x for v in found.values() for x in v], [series] if series else [],
                                 [details.get("Audible title"), album] + titles)
        if fr:                                              # authors.franchises: its franchise folder
            return style.clean(fr), "franchise", next(iter(found.values()), []), series, details
        for src, authors in found.items():
            if rules.unclear(authors) and not style.find(authors):
                # co-authors and no way to tell who leads: the unknown-author folder until you decide
                details["Co-authors"] = "unclear which one leads: " + ", ".join(authors)
                return None, "co-authors unclear", authors, series, details
            special = rules.special_folder(authors)
            if special:
                return style.clean(special), src, authors, series, details
            lead = rules.pair_lead(authors)
            if lead:                                        # authors.primary: the lead's own folder, never a shared one
                return style.folder_for([lead])[0], src, authors, series, details
    # an author folder that already exists wins, whichever trusted source names it
    for src, authors in found.items():
        if authors and style.find(authors):
            return style.find(authors), src, authors, series, details
    f = _from_name(name, style)
    if f:
        return f, "name", [f], series, details
    for src, authors in found.items():          # nothing in the library yet: new folder, best source's spelling
        if authors:
            return style.folder_for(authors)[0], src, authors, series, details
    return None, "unknown", [], series, details


def _strip_author_prefix(book, names):
    """'Martha Wells - All Systems Red' -> 'All Systems Red' when the part before the dash is the author
    (or the author folder). Anything else is kept as it is."""
    m = re.match(r"^(.+?)\s+[-–—]\s+(.+)$", book)
    if not m:
        return book
    lead = norm_person(m.group(1))
    if lead and any(lead == norm_person(n) for n in names if n):
        return m.group(2).strip() or book
    return book


TITLE_NOISE = re.compile(r"\s*[\(\[]\s*(un)?abridged(\s+edition)?\s*[\)\]]|\s*\[[A-Z0-9]{10}\]", re.I)


def book_title(details, name, people):
    """The title for the book's folder: Audible's, else the album tag, else the download name without
    the author, [ASIN], bitrate and the like. None when nothing usable is left."""
    for t in (details.get("Audible title"), details.get("Album tag")):
        t = TITLE_NOISE.sub("", t or "").strip()
        if len(t) >= 2 and not re.fullmatch(r"(audiobook|unknown|untitled)", t, re.I):
            return t
    s = os.path.splitext(name)[0] if re.search(r"\.(m4b|mp3|m4a)$", name, re.I) else name
    if " " not in s:
        s = s.replace("_", " ").replace(".", " ")
    s = " ".join(JUNK.sub(" ", s).split()).strip(" -_")
    s = _strip_author_prefix(s, people)
    return s if len(s) >= 2 else None


def plan_book(local, label, style, ic, aud=None, strip_author=False):
    """Where a download or folder would go in the library (style.root), and why.
    strip_author: drop a leading 'Author - ' from the book folder's name (it's already in the author folder)."""
    folder, source, authors, series, details = identify(local, label, style, ic, aud)
    unknown = folder is None
    if unknown:
        folder = style.clean(ic["unknown_author_folder"])
    book = style.clean(os.path.splitext(label)[0] if os.path.isfile(local) else os.path.basename(local))
    as_named = book
    if strip_author and not unknown:
        book = _strip_author_prefix(book, [folder, *authors])
    if ic.get("folder_name", "title") == "title":
        # the book's title, not the release name: 'Blessed by Death꞉ An Archmage's Second Life', not
        # 'Blessed by Death_ An Archmage's Second Life [B0HBHZX2QN]'. Only the new folder is named; the
        # download itself is never renamed.
        named = book_title(details, as_named, [folder, *authors])
        if named:
            book = style.clean(named)
    parts = [folder]
    sub = None if unknown or not ic["nest_series"] else style.series_folder(folder, series)
    if sub:
        parts.append(sub)
    parts.append(book)
    new_author = not unknown and not os.path.isdir(os.path.join(style.root, folder))
    how = ("co-authors: unclear which one leads" if source == "co-authors unclear" else
           "franchise folder (authors.franchises)" if source == "franchise" else
           "author not found" if unknown else f"author from {source}") + \
        (", new author folder" if new_author and source != "franchise" else "") + (", series folder" if sub else "")
    return {"parts": parts, "dest": os.path.join(style.root, *parts), "rel": os.path.join(*parts),
            "title": details.get("Audible title") or as_named, "unknown": unknown, "source": source, "authors": authors, "series": series, "details": details,
            "new_author": new_author, "how": how,
            "dup": None if unknown else style.existing_copy(folder, book)
            or (style.existing_copy(folder, as_named) if as_named != book else None)}


def hardlinked(path):
    """True when any audio file in path (a file or folder) has another hardlink, e.g. the download
    it was linked from. Writing into such a file changes the download too."""
    if os.path.isfile(path):
        return os.stat(path).st_nlink > 1
    for root, _dirs, files in os.walk(path):
        for f in files:
            if os.path.splitext(f)[1].lower() not in AUDIO_EXT:
                continue
            try:
                if os.lstat(os.path.join(root, f)).st_nlink > 1:
                    return True
            except OSError:
                pass
    return False


def place(local, dest, mode):
    """Put a file or folder at dest: copy | hardlink | move. Never half there under its real name.
    Returns True when the result shares files with the source (hardlinked)."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if mode == "move":
        try:
            os.rename(local, dest)
        except OSError:
            _copy(local, dest)
            shutil.rmtree(local) if os.path.isdir(local) else os.remove(local)
    else:
        _copy(local, dest, link=mode == "hardlink")
    return mode == "hardlink" and hardlinked(dest)


def place_converted(local, dest, mode, pl, meta, filename, timeout_minutes):
    """Like place, but the audio becomes one new m4b (convert.build); other files (cover, .opf...)
    are linked / copied as usual. The download's audio is kept, except with mode: move."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = _partial(dest)
    if os.path.exists(tmp):
        shutil.rmtree(tmp)
    os.makedirs(tmp)
    fn = _link_or_copy if mode == "hardlink" else shutil.copyfile
    try:
        if os.path.isdir(local):
            for f in _walk_files(local):
                base = os.path.basename(f)
                if SKIP_RE.search(base) or os.path.splitext(base)[1].lower() in AUDIO_EXT:
                    continue
                to = os.path.join(tmp, os.path.relpath(f, local))
                os.makedirs(os.path.dirname(to), exist_ok=True)
                fn(f, to)
        convert.build(pl, os.path.join(tmp, filename), meta, convert.find_cover(local), timeout_minutes)
        os.rename(tmp, dest)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    if mode == "move":
        shutil.rmtree(local) if os.path.isdir(local) else os.remove(local)
    return hardlinked(dest)


_ffmpeg_warned = []


def plan_convert(local, p, ic, api, name, label):
    """-> a convert plan, or None (not needed, off, or can't)."""
    cc = convert.settings(ic.get("convert"))
    afiles = _audio_files(local)
    if not cc["enabled"] or not convert.needed(afiles):
        return None
    if not convert.available():
        if not _ffmpeg_warned:
            _ffmpeg_warned.append(1)
            log.warning("intake: ffmpeg isn't installed, so downloads aren't converted to m4b "
                        "(it is in the shelfkeeper image)")
        return None
    try:
        pl = convert.plan(local, afiles, cc, api, (p["details"] or {}).get("Audible ASIN"))
    except convert.ConvertError as e:
        log.warning("[%s] intake: can't convert '%s' to m4b (%s); it's imported as it is", name, label, e)
        return None
    pl["timeout"] = cc["timeout_minutes"]
    return pl


def _meta_for(p, style):
    title = p.get("title") or p["parts"][-1]
    authors = ", ".join(p.get("authors") or [])
    return ({"title": title, "album": title, "artist": authors, "album_artist": authors},
            (style.clean(title).strip(" .") or "book")[:150] + ".m4b")


# ------------------------------------------------------------- the step --
def _walk_files(path):
    if os.path.isfile(path):
        yield path
        return
    for d, dirs, files in os.walk(path):
        dirs[:] = [x for x in dirs if not SKIP_RE.search(x)]
        for f in files:
            yield os.path.join(d, f)


def _ready(local, t, settle):
    """(ready, reason)."""
    if not path_exists(local):
        return False, "not in the download folder yet"
    size, newest = 0, 0.0
    for f in _walk_files(local):
        n = os.path.basename(f)
        if TEMP_RE.search(n):
            return False, "still syncing (temporary files present)"
        if SKIP_RE.search(n):
            continue
        st = os.stat(f)
        size += st.st_size
        newest = max(newest, st.st_mtime)
    want = int(t.get("size") or 0)
    if size < want:
        return False, f"still syncing ({size / 2**20:.0f} of {want / 2**20:.0f} MB)"
    if time.time() - newest < settle * 60:
        return False, "files changed in the last few minutes"
    return True, ""


_link_warned = set()


def _link_or_copy(a, b):
    """Hardlink a to b; copy when they're on different file systems (or links aren't supported)."""
    try:
        os.link(a, b)
    except OSError as e:
        key = os.path.dirname(os.path.dirname(b))
        if key not in _link_warned:
            _link_warned.add(key)
            log.info("intake: can't hardlink into %s (%s), copying instead", key, e.strerror or e)
        shutil.copyfile(a, b)


def _partial(dst):
    """the temporary name a book is built under before it's renamed into place: hidden (a leading dot), so
    Audiobookshelf's scanner doesn't take the half-copied folder for a new book (it ignores dot folders)"""
    return os.path.join(os.path.dirname(dst), "." + os.path.basename(dst) + ".shelfkeeper-partial")


def _copy(src, dst, link=False):
    """Copy (or hardlink) into dst through a temporary name; returns bytes placed."""
    tmp = _partial(dst)
    if os.path.exists(tmp):
        shutil.rmtree(tmp)
    fn = _link_or_copy if link else shutil.copyfile
    try:
        if os.path.isfile(src):
            os.makedirs(tmp)
            fn(src, os.path.join(tmp, os.path.basename(src)))
        else:
            shutil.copytree(src, tmp, copy_function=fn,
                            ignore=lambda d, names: [n for n in names if SKIP_RE.search(n)])
        # each source file must be there whole; files something else added meanwhile (a scanner's cover) don't count
        got = 0
        for f in _walk_files(src):
            if SKIP_RE.search(os.path.basename(f)):
                continue
            to = os.path.join(tmp, os.path.basename(f) if os.path.isfile(src) else os.path.relpath(f, src))
            want = os.path.getsize(f)
            have = os.path.getsize(to) if os.path.isfile(to) else -1
            if have != want:
                raise IntakeError(f"copy incomplete: {os.path.basename(f)} is {max(have, 0)} of {want} bytes")
            got += want
        os.rename(tmp, dst)
        return got
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


def _after_import(dc, t, ic, rec, lib, dry=False):
    """Once the book is safely in the library: tag the download and move it to the after-import category
    (as far as the client supports that). With qBittorrent's Automatic Torrent Management that moves its
    files out of the download/sync folder."""
    ai = ic.get("after_import") or {}
    if not ai:
        return
    tags = list(ai.get("tags") or [])
    tracker = t.get("tracker") or ""
    tags += [tag for dom, tag in (ai.get("tracker_tags") or {}).items() if dom.lower() in tracker.lower()]
    have = set(t.get("tags") or [])
    tags = [x for x in dict.fromkeys(tags) if x not in have]
    if dry:
        if tags or ai.get("category"):
            log.info("[dry-run] [%s] intake: %s: '%s'%s%s", lib, dc.label, t.get("name"),
                     f" tag {', '.join(tags)}" if tags else "", f", category -> {ai['category']}" if ai.get("category") else "")
        return
    try:
        cat = ai.get("category") if t.get("category") != ai.get("category") else None
        dc.finish(t, tags, cat)
        rec["after_import"] = "done"
        if (tags and dc.can_tag) or (cat and dc.can_categorize):
            log.info("[%s] intake: %s: '%s'%s%s", lib, dc.label, t.get("name"),
                     f" tagged {', '.join(tags)}" if tags and dc.can_tag else "",
                     f", category -> {cat}" if cat and dc.can_categorize else "")
    except IntakeError as e:
        rec["after_import"] = "pending"
        log.warning("[%s] intake: %s update for '%s' failed (retried next check): %s", lib, dc.label, t.get("name"), e)


def run_intake(api, library, lib_folders, ic, state, dry, notifier=None, authors_cfg=None):
    """Import finished downloads. Returns how many books were put in the library."""
    ic = {**DEFAULTS, **ic, "replace": {**DEFAULTS["replace"], **(ic.get("replace") or {})}}
    if not ic.get("enabled", True):
        return 0
    name = library["name"]
    pm = PathMap(ic.get("path_map"))
    root = ic.get("library_path") or (lib_folders[0] if lib_folders else None)
    if not root or not os.path.isdir(root):
        raise IntakeError(f"library folder '{root}' isn't visible in the container "
                          f"(mount it, or set intake.library_path)")
    done = state.data.setdefault("intake", {})
    dc = clients.make(client_config(ic))
    downloads = dc.items(ic["category"])
    for t in downloads:                        # imported earlier, but updating the client failed then
        if done.get(t["id"], {}).get("after_import") == "pending" and not dry:
            _after_import(dc, t, ic, done[t["id"]], name)
    todo = [t for t in downloads if done.get(t["id"], {}).get("status") not in FINAL]
    if not todo:
        log.debug("[%s] intake: nothing new in category '%s'", name, ic["category"])
        return 0

    style = LibraryStyle(root, ic)
    if authors_cfg:
        from .authors import AuthorRules
        style.rules = AuthorRules(authors_cfg, folders=style.single.values())
    from . import editions, finish
    mc = editions.settings(ic.get("match"))
    finder = editions.Finder(api, mc) if mc["enabled"] and ic.get("audible_region") else None
    aud = finder or (Audible(ic["audible_region"]) if ic.get("audible_region") else None)
    ask = ic.get("ask_artwork")
    wait_hours = ask.get("wait_hours", 0) if isinstance(ask, dict) else 0
    replies = finish.answers(state.dir)
    imported = 0
    notes = {"import": [], "review": []}
    for t in todo:
        if imported >= ic["max_per_run"]:
            log.info("[%s] intake: max_per_run reached; the rest next time", name)
            break
        label = t.get("name") or t["id"]
        h = t["id"]
        if not t["done"]:
            continue                                         # still downloading
        asked = done.get(h, {}) if done.get(h, {}).get("status") == "artwork" else {}
        if ask and asked and h not in replies and not (wait_hours and time.time() - asked["at"] > wait_hours * 3600):
            continue                                         # waiting for your choice of artwork
        local = pm.local(t["path"])
        ok, why = _ready(local, t, ic["settle_minutes"])
        if not ok:
            prev = done.get(h, {})
            if prev.get("detail") != why:
                log.info("[%s] intake: waiting for '%s': %s", name, label, why)
                if not dry:
                    done[h] = {"name": label, "status": "waiting", "detail": why, "at": time.time()}
            continue
        if not _audio_files(local):
            log.info("[%s] intake: '%s' has no audio files: needs review", name, label)
            if not dry:
                done[h] = {"name": label, "status": "review", "library": name,
                                   "detail": "no audio files in the download", "at": time.time()}
                notes["review"].append(f"🔎 **{label}** has no audio files. Review it in shelfkeeper (Dashboard → Needs review).")
            continue

        if finder:
            try:
                fx = finish.facts(local, _audio_files(local))
            except convert.ConvertError as e:
                log.warning("[%s] intake: '%s': length unknown (%s)", name, label, e)
                fx = {"minutes": None}
            finder.prepare(label, **fx)
        p = plan_book(local, label, style, ic, aud)
        match = finder.result if finder else None
        if finder:
            log.info("[%s] intake: '%s': %s", name, label, editions.describe(match))
            if match and not match["sure"]:
                p["details"].pop("Audible ASIN", None)
        details, unknown, source, new_author = p["details"], p["unknown"], p["source"], p["new_author"]
        if details:
            log.info("[%s] intake: '%s' authors: %s", name, label,
                     "; ".join(f"{k} {', '.join(v) if isinstance(v, list) else v}" for k, v in details.items()))
        parts, dest, rel, how, dup = p["parts"], p["dest"], p["rel"], p["how"], p["dup"]
        if os.path.exists(dest) or dup:
            rel = dup or rel
            log.warning("[%s] intake: '%s' is already in the library at '%s': needs review "
                        "(the download stays in '%s')", name, label, rel, ic["category"])
            if not dry:
                done[h] = {"name": label, "status": "review", "library": name, "dest": rel,
                                   "would_go": os.path.join(*parts), "sources": details,
                                   "detail": "already in the library", "at": time.time()}
                notes["review"].append(f"🔎 **{label}** is already in the library at `{rel}`. Nothing was copied and the "
                             f"download stays in `{ic['category']}`. Review it in shelfkeeper (Dashboard → Needs review).")
            continue
        if ask and not asked and h not in replies:
            log.info("%s[%s] intake: '%s' waits for your choice of artwork (Downloads page)", "[dry-run] " if dry else "", name, label)
            if not dry:
                finish.keep_current_cover(state.dir, h, local, _audio_files(local))
                done[h] = {"name": label, "status": "artwork", "library": name, "dest": rel, "title": p["title"],
                           "authors": p["authors"], "match": match, "match_text": editions.describe(match) if finder else "",
                           "detail": "waiting for your choice of artwork", "at": time.time()}
                state.save()
                notes["review"].append(f"🎨 **{p['title']}** is ready to import. Add your own cover or import it without one: "
                                       "shelfkeeper, Downloads page.")
            continue
        pl = plan_convert(local, p, ic, api, name, label)
        if dry:
            log.info("[dry-run] [%s] intake: %s  ->  %s  (%s)%s", name, label, rel, how,
                     f"; would convert: {pl['summary']}" if pl else "")
            _after_import(dc, t, ic, {}, name, dry)
            imported += 1
            continue
        converted = conv_note = None
        try:
            if pl:
                meta, fname = _meta_for(p, style)
                log.info("[%s] intake: '%s': converting %s", name, label, pl["summary"])
                try:
                    linked = place_converted(local, dest, ic["mode"], pl, meta, fname, pl["timeout"])
                    converted = pl["summary"]
                except convert.ConvertError as e:
                    conv_note = f"not converted to m4b: {e}"
                    log.warning("[%s] intake: '%s' %s; importing it as it is", name, label, conv_note)
                    linked = place(local, dest, ic["mode"])
            else:
                linked = place(local, dest, ic["mode"])
        except (OSError, IntakeError) as e:
            log.error("[%s] intake: '%s' failed: %s", name, label, e)
            done[h] = {"name": label, "status": "error", "detail": str(e)[:200], "at": time.time()}
            continue
        status = "unorganized" if unknown else "imported"
        done[h] = {"name": label, "status": status, "library": name, "dest": rel, "author_source": source, "sources": details,
                           "new_author": new_author, "at": time.time(), "linked": linked,
                           **({"converted": converted} if converted else {}),
                           **({"match": match} if match else {}),
                           "finish": "pending",
                           **({"detail": conv_note} if conv_note else {})}
        _after_import(dc, t, ic, done[h], name)
        state.save()
        log.info("[%s] intake: %s  ->  %s  (%s)", name, label, rel, how)
        notes["import"].append(("📥" if not unknown else "❓") + f" **{label}** → `{rel}`"
                     + (" (author not found, please sort it)" if unknown else f" ({how})")
                     + (" as one m4b" if converted else "")
                     + (f" ⚠️ {editions.describe(match)}" if finder and not (match and match["sure"] and match["how"] != "chapters") else "") + (f" ⚠️ {conv_note}" if conv_note else ""))
        imported += 1
    if imported and not dry:
        api.scan_library(library["id"], name)
    # failed imports are logged as errors, so they reach the run's 'error' notification instead
    n = (notifier or Notifier(dry=dry)).with_discord(ic.get("discord_webhook"))
    for event, lines in notes.items():
        n.send(event, lines, title=f"shelfkeeper: {name}: {TITLES[event].lower()}")
    return imported


def resolve(cfg, state, h, action):
    """Settle a download that needs review. action: keep | retry | ignore.
    keep   = the library copy is right: finish the download (after_import tags/category)
    retry  = look at it again on the next check (e.g. after removing the library copy)
    ignore = leave the download alone and don't ask again"""
    done = state.data.setdefault("intake", {})
    rec = done.get(h)
    if not rec or rec.get("status") != "review":
        raise IntakeError("that download isn't waiting for review")
    if action == "retry":
        del done[h]
    elif action == "ignore":
        rec.update(status="ignored", at=time.time())
    elif action == "keep":
        lib = cfg.libraries.get(rec.get("library") or "")
        if not lib or not lib.intake:
            raise IntakeError(f"library '{rec.get('library')}' has no intake config")
        ic = {**DEFAULTS, **lib.intake}
        dc = clients.make(client_config(ic))
        t = next((x for x in dc.items(ic["category"]) if x["id"] == h), None)
        if t is None:
            raise IntakeError(f"the download is no longer in category '{ic['category']}'")
        _after_import(dc, t, ic, rec, rec.get("library"))
        if rec.get("after_import") == "pending":
            raise IntakeError(f"{dc.label} couldn't be updated; try again")
        rec.update(status="kept", at=time.time())
    else:
        raise IntakeError(f"unknown action '{action}'")
    log.info("intake: '%s' reviewed: %s", rec.get("name"), {"keep": "kept the library copy, download finished",
             "retry": "will be checked again", "ignore": "ignored"}[action])
    state.save()


def history(state_data):
    rows = [{"hash": h, **v} for h, v in (state_data.get("intake") or {}).items()]
    return sorted(rows, key=lambda r: -(r.get("at") or 0))
