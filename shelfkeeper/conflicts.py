"""Folder conflicts: compare the two copies of a book and keep the better one.

When folder correction finds the target folder already taken (`John Grisham/The Reckoning` exists and
another copy of the book wants to go there), nothing is merged: the second copy waits in the review
folder (`_unorganized`) and is listed under Needs review. This module compares the two copies (length,
bitrate, codec, channels, size, number of files) and, on your choice, keeps one:

- keep "new": the copy in the review folder replaces the library copy. The library copy's ABS entry and
  files are removed, the review copy is renamed into its place, and the move is checked in ABS.
- keep "old": the library copy stays. The review copy's ABS entry and files are removed.

Nothing is decided automatically: it suggests a copy (a much shorter copy looks incomplete; otherwise
the higher bitrate), and you choose in the Dashboard or with --resolve-conflict PATH --keep new|old.
"""
import json
import logging
import os
import posixpath
import shutil
import subprocess
import time

from .api import ABS, ABSError
from .folders import PathMap, REVIEW_FOLDER, settle_moves
from .state import State

log = logging.getLogger("shelfkeeper.conflicts")

TAKEN = "target taken: "
AUDIO = (".m4b", ".m4a", ".mp3", ".aac", ".flac", ".ogg", ".opus", ".wma", ".wav", ".mp4")
LENGTH_TOLERANCE = 0.03          # copies within 3% of each other's length count as the same recording


class ConflictError(Exception):
    pass


def _target_of(entry):
    """The library folder the book wanted (relative to the library folder), or None if not a conflict."""
    if entry.get("target"):
        return entry["target"]
    reason = entry.get("reason") or ""
    return reason[len(TAKEN):].strip() if reason.startswith(TAKEN) else None


def conflicts(state):
    """Every book waiting in the review folder because its target folder was taken."""
    out = []
    for item_id, e in (state.data.get("folder_review") or {}).items():
        target = _target_of(e)
        if target:
            out.append({"id": item_id, "title": e.get("title", ""), "library": e.get("library", ""),
                        "path": e.get("path", ""), "target": target, "from": e.get("from", "")})
    return sorted(out, key=lambda c: c["title"].lower())


def _ffprobe(path):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams",
                            "-select_streams", "a:0", path], capture_output=True, text=True, timeout=120)
        return json.loads(r.stdout or "{}")
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def folder_stats(local_dir):
    """Length, size, bitrate and format of the audio in a book folder."""
    files = sorted(os.path.join(d, f) for d, _, fs in os.walk(local_dir) for f in fs
                   if f.lower().endswith(AUDIO) and "@eaDir" not in d)
    st = {"files": len(files), "size": 0, "duration": 0.0, "codec": "", "channels": 0, "sample_rate": 0,
          "bitrate_kbps": 0, "formats": sorted({os.path.splitext(f)[1].lower().lstrip(".") for f in files})}
    for i, f in enumerate(files):
        st["size"] += os.path.getsize(f)
        info = _ffprobe(f)
        st["duration"] += float((info.get("format") or {}).get("duration") or 0)
        if i == 0 and info.get("streams"):
            s = info["streams"][0]
            st.update(codec=s.get("codec_name", ""), channels=int(s.get("channels") or 0),
                      sample_rate=int(s.get("sample_rate") or 0))
    if st["duration"]:
        st["bitrate_kbps"] = round(st["size"] * 8 / st["duration"] / 1000)
    st["duration"] = round(st["duration"])
    return st


def suggest(new, old):
    """('new'|'old'|None, why)."""
    if not new["files"] or not old["files"]:
        return ("old" if old["files"] else "new" if new["files"] else None), "the other copy has no audio files"
    a, b = new["duration"], old["duration"]
    if a and b and abs(a - b) > LENGTH_TOLERANCE * max(a, b):
        longer = "new" if a > b else "old"
        diff = abs(a - b)
        gap = f"{diff / 60:.0f} minutes" if diff >= 120 else f"{diff:.0f} seconds"
        return longer, f"the other copy is {gap} shorter and may be incomplete"
    if new["bitrate_kbps"] != old["bitrate_kbps"]:
        better = "new" if new["bitrate_kbps"] > old["bitrate_kbps"] else "old"
        lo, hi = sorted((new["bitrate_kbps"], old["bitrate_kbps"]))
        return better, f"same length, higher bitrate ({hi} vs {lo} kbps)"
    return None, "same length and bitrate"


class _Ctx:
    """Paths and ABS entries for one conflict."""

    def __init__(self, cfg, state, item_id, dry):
        e = (state.data.get("folder_review") or {}).get(item_id)
        if not e or not _target_of(e):
            raise ConflictError("not a folder conflict on the review list")
        self.e, self.id, self.target_rel = e, item_id, _target_of(e)
        lc = cfg.libraries.get(e.get("library", ""))
        if lc is None:
            raise ConflictError(f"library '{e.get('library')}' isn't in the config")
        self.pm = PathMap((lc.folders or {}).get("path_map"))
        self.api = ABS(cfg.url, cfg.token, timeout=cfg.settings["request_timeout"], dry_run=dry)
        lib = next((l for l in self.api.libraries() if l["name"] == e["library"]), None)
        if not lib:
            raise ConflictError(f"library '{e['library']}' isn't in Audiobookshelf")
        self.library = lib
        roots = [f["fullPath"].rstrip("/") for f in self.api.get_library(lib["id"]).get("folders", [])]
        self.root = e.get("root") or next((r for r in roots if os.path.isdir(os.path.join(self.pm.local(r), e["path"]))),
                                          None)
        if not self.root:
            raise ConflictError(f"can't find '{e['path']}' in the library folders - was it moved or removed?")
        self.local_root = self.pm.local(self.root)
        self.new_local = os.path.normpath(os.path.join(self.local_root, e["path"]))
        self.old_local = os.path.normpath(os.path.join(self.local_root, self.target_rel))
        for p in (self.new_local, self.old_local):
            if not p.startswith(os.path.normpath(self.local_root) + os.sep) or p == os.path.normpath(self.local_root):
                raise ConflictError(f"path outside the library folder: {p}")
        self.new_abs = posixpath.join(self.root, *e["path"].split(os.sep))
        self.old_abs = posixpath.join(self.root, *self.target_rel.split(os.sep))

    def old_item(self):
        """The ABS entry of the library copy (at the target folder), or None."""
        want = posixpath.normpath(self.old_abs).lower()
        return next((it for it in self.api.items(self.library["id"])
                     if posixpath.normpath(it.get("path") or "").lower() == want), None)


def compare(cfg, state, item_id):
    c = _Ctx(cfg, state, item_id, True)
    if not os.path.isdir(c.new_local):
        raise ConflictError(f"the review copy is gone: {c.e['path']}")
    new = folder_stats(c.new_local)
    old = folder_stats(c.old_local) if os.path.isdir(c.old_local) else None
    pick, why = suggest(new, old) if old else ("new", "the library folder is gone: Fix folder… moves it there")
    return {"id": item_id, "title": c.e.get("title", ""), "new_path": c.e["path"], "old_path": c.target_rel,
            "new": new, "old": old, "suggest": pick, "why": why}


def _remove(c, item, local, label, dry):
    """Remove a book's ABS entry and its folder."""
    if dry:
        log.info("[dry-run] remove %s: %s (ABS entry and files)", label, os.path.relpath(local, c.local_root))
        return
    if item:
        c.api.delete_item(item["id"], label, hard=True)
        for _ in range(30):                      # ABS removes the folder itself
            if not os.path.exists(local):
                break
            time.sleep(1)
    if os.path.exists(local):                    # no ABS entry, or leftovers (thumbnails, @eaDir)
        shutil.rmtree(local)
    log.info("removed %s: %s", label, os.path.relpath(local, c.local_root))


def resolve(cfg, state, item_id, keep, dry):
    """keep='new': the review copy replaces the library copy. keep='old': the review copy is removed."""
    if keep not in ("new", "old"):
        raise ConflictError("keep must be 'new' (the copy in the review folder) or 'old' (the library copy)")
    c = _Ctx(cfg, state, item_id, dry)
    title = c.e.get("title", "")
    if not os.path.isdir(c.new_local):
        raise ConflictError(f"the review copy is gone: {c.e['path']}")
    if keep == "old":
        _remove(c, {"id": item_id}, c.new_local, f"the review copy of '{title}'", dry)
        msg = f"kept the library copy of '{title}' ({c.target_rel}); removed the copy in {c.e['path']}"
    else:
        if os.path.isdir(c.old_local):
            _remove(c, c.old_item(), c.old_local, f"the library copy of '{title}'", dry)
        if dry:
            log.info("[dry-run] move  %s  ->  %s", c.e["path"], c.target_rel)
        else:
            os.makedirs(os.path.dirname(c.old_local), exist_ok=True)
            os.rename(c.new_local, c.old_local)
            parent = os.path.dirname(c.new_local)
            if os.path.isdir(parent) and not os.listdir(parent) and os.path.basename(parent) != REVIEW_FOLDER:
                os.rmdir(parent)
            log.info("moved  %s  ->  %s", c.e["path"], c.target_rel)
            c.api.scan_library(c.library["id"], c.library["name"])
            lc = cfg.libraries[c.e["library"]]
            settle_moves(c.api, c.library, [{"id": item_id, "title": title, "to": c.old_abs}],
                         float((lc.folders or {}).get("verify_minutes", 30)) * 60)
        msg = f"replaced the library copy of '{title}' with the review copy ({c.target_rel})"
    if dry:
        return "dry run: " + msg
    state.data.setdefault("folder_review", {}).pop(item_id, None)
    state.save()
    log.info(msg)
    return msg


def find(state, path_or_id):
    """A conflict by item id, its review-folder path or its target path."""
    key = (path_or_id or "").strip().strip("/")
    for c in conflicts(state):
        if key in (c["id"], c["path"].strip("/"), c["target"].strip("/")):
            return c
    raise ConflictError(f"no folder conflict for '{path_or_id}' (see --conflicts)")


def _fmt(st):
    if not st:
        return "(missing)"
    h, m = divmod(st["duration"] // 60, 60)
    return (f"{h}h{m:02d}m, {st['bitrate_kbps']} kbps {st['codec']} {st['channels']}ch "
            f"{st['sample_rate'] // 1000 if st['sample_rate'] else '?'} kHz, {st['files']} file(s) "
            f"{'/'.join(st['formats'])}, {st['size'] / 1e6:.0f} MB")


def cli(config_path, dry_run, resolve_path=None, keep=None):
    from .config import load
    cfg = load(config_path)
    dry = cfg.settings["dry_run"] if dry_run is None else bool(dry_run)
    state = State(os.path.join(cfg.config_dir, "state"))
    if resolve_path:
        if not keep:
            raise ConflictError("--resolve-conflict needs --keep new|old")
        print(resolve(cfg, state, find(state, resolve_path)["id"], keep, dry))
        return
    items = conflicts(state)
    if not items:
        print("no folder conflicts")
        return
    for c in items:
        try:
            d = compare(cfg, state, c["id"])
        except (ConflictError, ABSError) as e:
            print(f"{c['title']}: {e}")
            continue
        print(f"{d['title']}\n  new (review): {d['new_path']}\n      {_fmt(d['new'])}\n"
              f"  old (library): {d['old_path']}\n      {_fmt(d['old'])}\n"
              f"  suggested: keep {d['suggest'] or '(either)'} - {d['why']}\n"
              f"  resolve: --resolve-conflict \"{d['new_path']}\" --keep new|old\n")
