"""Prowlarr: search your indexers for a book and send a release to intake's download client.

Prowlarr is set once, under settings.prowlarr (url, api_key). A search asks every indexer
(or the ones listed under indexers) in the audiobook category, and each release is scored
against the book: its title must contain the book's title, reject words and too-small
files rule it out, and the author, series number, preferred format, protocol, seeders and
indexer order add points.

A grab downloads the .torrent / magnet / .nzb through Prowlarr and adds it to the library's
intake client in the intake category, so intake picks it up when it finishes. The new
download's id (info hash, or the SABnzbd / NZBGet job id) is kept in state.json under
"grabs" with the book's ASIN, title and authors, so intake knows which book it is. When
intake uses a watch folder, Prowlarr's own grab sends it to the client set up in Prowlarr.
"""
import base64
import hashlib
import logging
import math
import re
import time
import urllib.parse

import requests

from .clients import IntakeError, redact
from .intake import norm_person, norm_text, split_authors
from .series import _series_key

log = logging.getLogger("shelfkeeper.prowlarr")

PROWLARR_KEYS = {"url", "api_key", "verify_ssl", "indexers", "categories", "timeout"}
SEARCH_KEYS = {"prefer_formats", "prefer_protocol", "min_seeders", "reject_words", "min_size_mb",
               # the search step (wanted.py)
               "auto_grab", "min_score", "want_missing", "max_searches_per_run", "max_grabs_per_run", "grab_timeout_days"}
SEARCH_DEFAULTS = {
    "prefer_formats": ["m4b", "mp3"],
    "prefer_protocol": "torrent",       # torrent | usenet
    "min_seeders": 1,
    "reject_words": ["abridged", "epub", "mobi", "azw3", "pdf"],
    "min_size_mb": 15,                  # smaller than this is an ebook or a sample, not an audiobook
}
AUDIOBOOK_CATEGORY = 3030              # Newznab Audio/Audiobook
FORMATS = ("m4b", "mp3", "m4a", "flac", "opus", "aac", "ogg")
TORRENT_CLIENTS = {"qbittorrent", "transmission", "deluge", "rtorrent"}
USENET_CLIENTS = {"sabnzbd", "nzbget"}


class ProwlarrError(Exception):
    pass


# --------------------------------------------------------------- config --
def check_config(pc, where, config_error):
    """settings.prowlarr"""
    if pc is None:
        return
    if not isinstance(pc, dict):
        raise config_error(f"{where}: expected url and api_key")
    extra = set(pc) - PROWLARR_KEYS
    if extra:
        raise config_error(f"{where}: unknown key(s) {sorted(extra)}; allowed: {sorted(PROWLARR_KEYS)}")
    if not pc.get("url") or not pc.get("api_key"):
        raise config_error(f"{where}: needs url and api_key (Prowlarr: Settings > General > API Key)")
    if pc.get("indexers") is not None and not isinstance(pc["indexers"], list):
        raise config_error(f"{where}.indexers: expected a list of indexer names")
    cats = pc.get("categories")
    if cats is not None and (not isinstance(cats, list) or not all(isinstance(c, int) for c in cats)):
        raise config_error(f"{where}.categories: expected a list of category numbers (audiobooks: 3030)")


def check_search(sc, where, config_error):
    """libraries.<name>.search"""
    if sc is None:
        return
    if not isinstance(sc, dict):
        raise config_error(f"{where}: expected a mapping")
    extra = set(sc) - SEARCH_KEYS
    if extra:
        raise config_error(f"{where}: unknown key(s) {sorted(extra)}; allowed: {sorted(SEARCH_KEYS)}")
    if sc.get("prefer_protocol", "torrent") not in ("torrent", "usenet"):
        raise config_error(f"{where}.prefer_protocol must be torrent or usenet")
    for k in ("prefer_formats", "reject_words"):
        if k in sc and not isinstance(sc[k], list):
            raise config_error(f"{where}.{k}: expected a list")
    for k in ("auto_grab", "want_missing"):
        if k in sc and not isinstance(sc[k], bool):
            raise config_error(f"{where}.{k} must be true or false")
    if "min_score" in sc and (not isinstance(sc["min_score"], (int, float)) or not 0 <= sc["min_score"] <= 100):
        raise config_error(f"{where}.min_score must be a number from 0 to 100")
    for k in ("min_seeders", "min_size_mb", "max_searches_per_run", "max_grabs_per_run", "grab_timeout_days"):
        if k in sc and (not isinstance(sc[k], (int, float)) or sc[k] < 0):
            raise config_error(f"{where}.{k} must be a number, 0 or more")


def rules(sc):
    return {**SEARCH_DEFAULTS, **(sc or {})}


# --------------------------------------------------------------- client --
class Prowlarr:
    def __init__(self, c):
        self.base = c["url"].rstrip("/")
        self.key = c["api_key"]
        self.timeout = int(c.get("timeout") or 90)
        self.categories = list(c.get("categories") or [AUDIOBOOK_CATEGORY])
        self.indexer_names = list(c.get("indexers") or [])
        self.s = requests.Session()
        self.s.verify = bool(c.get("verify_ssl", True))
        self.s.headers["X-Api-Key"] = self.key

    def _req(self, method, path, what, timeout=30, **kw):
        try:
            r = self.s.request(method, self.base + path, timeout=timeout, **kw)
        except requests.Timeout:
            raise ProwlarrError(f"Prowlarr {what}: no answer in {timeout} seconds") from None
        except requests.RequestException as e:
            raise ProwlarrError(redact(f"Prowlarr unreachable: {e}", self.key)) from None
        if r.status_code in (401, 403):
            raise ProwlarrError("Prowlarr refused the API key (Settings > General > API Key)")
        if r.status_code >= 400:
            raise ProwlarrError(redact(f"Prowlarr {what}: HTTP {r.status_code} {r.text[:120]}", self.key))
        try:
            return r.json() if r.content else None
        except ValueError:
            raise ProwlarrError(f"Prowlarr {what}: unexpected reply (check the url)") from None

    def status(self):
        """{"version", "indexers": [{"id", "name", "protocol", "enabled"}]} (the connection test)."""
        st = self._req("GET", "/api/v1/system/status", "status") or {}
        ix = self._req("GET", "/api/v1/indexer", "indexers") or []
        return {"version": st.get("version", "?"),
                "indexers": [{"id": i.get("id"), "name": i.get("name"), "protocol": i.get("protocol"),
                              "enabled": bool(i.get("enable", True)),
                              "definition": i.get("definitionName") or ""} for i in ix]}

    @staticmethod
    def _is_mam(i):
        return "myanonamouse" in norm_text(f"{i.get('name', '')} {i.get('definition', '')}").replace(" ", "")

    def indexer_ids(self):
        """Ids of the indexers to search: settings.prowlarr.indexers in that order, or every enabled one.
        MyAnonamouse is always left out: its rule 1.7 doesn't allow AI-written tools to search it,
        even through Prowlarr."""
        ix = self.status()["indexers"]
        mam = [i for i in ix if self._is_mam(i)]
        if not self.indexer_names:
            if not mam:
                return []
            ids = [i["id"] for i in ix if i["enabled"] and not self._is_mam(i)]
            if not ids:
                raise ProwlarrError("the only indexer is MyAnonamouse, which shelfkeeper doesn't search "
                                    "(MAM's rule 1.7 doesn't allow AI-written tools)")
            return ids
        have = {norm_text(i["name"] or ""): i for i in ix}
        ids = []
        for n in self.indexer_names:
            i = have.get(norm_text(str(n)))
            if i is not None and self._is_mam(i):
                log.warning("prowlarr: skipping '%s' - MyAnonamouse doesn't allow AI-written tools (its rule 1.7)", n)
                continue
            if i is not None:
                i = i["id"]
            if i is None:
                log.warning("prowlarr: no indexer named '%s' (have: %s)", n, ", ".join(sorted(have)) or "none")
            else:
                ids.append(i)
        return ids

    def search(self, query):
        """Releases for a text query, in the configured categories and indexers."""
        params = [("query", query), ("type", "search"), ("limit", 100)]
        params += [("categories", c) for c in self.categories]
        params += [("indexerIds", i) for i in self.indexer_ids()]
        rows = self._req("GET", "/api/v1/search", "search", timeout=self.timeout, params=params) or []
        return [release(r) for r in rows]

    def fetch(self, rel):
        """The release itself: ("magnet", uri) | ("torrent", bytes) | ("nzb", bytes)."""
        url = rel.get("download_url") or rel.get("magnet_url")
        if not url:
            raise ProwlarrError("the release has no download link")
        for _ in range(6):
            if url.startswith("magnet:"):
                return "magnet", url
            try:
                r = self.s.get(url, timeout=60, allow_redirects=False)
            except requests.RequestException as e:
                raise ProwlarrError(redact(f"downloading the release failed: {e}", self.key)) from None
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("Location"):
                url = urllib.parse.urljoin(url, r.headers["Location"])
                continue
            if r.status_code != 200 or not r.content:
                raise ProwlarrError(f"downloading the release failed: HTTP {r.status_code} {r.text[:120]!r}")
            data = r.content
            if rel.get("protocol") == "torrent" or (data[:1] == b"d" and b"4:info" in data[:4096]):
                if data[:1] != b"d":
                    raise ProwlarrError("the indexer didn't send a .torrent file (maybe a login or rate limit page)")
                return "torrent", data
            if b"<nzb" not in data[:4096] and b"<?xml" not in data[:200]:
                raise ProwlarrError("the indexer didn't send an .nzb file (maybe a login or rate limit page)")
            return "nzb", data
        raise ProwlarrError("too many redirects downloading the release")

    def grab(self, rel):
        """Prowlarr's own grab: it sends the release to its own download client."""
        self._req("POST", "/api/v1/search", "grab", timeout=60,
                  json={"guid": rel["guid"], "indexerId": rel["indexer_id"]})


def release(r):
    """Prowlarr's release resource, cut down to what shelfkeeper uses."""
    proto = (r.get("protocol") or "").lower()
    return {"guid": r.get("guid") or "", "indexer_id": r.get("indexerId"), "indexer": r.get("indexer") or "",
            "title": r.get("title") or "", "size": int(r.get("size") or 0), "protocol": proto,
            "seeders": r.get("seeders"), "leechers": r.get("leechers"), "grabs": r.get("grabs"),
            "age_days": r.get("age"), "published": r.get("publishDate") or "",
            "download_url": r.get("downloadUrl") or "", "magnet_url": r.get("magnetUrl") or "",
            "info_hash": (r.get("infoHash") or "").lower(), "info_url": r.get("infoUrl") or "",
            "categories": [c.get("id") for c in r.get("categories") or [] if isinstance(c, dict)]}


def public(rel):
    """A release without its download links (they carry the Prowlarr API key)."""
    return {k: v for k, v in rel.items() if k not in ("download_url", "magnet_url")}


# -------------------------------------------------------------- scoring --
TAIL_NOISE = re.compile(r"\b(book|bk|vol|volume|part|novel|novella|novels|series|saga|trilogy|duology|"
                        r"unabridged|abridged|edition|collection|omnibus)\b")


def title_core(book):
    """The part of a book's title that a release name must have.
    'The Final Empire: Mistborn Book 1' -> 'The Final Empire'  (after the colon: series / book noise)
    'Mistborn: Secret History'          -> 'Secret History'    (before the colon: the series)
    'Star Wars: Thrawn'                 -> 'Star Wars Thrawn'  (not clear: both parts)"""
    full = (book.get("title") or "").strip()
    t = re.sub(r"\s*[(\[][^)\]]*[)\]]\s*$", "", full).strip() or full    # trailing (Unabridged) / [tags]
    head, sep, tail = t.partition(":")
    head, tail = head.strip(), re.sub(r"\s*[(\[].*$", "", tail).strip()
    if not sep or not tail:
        return head or full
    if not head:
        return tail
    series = _series_key(book.get("series") or "")
    if TAIL_NOISE.search(norm_text(tail)) or (series and _series_key(tail) == series):
        return head
    if series and _series_key(head) == series:
        return tail
    return f"{head} {tail}"


def query_for(book):
    """'Title Surname': the title's core (title_core), author by last name (indexers spell first
    names many ways)."""
    title = title_core(book)
    authors = book.get("authors") or []
    last = norm_person(authors[0]).split()[-1] if authors and norm_person(authors[0]) else ""
    return " ".join(x for x in (title, last) if x)


def _words(s):
    return norm_text(s).split()


def _contains(hay, needle):
    """needle's words appear in hay, in order, as whole words."""
    n = _words(needle)
    h = " " + " ".join(_words(hay)) + " "
    return bool(n) and (" " + " ".join(n) + " ") in h


def _fmt(title):
    w = set(_words(title))
    return next((f for f in FORMATS if f in w), "")


def score(rel, book, r, client_type=None):
    """(score 0-100, [reasons], why rejected or None)."""
    title = rel["title"]
    base = title_core(book)
    proto = rel["protocol"]
    if client_type in TORRENT_CLIENTS and proto == "usenet":
        return 0, [], "Usenet release, but intake uses a torrent client"
    if client_type in USENET_CLIENTS and proto == "torrent":
        return 0, [], "torrent release, but intake uses a Usenet client"
    if not _contains(title, re.sub(r"^(the|a|an)\s+", "", norm_text(base))):    # releases often drop "The"
        return 0, [], "title doesn't match"
    for w in r["reject_words"]:
        if _contains(title, str(w)):
            return 0, [], f"contains '{w}'"
    if rel["size"] and rel["size"] < float(r["min_size_mb"]) * 2**20:
        return 0, [], f"only {rel['size'] / 2**20:.0f} MB"
    if proto == "torrent" and rel["seeders"] is not None and rel["seeders"] < r["min_seeders"]:
        return 0, [], f"{rel['seeders']} seeders"
    pts, why = 40, ["title"]
    authors = book.get("authors") or []
    for a in authors:
        last = norm_person(a).split()[-1:] if norm_person(a) else []
        if last and _contains(title, last[0]):
            pts += 20
            why.append("author")
            break
    seq = str(book.get("sequence") or "").strip()
    if seq and re.search(rf"(?:\b(?:book|bk|vol(?:ume)?\.?|part)\s*|#\s*|\s)0*{re.escape(seq)}\b", title, re.I):
        pts += 10
        why.append(f"#{seq}")
    elif book.get("series") and _contains(title, book["series"]):
        pts += 5
        why.append("series")
    fmts = [str(f).lower() for f in r["prefer_formats"]]
    f = _fmt(title)
    if f and f in fmts:
        bonus = max(15 - 7 * fmts.index(f), 2)
        pts += bonus
        why.append(f)
    if proto == r["prefer_protocol"]:
        pts += 5
    if proto == "torrent" and rel["seeders"]:
        pts += min(10, round(2 * math.log2(rel["seeders"] + 1)))
    return min(pts, 100), why, None


def rank(releases, book, sc, client_type=None, indexer_order=()):
    """Releases with score, reasons and rejected, best first."""
    r = rules(sc)
    order = [norm_text(str(x)) for x in indexer_order]
    out = []
    for rel in releases:
        s, why, rej = score(rel, book, r, client_type)
        if not rej and order and norm_text(rel["indexer"]) in order:
            s = min(100, s + max(0, 5 - order.index(norm_text(rel["indexer"]))))
        out.append({**rel, "score": s, "reasons": why, "rejected": rej})
    out.sort(key=lambda x: (x["rejected"] is None, x["score"], x["protocol"] == r["prefer_protocol"],
                            x["seeders"] or 0, x["published"]), reverse=True)
    return out


# ----------------------------------------------------------- torrents --
def _bdecode_end(data, i):
    """Index just past the bencoded value that starts at i."""
    c = data[i:i + 1]
    if c == b"i":
        return data.index(b"e", i) + 1
    if c in (b"l", b"d"):
        i += 1
        while data[i:i + 1] != b"e":
            i = _bdecode_end(data, i)
        return i + 1
    if c.isdigit():
        colon = data.index(b":", i)
        return colon + 1 + int(data[i:colon])
    raise ValueError("not bencoded")


def torrent_hash(data):
    """The v1 info hash (hex) of a .torrent file."""
    if data[:1] != b"d":
        raise ValueError("not a .torrent file")
    i = 1
    while data[i:i + 1] != b"e":
        kend = _bdecode_end(data, i)
        key = data[data.index(b":", i) + 1:kend]
        vend = _bdecode_end(data, kend)
        if key == b"info":
            return hashlib.sha1(data[kend:vend]).hexdigest()
        i = vend
    raise ValueError("no info dictionary in the .torrent file")


def magnet_hash(uri):
    for xt in urllib.parse.parse_qs(urllib.parse.urlsplit(uri).query).get("xt", []):
        if xt.lower().startswith("urn:btih:"):
            h = xt[9:]
            if len(h) == 32:
                h = base64.b32decode(h.upper()).hex()
            return h.lower()
    return ""


# ---------------------------------------------------------------- grab --
def send(pr, dc, client_type, rel, category, name):
    """Fetch the release and add it to the intake client. -> (download id, how)."""
    if client_type == "folder":
        pr.grab(rel)
        return None, "sent by Prowlarr to its own download client (intake uses a watch folder)"
    kind, payload = pr.fetch(rel)
    if kind == "nzb" and client_type in TORRENT_CLIENTS:
        raise ProwlarrError("this is a Usenet release, but intake uses a torrent client")
    if kind != "nzb" and client_type in USENET_CLIENTS:
        raise ProwlarrError("this is a torrent, but intake uses a Usenet client")
    h = ""
    if kind == "torrent":
        h = torrent_hash(payload)
    elif kind == "magnet":
        h = magnet_hash(payload) or rel.get("info_hash") or ""
    try:
        got = dc.add(kind, payload, category, name)
    except IntakeError as e:
        raise ProwlarrError(str(e)) from None
    return got or h or None, f"added to {dc.label} in '{category}'"


def grab_record(lib, book, rel, via):
    return {"library": lib, "asin": book.get("asin") or "", "title": book.get("title") or "",
            "authors": list(book.get("authors") or []), "series": book.get("series") or "",
            "sequence": str(book.get("sequence") or ""), "release": rel["title"], "indexer": rel["indexer"],
            "protocol": rel["protocol"], "size": rel["size"], "guid": rel["guid"], "via": via,
            "status": "grabbed", "at": time.time()}


def book_authors(book):
    a = book.get("authors") or []
    return a if isinstance(a, list) else split_authors(str(a))
