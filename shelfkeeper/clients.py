"""Download clients for intake: torrent clients, Usenet clients, or a plain folder.

Every client gives intake the same thing, a list of downloads in one category:

    {"id":       key in state.json (the info hash for torrents, "<client>:<id>" otherwise),
     "name":     the download's name,
     "done":     True when the client says it has finished,
     "path":     the finished file or folder, as the client sees it (path_map translates it),
     "size":     total bytes to expect on disk, or 0 when unknown (Usenet: unpacking changes it),
     "category": the category / label it is in,
     "tags":     its tags (empty when the client has none),
     "tracker":  the tracker's address (for after_import.tracker_tags), or "",
     "infohash": the torrent's info hash, or ""}

and can finish a download after the import (`finish`): add tags and move it to another
category, where the client supports that. What a client can't do is skipped with a note.

Torrent and Usenet clients can also take a new download (`add`, used by Prowlarr grabs): a
.torrent file or magnet link, or an .nzb file, put straight into the intake category.
"""
import base64
import json
import logging
import os
import re
import ssl
import urllib.parse
import xmlrpc.client

import requests

log = logging.getLogger("shelfkeeper.intake")

CLIENT_KEYS = {"type", "url", "api_key", "username", "password", "verify_ssl", "path"}
NEEDS = {                                   # type -> what has to be set (one of each tuple)
    "qbittorrent": [("url",), ("api_key", "username")],
    "transmission": [("url",)],
    "deluge": [("url",), ("password",)],
    "rtorrent": [("url",)],
    "sabnzbd": [("url",), ("api_key",)],
    "nzbget": [("url",)],
    "folder": [("path",)],
}
TYPES = tuple(NEEDS)


class IntakeError(Exception):
    pass


_SECRET_RE = re.compile(r"((?:api_?key|apikey|password|token)=)[^&\s'\")]+", re.I)


def redact(msg, *secrets):
    """An error message without keys or passwords (request URLs end up in error messages)."""
    msg = _SECRET_RE.sub(r"\1***", str(msg))
    msg = re.sub(r"(//[^/@\s:]+:)[^@/\s]+@", r"\1***@", msg)          # user:password@host
    for x in secrets:
        if x and len(str(x)) >= 4:
            msg = msg.replace(str(x), "***")
    return msg


def check_client(c, where, config_error):
    if not isinstance(c, dict):
        raise config_error(f"{where}: expected a mapping")
    t = c.get("type")
    if t not in NEEDS:
        raise config_error(f"{where}.type must be one of {list(TYPES)}")
    extra = set(c) - CLIENT_KEYS
    if extra:
        raise config_error(f"{where}: unknown key(s) {sorted(extra)}; allowed: {sorted(CLIENT_KEYS)}")
    for need in NEEDS[t]:
        if not any(c.get(k) for k in need):
            raise config_error(f"{where}: {t} needs {' or '.join(need)}")
    if t == "qbittorrent" and not c.get("api_key") and not (c.get("username") and c.get("password")):
        raise config_error(f"{where}: qbittorrent needs api_key (qBittorrent 5.2+) or username and password")


def make(c):
    """A client object for the intake.client config (already checked)."""
    return {"qbittorrent": QBittorrent, "transmission": Transmission, "deluge": Deluge, "rtorrent": RTorrent,
            "sabnzbd": SABnzbd, "nzbget": NZBGet, "folder": Folder}[c["type"]](c)


class Client:
    label = "client"
    can_tag = False             # after_import.tags
    can_categorize = False      # after_import.category
    timeout = 30
    _warned = set()

    def items(self, category):
        raise NotImplementedError

    def comment(self, item):
        """The torrent comment (MyAnonamouse puts its torrent id there), or ""."""
        return ""

    def finish(self, item, tags, category):
        """Add tags and move to category (each may be empty). Raises IntakeError when the client fails."""
        for what, want, can in (("tags", tags, self.can_tag), ("category", category, self.can_categorize)):
            if want and not can and (self.label, what) not in Client._warned:
                Client._warned.add((self.label, what))
                log.info("intake: %s has no %s; after_import.%s is skipped", self.label,
                         "tags" if what == "tags" else "categories to move to", what)
        tags = tags if self.can_tag else []
        category = category if self.can_categorize else None
        if tags or category:
            self._finish(item, tags, category)

    def _finish(self, item, tags, category):
        pass

    def add(self, kind, payload, category, name):
        """Add a download in category. kind: torrent (bytes) | magnet (uri) | nzb (bytes).
        Returns its id as items() gives it, or None when the client doesn't say (then the caller
        works it out from the .torrent). Raises IntakeError."""
        raise IntakeError(f"{self.label} can't take new downloads")

    # ---- HTTP helpers
    def _session(self, c):
        s = requests.Session()
        s.verify = bool(c.get("verify_ssl", True))
        return s

    def _check(self, r, what):
        if r.status_code in (401, 403):
            why = r.text.strip()[:160] if r.text.strip() and "<" not in r.text[:20] else ""
            raise IntakeError(f"{self.label} refused the request (HTTP {r.status_code}"
                              + (f": {why}" if why else "") + "); check url, username/password/api_key")
        if r.status_code != 200:
            raise IntakeError(f"{self.label} {what}: HTTP {r.status_code} {r.text[:80]}")
        return r

    def _req(self, method, url, what, **kw):
        try:
            r = self.s.request(method, url, timeout=self.timeout, **kw)
        except requests.RequestException as e:
            raise IntakeError(redact(f"{self.label} unreachable: {e}", *self._secrets())) from None
        return self._check(r, what)

    def _secrets(self):
        return [getattr(self, "key", None), *(getattr(getattr(self, "s", None), "auth", None) or ())]


def _item(id_, name, done, path, size=0, category="", tags=(), tracker="", infohash=""):
    return {"id": id_, "name": name, "done": bool(done), "path": path, "size": int(size or 0), "category": category or "",
            "tags": [t for t in tags if t], "tracker": tracker or "", "infohash": (infohash or "").lower()}


# ------------------------------------------------------------- qBittorrent --
class QBittorrent(Client):
    label = "qBittorrent"
    can_tag = can_categorize = True

    def __init__(self, c):
        self.base = c["url"].rstrip("/")
        self.s = self._session(c)
        self.s.headers["Referer"] = self.base               # qBittorrent's CSRF check
        if c.get("api_key"):
            self.s.headers["Authorization"] = f"Bearer {c['api_key']}"
        else:
            try:
                r = self.s.post(self.base + "/api/v2/auth/login", timeout=self.timeout,
                                data={"username": c["username"], "password": c["password"]})
            except requests.RequestException as e:
                raise IntakeError(redact(f"qBittorrent unreachable: {e}")) from None
            # older versions answer 200 "Ok." / "Fails."; 5.x answers 204 (no body) / 401
            if not (r.status_code == 204 or (r.status_code == 200 and r.text.strip() == "Ok.")):
                raise IntakeError(f"qBittorrent login failed (HTTP {r.status_code}: {r.text[:80] or 'wrong username or password'})")

    def items(self, category):
        r = self._req("GET", self.base + "/api/v2/torrents/info", "torrents", params={"category": category})
        out = []
        for t in r.json():
            path = t.get("content_path") or os.path.join(t.get("save_path", ""), t.get("name", ""))
            out.append(_item(t["hash"].lower(), t.get("name") or t["hash"],
                             t.get("progress", 0) >= 1 and t.get("amount_left", 0) == 0, path,
                             t.get("size") or t.get("total_size"), t.get("category"),
                             [x.strip() for x in (t.get("tags") or "").split(",")], t.get("tracker"), t["hash"]))
        return out

    def comment(self, item):
        try:
            r = self.s.get(self.base + "/api/v2/torrents/properties", params={"hash": item["id"]}, timeout=self.timeout)
            return (r.json().get("comment") or "") if r.status_code == 200 else ""
        except (requests.RequestException, ValueError):
            return ""

    def add(self, kind, payload, category, name):
        if kind == "nzb":
            raise IntakeError("qBittorrent can't take an .nzb")
        data = {"category": category}
        files = None
        if kind == "magnet":
            data["urls"] = payload
        else:
            files = {"torrents": (f"{name or 'release'}.torrent", payload, "application/x-bittorrent")}
        r = self._req("POST", self.base + "/api/v2/torrents/add", "add", data=data, files=files)
        if r.text.strip() == "Fails.":
            raise IntakeError("qBittorrent refused the torrent (already added, or not a valid torrent)")
        return None

    def _finish(self, item, tags, category):
        if tags:
            self._req("POST", self.base + "/api/v2/torrents/addTags", "addTags", data={"hashes": item["id"], "tags": ",".join(tags)})
        if category:
            self._req("POST", self.base + "/api/v2/torrents/setCategory", "setCategory",
                      data={"hashes": item["id"], "category": category})


# ------------------------------------------------------------ Transmission --
class Transmission(Client):
    """Transmission's RPC. The category is a label (Transmission 3+) or the last folder of the download
    directory. after_import.tags adds labels; after_import.category swaps the category label."""
    label = "Transmission"
    can_tag = can_categorize = True
    FIELDS = ["hashString", "name", "percentDone", "leftUntilDone", "downloadDir", "totalSize", "labels",
              "comment", "trackers"]

    def __init__(self, c):
        u = c["url"].rstrip("/")
        self.url = u if u.endswith("/rpc") else u + "/transmission/rpc"
        self.s = self._session(c)
        if c.get("username"):
            self.s.auth = (c["username"], c.get("password") or "")
        self._cache = {}

    def _call(self, method, args):
        for _ in range(2):
            r = self._req_raw("POST", self.url, json={"method": method, "arguments": args})
            if r.status_code == 409:                        # first call: pick up the session id
                self.s.headers["X-Transmission-Session-Id"] = r.headers.get("X-Transmission-Session-Id", "")
                continue
            self._check(r, method)
            d = r.json()
            if d.get("result") != "success":
                raise IntakeError(f"Transmission {method}: {d.get('result')}")
            return d.get("arguments") or {}
        raise IntakeError("Transmission: no session id")

    def _req_raw(self, method, url, **kw):
        try:
            return self.s.request(method, url, timeout=self.timeout, **kw)
        except requests.RequestException as e:
            raise IntakeError(redact(f"Transmission unreachable: {e}", *self._secrets())) from None

    def items(self, category):
        out = []
        for t in self._call("torrent-get", {"fields": self.FIELDS}).get("torrents") or []:
            labels = t.get("labels") or []
            ddir = (t.get("downloadDir") or "").rstrip("/")
            if category not in labels and os.path.basename(ddir) != category:
                continue
            self._cache[t["hashString"].lower()] = t
            tr = (t.get("trackers") or [{}])[0].get("announce", "")
            out.append(_item(t["hashString"].lower(), t.get("name") or t["hashString"],
                             t.get("percentDone", 0) >= 1 and t.get("leftUntilDone", 0) == 0,
                             os.path.join(ddir, t.get("name", "")), t.get("totalSize"),
                             category, [x for x in labels if x != category], tr, t["hashString"]))
        return out

    def comment(self, item):
        return (self._cache.get(item["id"]) or {}).get("comment") or ""

    def add(self, kind, payload, category, name):
        if kind == "nzb":
            raise IntakeError("Transmission can't take an .nzb")
        args = {"filename": payload} if kind == "magnet" else {"metainfo": base64.b64encode(payload).decode()}
        res = self._call("torrent-add", args)
        t = res.get("torrent-added") or res.get("torrent-duplicate")
        if not t:
            raise IntakeError("Transmission didn't add the torrent")
        if res.get("torrent-duplicate"):
            log.info("intake: Transmission already has '%s'; its labels are left as they are", t.get("name"))
        else:
            self._call("torrent-set", {"ids": [t["hashString"]], "labels": [category]})
        return t["hashString"].lower()

    def _finish(self, item, tags, category):
        t = self._cache.get(item["id"]) or {}
        labels = list(t.get("labels") or [])
        if category:
            labels = [x for x in labels if x != item["category"]] + [category]
        labels += [x for x in tags if x not in labels]
        self._call("torrent-set", {"ids": [t.get("hashString") or item["id"]], "labels": list(dict.fromkeys(labels))})


# ------------------------------------------------------------------ Deluge --
class Deluge(Client):
    """Deluge's Web UI JSON-RPC (url of the web UI, its password). Categories are labels (Label plugin)."""
    label = "Deluge"
    can_categorize = True
    FIELDS = ["name", "progress", "save_path", "download_location", "total_size", "total_wanted", "label",
              "comment", "tracker_host", "is_finished", "hash"]

    def __init__(self, c):
        self.url = c["url"].rstrip("/") + ("" if c["url"].rstrip("/").endswith("/json") else "/json")
        self.s = self._session(c)
        self._id = 0
        self._cache = {}
        if not self._call("auth.login", [c["password"]]):
            raise IntakeError("Deluge refused the password")
        if not self._call("web.connected", []):             # the web UI must be connected to a daemon
            hosts = self._call("web.get_hosts", []) or []
            if not hosts:
                raise IntakeError("Deluge web UI has no daemon to connect to")
            self._call("web.connect", [hosts[0][0]])

    def _call(self, method, params):
        self._id += 1
        r = self._req("POST", self.url, method, json={"method": method, "params": params, "id": self._id})
        d = r.json()
        if d.get("error"):
            raise IntakeError(f"Deluge {method}: {(d['error'] or {}).get('message', d['error'])}")
        return d.get("result")

    def items(self, category):
        try:
            res = self._call("core.get_torrents_status", [{"label": category}, self.FIELDS]) or {}
        except IntakeError:                                 # Label plugin off: look at all and filter
            res = self._call("core.get_torrents_status", [{}, self.FIELDS]) or {}
        out = []
        for h, t in res.items():
            if (t.get("label") or "") != category:
                continue
            self._cache[h.lower()] = t
            where = t.get("download_location") or t.get("save_path") or ""
            size = t.get("total_wanted") or t.get("total_size")
            out.append(_item(h.lower(), t.get("name") or h, t.get("is_finished") or t.get("progress", 0) >= 100,
                             os.path.join(where, t.get("name", "")), size, t.get("label"), (), t.get("tracker_host"), h))
        return out

    def comment(self, item):
        return (self._cache.get(item["id"]) or {}).get("comment") or ""

    def add(self, kind, payload, category, name):
        if kind == "nzb":
            raise IntakeError("Deluge can't take an .nzb")
        if kind == "magnet":
            h = self._call("core.add_torrent_magnet", [payload, {}])
        else:
            h = self._call("core.add_torrent_file", [f"{name or 'release'}.torrent", base64.b64encode(payload).decode(), {}])
        if not h:
            raise IntakeError("Deluge didn't add the torrent (already added?)")
        try:
            self._call("label.add", [category])
        except IntakeError:
            pass
        try:
            self._call("label.set_torrent", [h, category])
        except IntakeError as e:
            raise IntakeError(f"Deluge added the torrent but couldn't label it '{category}' "
                              f"(is the Label plugin on?): {e}") from None
        return h.lower()

    def _finish(self, item, tags, category):
        try:
            self._call("label.add", [category])
        except IntakeError:
            pass                                            # already there
        self._call("label.set_torrent", [item["id"], category])


# ---------------------------------------------------------------- rTorrent --
class RTorrent(Client):
    """rTorrent's XML-RPC (e.g. https://host/RPC2, as ruTorrent and Flood use it). Categories are ruTorrent
    labels (custom1); the comment is ruTorrent's (custom2)."""
    label = "rTorrent"
    can_categorize = True

    def __init__(self, c):
        p = urllib.parse.urlsplit(c["url"])
        self._password = c.get("password")
        netloc = p.netloc
        if c.get("username"):
            netloc = f"{urllib.parse.quote(c['username'], safe='')}:{urllib.parse.quote(c.get('password') or '', safe='')}@{p.hostname}" \
                     + (f":{p.port}" if p.port else "")
        url = urllib.parse.urlunsplit((p.scheme, netloc, p.path or "/RPC2", p.query, ""))
        ctx = None
        if p.scheme == "https" and not c.get("verify_ssl", True):
            ctx = ssl._create_unverified_context()          # noqa: S323 - the user turned verification off
        self.rpc = xmlrpc.client.ServerProxy(url, context=ctx) if p.scheme == "https" else xmlrpc.client.ServerProxy(url)
        self._cache = {}

    def _do(self, fn, *a):
        try:
            return fn(*a)
        except (OSError, xmlrpc.client.Error) as e:
            msg = getattr(e, "errmsg", None) or getattr(e, "faultString", None) or str(e)
            raise IntakeError(redact(f"rTorrent: {msg}", self._password)) from None

    def items(self, category):
        rows = self._do(self.rpc.d.multicall2, "", "main", "d.hash=", "d.name=", "d.complete=", "d.base_path=",
                        "d.directory=", "d.is_multi_file=", "d.size_bytes=", "d.custom1=", "d.custom2=")
        out = []
        for h, name, complete, base, directory, multi, size, label, c2 in rows:
            if urllib.parse.unquote(label or "") != category:
                continue
            self._cache[h.lower()] = c2
            path = base or (directory if multi else os.path.join(directory, name))
            out.append(_item(h.lower(), name, complete == 1, path, size, category, (), "", h))
        return out

    def comment(self, item):
        c2 = self._cache.get(item["id"]) or ""
        return urllib.parse.unquote(c2[10:]) if c2.startswith("VRS24mrker") else c2

    def add(self, kind, payload, category, name):
        if kind == "nzb":
            raise IntakeError("rTorrent can't take an .nzb")
        label = "d.custom1.set=" + urllib.parse.quote(category, safe=" ")
        if kind == "magnet":
            self._do(self.rpc.load.start, "", payload, label)
        else:
            self._do(self.rpc.load.raw_start, "", xmlrpc.client.Binary(payload), label)
        return None

    def _finish(self, item, tags, category):
        self._do(self.rpc.d.custom1.set, item["infohash"].upper(), urllib.parse.quote(category, safe=" "))


# ----------------------------------------------------------------- SABnzbd --
class SABnzbd(Client):
    """SABnzbd's API (url, api_key). Finished jobs come from the history; Usenet has no tags, and a finished
    job's category can't be changed, so after_import is skipped."""
    label = "SABnzbd"

    def __init__(self, c):
        self.url = c["url"].rstrip("/") + ("" if c["url"].rstrip("/").endswith("/api") else "/api")
        self.key = c["api_key"]
        self.s = self._session(c)

    def items(self, category):
        r = self._req("GET", self.url, "history", params={"mode": "history", "output": "json", "apikey": self.key,
                                                         "category": category, "limit": 500})
        try:
            d = r.json()
        except ValueError:
            raise IntakeError("SABnzbd: unexpected reply (check the url)") from None
        if d.get("error"):
            raise IntakeError(f"SABnzbd: {d['error']}")
        out = []
        for j in (d.get("history") or {}).get("slots") or []:
            if (j.get("category") or "") != category:
                continue
            out.append(_item(f"sabnzbd:{j['nzo_id']}", j.get("name") or j["nzo_id"], j.get("status") == "Completed",
                             j.get("storage") or "", 0, j.get("category")))
        return out

    def add(self, kind, payload, category, name):
        if kind != "nzb":
            raise IntakeError("SABnzbd can only take an .nzb")
        r = self._req("POST", self.url, "addfile",
                      params={"mode": "addfile", "output": "json", "apikey": self.key, "cat": category,
                              "nzbname": name or ""},
                      files={"name": (f"{name or 'release'}.nzb", payload, "application/x-nzb")})
        try:
            d = r.json()
        except ValueError:
            raise IntakeError("SABnzbd: unexpected reply (check the url)") from None
        ids = d.get("nzo_ids") or []
        if not d.get("status") or not ids:
            raise IntakeError(f"SABnzbd refused the .nzb: {d.get('error') or d}")
        return f"sabnzbd:{ids[0]}"


# ------------------------------------------------------------------ NZBGet --
class NZBGet(Client):
    """NZBGet's JSON-RPC (url, ControlUsername/ControlPassword). Finished jobs come from the history;
    after_import.category moves the history item to that category."""
    label = "NZBGet"
    can_categorize = True

    def __init__(self, c):
        self.url = c["url"].rstrip("/") + ("" if c["url"].rstrip("/").endswith("/jsonrpc") else "/jsonrpc")
        self.s = self._session(c)
        if c.get("username"):
            self.s.auth = (c["username"], c.get("password") or "")

    def _call(self, method, params):
        r = self._req("POST", self.url, method, json={"method": method, "params": params, "id": 1})
        d = r.json()
        if d.get("error"):
            raise IntakeError(f"NZBGet {method}: {(d['error'] or {}).get('message', d['error'])}")
        return d.get("result")

    def items(self, category):
        out = []
        for j in self._call("history", [False]) or []:
            if (j.get("Category") or "") != category or j.get("Kind", "NZB") != "NZB":
                continue
            out.append(_item(f"nzbget:{j['NZBID']}", j.get("Name") or str(j["NZBID"]),
                             str(j.get("Status", "")).startswith("SUCCESS"), j.get("FinalDir") or j.get("DestDir") or "",
                             0, j.get("Category")))
        return out

    def add(self, kind, payload, category, name):
        if kind != "nzb":
            raise IntakeError("NZBGet can only take an .nzb")
        # append(NZBFilename, Content, Category, Priority, AddToTop, AddPaused, DupeKey, DupeScore, DupeMode, PPParameters)
        nid = self._call("append", [f"{name or 'release'}.nzb", base64.b64encode(payload).decode(), category,
                                    0, False, False, "", 0, "SCORE", []])
        if not nid or int(nid) <= 0:
            raise IntakeError("NZBGet refused the .nzb")
        return f"nzbget:{int(nid)}"

    def _finish(self, item, tags, category):
        if not self._call("editqueue", ["HistorySetCategory", category, [int(item["id"].split(":", 1)[1])]]):
            raise IntakeError("NZBGet refused to change the category")


# ------------------------------------------------------------------ Folder --
class Folder(Client):
    """No download client: every file or folder that lands in `path` is a finished download once it has
    stopped changing (intake.settle_minutes) and holds no temporary files. Works with any downloader.
    The path is the one inside this container (path_map isn't needed). category isn't used."""
    label = "the watch folder"

    def __init__(self, c):
        self.path = c["path"]
        if not os.path.isdir(self.path):
            raise IntakeError(f"watch folder '{self.path}' isn't visible in the container")

    def items(self, category):
        out = []
        for n in sorted(os.listdir(self.path)):
            if n.startswith((".", "@", "~")) or n.endswith((".part", ".!qB", ".tmp", ".shelfkeeper-partial")):
                continue
            out.append(_item(f"folder:{n}", n, True, os.path.join(self.path, n)))
        return out
