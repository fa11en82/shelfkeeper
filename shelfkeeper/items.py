"""Book model, filters, sorting and text templates."""
import os
import re
import time
from dataclasses import dataclass


class ConfigError(Exception):
    pass


# ---------------------------------------------------------------- model --
@dataclass
class Series:
    name: str
    sequence: str
    number: float


def _split(s):
    return [p.strip() for p in (s or "").split(",") if p.strip()]


# Series names Audiobookshelf knows (api.items() fills this per library). ABS sends a minified book's series
# as one line, "Warhammer 40,000 #3, Ciaphas Cain #1", so a name with a comma can't be told apart by splitting.
_KNOWN_SERIES = set()


def _key(name):
    return " ".join(str(name or "").lower().split())


def remember_series(names):
    _KNOWN_SERIES.update(_key(n) for n in names if n)


def _split_series(s):
    """Split ABS's seriesName line into 'Name #seq' parts, keeping commas inside series names: the longest run of
    parts that makes a series name ABS knows wins; without that list, a part starting with a digit after one
    ending in a digit is a thousands comma ("Warhammer 40,000")."""
    pieces = re.split(r"(,\s*)", s or "")
    parts, seps = pieces[0::2], pieces[1::2]
    out, i = [], 0
    while i < len(parts):
        take = 1
        if _KNOWN_SERIES:
            for j in range(len(parts), i + 1, -1):
                text = "".join(p + (seps[k] if k < j - 1 else "") for k, p in enumerate(parts[i:j], start=i))
                m = _SERIES_RE.match(text.strip())
                if _key(m.group(1) if m else text) in _KNOWN_SERIES:
                    take = j - i
                    break
        text = "".join(p + (seps[k] if k < i + take - 1 else "") for k, p in enumerate(parts[i:i + take], start=i))
        while i + take < len(parts) and re.match(r"\d", parts[i + take]) and re.search(r"\d$", text) \
                and not seps[i + take - 1].endswith(" ") and not (_KNOWN_SERIES and _key(text) in _KNOWN_SERIES):
            text += seps[i + take - 1] + parts[i + take]
            take += 1
        if text.strip():
            out.append(text.strip())
        i += take
    return out


def _seq_num(seq):
    m = re.match(r"\d+(?:\.\d+)?", str(seq or ""))
    return float(m.group()) if m else float("inf")


def _pad_seq(seq):
    """'1' -> '01', '2.5' -> '02.5', other text unchanged."""
    m = re.fullmatch(r"(\d+)(\.\d+)?", str(seq or ""))
    return f"{int(m.group(1)):02d}{m.group(2) or ''}" if m else str(seq or "")


_SERIES_RE = re.compile(r"^(.*?)\s+#\s*(\S+)$")


def _parse_series(meta):
    out = []
    if isinstance(meta.get("series"), list):
        for s in meta["series"]:
            if isinstance(s, dict) and s.get("name"):
                seq = str(s.get("sequence") or "")
                out.append(Series(s["name"], seq, _seq_num(seq)))
        return out
    for part in _split_series(meta.get("seriesName")):
        m = _SERIES_RE.match(part)
        name, seq = (m.group(1), m.group(2)) if m else (part, "")
        out.append(Series(name.strip(), seq, _seq_num(seq)))
    return out


def _names(meta, list_key, str_key):
    v = meta.get(list_key)
    if isinstance(v, list):
        return [x["name"] if isinstance(x, dict) else str(x) for x in v if x]
    return _split(meta.get(str_key))


@dataclass
class Book:
    id: str
    title: str
    sort_title: str
    subtitle: str
    authors: list
    author_sort: str
    narrators: list
    series: list
    genres: list
    tags: list
    year: int
    published_date: str
    publisher: str
    language: str
    explicit: bool
    abridged: bool
    asin: str
    isbn: str
    duration: float
    added_at: int
    updated_at: int
    cover_path: str
    missing: bool
    description: str = ""
    path: str = ""
    rel_path: str = ""
    folder_id: str = ""
    is_file: bool = False
    num_tracks: int = 0
    finished: bool = False      # listened to the end, by the Audiobookshelf user of the API token (set by mark_finished)

    @classmethod
    def from_api(cls, item):
        media = item.get("media") or {}
        meta = media.get("metadata") or {}
        title = meta.get("title") or os.path.basename(item.get("path") or "") or item["id"]
        year = None
        m = re.search(r"\d{4}", str(meta.get("publishedYear") or meta.get("publishedDate") or ""))
        if m:
            year = int(m.group())
        authors = _names(meta, "authors", "authorName")
        return cls(
            id=item["id"],
            title=title,
            sort_title=meta.get("titleIgnorePrefix") or title,
            subtitle=meta.get("subtitle") or "",
            authors=authors,
            author_sort=meta.get("authorNameLF") or ", ".join(authors),
            narrators=_names(meta, "narrators", "narratorName"),
            series=_parse_series(meta),
            genres=list(meta.get("genres") or []),
            tags=list(media.get("tags") or []),
            year=year,
            published_date=meta.get("publishedDate") or "",
            publisher=meta.get("publisher") or "",
            language=meta.get("language") or "",
            explicit=bool(meta.get("explicit")),
            abridged=bool(meta.get("abridged")),
            asin=meta.get("asin") or "",
            isbn=meta.get("isbn") or "",
            duration=float(media.get("duration") or 0),
            added_at=int(item.get("addedAt") or 0),
            updated_at=int(item.get("updatedAt") or 0),
            cover_path=media.get("coverPath") or "",
            missing=bool(item.get("isMissing") or item.get("isInvalid")),
            description=meta.get("description") or "",
            path=item.get("path") or "",
            rel_path=item.get("relPath") or "",
            folder_id=item.get("folderId") or "",
            is_file=bool(item.get("isFile")),
            num_tracks=int(media.get("numTracks") or len(media.get("tracks") or media.get("audioFiles") or [])),
        )

    # values used by filters / dynamic grouping
    def values(self, fld):
        if fld == "author":
            return self.authors
        if fld == "narrator":
            return self.narrators
        if fld == "series":
            return [s.name for s in self.series]
        if fld == "genre":
            return self.genres
        if fld == "tag":
            return self.tags
        if fld == "decade":
            return [f"{self.year // 10 * 10}s"] if self.year else []
        if fld == "year":
            return [str(self.year)] if self.year else []
        v = getattr(self, fld, "")
        return [v] if v else []

    def template_vars(self):
        s = self.series[0] if self.series else None
        h, rem = divmod(int(self.duration), 3600)
        return {
            "title": self.title,
            "subtitle": self.subtitle,
            "author": self.authors[0] if self.authors else "",
            "authors": ", ".join(self.authors),
            "narrator": self.narrators[0] if self.narrators else "",
            "narrators": ", ".join(self.narrators),
            "series": s.name if s else "",
            "series_sequence": s.sequence if s else "",
            "series_sequence_padded": _pad_seq(s.sequence) if s else "",
            "year": self.year or "",
            "decade": f"{self.year // 10 * 10}s" if self.year else "",
            "publisher": self.publisher,
            "language": self.language,
            "genre": self.genres[0] if self.genres else "",
            "duration_hours": round(self.duration / 3600) if self.duration else "",
            "duration": f"{h}h {rem // 60}m" if self.duration else "",
            "asin": self.asin,
        }


def mark_finished(api, books):
    """Set Book.finished from the API token user's listening progress (one request)."""
    done = api.finished_ids()
    for b in books:
        b.finished = b.id in done
    return books


class SafeDict(dict):
    def __missing__(self, key):
        return ""


def render_template(template, book=None, **extra):
    vars_ = book.template_vars() if book else {}
    vars_.update(extra)
    try:
        return str(template).format_map(SafeDict(vars_))
    except (ValueError, IndexError) as e:
        raise ConfigError(f"bad template '{template}': {e}") from e


# -------------------------------------------------------------- filters --
TEXT_FIELDS = {"author", "narrator", "series", "genre", "tag", "title", "subtitle",
               "publisher", "language", "asin", "isbn", "decade"}
GROUP_TYPES = {"author", "narrator", "series", "genre", "tag", "publisher", "language",
               "decade", "year"}
NUM_KEYS = {"year_min", "year_max", "duration_min", "duration_max",
            "added_within_days", "added_before_days", "published_within_years",
            "series_number", "series_number_min", "series_number_max"}
BOOL_KEYS = {"explicit", "abridged", "has_series", "has_cover", "finished"}
DATE_KEYS = {"added_after"}          # YYYY-MM-DD, local time: added to the library on or after that day
LOGIC_KEYS = {"any", "all", "not"}


def _filter_keys():
    keys = set(NUM_KEYS | BOOL_KEYS | LOGIC_KEYS | DATE_KEYS)
    for f in TEXT_FIELDS:
        keys |= {f, f + "_contains", f + "_regex"}
    return keys


ALL_FILTER_KEYS = _filter_keys()


def _as_list(v):
    return [str(x) for x in v] if isinstance(v, list) else [str(v)]


def validate_filter(f, where="filter"):
    if not isinstance(f, dict):
        raise ConfigError(f"{where}: expected a mapping")
    for k, v in f.items():
        if k not in ALL_FILTER_KEYS:
            raise ConfigError(f"{where}: unknown filter '{k}'")
        if k in ("any", "all"):
            if not isinstance(v, list):
                raise ConfigError(f"{where}.{k}: expected a list of filters")
            for i, sub in enumerate(v):
                validate_filter(sub, f"{where}.{k}[{i}]")
        elif k == "not":
            validate_filter(v, f"{where}.not")
        elif k in NUM_KEYS and not isinstance(v, (int, float)):
            raise ConfigError(f"{where}.{k}: expected a number")
        elif k in DATE_KEYS and _day_start(v) is None:
            raise ConfigError(f"{where}.{k}: expected a date like 2026-12-17")
        elif k in BOOL_KEYS and not isinstance(v, bool):
            raise ConfigError(f"{where}.{k}: expected true/false")
        elif k.endswith("_regex"):
            for p in _as_list(v):
                try:
                    re.compile(p)
                except re.error as e:
                    raise ConfigError(f"{where}.{k}: bad regex '{p}': {e}") from e


def _day_start(v):
    try:
        return time.mktime(time.strptime(str(v).strip()[:10], "%Y-%m-%d"))
    except (ValueError, OverflowError):
        return None


def matches(book, f, now=None):
    if not f:
        return True
    now = now or time.time()
    for k, want in f.items():
        if k == "any":
            if not any(matches(book, sub, now) for sub in want):
                return False
        elif k == "all":
            if not all(matches(book, sub, now) for sub in want):
                return False
        elif k == "not":
            if matches(book, want, now):
                return False
        elif k == "year_min":
            if not book.year or book.year < want:
                return False
        elif k == "year_max":
            if not book.year or book.year > want:
                return False
        elif k == "duration_min":
            if book.duration < want * 3600:
                return False
        elif k == "duration_max":
            if book.duration > want * 3600:
                return False
        elif k == "added_within_days":
            if book.added_at / 1000 < now - want * 86400:
                return False
        elif k == "added_before_days":
            if book.added_at / 1000 > now - want * 86400:
                return False
        elif k == "published_within_years":
            if not book.year or book.year < time.localtime(now).tm_year - want:
                return False
        elif k == "explicit":
            if book.explicit != want:
                return False
        elif k == "abridged":
            if book.abridged != want:
                return False
        elif k == "has_series":
            if bool(book.series) != want:
                return False
        elif k == "has_cover":
            if bool(book.cover_path) != want:
                return False
        elif k == "added_after":
            if book.added_at / 1000 < (_day_start(want) or float("inf")):
                return False
        elif k == "finished":
            if bool(book.finished) != want:
                return False
        elif k in ("series_number", "series_number_min", "series_number_max"):
            # the book's number in any of its series (a book without a number never matches)
            nums = [s.number for s in book.series if s.number != float("inf")]
            ok = (any(n == want for n in nums) if k == "series_number"
                  else any(n >= want for n in nums) if k == "series_number_min"
                  else any(n <= want for n in nums))
            if not ok:
                return False
        else:
            if k.endswith("_contains"):
                fld, mode = k[: -len("_contains")], "contains"
            elif k.endswith("_regex"):
                fld, mode = k[: -len("_regex")], "regex"
            else:
                fld, mode = k, "exact"
            vals = [v.lower() for v in book.values(fld)]
            wants = _as_list(want)
            if mode == "exact":
                ok = any(w.lower() in vals for w in wants)
            elif mode == "contains":
                ok = any(w.lower() in v for w in wants for v in vals)
            else:
                ok = any(re.search(w, v, re.I) for w in wants for v in book.values(fld))
            if not ok:
                return False
    return True


# -------------------------------------------------------------- sorting --
SORT_FIELDS = {"title", "author", "narrator", "published", "added", "duration", "series"}


def parse_sort(s, where="sort"):
    s = str(s).strip().replace(" ", ".")
    fld, _, direction = s.partition(".")
    direction = direction or "asc"
    if fld not in SORT_FIELDS or direction not in ("asc", "desc"):
        raise ConfigError(f"{where}: sort must be <{'|'.join(sorted(SORT_FIELDS))}>.<asc|desc>, got '{s}'")
    return fld, direction == "desc"


def sort_key(book, fld, prefer_series=None):
    t = book.sort_title.lower()
    if fld == "title":
        return (t,)
    if fld == "author":
        return (book.author_sort.lower(), t)
    if fld == "narrator":
        return ((book.narrators[0] if book.narrators else "").lower(), t)
    if fld == "published":
        return (book.year or 0, book.published_date, t)
    if fld == "added":
        return (book.added_at, t)
    if fld == "duration":
        return (book.duration, t)
    # series
    s = None
    if prefer_series:
        s = next((x for x in book.series if x.name.lower() == prefer_series.lower()), None)
    if s is None and book.series:
        s = book.series[0]
    if s is None:
        return (1, "", 0.0, t)
    return (0, s.name.lower(), s.number, t)
