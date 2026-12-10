"""Audio files: write the library's metadata into the files' own tags.

Uses Audiobookshelf's own tool (the same as "Embed metadata" in an item's Manage
menu), so ABS does the work with its bundled ffmpeg and, with backup on, keeps a
copy of every original file in its metadata/cache folder.

Each book's metadata is fingerprinted. The first run only records the
fingerprints (unless embed_existing is on), so it doesn't rewrite the whole
library; after that a book is embedded again whenever its metadata changes.
"""
import hashlib
import json
import logging

from .api import ABSError
from .items import ConfigError, matches, validate_filter

log = logging.getLogger("shelfkeeper.files")

EMBED_KEYS = {"enabled", "filter", "backup", "chapters", "embed_existing", "max_per_run"}
FILES_KEYS = {"embed_metadata"}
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
        if int(em.get("max_per_run", 50)) < 1:
            raise ConfigError(f"{where}.embed_metadata.max_per_run must be 1 or more")


def fingerprint(b):
    """What ends up in the tags. A change in any of these means the files are out of date."""
    data = [b.title, b.subtitle, b.authors, b.narrators, [(s.name, s.sequence) for s in b.series],
            b.genres, b.year, b.published_date, b.publisher, b.language, b.asin, b.isbn,
            b.description, b.cover_path, b.num_tracks]
    return hashlib.sha1(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()[:16]


def run_embed(api, library, books, ec, state, dry):
    """Embed metadata into books whose metadata changed. Returns how many were sent to ABS."""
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
