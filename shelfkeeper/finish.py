"""Before and after an import: ask about custom artwork, then give the new book its ASIN, chapter names and cover.

Before (intake.ask_artwork): a finished download waits on the Downloads page until you pick an image, upload one, or
choose no custom artwork. The answers are in their own file (state/intake-artwork.json), so the web page can save one
while a run is busy; the images chosen are copied to state/intake-artwork/ right away.

After: Audiobookshelf has to scan the new folder first, so the book is finished on the same or a later download check.
Only an empty ASIN and chapter titles that just count ('001', 'Chapter 12') are filled in: what you entered stays.
A custom cover is kept as an asset (settings.asset_directory), so it comes back if a match or a scan replaces it.
"""
import hashlib
import io
import json
import logging
import os
import threading
import time

from . import convert, editions
from .api import ABSError
from .items import Book

log = logging.getLogger("shelfkeeper.finish")

FILE, FOLDER = "intake-artwork.json", "intake-artwork"
GIVE_UP = 3 * 86400
MAX_IMAGE = 40 * 2**20
_lock = threading.Lock()


# ------------------------------------------------------------- artwork --
def check_ask(v, where, config_error):
    if v is None or isinstance(v, bool):
        return
    h = v.get("wait_hours", 0) if isinstance(v, dict) and not set(v) - {"wait_hours"} else None
    if h is None or isinstance(h, bool) or not isinstance(h, (int, float)) or h < 0:
        raise config_error(f"{where}: true, false or {{wait_hours: N}} (0 = wait until you answer)")


def answers(state_dir):
    try:
        with open(os.path.join(state_dir, FILE), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save(state_dir, data):
    tmp = os.path.join(state_dir, FILE + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, os.path.join(state_dir, FILE))


def _stem(h):
    return hashlib.sha1(str(h).encode()).hexdigest()


def image_ext(data):
    """'.jpg' / '.png' / '.webp' for a readable image, else ValueError."""
    from PIL import Image
    if len(data) > MAX_IMAGE:
        raise ValueError("the image is larger than 40 MB")
    try:
        im = Image.open(io.BytesIO(data))
        fmt = im.format
        im.verify()
    except Exception:  # noqa: BLE001 - Pillow raises many kinds
        raise ValueError("that isn't an image shelfkeeper can read (use JPG, PNG or WebP)") from None
    ext = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}.get(fmt)
    if not ext:
        raise ValueError(f"{fmt} images can't be used (use JPG, PNG or WebP)")
    return ext


def answer(state_dir, h, data=None, src=None, rel=None):
    """Save the choice for download h: data = the custom image's bytes, None = no custom artwork."""
    rec = {"choice": "none", "at": time.time()}
    ext = image_ext(data) if data is not None else None
    with _lock:
        if data is not None:
            os.makedirs(os.path.join(state_dir, FOLDER), exist_ok=True)
            name = _stem(h) + ext
            with open(os.path.join(state_dir, FOLDER, name), "wb") as f:
                f.write(data)
            rec = {"choice": "image", "file": name, "at": time.time(), **({"src": src, "rel": rel} if src else {})}
        d = answers(state_dir)
        old = (d.get(h) or {}).get("file")
        if old and old != rec.get("file"):               # another choice: an image of another type
            try:
                os.remove(os.path.join(state_dir, FOLDER, old))
            except OSError:
                pass
        d[h] = rec
        _save(state_dir, d)


def forget(state_dir, h):
    with _lock:
        d = answers(state_dir)
        rec = d.pop(h, None)
        _save(state_dir, d)
    for name in ((rec or {}).get("file"), _stem(h) + "-current.jpg"):
        p = os.path.join(state_dir, FOLDER, name) if name else None
        if p and os.path.exists(p):
            os.remove(p)


def current_cover(state_dir, h):
    return os.path.join(state_dir, FOLDER, _stem(h) + "-current.jpg")


def own_cover(local, audio_files):
    """A small copy (JPEG bytes) of the cover a download or folder brings, or None. Best effort."""
    from .artsources import thumbnail
    try:
        data, pic = None, convert.find_cover(local)
        if pic:
            with open(pic, "rb") as f:
                data = f.read()
        elif audio_files and convert.available():
            import subprocess
            data = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", audio_files[0], "-map", "0:v:0", "-frames:v", "1",
                                   "-c:v", "mjpeg", "-f", "image2pipe", "-"], capture_output=True, timeout=60).stdout
        return thumbnail(data, 400)[0] if data else None
    except Exception as e:  # noqa: BLE001 - only a preview
        log.debug("no cover preview for %s: %s", local, e)
        return None


def keep_current_cover(state_dir, h, local, audio_files):
    """Keep that small copy, to show next to the question."""
    small = own_cover(local, audio_files)
    if small:
        try:
            os.makedirs(os.path.join(state_dir, FOLDER), exist_ok=True)
            with open(current_cover(state_dir, h), "wb") as f:
                f.write(small)
        except OSError as e:
            log.debug("cover preview not saved: %s", e)


# ------------------------------------------------------ before the import --
def facts(local, audio_files):
    """{minutes, narrators, asins, chapters} of a download, for editions.Finder.prepare."""
    from .intake import _tags
    probes = convert.order([convert.probe(f) for f in audio_files],
                           local if os.path.isdir(local) else os.path.dirname(local))
    chapters, _ = convert.file_chapters(probes)
    asins = [p["tags"].get(k, "") for p in probes[:1] for k in ("asin", "audible_asin", "cdek")]
    return {"minutes": sum(p["duration"] for p in probes) / 60, "narrators": _tags(local)[1],
            "asins": [a for a in asins if editions.ASIN_RE.fullmatch(a or "")], "chapters": chapters}


# ------------------------------------------------------- after the import --
def _finish_one(api, cfg, library, state, h, rec, b, mc, finder):
    """-> list of what was done."""
    done, m = [], rec.get("match") or {}
    item = api.get_item(b.id)
    media = item["media"]
    asin = (media.get("metadata") or {}).get("asin") or ""
    if m.get("sure") and mc["asin"] and not asin:
        api.update_media(b.id, b.title, {"asin": m["asin"]})
        done.append(f"ASIN {m['asin']} (Audible {m['region'].upper()})")
    if m.get("sure") and mc["chapters"]:
        total = float(media.get("duration") or 0)
        mine = [(float(c["start"]), c.get("title") or "") for c in media.get("chapters") or []]
        new, why = editions.plan_chapters(mine, total, finder.chapters(m["asin"], m["region"])) if total else (None, "no length")
        if new:
            api.set_chapters(b.id, b.title, editions.as_abs(new, total))
            done.append(f"{len(new)} chapter names")
        log.info("finish: '%s' chapters: %s", b.title, why)
    from .onlineart import has_banner, replaces_banners, without_banner
    ans = answers(state.dir).get(h) or {}
    if ans.get("choice") == "image":
        path = os.path.join(state.dir, FOLDER, ans["file"])
        with open(path, "rb") as f:
            data = f.read()
        _custom_cover(api, cfg, library, state, data, os.path.splitext(path)[1], b, ans.get("src"), ans.get("rel"))
        done.append("your cover")
    elif replaces_banners(cfg.settings) and media.get("coverPath"):
        # the cover that came with the download: only one with a store's banner on it is changed
        from PIL import Image
        data = api.get_cover_raw(b.id)
        if data and has_banner(Image.open(io.BytesIO(data))):
            new = without_banner(data, cfg.settings, b.title, (b.authors or [""])[0], b.asin or "")
            if new != data:
                _custom_cover(api, cfg, library, state, new, image_ext(new), b, None, "cover without the store banner")
                done.append("cover without the store banner")
    return done


def _custom_cover(api, cfg, library, state, data, ext, b, src, rel):
    """Set data as the book's cover and keep it as an asset, so it comes back if something replaces it."""
    from . import artsources
    full = Book.from_api(api.get_item(b.id))                        # with the ASIN just set
    t = {"kind": "audio", "library": library, "id": b.id, "title": full.title, "authors": full.authors, "asin": full.asin}
    out = artsources._apply_audio(api, cfg, state, t, data, ext, False)
    ast = artsources.load_state(state.dir)
    if src:
        rel = artsources._rename_applied(cfg, state.dir, artsources.load_scan(state.dir) or {}, ast, src, rel, t, data)
    ast["applied"][artsources.tkey(t)] = {"src": src or "upload", "rel": rel or "your image", "sha": hashlib.sha256(data).hexdigest(),
                                          "at": time.time(), "title": full.title, **out}
    with artsources._lock:
        artsources._save(state.dir, artsources.STATE_FILE, ast)


def unfinished(state, lib_name):
    return any(r.get("finish") == "pending" and r.get("library") == lib_name for r in (state.data.get("intake") or {}).values())


def finish_imports(api, cfg, library, ic, state, dry):
    """Finish the books imported since the last check that Audiobookshelf has scanned by now."""
    todo = {h: r for h, r in (state.data.get("intake") or {}).items()
            if r.get("finish") == "pending" and r.get("library") == library["name"]}
    if not todo or dry:
        return 0
    mc, name = editions.settings(ic.get("match")), library["name"]
    books = {b.rel_path: b for b in (Book.from_api(i) for i in api.items(library["id"])) if not b.missing}
    finder = editions.Finder(api, mc)
    n = 0
    for h, rec in todo.items():
        b = books.get(rec.get("dest"))
        if b is None or not b.duration:
            if time.time() - rec.get("at", 0) > GIVE_UP:
                rec["finish"] = "not found in Audiobookshelf"
                log.warning("[%s] finish: '%s' isn't in Audiobookshelf after 3 days; its ASIN, chapter names and custom "
                            "cover weren't set", name, rec.get("dest"))
            continue
        try:
            did = _finish_one(api, cfg, name, state, h, rec, b, mc, finder)
        except (ABSError, OSError, ValueError, KeyError) as e:
            rec["finish_error"] = str(e)[:200]
            if time.time() - rec.get("at", 0) > GIVE_UP:
                rec["finish"] = "failed"
            log.error("[%s] finish: '%s': %s (tried again at the next check)", name, b.title, e)
            continue
        rec.pop("finish_error", None)
        rec["finish"], rec["finished"] = "done", did
        state.save()
        forget(state.dir, h)
        log.info("[%s] finish: '%s': %s", name, b.title, ", ".join(did) or "nothing to fill in")
        n += 1
    return n


# ----------------------------------------------------- books you have already --
def recheck(api, cfg, state, days, apply, only=()):
    """--check-imports DAYS: what matching and chapter names would do to the books imported in the last DAYS days.
    Changes nothing without apply. Prints one line per book."""
    since = time.time() - days * 86400
    libs = {lib["name"]: lib for lib in api.libraries()}
    count = {"asin": 0, "chapters": 0, "look": 0, "ok": 0}
    for name, lc in cfg.libraries.items():
        if name not in libs or not lc.intake:
            continue
        mc = editions.settings(lc.intake.get("match"))
        rows = [r for r in (state.data.get("intake") or {}).values() if r.get("library") == name and r.get("at", 0) > since
                and r.get("status") in ("imported", "unorganized") and (not only or any(o.lower() in r["dest"].lower() for o in only))]
        books = {b.rel_path: b for b in (Book.from_api(i) for i in api.items(libs[name]["id"]))}
        finder = editions.Finder(api, mc)
        for r in sorted(rows, key=lambda r: r["dest"]):
            b = books.get(r["dest"])
            if b is None:
                print(f"-- {r['dest']}: not in Audiobookshelf under this folder any more")
                continue
            media = api.get_item(b.id)["media"]
            total = float(media.get("duration") or 0)
            mine = [(float(c["start"]), c.get("title") or "") for c in media.get("chapters") or []]
            src = r.get("sources") or {}
            finder.prepare(r["name"], total / 60, b.narrators, [b.asin], mine)
            finder.match([src.get("Album tag")], src.get("files") or b.authors)
            m, notes = finder.result, []
            sure = bool(m and m["sure"])
            if sure and mc["asin"] and not b.asin:
                notes.append(f"set ASIN {m['asin']}")
                count["asin"] += 1
                if apply:
                    api.update_media(b.id, b.title, {"asin": m["asin"]})
            elif sure and b.asin and b.asin != m["asin"]:
                notes.append(f"keep ASIN {b.asin}")
            new, why = editions.plan_chapters(mine, total, finder.chapters(m["asin"], m["region"])) if sure and mc["chapters"] else (None, "")
            if new:
                notes.append(f"{len(new)} chapter names ({why}), e.g. {', '.join(repr(t) for _, t in new[1:3])}")
                count["chapters"] += 1
                if apply:
                    api.set_chapters(b.id, b.title, editions.as_abs(new, total))
            elif why:
                notes.append(f"chapters stay: {why}")
            folder = r["dest"].split("/")[-1]
            if sure and editions.number_clash(editions.numbers(m["title"]), {"title": folder}) == "hard":
                notes.append(f"LOOK: the folder says '{folder}'")
            if not sure or notes and notes[-1].startswith("LOOK"):
                count["look"] += 1
            count["ok"] += sure
            print(f"{'ok' if sure else '??'} {r['dest']}\n     {editions.describe(m)}\n     {'; '.join(notes) or 'nothing to do'}", flush=True)
    print(f"{count['ok']} matched with the right length; {'set' if apply else 'would set'}: {count['asin']} ASINs, "
          f"{count['chapters']} chapter lists; {count['look']} to look at")
