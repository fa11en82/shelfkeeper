"""Audio files: merge multi-file books into one m4b, and write the library's
metadata into the files' own tags.

Uses Audiobookshelf's own tool (the same as "Embed metadata" in an item's Manage
menu), so ABS does the work with its bundled ffmpeg and, with backup on, keeps a
copy of every original file in its metadata/cache folder.

Each book's metadata is fingerprinted. The first run only records the
fingerprints (unless embed_existing is on), so it doesn't rewrite the whole
library; after that a book is embedded again whenever its metadata changes.

Hardlinked books are skipped (skip_hardlinked, default on). ABS writes the new tags into the
existing file, so for a book hardlinked from a download that is still seeding it would change
the download as well, and the torrent would fail its check. A book is skipped while any of its
files has another link (seen through the library mount), or, when shelfkeeper can't see the
library, while intake or bulk import recorded that it was linked. It's embedded once the
download is gone.
"""
import hashlib
import json
import logging
import os
import time

from .api import ABSError
from .items import ConfigError, matches, validate_filter

log = logging.getLogger("shelfkeeper.files")

EMBED_KEYS = {"enabled", "filter", "backup", "chapters", "embed_existing", "max_per_run", "skip_hardlinked"}
MERGE_KEYS = {"enabled", "filter", "min_files", "codec", "bitrate", "channels", "max_per_run",
              "timeout_minutes", "retry_failed_days"}
FILES_KEYS = {"embed_metadata", "merge_m4b"}
BATCH = 25


def check_config(fc, where):
    if not isinstance(fc, dict):
        raise ConfigError(f"{where}: expected a mapping")
    extra = set(fc) - FILES_KEYS
    if extra:
        raise ConfigError(f"{where}: unknown key(s) {sorted(extra)}; allowed: {sorted(FILES_KEYS)}")
    em = fc.get("embed_metadata")
    if em is not None:
        if em is True:
            return
        if not isinstance(em, dict):
            raise ConfigError(f"{where}.embed_metadata: expected a mapping (or true)")
        extra = set(em) - EMBED_KEYS
        if extra:
            raise ConfigError(f"{where}.embed_metadata: unknown key(s) {sorted(extra)}; allowed: {sorted(EMBED_KEYS)}")
        if em.get("filter") is not None:
            validate_filter(em["filter"], f"{where}.embed_metadata.filter")
        if "skip_hardlinked" in em and not isinstance(em["skip_hardlinked"], bool):
            raise ConfigError(f"{where}.embed_metadata.skip_hardlinked must be true or false")
        if int(em.get("max_per_run", 50)) < 1:
            raise ConfigError(f"{where}.embed_metadata.max_per_run must be 1 or more")
    mc = fc.get("merge_m4b")
    if mc is not None and mc is not True:
        if not isinstance(mc, dict):
            raise ConfigError(f"{where}.merge_m4b: expected a mapping (or true)")
        extra = set(mc) - MERGE_KEYS
        if extra:
            raise ConfigError(f"{where}.merge_m4b: unknown key(s) {sorted(extra)}; allowed: {sorted(MERGE_KEYS)}")
        if mc.get("filter") is not None:
            validate_filter(mc["filter"], f"{where}.merge_m4b.filter")
        if int(mc.get("min_files", 2)) < 2:
            raise ConfigError(f"{where}.merge_m4b.min_files must be 2 or more")
        if int(mc.get("max_per_run", 1)) < 1:
            raise ConfigError(f"{where}.merge_m4b.max_per_run must be 1 or more")


def fingerprint(b):
    """What ends up in the tags. A change in any of these means the files are out of date."""
    data = [b.title, b.subtitle, b.authors, b.narrators, [(s.name, s.sequence) for s in b.series],
            b.genres, b.year, b.published_date, b.publisher, b.language, b.asin, b.isbn,
            b.description, b.cover_path]
    return hashlib.sha1(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _linked_records(state, lib_name):
    """Library folders intake / bulk import put in as hardlinks."""
    return {(r.get("dest") or "").strip("/") for r in (state.data.get("intake") or {}).values()
            if r.get("linked") and r.get("library") == lib_name and r.get("dest")}


def is_hardlinked(b, pm, records):
    """-> (linked?, how we know)."""
    local = pm.local(b.path) if pm else b.path
    if local and os.path.exists(local):
        from .intake import hardlinked
        return hardlinked(local), "seen"
    rel = (b.rel_path or "").strip("/")
    return any(rel == r or rel.startswith(r + "/") or r.startswith(rel + "/") for r in records), "recorded"


def run_embed(api, library, books, ec, state, dry, pm=None):
    """Embed metadata into books whose metadata changed. Returns how many were sent to ABS.
    pm: a folders.PathMap to find the books' folders in this container (hardlink check)."""
    if ec is None or ec is False:
        return 0
    if ec is True:
        ec = {}
    if not ec.get("enabled", True):
        return 0
    name = library["name"]
    seen = state.data.setdefault("embedded", {}).setdefault(library["id"], {})
    first = not seen
    todo, baseline = [], 0
    for b in books:
        if not b.num_tracks or not matches(b, ec.get("filter")):
            continue
        fp = fingerprint(b)
        if seen.get(b.id) == fp:
            continue
        if first and not ec.get("embed_existing"):
            if not dry:
                seen[b.id] = fp
            baseline += 1
            continue
        todo.append((b, fp))
    if todo and ec.get("skip_hardlinked", True):
        records, keep = _linked_records(state, name), []
        for b, fp in todo:
            linked, how = is_hardlinked(b, pm, records)
            if linked:
                log.info("[%s] embed metadata: skipping '%s': its files are hardlinked to a download (%s), and "
                         "ABS writes tags into the file itself, which would change the download too. Tried again "
                         "next run%s", name, b.title, "still linked" if how == "seen" else "recorded at import",
                         "" if how == "seen" else " (mount the library into shelfkeeper so it can see when the "
                         "download is gone)")
                continue
            keep.append((b, fp))
        todo = keep
    if baseline:
        log.info("[%s] embed metadata: first run, noted %d books as they are now; from now on a book's files "
                 "are updated when its metadata changes (embed_existing: true does the whole library)", name, baseline)
    if not todo:
        log.debug("[%s] embed metadata: nothing changed", name)
        return 0
    limit = int(ec.get("max_per_run", 50))
    log.info("[%s] embed metadata: %d books changed%s", name, len(todo),
             f" (doing {limit} this run)" if len(todo) > limit else "")
    todo = todo[:limit]
    if dry:
        for b, _ in todo:
            log.info("[dry-run] [%s] embed metadata into the files of '%s'", name, b.title)
        return len(todo)
    sent = 0
    for i in range(0, len(todo), BATCH):
        chunk = todo[i:i + BATCH]
        try:
            api.embed_metadata([b.id for b, _ in chunk], backup=ec.get("backup", True),
                               chapters=bool(ec.get("chapters", False)))
            ok = chunk
        except ABSError as e:
            # ABS refuses the whole batch if one book is busy: retry one at a time
            log.debug("[%s] embed metadata batch refused (%s); sending one by one", name, e)
            ok = []
            for b, fp in chunk:
                try:
                    api.embed_metadata([b.id], backup=ec.get("backup", True), chapters=bool(ec.get("chapters", False)))
                    ok.append((b, fp))
                except ABSError as e2:
                    log.warning("[%s] embed metadata into '%s' failed (tried again next run): %s", name, b.title, e2)
        for b, fp in ok:
            seen[b.id] = fp
            log.info("[%s] embed metadata: '%s'", name, b.title)
        sent += len(ok)
    state.save()
    log.info("[%s] embed metadata: %d books queued in Audiobookshelf (it writes the files in the background)", name, sent)
    return sent


# ------------------------------------------------------------- m4b merge --
def _wait_for_merge(api, item_id, timeout, poll=20):
    """Wait for ABS's encode-m4b task of this book. Returns (ok, error text)."""
    deadline = time.time() + timeout
    seen = False
    while time.time() < deadline:
        time.sleep(poll)
        try:
            tasks = [t for t in api.tasks() if t.get("action") == "encode-m4b"
                     and (t.get("data") or {}).get("libraryItemId") == item_id]
        except ABSError as e:
            log.debug("merge: can't read ABS tasks: %s", e)
            continue
        if not tasks:
            return (True, None) if seen else (None, None)   # gone: finished (seen) or never listed
        seen = True
        t = tasks[-1]
        if t.get("isFailed"):
            return False, t.get("error") or "the merge failed"
        if t.get("isFinished"):
            return True, None
    return False, f"still running after {timeout // 60} minutes (left running in ABS)"


def _audio(item):
    """(number of audio files, duration) ABS has for a library item."""
    media = (item or {}).get("media") or {}
    tracks = len(media.get("tracks") or media.get("audioFiles") or []) or int(media.get("numTracks") or 0)
    return tracks, float(media.get("duration") or 0)


def _wait_for_rescan(api, item_id, old_duration, timeout, every=10):
    """After a merge ABS rescans the book's folder, and while it does it reports no audio files (or still the
    old ones). Wait until it sees one file of about the old length, or until `timeout` seconds pass; the item
    as last seen."""
    end = time.time() + max(0.0, timeout)
    while True:
        item = api.get_item(item_id)
        tracks, dur = _audio(item)
        if tracks == 1 and (not old_duration or dur > 0):
            return item
        if time.time() >= end:
            return item
        log.debug("merge m4b: waiting for ABS's rescan of %s (%d audio file(s) so far)", item_id, tracks)
        time.sleep(every)


def run_merge(api, library, books, mc, state, dry):
    """Merge books made of several audio files into one m4b with chapters. Returns how many were merged."""
    if mc is None or mc is False:
        return 0
    if mc is True:
        mc = {}
    if not mc.get("enabled", True):
        return 0
    name = library["name"]
    done = state.data.setdefault("merged", {})
    retry = float(mc.get("retry_failed_days", 7)) * 86400
    min_files = int(mc.get("min_files", 2))
    todo = []
    for b in books:
        if b.is_file or b.num_tracks < min_files or not matches(b, mc.get("filter")):
            continue
        prev = done.get(b.id)
        if prev and prev.get("result") == "merged":
            continue                       # merged before; ABS may not have rescanned it yet
        if prev and prev.get("result") == "failed" and time.time() - prev.get("at", 0) < retry:
            continue
        todo.append(b)
    if not todo:
        log.debug("[%s] merge m4b: no books with %d+ audio files", name, min_files)
        return 0
    limit = int(mc.get("max_per_run", 1))
    log.info("[%s] merge m4b: %d books have %d+ audio files%s", name, len(todo), min_files,
             f" (doing {limit} this run)" if len(todo) > limit else "")
    merged = 0
    opts = {"codec": str(mc.get("codec", "aac")), "bitrate": str(mc.get("bitrate", "128k")),
            "channels": int(mc.get("channels", 2))}
    for b in todo[:limit]:
        if dry:
            log.info("[dry-run] [%s] merge m4b: '%s' (%d files) into one m4b (%s %s)",
                     name, b.title, b.num_tracks, opts["codec"], opts["bitrate"])
            continue
        log.info("[%s] merge m4b: '%s': merging %d files (%s %s); ABS keeps the originals in its cache",
                 name, b.title, b.num_tracks, opts["codec"], opts["bitrate"])
        try:
            api.encode_m4b(b.id, b.title, **opts)
            ok, err = _wait_for_merge(api, b.id, int(mc.get("timeout_minutes", 180)) * 60)
            if ok is None:
                ok, err = True, None   # finished before the first look
            api.scan_item(b.id)
            after = _wait_for_rescan(api, b.id, b.duration, float(mc.get("rescan_wait_minutes", 10)) * 60) if ok else None
        except ABSError as e:
            ok, err, after = False, str(e)[:200], None
        if ok and after is not None:
            tracks, dur = _audio(after)
            if tracks != 1:
                ok, err = False, (f"ABS still sees {tracks} audio files {int(mc.get('rescan_wait_minutes', 10))} min "
                                  "after the merge")
            elif b.duration and abs(dur - b.duration) > max(5.0, b.duration * 0.005):
                ok, err = False, (f"the merged file is {dur / 60:.1f} min long, the originals were "
                                  f"{b.duration / 60:.1f} min: check it")
        done[b.id] = {"title": b.title, "result": "merged" if ok else "failed", "at": time.time(),
                      **({} if ok else {"error": err})}
        state.save()
        if ok:
            merged += 1
            log.info("[%s] merge m4b: '%s' is now one m4b with chapters", name, b.title)
        else:
            log.error("[%s] merge m4b: '%s': %s. The original files are in ABS's metadata/cache/items/%s "
                      "folder until ABS's cache is purged.", name, b.title, err, b.id)
    return merged
