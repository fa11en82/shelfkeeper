"""Scan watch: tell you when Audiobookshelf can't read a file (1.27.0).

When ABS's scanner can't read an audio file (a damaged file, a broken tag ffmpeg rejects, no audio stream),
it writes an error to its own log and leaves the book out of the library, or out of the book's tracks, without
telling anyone. Every run (the download check too) reads ABS's log of the day (GET /api/logger-data, needs an
admin API key) and sends an "unreadable" notification the first time a file is reported. Once ABS reads it
(the file is a track of a book in the library) or it's gone from the library folder, a follow-up says so.

Files that aren't there any more aren't unreadable (1.34.0): ABS logs "No such file or directory" for the
original files of a book shelfkeeper just merged, or for a file moved or renamed while it was scanning. Those
are left out, and so is every original file the merge took out of a folder (recorded in "ignore" for 2 days).
The same goes for a podcast episode ABS deleted itself to keep only the newest ones (1.35.2).

State (state.json "scan_watch"): the last log entry read, the files still open, and the files to ignore.
"""
import logging
import os
import re
import time

from .api import ABSError

log = logging.getLogger("shelfkeeper.scanwatch")

# [AudioFileScanner] Invalid data found when processing input : "/path/file.m4b"
AUDIO_RE = re.compile(r'^\[AudioFileScanner\] (.+?) : "(.+)"\s*$')
# [LibraryScanner] Failed while scanning "Title" at "/path"  |  Failed while scanning "/path"
ITEM_RE = re.compile(r'^\[LibraryScanner\] Failed while scanning (?:"[^"]*" at )?"(.+)"\s*$')
START_RE = re.compile(r'^\[LibraryScanner\] Starting library scan (\S+) for (.+?)\s*$')
DONE_RE = re.compile(r'^\[LibraryScanner\] Library scan "(\S+)" completed in')
KEEP_DAYS = 30          # a file still unreadable after this long is dropped from state (it was reported)
IGNORE_DAYS = 2         # files shelfkeeper took out of a folder (merge originals) are ignored this long
GONE = "No such file or directory"


def ignore_paths(state, paths):
    """Files shelfkeeper itself removed or moved (ABS's paths): if ABS logs them as unreadable, that's not news."""
    sw = state.data.setdefault("scan_watch", {"last": "", "open": {}, "scans": {}})
    ign = sw.setdefault("ignore", {})
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    for p in paths:
        ign[p] = now
        sw.get("open", {}).pop(p, None)


def _gone(path, name, root, path_maps):
    """True when the file was moved, renamed or deleted: it isn't there, or its library folder can't be seen from
    here (a podcast library that isn't mounted in shelfkeeper), so ABS's own "no such file" has to do."""
    pm = (path_maps or {}).get(name)
    here = pm.local(path) if pm else path
    root_here = pm.local(root) if (pm and root) else root
    if not root_here or not os.path.isdir(root_here):
        return True
    return not os.path.exists(here)


def _library_of(path, folders):
    """The library a path is in: folders is [(folder path, library name)], longest first."""
    for root, name in folders:
        if path == root or path.startswith(root + "/"):
            return name, root
    return None, None


def _read_log(api, sw):
    """New entries of ABS's log of the day, oldest first, after the last one read."""
    entries = api.get("/api/logger-data").get("currentDailyLogs") or []
    last = sw.get("last") or ""         # timestamps sort as text, so a new day's log is all new
    return [e for e in entries if e.get("timestamp", "") > last]


def run_scan_watch(api, libs, state, dry, notifier, path_maps=None):
    """libs: {name: library} from api.libraries(). path_maps: {library name: PathMap} to see the files here.
    Never raises (a log it can't read is only logged)."""
    first = "scan_watch" not in state.data       # the first run only learns what's there, quietly
    sw = state.data.setdefault("scan_watch", {"last": "", "open": {}, "scans": {}})
    sw.setdefault("open", {})
    sw.setdefault("scans", {})
    ign = sw.setdefault("ignore", {})
    old = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - IGNORE_DAYS * 86400))
    for p in [p for p, t in ign.items() if t < old]:
        ign.pop(p)
    try:
        new = _read_log(api, sw)
    except ABSError as e:
        msg = str(e)
        if "HTTP 403" in msg:
            log.warning("scan watch: ABS's log needs an admin API key (this key isn't one): scan watch is off")
        else:
            log.warning("scan watch: couldn't read ABS's log: %s", msg[:200])
        return
    folders = sorted(((f["fullPath"].rstrip("/"), name) for name, lib in libs.items()
                      for f in lib.get("folders") or []), key=lambda p: -len(p[0]))
    opened = []
    starts = {}
    skipped = 0
    for e in new:
        msg, ts = (e.get("message") or "").strip(), e.get("timestamp", "")
        m = START_RE.match(msg)
        if m:
            starts[m.group(1)] = (ts, m.group(2))
            continue
        m = DONE_RE.match(msg)
        if m and m.group(1) in starts:
            st, name = starts.pop(m.group(1))
            sw["scans"][name] = {"start": st, "end": ts}
            continue
        m = AUDIO_RE.match(msg)
        if m:
            reason, path = m.group(1).strip(), m.group(2)
        else:
            m = ITEM_RE.match(msg)
            if not m:
                continue
            reason, path = "the scan of this book failed", m.group(1)
        name, _root = _library_of(path, folders)
        if path in ign or (GONE in reason and _gone(path, name, _root, path_maps)):
            sw["open"].pop(path, None)       # shelfkeeper's own merge, or a file moved away: not unreadable
            skipped += 1
            continue
        rec = sw["open"].get(path)
        if rec:
            rec["last"] = ts
            rec["reason"] = reason
            continue
        sw["open"][path] = rec = {"library": name or "", "reason": reason, "first": ts, "last": ts}
        opened.append((path, rec))
    if new:
        sw["last"] = new[-1].get("timestamp", sw.get("last", ""))
    if skipped:
        log.info("scan watch: %d report(s) of files that are gone (merged or moved) left out", skipped)
    stale = [p for p, r in sw["open"].items()
             if p in ign or (GONE in (r.get("reason") or "") and _gone(p, r.get("library"), _library_of(p, folders)[1], path_maps))]
    for p in stale:                          # reported before 1.34.0: drop them quietly
        sw["open"].pop(p)
    if stale:
        log.info("scan watch: %d open report(s) of files that are gone (merged or moved) dropped", len(stale))

    if opened and first:
        log.info("scan watch: started; %d file(s) ABS couldn't read earlier today (not notified)", len(opened))
    elif opened:
        lines = []
        for path, rec in opened:
            lib = f" ({rec['library']})" if rec["library"] else ""
            lines.append(f"**{os.path.basename(path)}**{lib}: {rec['reason']}")
            lines.append(f"`{path}`")
            log.warning("ABS can't read %s: %s", path, rec["reason"])
        lines.append("ABS leaves it out until the file is fixed or replaced.")
        notifier.send("unreadable", lines,
                      title=f"ABS can't read {len(opened)} file{'s' if len(opened) != 1 else ''}")

    _resolve(api, libs, folders, sw, notifier if not first else None, path_maps or {})
    cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - KEEP_DAYS * 86400))
    for path in [p for p, r in sw["open"].items() if r.get("last", "")[:10] < cutoff]:
        log.info("scan watch: %s still unreadable after %d days, no longer followed", path, KEEP_DAYS)
        sw["open"].pop(path)


def _resolve(api, libs, folders, sw, notifier, path_maps):
    """Files reported before that ABS reads now (a track of a book), or that are gone from the library."""
    # only after a whole scan of its library ran without reporting it again
    # (looked at once per scan: the library's items are only listed when a new scan has run)
    cand = {}
    for p, r in sw["open"].items():
        start = (sw["scans"].get(r.get("library")) or {}).get("start", "")
        if start > max(r.get("last", ""), r.get("checked", "")):
            r["checked"] = start
            cand[p] = r
    if not cand:
        return
    done = []
    by_lib = {}
    for p, r in cand.items():
        by_lib.setdefault(r.get("library"), []).append(p)
    for name, paths in by_lib.items():
        lib = libs.get(name)
        if not lib:
            continue
        try:
            items = api.items(lib["id"])
        except ABSError as e:
            log.debug("scan watch: items of %s: %s", name, e)
            continue
        homes = {(i.get("path") or "").rstrip("/"): i["id"] for i in items if i.get("path")}
        pm = path_maps.get(name)
        for p in paths:
            home = next((h for h in homes if p == h or p.startswith(h + "/")), None)
            if home:
                try:
                    item = api.get_item(homes[home])
                except ABSError:
                    continue
                tracks = {a.get("metadata", {}).get("path") for a in (item.get("media") or {}).get("audioFiles") or []}
                if p == home or p in tracks:
                    done.append((p, "ABS reads it now"))
                continue
            here = pm.local(p) if pm else p
            root = _library_of(p, folders)[1]
            root_here = pm.local(root) if (pm and root) else root
            if root_here and os.path.isdir(root_here) and not os.path.exists(here):
                done.append((p, "gone from the library folder (moved, renamed or deleted)"))
    if not done:
        return
    lines = []
    for p, how in done:
        sw["open"].pop(p, None)
        lines.append(f"**{os.path.basename(p)}**: {how}")
        lines.append(f"`{p}`")
        log.info("scan watch: %s: %s", p, how)
    if notifier is None:
        return
    notifier.send("unreadable", lines, title="ABS can read it again" if len(done) == 1 else
                  f"ABS: {len(done)} unreadable files sorted out")
