"""Artwork sources: folders of cover images (a local disk, or a NAS share mounted on the host) matched to
the books in your Audiobookshelf libraries and your ebook library (Calibre run by CWA).

  * scan(): lists every image in every source and matches it to books: by ASIN or ISBN in the file name,
    otherwise by title and author (`Author - Title`, `Title - Author`, `Title`, or a generic file such as
    `cover.jpg` named by its folders: `Author/Title/cover.jpg`). One image can match the audiobook and
    the ebook of the same book. Saved in state/artwork-scan.json.
  * apply(): an audiobook's image is copied into the asset folder (named by ASIN, else the item id) and the
    cover is updated at once, overlays included, the way the covers step does it; the covers step keeps it
    from then on. An ebook's cover goes through CWA (cwa.py); its old cover is kept first so it can be put back.
  * remove(): takes a cover set here away again (the saved original comes back).

Nothing is applied on its own: you choose on the Covers page. Dry run is followed.
"""
import hashlib
import io
import json
import logging
import os
import re
import shutil
import threading
import time
import types

from . import ebooks
from .artwork import IMAGE_EXTS, AssetIndex, _process_one, sanitize
from .items import Book

log = logging.getLogger("shelfkeeper.artwork")

GENERIC = {"cover", "poster", "folder", "front", "book", "artwork", "default", "image", "thumb", "jacket",
           "audiobook", "ebook", "art"}
ASIN_RE = re.compile(r"(?<![A-Z0-9])(B0[0-9A-Z]{8})(?![A-Z0-9])")
ISBN_RE = re.compile(r"(?<!\d)(97[89]\d{10}|\d{9}[\dX])(?![\dX])")
SCAN_FILE = "artwork-scan.json"
DUP_DIR = "_duplicates"           # exact copies set aside by rename (rename: true)
STATE_FILE = "artwork.json"
_lock = threading.Lock()


def check_sources(sources, config_error):
    if sources is None:
        return
    if not isinstance(sources, list):
        raise config_error("settings.artwork_sources: a list of {name, path}")
    names = set()
    for i, s in enumerate(sources):
        if not isinstance(s, dict) or not s.get("path") or set(s) - {"name", "path", "rename", "pending"}:
            raise config_error(f"settings.artwork_sources[{i}]: give path (a folder in the container) and a name "
                               "(and rename: true to rename images to their book when applied, pending: a subfolder "
                               "for images waiting for a book)")
        if "rename" in s and not isinstance(s["rename"], bool):
            raise config_error(f"settings.artwork_sources[{i}].rename must be true or false")
        if s.get("pending") is not None:
            pf = s["pending"]
            if (not isinstance(pf, str) or not pf.strip() or pf.strip() in (".", "..", DUP_DIR)
                    or "/" in pf or "\\" in pf):
                raise config_error(f"settings.artwork_sources[{i}].pending: the name of one subfolder of the source "
                                   f"(not {DUP_DIR}), for example Pending")
            if not s.get("rename"):
                raise config_error(f"settings.artwork_sources[{i}].pending needs rename: true (an assigned image is "
                                   "renamed to its book as it moves up)")
        n = str(s.get("name") or s["path"])
        if n in names:
            raise config_error(f"settings.artwork_sources: the name '{n}' is used twice")
        names.add(n)


def sources_of(settings):
    return [{"name": str(s.get("name") or s["path"]), "path": s["path"], "rename": bool(s.get("rename")),
             "pending": (s.get("pending") or "").strip() or None}
            for s in settings.get("artwork_sources") or []]


def in_pending(src, rel):
    """Is this image (rel in source src, a sources_of entry) in the source's pending folder?"""
    return bool(src.get("pending")) and rel.replace("\\", "/").split("/", 1)[0] == src["pending"]


# ----------------------------------------------------------------- state --
def _load(state_dir, name, default):
    try:
        with open(os.path.join(state_dir, name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save(state_dir, name, data):
    tmp = os.path.join(state_dir, name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, os.path.join(state_dir, name))


def load_state(state_dir):
    st = _load(state_dir, STATE_FILE, {})
    st.setdefault("applied", {})            # target key -> {src, rel, sha, at, file (audio asset) | original (ebook)}
    st.setdefault("dismissed", [])          # "image key|target key" pairs
    return st


def load_scan(state_dir):
    return _load(state_dir, SCAN_FILE, None)


def tkey(t):
    return f"{t['kind']}:{t['library']}:{t['id']}"


def ikey(src, rel):
    return f"{src}/{rel}"


# ----------------------------------------------------------------- names --
def _clean(s):
    s = re.sub(r"[\[{(][^\]})]*[\]})]", " ", s)                     # (2019) [retail] {tmdb-1}
    s = re.sub(r"[ _.-]+(cover|poster|front|art|artwork|hq|hd|\d{3,4}x\d{3,4})$", "", s.strip(), flags=re.I)
    return re.sub(r"\s+", " ", s).strip(" -_.")


def image_info(rel, index=None):
    """What an image's path says about its book: {asin, isbn, title, authors}."""
    parts = rel.replace("\\", "/").split("/")
    stem = os.path.splitext(parts[-1])[0]
    folders = [p for p in parts[:-1] if p]
    text = " ".join(parts)
    asin = next(iter(ASIN_RE.findall(text.upper())), None)
    isbn = next((x for x in ISBN_RE.findall(text.upper().replace("-", "")) if len(x) in (10, 13)), None)
    base = _clean(stem)
    if base.lower() in GENERIC or re.fullmatch(r"(cover|poster|folder)[\s_-]*\d*", base.lower()) or not base:
        base = _clean(folders[-1]) if folders else ""
        if len(folders) >= 2 and " - " not in base:         # Author/Title/cover.jpg
            base = f"{_clean(folders[-2])} - {base}"
    title, authors = ebooks.name_meta(base, index) if base else ("", [])
    if not authors and folders and base == _clean(stem) and len(folders) >= 1:
        # Author/Title.jpg
        cand = _clean(folders[-1])
        if index is not None and ebooks.person_key(cand) in index.authors:
            authors = [cand]
    return {"asin": asin, "isbn": isbn, "title": title, "authors": authors}


def walk_images(path):
    out = []
    for d, dirs, files in os.walk(path):
        dirs[:] = sorted(x for x in dirs if not x.startswith((".", "@", "#")) and x != DUP_DIR)
        for fn in sorted(files):
            if fn.startswith(".") or os.path.splitext(fn)[1].lower() not in IMAGE_EXTS:
                continue
            p = os.path.join(d, fn)
            try:
                st = os.stat(p)
            except OSError:
                continue
            out.append({"rel": os.path.relpath(p, path), "size": st.st_size, "mtime": int(st.st_mtime)})
    return out


# --------------------------------------------------------------- targets --
def audio_targets(api, cfg):
    libs = {l["name"]: l for l in api.libraries()}
    out = []
    for name in cfg.libraries:
        lib = libs.get(name)
        if not lib or lib.get("mediaType", "book") != "book":
            continue
        for it in api.items(lib["id"]):
            b = Book.from_api(it)
            if b.missing:
                continue
            out.append({"kind": "audio", "library": name, "id": b.id, "title": b.title, "authors": b.authors,
                        "asin": (b.asin or "").upper() or None, "isbn": (b.isbn or "").replace("-", "") or None,
                        "has_cover": bool(b.cover_path)})
    return out


def ebook_targets(cfg):
    ec = cfg.ebooks or {}
    if not ec.get("library"):
        return []
    out = []
    for b in ebooks.load_books(ec["library"]):
        ids = {k.lower(): v for k, v in (b["identifiers"] or {}).items()}
        asin = next((ids[k] for k in ("asin", "amazon", "mobi-asin", "audible") if ids.get(k)), None)
        out.append({"kind": "ebook", "library": "Ebooks", "id": b["id"], "title": b["title"], "authors": b["authors"],
                    "asin": asin.upper() if asin else None, "isbn": (ids.get("isbn") or "").replace("-", "") or None,
                    "has_cover": b["cover"], "path": b["path"]})
    return out


# ------------------------------------------------------------------ scan --
def scan(api, cfg, state_dir):
    """List every source image and match it to books. Saves and returns the scan."""
    t0 = time.time()
    sources = sources_of(cfg.settings)
    targets, errors = [], []
    try:
        targets += audio_targets(api, cfg)
    except Exception as e:  # noqa: BLE001 - an unreachable ABS shouldn't stop ebook matching
        errors.append(f"Audiobookshelf: {e}")
    try:
        targets += ebook_targets(cfg)
    except Exception as e:  # noqa: BLE001
        errors.append(f"ebook library: {e}")
    by_asin, by_isbn = {}, {}
    indexes = {}
    for i, t in enumerate(targets):
        if t["asin"]:
            by_asin.setdefault(t["asin"], []).append(i)
        if t["isbn"]:
            by_isbn.setdefault(t["isbn"], []).append(i)
        indexes.setdefault((t["kind"], t["library"]), []).append({**t, "formats": [], "_i": i})
    indexes = {k: ebooks.Index(v) for k, v in indexes.items()}
    all_authors = ebooks.Index([])
    for ix in indexes.values():
        for a, bs in ix.by_author.items():
            all_authors.by_author[a] = bs
    images, matches = [], []
    for src in sources:
        if not os.path.isdir(src["path"]):
            errors.append(f"source '{src['name']}': {src['path']} isn't visible in the container (mount it)")
            continue
        for im in walk_images(src["path"]):
            info = image_info(im["rel"], all_authors)
            row = {"src": src["name"], **im, **info}
            hits = []
            if info["asin"]:
                hits += [(i, "ASIN") for i in by_asin.get(info["asin"], [])]
            if info["isbn"]:
                hits += [(i, "ISBN") for i in by_isbn.get(info["isbn"], [])]
            if not hits and info["title"]:
                for ix in indexes.values():
                    b = ix.find(info["title"], info["authors"])
                    if b:
                        hits.append((b["_i"], "title and author" if info["authors"] else "title"))
            seen = set()
            for i, how in hits:
                if i not in seen:
                    seen.add(i)
                    matches.append({"img": ikey(src["name"], im["rel"]), "target": i, "how": how})
            row["matched"] = bool(seen)
            images.append(row)
    for t in targets:
        t.pop("_i", None)
    _compare(api, cfg, sources, images, targets, matches)
    result = {"at": time.time(), "seconds": round(time.time() - t0, 1), "sources": [
        {**s, "visible": os.path.isdir(s["path"]), "images": sum(1 for x in images if x["src"] == s["name"])}
        for s in sources], "images": images, "targets": targets, "matches": matches, "errors": errors}
    with _lock:
        _save(state_dir, SCAN_FILE, result)
    _assign_pending(cfg, state_dir, result, sources)
    log.info("artwork: %d images in %d source(s), %d match(es) for %d audiobooks and %d ebooks (%.1fs)%s",
             len(images), len(sources), len(matches), sum(1 for t in targets if t["kind"] == "audio"),
             sum(1 for t in targets if t["kind"] == "ebook"), result["seconds"],
             "; " + "; ".join(errors) if errors else "")
    for e in errors:
        log.warning("artwork: %s", e)
    return result


# --------------------------------------------------------------- compare --
def img_facts(data):
    """Pixel size, bytes, sha256 and a small picture hash of an image (None for what isn't one)."""
    from PIL import Image
    try:
        im = Image.open(io.BytesIO(data))
        w, h = im.size
        im.draft("L", (64, 64))
        g = im.convert("L").resize((17, 16))
        px = list(g.getdata())
        dh = 0
        for r in range(16):
            for c in range(16):
                dh = (dh << 1) | (px[r * 17 + c] > px[r * 17 + c + 1])
    except Exception:  # noqa: BLE001 - a damaged or odd file just has no facts
        return None
    return {"w": w, "h": h, "bytes": len(data), "sha": hashlib.sha256(data).hexdigest(), "dh": f"{dh:064x}"}


def same_picture(a, b):
    """'exact' (the same file), 'same' (the same picture at the same size, saved again), 'similar' (the same
    picture at another size) or None."""
    if not a or not b:
        return None
    if a["sha"] == b["sha"]:
        return "exact"
    if bin(int(a["dh"], 16) ^ int(b["dh"], 16)).count("1") > 6:
        return None
    return "same" if (a["w"], a["h"]) == (b["w"], b["h"]) else "similar"


def _compare(api, cfg, sources, images, targets, matches):
    """Note the pixel size and file size of every matched image and of its book's current cover, and whether
    the image already is that cover (set in Audiobookshelf or CWA by hand, say)."""
    from concurrent.futures import ThreadPoolExecutor
    roots = {s["name"]: s["path"] for s in sources}
    by_key = {ikey(i["src"], i["rel"]): i for i in images}

    def image(k):
        i = by_key[k]
        try:
            with open(os.path.join(roots[i["src"]], i["rel"]), "rb") as f:
                i["facts"] = img_facts(f.read())
        except OSError:
            i["facts"] = None

    def cover(n):
        t = targets[n]
        data = None
        try:
            if t["kind"] == "audio":
                data = api.get_cover_raw(t["id"]) if t["has_cover"] else None
            elif t["has_cover"]:
                with open(ebook_cover_path(cfg, t["path"]), "rb") as f:
                    data = f.read()
        except Exception as e:  # noqa: BLE001 - no comparison for this one book
            log.debug("artwork: current cover of '%s': %s", t["title"], e)
        t["cover"] = img_facts(data) if data else None

    with ThreadPoolExecutor(8) as ex:
        list(ex.map(image, {m["img"] for m in matches}))
        list(ex.map(cover, {m["target"] for m in matches}))
    for m in matches:
        m["same"] = same_picture(by_key[m["img"]].get("facts"), targets[m["target"]].get("cover"))


def _assign_pending(cfg, state_dir, scan_data, sources):
    """Images in a source's pending folder that already are a book's cover (set by hand in Audiobookshelf or
    CWA, say) are assigned: renamed to the book and moved up into the source folder, as Set cover does.
    Also makes the pending folder when it's missing. Not in dry run."""
    srcs = {s["name"]: s for s in sources if s.get("pending") and s.get("rename")}
    if not srcs:
        return
    dry = cfg.settings.get("dry_run")
    for s in srcs.values():
        if not dry and os.path.isdir(s["path"]):
            try:
                os.makedirs(os.path.join(s["path"], s["pending"]), exist_ok=True)
            except OSError as e:
                log.warning("artwork: couldn't make the pending folder in '%s' (%s)", s["name"], e)
    ast = load_state(state_dir)
    done = set()
    for m in list(scan_data["matches"]):
        src, rel = m["img"].split("/", 1)
        s = srcs.get(src)
        if not s or m.get("same") not in ("exact", "same") or not in_pending(s, rel) or m["img"] in done:
            continue
        t = scan_data["targets"][m["target"]]
        done.add(m["img"])
        if dry:
            log.info("artwork: [dry-run] would assign %s to '%s' (it already is its cover)", rel, t["title"])
            continue
        try:
            with open(source_path(cfg.settings, src, rel), "rb") as f:
                data = f.read()
        except (OSError, ValueError) as e:
            log.warning("artwork: pending image %s: %s", rel, e)
            continue
        new = _rename_applied(cfg, state_dir, scan_data, ast, src, rel, t, data)
        if new != rel:
            log.info("artwork: %s is '%s's cover: assigned as %s", rel, t["title"], new)
    if done and not dry:
        with _lock:
            _save(state_dir, STATE_FILE, ast)


def _size(f):
    return {"w": f["w"], "h": f["h"], "bytes": f["bytes"]} if f else None


# ----------------------------------------------------------------- paths --
def source_path(settings, src, rel):
    """The file of a source image, refusing anything outside the source folder."""
    s = next((x for x in sources_of(settings) if x["name"] == src), None)
    if s is None:
        raise ValueError(f"no artwork source '{src}'")
    root = os.path.realpath(s["path"])
    p = os.path.realpath(os.path.join(root, rel))
    if not p.startswith(root + os.sep) or os.path.splitext(p)[1].lower() not in IMAGE_EXTS or not os.path.isfile(p):
        raise ValueError("no such image")
    return p


def thumbnail(data, width=320):
    from PIL import Image, ImageOps
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    size = img.size
    img.thumbnail((width, width * 2))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=82)
    return buf.getvalue(), size


def ebook_cover_path(cfg, book_path):
    root = os.path.realpath(cfg.ebooks["library"])
    p = os.path.realpath(os.path.join(root, book_path, "cover.jpg"))
    if not p.startswith(root + os.sep):
        raise ValueError("bad path")
    return p


# ----------------------------------------------------------------- apply --
def _asset_dir(cfg, library):
    """The folder the covers step reads for this library: <asset_directory>/<library> when it exists,
    otherwise asset_directory itself (writing there keeps the covers step reading the same folder)."""
    root = cfg.settings["asset_directory"]
    lib_dir = os.path.join(root, library)
    return lib_dir if os.path.isdir(lib_dir) else root


def _apply_audio(api, cfg, state, t, data, ext, dry):
    lib_cfg = cfg.libraries[t["library"]]
    book = Book.from_api(api.get_item(t["id"]))
    key = sanitize(book.asin or book.id)
    lib_dir = _asset_dir(cfg, t["library"])
    target = os.path.join(lib_dir, key + ext)
    if dry:
        log.info("[dry-run] artwork: %s: cover from the artwork source (asset %s)", book.title, os.path.basename(target))
        return {"file": target}
    os.makedirs(lib_dir, exist_ok=True)
    keep = os.path.join(state.dir, "artwork-replaced")
    for e in IMAGE_EXTS:                                    # an asset of the same name is set aside, not lost
        old = os.path.join(lib_dir, key + e)
        if os.path.exists(old):
            os.makedirs(keep, exist_ok=True)
            shutil.move(old, os.path.join(keep, f"{t['library']}-{key}-{int(time.time())}{e}"))
    tmp = target + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, target)
    assets = AssetIndex(lib_dir)
    _process_one(api, book, lib_cfg.overlays, assets, state.covers, state.originals_dir, cfg.config_dir, False)
    log.info("artwork: %s: new cover (asset %s)", book.title, os.path.relpath(target, cfg.settings["asset_directory"]))
    return {"file": target}


def _tiny(data):
    """(32x32 colour thumbnail, shorter side in pixels), or None for what isn't an image."""
    from PIL import Image
    try:
        im = Image.open(io.BytesIO(data))
        return im.convert("RGB").resize((32, 32), Image.Resampling.BOX).tobytes(), min(im.size)
    except Exception:  # noqa: BLE001
        return None


def _alike(a, b, limit=6.0):
    """The same picture at any size or quality? Compares colours, so plain backgrounds don't confuse it."""
    return bool(a and b) and sum(abs(x - y) for x, y in zip(a[0], b[0])) / len(a[0]) < limit


class Chosen:
    """When a custom cover set here was replaced in Audiobookshelf: was that you, or a match or scan?

    A match brings the store's cover and a scan the one from the audio files, so those two are undone. Any other
    picture is one somebody picked: it becomes the book's custom cover, protected like the one before."""

    def __init__(self, library, state, dry=False):
        self.library, self.state, self.dry = library, state, dry

    def _store_covers(self, book):
        """Thumbnails of the store's covers for the book's ASIN, or None when no region answered."""
        from .editions import DEFAULTS
        from .onlineart import _audible, _get
        got, answered = [], False
        for region in DEFAULTS["regions"]:
            try:
                rows = _audible("", "", book.asin, region)
                answered = True
                got += [_tiny(_get(x["thumb"])[0]) for x in rows]
            except Exception as e:  # noqa: BLE001 - this region didn't answer
                log.debug("store cover %s/%s: %s", book.asin, region, e)
            if got:
                break
        return got if answered else None

    def check(self, book, current, asset, asset_path, before):
        """-> the new asset's path (yours: kept), None (undo it), or 'unsure' (decide at the next run)."""
        key = f"audio:{self.library}:{book.id}"
        ast = load_state(self.state.dir)
        rec = ast["applied"].get(key)
        if not rec or os.path.realpath(rec.get("file") or "") != os.path.realpath(asset_path):
            return None                                             # an asset you manage by hand in the asset folder: it wins
        now, was = _tiny(current), _tiny(asset)
        if now is None or (_alike(now, was) and now[1] <= was[1]) or (before and _alike(now, _tiny(before))):
            return None                                             # (your own picture again, but larger, is a change you made)
        if book.asin and not _alike(now, was):
            store = self._store_covers(book)
            if store is None:
                return "unsure"
            if any(_alike(now, s) for s in store):
                return None
        from PIL import Image
        ext = {"PNG": ".png", "WEBP": ".webp"}.get(Image.open(io.BytesIO(current)).format, ".jpg")
        new = os.path.splitext(asset_path)[0] + ext
        log.info("%sartwork: %s: you changed its cover in Audiobookshelf; that one is kept and protected now",
                 "[dry-run] " if self.dry else "", book.title)
        if self.dry:
            return new
        keep = os.path.join(self.state.dir, "artwork-replaced")
        os.makedirs(keep, exist_ok=True)
        shutil.move(asset_path, os.path.join(keep, f"{self.library}-{os.path.splitext(os.path.basename(asset_path))[0]}"
                                                   f"-{int(time.time())}{os.path.splitext(asset_path)[1]}"))
        with open(new + ".tmp", "wb") as f:
            f.write(current)
        os.replace(new + ".tmp", new)
        ast["applied"][key] = {**rec, "src": "Audiobookshelf", "rel": "changed there by you", "file": new,
                               "sha": hashlib.sha256(current).hexdigest(), "at": time.time()}
        with _lock:
            _save(self.state.dir, STATE_FILE, ast)
        return new


def _cwa(cfg):
    from .cwa import CWA
    ec = cfg.ebooks or {}
    return CWA(ec.get("cwa_url"), ec.get("cwa_username"), ec.get("cwa_password"),
               timeout=cfg.settings["request_timeout"], verify_ssl=ec.get("cwa_verify_ssl", True))


def _apply_ebook(cfg, state, t, data, ext, dry, cwa):
    orig_dir = os.path.join(state.dir, "originals", "ebooks")
    orig = os.path.join(orig_dir, f"{t['id']}.jpg")
    if dry:
        log.info("[dry-run] artwork: ebook %s: cover from the artwork source (through CWA)", t["title"])
        return {"original": orig}
    if not os.path.exists(orig):                            # the cover before the first change, kept to put back
        cur = ebook_cover_path(cfg, t["path"])
        if os.path.exists(cur):
            os.makedirs(orig_dir, exist_ok=True)
            shutil.copyfile(cur, orig)
    cwa.set_cover(t["id"], data, "cover" + ext)
    log.info("artwork: ebook %s: new cover (through CWA)", t["title"])
    return {"original": orig if os.path.exists(orig) else None}


def find_target(api, cfg, state_dir, key):
    """The book of a target key: from the last scan, or (an audiobook added since) from Audiobookshelf. None = unknown."""
    t = next((x for x in (load_scan(state_dir) or {}).get("targets", []) if tkey(x) == key), None)
    parts = str(key).split(":")
    if t is None and len(parts) >= 3 and parts[0] == "audio" and ":".join(parts[1:-1]) in cfg.libraries:
        b = Book.from_api(api.get_item(parts[-1]))
        t = {"kind": "audio", "library": ":".join(parts[1:-1]), "id": b.id, "title": b.title, "authors": b.authors,
             "asin": (b.asin or "").upper() or None, "isbn": (b.isbn or "").replace("-", "") or None, "has_cover": bool(b.cover_path)}
    return t


def set_image(api, cfg, state, key, data, src=None, rel=None):
    """Make data (an image's bytes) the custom cover of an audiobook, protected from then on."""
    from .finish import _custom_cover, image_ext
    t = find_target(api, cfg, state.dir, key)
    if not t or t["kind"] != "audio":
        raise ValueError("that audiobook isn't in Audiobookshelf any more")
    _custom_cover(api, cfg, t["library"], state, data, image_ext(data), types.SimpleNamespace(id=t["id"]), src, rel)
    state.save()


# ---------------------------------------- audiobooks without custom artwork --
_plain = {}                             # state dir -> {"at", "rows"}: the library, read again after PLAIN_AGE or on request
PLAIN_AGE = 300
BANNERS = "cover-banners.json"          # item id -> [when the book last changed, has a store's banner]


def _audiobooks(api, cfg, state_dir, fresh=False):
    """Every audiobook with a cover of its own in the asset folder marked as custom."""
    hit = _plain.get(state_dir)
    if hit and not fresh and time.time() - hit["at"] < PLAIN_AGE:
        return hit["rows"]
    libs, rows = {x["name"]: x for x in api.libraries()}, []
    for name in cfg.libraries:
        lib = libs.get(name)
        if not lib or lib.get("mediaType", "book") != "book":
            continue
        assets = AssetIndex(_asset_dir(cfg, name)) if cfg.libraries[name].assets else None
        for it in api.items(lib["id"]):
            b = Book.from_api(it)
            if not b.missing:
                rows.append({"target": f"audio:{name}:{b.id}", "id": b.id, "library": name, "title": b.title, "authors": b.authors,
                             "asin": b.asin or "", "has_cover": bool(b.cover_path), "added": b.added_at, "updated": b.updated_at,
                             "custom": bool(assets and assets.find(b))})
    _plain[state_dir] = {"at": time.time(), "rows": rows}
    return rows


def plain_books(api, cfg, state_dir, q="", banner=False, offset=0, limit=24, fresh=False):
    """Audiobooks whose cover isn't one you chose (set here, in the asset folder, or an image of your artwork sources),
    newest first. banner: only those with a store's banner, as far as looked at (find_banners)."""
    rows = _audiobooks(api, cfg, state_dir, fresh)
    ast, sc = load_state(state_dir), load_scan(state_dir) or {}
    mine = set(ast["applied"]) | {tkey(sc["targets"][m["target"]]) for m in sc.get("matches", []) if m.get("same") in ("exact", "same")}
    seen = _load(state_dir, BANNERS, {})
    words = ebooks.fold(q).split()
    has = lambda r: bool((seen.get(r["id"]) or [0, False])[1])
    left = [r for r in rows if not r["custom"] and r["target"] not in mine]
    out = [r for r in left if (not banner or has(r))
           and all(w in ebooks.fold(f"{r['title']} {' '.join(r['authors'])} {r['asin']}") for w in words)]
    out.sort(key=lambda r: -r["added"])
    return {"total": len(out), "without": len(left), "looked": sum(1 for r in left if r["id"] in seen),
            "banners": sum(1 for r in left if has(r)),
            "books": [{**r, "banner": has(r)} for r in out[offset:offset + limit]]}


def find_banners(api, cfg, state_dir):
    """Look at the covers of the audiobooks without custom artwork for a store's banner. Only new and changed ones."""
    from concurrent.futures import ThreadPoolExecutor
    from PIL import Image
    from .onlineart import has_banner
    old, rows = _load(state_dir, BANNERS, {}), plain_books(api, cfg, state_dir, limit=10**6, fresh=True)["books"]
    todo = [r for r in rows if r["has_cover"] and (old.get(r["id"]) or [None])[0] != r["updated"]]

    def look(r):
        try:
            return r, has_banner(Image.open(io.BytesIO(api.get_cover_raw(r["id"]))))
        except Exception as e:  # noqa: BLE001 - one odd cover shouldn't stop the rest
            log.debug("artwork: cover of '%s': %s", r["title"], e)
            return r, None
    with ThreadPoolExecutor(6) as ex:
        for n, (r, yes) in enumerate(ex.map(look, todo), 1):
            if yes is not None:
                old[r["id"]] = [r["updated"], yes]
            if n % 500 == 0:
                log.info("artwork: %d of %d covers looked at", n, len(todo))
    ids = {r["id"] for r in rows}
    old = {k: v for k, v in old.items() if k in ids}
    with _lock:
        _save(state_dir, BANNERS, old)
    n = sum(1 for v in old.values() if v[1])
    log.info("artwork: %d cover(s) looked at, %d audiobook(s) have a cover with a store's banner", len(todo), n)
    return n


def clean_covers(api, cfg, state, keys, dry):
    """Replace the covers these audiobooks have now by the same cover without a store's banner, as their custom cover.
    Without one, the cover stays as it is. -> (changed, left alone, failed)"""
    from PIL import Image
    from .onlineart import has_banner, without_banner
    changed = same = failed = 0
    for k in keys:
        title = k
        try:
            t = find_target(api, cfg, state.dir, k)
            if not t or t["kind"] != "audio":
                raise ValueError("not an audiobook in Audiobookshelf")
            title = t["title"]
            data = api.get_cover_raw(t["id"])
            if not data:
                raise ValueError("it has no cover")
            st = state.covers.get(t["id"]) or {}
            orig = os.path.join(state.originals_dir, st["original_file"]) if st.get("original_file") else None
            if orig and os.path.isfile(orig) and hashlib.sha256(data).hexdigest() == st.get("applied_hash"):
                with open(orig, "rb") as f:                 # with overlays on it: clean the picture underneath
                    data = f.read()
            if dry:
                log.info("[dry-run] artwork: would clean the cover of %s", title)
                continue
            new = without_banner(data, cfg.settings, title, (t.get("authors") or [""])[0], t.get("asin") or "", strict=True)
            if new == data:
                same += 1
                if has_banner(Image.open(io.BytesIO(data))):
                    log.info("artwork: %s: no cover without the banner found, it stays as it is", title)
                    continue
                with _lock:                                 # what looked like a banner wasn't one
                    seen = _load(state.dir, BANNERS, {})
                    if t["id"] in seen:
                        seen[t["id"]][1] = False
                        _save(state.dir, BANNERS, seen)
                log.info("artwork: %s: nothing to clean, its cover stays as it is", title)
                continue
            set_image(api, cfg, state, k, new, None, "cleaned cover")
            changed += 1
        except Exception as e:  # noqa: BLE001 - one book shouldn't stop the rest
            failed += 1
            log.error("artwork: clean cover of %s: %s", title, e)
    log.info("artwork: %d cover(s) cleaned, %d left as they were, %d failed", changed, same, failed)
    return changed, same, failed


_review = {}


def to_review(state_dir):
    """How many matched images wait for your decision (the Covers page's To review). Read again only when it changed."""
    stamp = tuple(os.path.getmtime(p) if os.path.exists(p) else 0
                  for p in (os.path.join(state_dir, SCAN_FILE), os.path.join(state_dir, STATE_FILE)))
    if _review.get(state_dir, (None, 0))[0] != stamp:
        _review[state_dir] = (stamp, sum(1 for r in view(state_dir, {}).get("matches", []) if r["status"] == "new"))
    return _review[state_dir][1]


def apply(api, cfg, state, pairs, dry):
    """pairs: [{"src", "rel", "target": target key}]. Returns (done, failed)."""
    scan_data = load_scan(state.dir) or {}
    targets = {tkey(t): t for t in scan_data.get("targets", [])}
    ast = load_state(state.dir)
    cwa = None
    done = failed = 0
    for p in pairs:
        t = targets.get(p.get("target"))
        try:
            if t is None:
                t = find_target(api, cfg, state.dir, p.get("target"))
            if t is None:
                raise ValueError("book not in the last scan; scan again")
            path = source_path(cfg.settings, p["src"], p["rel"])
            with open(path, "rb") as f:
                data = f.read()
            ext = os.path.splitext(path)[1].lower()
            ext = ".jpg" if ext == ".jpeg" else ext
            if t["kind"] == "audio":
                if t["library"] not in cfg.libraries:
                    raise ValueError(f"library '{t['library']}' is no longer in the config")
                rec = _apply_audio(api, cfg, state, t, data, ext, dry)
            else:
                if cwa is None and not dry:
                    cwa = _cwa(cfg)
                rec = _apply_ebook(cfg, state, t, data, ext, dry, cwa)
            if not dry and t["kind"] == "audio":
                p = {**p, "rel": _rename_applied(cfg, state.dir, scan_data, ast, p["src"], p["rel"], t, data)}
            if not dry:
                prev = ast["applied"].get(tkey(t)) or {}
                ast["applied"][tkey(t)] = {"src": p["src"], "rel": p["rel"], "sha": hashlib.sha256(data).hexdigest(),
                                           "at": time.time(), "title": t["title"],
                                           **({"original": prev.get("original")} if prev.get("original") else {}), **rec}
            done += 1
        except Exception as e:  # noqa: BLE001 - one bad image or book shouldn't stop the rest
            failed += 1
            log.error("artwork: %s -> %s: %s", p.get("rel"), (t or {}).get("title", p.get("target")), e)
    if not dry:
        state.save()
        with _lock:
            _save(state.dir, STATE_FILE, ast)
    return done, failed


# ---------------------------------------------------------------- rename --
FILE_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def book_file_name(t):
    """'Author - Title [ASIN]' (without the ASIN when the book has none): a name the scan matches by ASIN, or by
    title and author."""
    author = (t.get("authors") or [""])[0]
    name = f"{author} - {t['title']}" if author else t["title"]
    if t.get("asin"):
        name += f" [{t['asin']}]"
    return FILE_UNSAFE.sub("", name).strip().rstrip(".")[:200] or "cover"


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _rename_applied(cfg, state_dir, scan_data, ast, src, rel, t, data):
    """With rename on for the source: give the applied image its book's name, in the same folder (an image in
    the source's pending folder moves up into the source folder itself), and set aside
    exact copies of it (same bytes, any name) in the source's _duplicates folder. -> the image's rel now.
    A read-only folder or any other failure only logs: the cover is set either way."""
    s = next((x for x in sources_of(cfg.settings) if x["name"] == src), None)
    if not s or not s.get("rename"):
        return rel
    root = os.path.realpath(s["path"])
    try:
        path = source_path(cfg.settings, src, rel)
        sha = hashlib.sha256(data).hexdigest()
        ext = os.path.splitext(path)[1].lower()
        base = book_file_name(t)
        folder = root if in_pending(s, os.path.relpath(path, root)) else os.path.dirname(path)
        dest = os.path.join(folder, base + ext)
        moved = {}                                                  # old rel -> new rel (None: set aside)

        def set_aside(p):
            r = os.path.relpath(p, root)
            d = os.path.join(root, DUP_DIR, r)
            os.makedirs(os.path.dirname(d), exist_ok=True)
            n = 2
            while os.path.exists(d):
                d = os.path.join(root, DUP_DIR, os.path.splitext(r)[0] + f" ({n})" + os.path.splitext(r)[1])
                n += 1
            shutil.move(p, d)
            moved[r] = None
            log.info("artwork: %s: exact copy set aside in %s/", r, DUP_DIR)

        if os.path.realpath(dest) != path:
            if os.path.exists(dest) and _sha(dest) == sha:
                set_aside(path)                                     # the named one is already there: keep it
                path = dest
            else:
                n = 2
                while os.path.exists(dest):
                    dest = os.path.join(folder, f"{base} ({n}){ext}")
                    n += 1
                os.rename(path, dest)
                moved[os.path.relpath(path, root)] = os.path.relpath(dest, root)
                log.info("artwork: %s renamed to %s", os.path.relpath(path, root), os.path.relpath(dest, root))
                path = dest
        new_rel = os.path.relpath(path, root)
        # other exact copies of this image in the same source (same size first, then the bytes)
        for im in scan_data.get("images", []):
            if im.get("src") != src or im["rel"] in moved or im["rel"] == new_rel or im.get("size") != len(data):
                continue
            p = os.path.join(root, im["rel"])
            if os.path.isfile(p) and _sha(p) == sha:
                set_aside(p)
    except (OSError, ValueError) as e:
        log.warning("artwork: couldn't rename %s in '%s' (%s); the cover is set. Is the folder mounted read-only?",
                    rel, src, e)
        return rel
    _remember_moves(state_dir, scan_data, ast, src, moved, new_rel)
    return new_rel


def _remember_moves(state_dir, scan_data, ast, src, moved, new_rel):
    """Keep the last scan and the applied covers pointing at the files' new names, without a new scan."""
    if not moved:
        return
    old_keys = {ikey(src, r): (ikey(src, n) if n else ikey(src, new_rel)) for r, n in moved.items()}
    keep = []
    for im in scan_data.get("images", []):
        k = ikey(im["src"], im["rel"])
        if k in old_keys:
            if moved.get(im["rel"]) is None:
                continue                                            # set aside: no longer in the source
            im["rel"] = moved[im["rel"]]
        keep.append(im)
    scan_data["images"] = keep
    seen, ms = set(), []
    for m in scan_data.get("matches", []):
        m["img"] = old_keys.get(m["img"], m["img"])
        if (m["img"], m["target"]) not in seen:
            seen.add((m["img"], m["target"]))
            ms.append(m)
    scan_data["matches"] = ms
    for v in ast["applied"].values():
        k = ikey(v.get("src"), v.get("rel")) if v.get("src") else None
        if k in old_keys:
            v["rel"] = old_keys[k].split("/", 1)[1]
    with _lock:
        _save(state_dir, SCAN_FILE, scan_data)


def remove(api, cfg, state, keys, dry):
    """Take covers set from the artwork page away again; the cover from before comes back."""
    ast = load_state(state.dir)
    scan_data = load_scan(state.dir) or {}
    targets = {tkey(t): t for t in scan_data.get("targets", [])}
    done = failed = 0
    cwa = None
    for k in keys:
        rec = ast["applied"].get(k)
        try:
            if not rec:
                raise ValueError("no cover was set here for that book")
            kind, library, item_id = k.split(":", 2)
            if kind == "audio":
                if dry:
                    log.info("[dry-run] artwork: would remove the custom cover of %s", rec.get("title"))
                else:
                    if rec.get("file") and os.path.exists(rec["file"]):
                        os.remove(rec["file"])
                    book = Book.from_api(api.get_item(item_id))
                    assets = AssetIndex(_asset_dir(cfg, library))
                    _process_one(api, book, cfg.libraries[library].overlays if library in cfg.libraries else [],
                                 assets, state.covers, state.originals_dir, cfg.config_dir, False)
            else:
                orig = rec.get("original")
                if not orig or not os.path.exists(orig):
                    raise ValueError("the ebook's earlier cover wasn't kept; change it in CWA")
                if dry:
                    log.info("[dry-run] artwork: would put back the earlier cover of ebook %s", rec.get("title"))
                else:
                    if cwa is None:
                        cwa = _cwa(cfg)
                    with open(orig, "rb") as f:
                        cwa.set_cover(int(item_id), f.read(), "cover.jpg")
                    os.remove(orig)
            if not dry:
                del ast["applied"][k]
                log.info("artwork: custom cover removed: %s", rec.get("title") or (targets.get(k) or {}).get("title"))
            done += 1
        except Exception as e:  # noqa: BLE001
            failed += 1
            log.error("artwork: remove %s: %s", (rec or {}).get("title", k), e)
    if not dry:
        state.save()
        with _lock:
            _save(state.dir, STATE_FILE, ast)
    return done, failed


def dismiss(state_dir, pairs, undo=False):
    with _lock:
        ast = load_state(state_dir)
        d = set(ast["dismissed"])
        for p in pairs:
            k = f"{ikey(p['src'], p['rel'])}|{p['target']}"
            (d.discard if undo else d.add)(k)
        ast["dismissed"] = sorted(d)
        _save(state_dir, STATE_FILE, ast)
    return len(pairs)


# ------------------------------------------------------------------ view --
def view(state_dir, settings):
    """The Covers page's artwork part: sources, matches (with what was applied or dismissed), unmatched images."""
    sc = load_scan(state_dir)
    ast = load_state(state_dir)
    srcs = sources_of(settings)
    if not sc:
        return {"scanned": False, "sources": [{**s, "visible": os.path.isdir(s["path"])} for s in srcs],
                "applied": len(ast["applied"])}
    targets = sc["targets"]
    dismissed = set(ast["dismissed"])
    facts = {ikey(i["src"], i["rel"]): i.get("facts") for i in sc["images"]}
    in_use = {}                                   # book -> the source image that already is its cover
    for m in sc["matches"]:
        if m.get("same") in ("exact", "same"):
            in_use.setdefault(m["target"], m["img"].split("/", 1)[1])
    rows = []
    for m in sc["matches"]:
        t = targets[m["target"]]
        k = tkey(t)
        src, rel = m["img"].split("/", 1)
        a = ast["applied"].get(k)
        rows.append({"src": src, "rel": rel, "how": m["how"], "target": k, "kind": t["kind"], "library": t["library"],
                     "id": t["id"], "title": t["title"], "authors": t["authors"], "has_cover": t["has_cover"],
                     "path": t.get("path"),
                     "status": "applied" if a and a.get("src") == src and a.get("rel") == rel else
                               "current" if m.get("same") in ("exact", "same") else
                               "dismissed" if f"{m['img']}|{k}" in dismissed else "new",
                     "other_applied": bool(a and (a.get("src"), a.get("rel")) != (src, rel)),
                     "same": m.get("same"), "now_size": _size(t.get("cover")), "img_size": _size(facts.get(m["img"])),
                     "in_use": in_use.get(m["target"]) if in_use.get(m["target"]) != rel else None})
    known = {s["name"] for s in srcs}
    return {"scanned": True, "at": sc["at"], "seconds": sc["seconds"], "errors": sc.get("errors", []),
            "sources": [{**s, "visible": os.path.isdir(s["path"]),
                         "images": next((x["images"] for x in sc["sources"] if x["name"] == s["name"]), None)}
                        for s in srcs],
            "images": len(sc["images"]), "matches": rows,
            "unmatched": [{"src": i["src"], "rel": i["rel"], "title": i["title"], "authors": i["authors"]}
                          for i in sc["images"] if not i["matched"] and i["src"] in known][:2000],
            "unmatched_total": sum(1 for i in sc["images"] if not i["matched"]),
            "applied": [{"target": k, **v} for k, v in ast["applied"].items()]}


def search_books(state_dir, q, limit=40):
    sc = load_scan(state_dir) or {}
    words = ebooks.fold(q).split()
    if not words:
        return []
    out = []
    for t in sc.get("targets", []):
        hay = ebooks.fold(f"{t['title']} {' '.join(t['authors'])} {t.get('asin') or ''} {t.get('isbn') or ''}")
        if all(w in hay for w in words):
            out.append({"target": tkey(t), "kind": t["kind"], "library": t["library"], "id": t["id"], "title": t["title"],
                        "authors": t["authors"], "asin": t.get("asin") or "", "has_cover": t["has_cover"], "path": t.get("path")})
            if len(out) >= limit:
                break
    return out


def search_images(state_dir, settings, q, limit=60):
    sc = load_scan(state_dir) or {}
    words = ebooks.fold(q).split()
    known = {s["name"] for s in sources_of(settings)}
    out = []
    for i in sc.get("images", []):
        if i["src"] not in known:
            continue
        if words and not all(w in ebooks.fold(i["rel"]) for w in words):
            continue
        out.append({"src": i["src"], "rel": i["rel"], "matched": i["matched"]})
        if len(out) >= limit:
            break
    return out
