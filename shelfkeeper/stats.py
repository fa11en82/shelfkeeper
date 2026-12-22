"""Statistics page: what's in the Audiobookshelf libraries and the ebook library, and how they're used.

Built on demand by the web UI (GET /api/stats) in a background thread and kept for STALE_SECONDS, because
reading a big library takes a while. Nothing is written anywhere: ABS is only read (its library stats, the
item list, and, with an admin key, each user's listening stats), and the Calibre library is read from the
same private read-only snapshot the ebook checks use.
"""
import calendar
import logging
import os
import re
import shutil
import threading
import time
from collections import Counter, defaultdict

from .api import ABS, ABSError
from .files import merge_watch

log = logging.getLogger("shelfkeeper.stats")

STALE_SECONDS = 30 * 60
MONTHS = 24          # added-per-month charts
DAYS = 30            # listening-per-day chart
TOP = 10

_lock = threading.Lock()
_cache = {"data": None, "at": 0.0, "building": False, "error": None, "started": 0.0}


def _month_keys(n=MONTHS):
    t = time.localtime()
    y, m = t.tm_year, t.tm_mon
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return out[::-1]


def _per_month(stamps):
    """[{"month": "2026-01", "n": 12}, ...] for the last MONTHS months (epoch seconds in)."""
    keys = _month_keys()
    c = Counter(time.strftime("%Y-%m", time.localtime(s)) for s in stamps if s)
    return [{"month": k, "n": c.get(k, 0)} for k in keys]


def _top(counter, n=TOP):
    return [{"name": k, "n": v} for k, v in counter.most_common(n)]


def _split_people(s):
    return [p.strip() for p in re.split(r",|;|&| and ", s or "") if p.strip()]


def _series_name(s):
    return re.sub(r"\s*#[\d.,\- ]*$", "", s or "").strip()


LANGS = {"en": "English", "eng": "English", "fr": "French", "fre": "French", "fra": "French", "de": "German",
         "ger": "German", "deu": "German", "es": "Spanish", "spa": "Spanish", "it": "Italian", "ita": "Italian",
         "ja": "Japanese", "jpn": "Japanese", "nl": "Dutch", "dut": "Dutch", "nld": "Dutch", "pt": "Portuguese",
         "por": "Portuguese", "ru": "Russian", "rus": "Russian", "zh": "Chinese", "chi": "Chinese", "zho": "Chinese",
         "sv": "Swedish", "swe": "Swedish", "pl": "Polish", "pol": "Polish", "ko": "Korean", "kor": "Korean"}


def _lang(v):
    v = str(v or "").strip()
    return LANGS.get(v.lower(), v.title() if len(v) > 3 else v.upper())


def _decade(y):
    m = re.match(r"\s*(\d{4})", str(y or ""))
    return f"{m.group(1)[:3]}0s" if m else None


def _disk(paths):
    """Free and total space of the disks the libraries are on, one row per disk."""
    seen, out = set(), []
    for label, p in paths:
        if not p or not os.path.isdir(p):
            continue
        try:
            u = shutil.disk_usage(p)
            key = (u.total, u.used // 2**30)          # two shares of one disk: same size and use (to the GB)
            if os.stat(p).st_dev in seen or key in seen:
                for row in out:
                    if (row["total"], row["used"] // 2**30) == key and label not in row["label"]:
                        row["label"] += ", " + label
                continue
            seen.update({os.stat(p).st_dev, key})
            out.append({"label": label, "path": p, "total": u.total, "free": u.free, "used": u.used})
        except OSError:
            continue
    return out


# ---------------------------------------------------------------- Audiobookshelf --
def _book_library(api, lib):
    items = api.items(lib["id"])
    try:
        st = api.get(f"/api/libraries/{lib['id']}/stats")
    except ABSError:
        st = {}
    narrators, series, langs, decades = Counter(), Counter(), Counter(), Counter()
    single = multi = no_audio = asin = cover = explicit = abridged = 0
    dur = size = 0.0
    added = []
    for it in items:
        m = it.get("media") or {}
        md = m.get("metadata") or {}
        n = int(m.get("numAudioFiles") or m.get("numTracks") or 0)
        if n == 0:
            no_audio += 1
        elif n == 1:
            single += 1
        else:
            multi += 1
        asin += bool(md.get("asin"))
        cover += bool(m.get("coverPath"))
        explicit += bool(md.get("explicit"))
        abridged += bool(md.get("abridged"))
        for p in _split_people(md.get("narratorName")):
            narrators[p] += 1
        if md.get("seriesName"):
            for s in str(md["seriesName"]).split(", "):
                if _series_name(s):
                    series[_series_name(s)] += 1
        if md.get("language"):
            langs[_lang(md["language"])] += 1
        d = _decade(md.get("publishedYear"))
        if d:
            decades[d] += 1
        dur += float(m.get("duration") or 0)
        size += float(it.get("size") or m.get("size") or 0)
        if it.get("addedAt"):
            added.append(it["addedAt"] / 1000)
    total = len(items)
    with_dur = sum(1 for it in items if float((it.get("media") or {}).get("duration") or 0) > 0)
    return {
        "name": lib["name"], "type": "book",
        "totals": {"books": total, "authors": st.get("totalAuthors"), "narrators": len(narrators),
                   "series": len(series), "genres": st.get("totalGenres"), "duration": st.get("totalDuration") or dur,
                   "size": st.get("totalSize") or size, "audio_files": st.get("numAudioTracks"),
                   "avg_duration": (dur / with_dur) if with_dur else 0},
        "files": {"single": single, "multi": multi, "no_audio": no_audio},
        "metadata": {"asin": asin, "cover": cover, "explicit": explicit, "abridged": abridged},
        "added": _per_month(added),
        "top_authors": [{"name": a["name"], "n": a["count"]} for a in (st.get("authorsWithCount") or [])[:TOP]],
        "top_narrators": _top(narrators), "top_series": _top(series),
        "top_genres": [{"name": g["genre"], "n": g["count"]} for g in (st.get("genresWithCount") or [])[:TOP]],
        "languages": _top(langs, 8),
        "decades": sorted(({"name": k, "n": v} for k, v in decades.items()), key=lambda r: r["name"]),
        "longest": [{"id": x["id"], "title": x["title"], "duration": x.get("duration")} for x in (st.get("longestItems") or [])[:5]],
        "largest": [{"id": x["id"], "title": x["title"], "size": x.get("size")} for x in (st.get("largestItems") or [])[:5]],
    }


def _podcast_library(api, lib):
    items = api.items(lib["id"])
    try:
        st = api.get(f"/api/libraries/{lib['id']}/stats")
    except ABSError:
        st = {}
    episodes = sum(int((it.get("media") or {}).get("numEpisodes") or 0) for it in items)
    return {"name": lib["name"], "type": "podcast",
            "totals": {"shows": len(items), "episodes": episodes or st.get("numAudioTracks"),
                       "duration": st.get("totalDuration"), "size": st.get("totalSize")},
            "added": _per_month([it["addedAt"] / 1000 for it in items if it.get("addedAt")])}


def _listening(api, titles):
    """Listening across every ABS user: needs an admin key (None without one)."""
    try:
        users = api.get("/api/users").get("users") or []
    except ABSError as e:
        log.debug("stats: no user list (%s)", e)
        return None
    days = Counter()
    books = defaultdict(float)
    people = []
    total = 0.0
    keys = [time.strftime("%Y-%m-%d", time.localtime(time.time() - i * 86400)) for i in range(DAYS)][::-1]
    for u in users:
        try:
            ls = api.get(f"/api/users/{u['id']}/listening-stats")
        except ABSError:
            continue
        try:
            full = api.get(f"/api/users/{u['id']}")
            finished = sum(1 for p in full.get("mediaProgress") or [] if p.get("isFinished"))
        except ABSError:
            finished = None
        t = float(ls.get("totalTime") or 0)
        total += t
        recent = 0.0
        for d, s in (ls.get("days") or {}).items():
            days[d] += float(s or 0)
            if d in keys:
                recent += float(s or 0)
        for iid, v in (ls.get("items") or {}).items():
            books[iid] += float(v.get("timeListening") or 0)
            if iid not in titles:
                titles[iid] = ((v.get("mediaMetadata") or {}).get("title")) or "?"
        if t or finished:
            people.append({"name": u.get("username") or "?", "total": t, "last30": recent, "finished": finished,
                           "last_seen": (u.get("lastSeen") or 0) / 1000 or None})
    people.sort(key=lambda p: -p["total"])
    top = sorted(books.items(), key=lambda kv: -kv[1])[:TOP]
    return {"total": total, "users": len(users), "listeners": len(people),
            "days": [{"day": k, "seconds": days.get(k, 0)} for k in keys],
            "last30": sum(days.get(k, 0) for k in keys),
            "people": people, "top_books": [{"id": i, "title": titles.get(i, "?"), "seconds": s} for i, s in top]}


# ------------------------------------------------------------------------ ebooks --
def ebook_stats(library):
    from .ebooks import display_name, snapshot
    con = snapshot(library)
    try:
        q = lambda sql: con.execute(sql).fetchall()      # noqa: E731
        books = q("select id, timestamp, pubdate, has_cover from books")
        fmts = q("select format, count(*), sum(uncompressed_size) from data group by format order by count(*) desc")
        authors = q("select a.name, count(*) n from books_authors_link l join authors a on a.id=l.author "
                    "group by a.id order by n desc limit %d" % TOP)
        series = q("select s.name, count(*) n from books_series_link l join series s on s.id=l.series "
                   "group by s.id order by n desc limit %d" % TOP)
        tags = q("select t.name, count(*) n from books_tags_link l join tags t on t.id=l.tag "
                 "group by t.id order by n desc limit %d" % TOP)
        langs = q("select g.lang_code, count(*) n from books_languages_link l join languages g on g.id=l.lang_code "
                  "group by g.id order by n desc limit 8")
        n_auth = q("select count(distinct author) from books_authors_link")[0][0]
        n_ser = q("select count(distinct series) from books_series_link")[0][0]
        n_pub = q("select count(distinct publisher) from books_publishers_link")[0][0]
        n_isbn = q("select count(distinct book) from identifiers where type='isbn'")[0][0]
        rated = q("select avg(r.rating), count(*) from books_ratings_link l join ratings r on r.id=l.rating where r.rating>0")[0]
        no_fmt = q("select count(*) from books where id not in (select book from data)")[0][0]
    finally:
        con.close()

    def stamp(s):
        try:
            return calendar.timegm(time.strptime(str(s)[:19], "%Y-%m-%d %H:%M:%S"))      # Calibre keeps UTC
        except (ValueError, OverflowError):
            return None
    decades = Counter(d for d in (_decade(b["pubdate"]) for b in books) if d and not d.startswith("010"))
    lang_names = Counter()
    for code, n in langs:
        lang_names[_lang(code)] += n
    size = sum(f[2] or 0 for f in fmts)
    return {
        "totals": {"books": len(books), "authors": n_auth, "series": n_ser, "publishers": n_pub,
                   "files": sum(f[1] for f in fmts), "size": size},
        "metadata": {"cover": sum(1 for b in books if b["has_cover"]), "isbn": n_isbn, "no_files": no_fmt,
                     "rated": rated[1], "avg_rating": round(rated[0] / 2, 2) if rated[0] else None},
        "formats": [{"name": f[0], "n": f[1], "size": f[2] or 0} for f in fmts],
        "added": _per_month([stamp(b["timestamp"]) for b in books]),
        "top_authors": [{"name": display_name(a[0]), "n": a[1]} for a in authors],
        "top_series": [{"name": s[0], "n": s[1]} for s in series],
        "top_tags": [{"name": t[0], "n": t[1]} for t in tags],
        "languages": _top(lang_names, 8),
        "decades": sorted(({"name": k, "n": v} for k, v in decades.items()), key=lambda r: r["name"]),
    }


# ---------------------------------------------------------------------- building --
def build(cfg, state_data):
    from .folders import PathMap
    out = {"at": time.time(), "libraries": [], "listening": None, "ebooks": None, "disks": [], "errors": [],
           "shelfkeeper": {}}
    disk_paths = []
    try:
        api = ABS(cfg.url, cfg.token, timeout=max(120, cfg.settings.get("request_timeout") or 60), dry_run=True)
        titles = {}
        for lib in api.libraries():
            try:
                kind = lib.get("mediaType")
                one = _podcast_library(api, lib) if kind == "podcast" else _book_library(api, lib)
                out["libraries"].append(one)
            except ABSError as e:
                out["errors"].append(f"{lib.get('name')}: {e}")
                continue
            lc = (cfg.libraries or {}).get(lib["name"])
            pm = PathMap(((getattr(lc, "folders", None) or {}).get("path_map")) if lc else None)
            for f in lib.get("folders") or []:
                disk_paths.append((lib["name"], pm.local(f["fullPath"].rstrip("/"))))
        out["listening"] = _listening(api, titles)
    except ABSError as e:
        out["errors"].append(f"Audiobookshelf: {e}")
    ec = cfg.ebooks or {}
    if ec.get("library"):
        try:
            out["ebooks"] = ebook_stats(ec["library"])
            disk_paths.append(("Ebooks", ec["library"]))
        except Exception as e:                          # noqa: BLE001 (a missing or locked metadata.db)
            out["errors"].append(f"Ebooks: {e}")
    out["disks"] = _disk(disk_paths)
    sd = state_data or {}
    merged = sd.get("merged") or {}

    def per_lib(key):                                   # {library: {id: record}} -> every record
        return [r for v in (sd.get(key) or {}).values() if isinstance(v, dict) for r in v.values()]
    wanted = {i: r for i, r in enumerate(per_lib("wanted")) if isinstance(r, dict)}
    out["shelfkeeper"] = {
        "imports": len(sd.get("intake") or {}), "ebook_imports": len(sd.get("ebook_intake") or {}),
        "merged": sum(1 for v in merged.values() if v.get("result") == "merged"),
        "merge_failed": sum(1 for v in merged.values() if v.get("result") == "failed"),
        "wanted": len(wanted), "wanted_arrived": sum(1 for v in wanted.values() if v.get("imported_at")),
        "following": len(per_lib("follow")), "collections": len(per_lib("collections")),
        "merge_watch": merge_watch(sd),
    }
    return out


def get(cfg_loader, state_loader, refresh=False):
    """The cached statistics; starts a rebuild in the background when they're missing, stale or asked for."""
    with _lock:
        stale = not _cache["data"] or time.time() - _cache["at"] > STALE_SECONDS
        if (stale or refresh) and not _cache["building"]:
            _cache["building"], _cache["started"] = True, time.time()

            def work():
                try:
                    data = build(cfg_loader(), state_loader())
                    with _lock:
                        _cache.update(data=data, at=time.time(), error=None)
                except Exception as e:                  # noqa: BLE001
                    log.warning("statistics: %s", e)
                    with _lock:
                        _cache["error"] = str(e)[:300]
                finally:
                    with _lock:
                        _cache["building"] = False
            threading.Thread(target=work, name="stats", daemon=True).start()
        return {"data": _cache["data"], "building": _cache["building"], "error": _cache["error"],
                "started": _cache["started"]}
