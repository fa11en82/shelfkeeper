"""Which Audible edition is a download, and what are its chapters called? (intake.match)

A title search alone picks the wrong book too easily: 'Dungeon Diving 201' and 'Dungeon Diving 303' look alike,
and a re-release has the same title with other narrators. So an edition counts as right only when

  * the title fits and the author agrees with the files,
  * the volume number doesn't contradict the download's name or album tag, and
  * the length is within tolerance_minutes of the files. When the length on Audible's listing is off, the length
    of that edition's chapter list is compared too: listings are sometimes wrong. And when nearly all chapters are
    equally long, in the same order, it's the same recording even if one of the two has a chapter more.

The regions are tried in order (us, ca, uk, au by default). The next one is asked only while no edition fits, since
some editions are sold in one region only. When nothing fits, the closest one is reported but its ASIN isn't used.
"""
import logging
import re

from .intake import AUDIBLE_HOSTS, Audible, _overlap, _same_title, norm_person, norm_text, same_short_title, title_candidates

log = logging.getLogger("shelfkeeper.editions")

DEFAULTS = {"enabled": True, "tolerance_minutes": 5, "regions": ["us", "ca", "uk", "au"], "asin": True, "chapters": True}
WORDS = {w: i for i, w in enumerate("one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
                                    "fifteen sixteen seventeen eighteen nineteen twenty".split(), 1)}
ASIN_RE = re.compile(r"(?<![A-Z0-9])(B0[A-Z0-9]{8})(?![A-Z0-9])")
UNABRIDGED = re.compile(r"\s*[\(\[]\s*(un)?abridged[^\)\]]*[\)\]]", re.I)


def settings(mc):
    if mc is None or mc is True:
        return dict(DEFAULTS)
    if mc is False:
        return {**DEFAULTS, "enabled": False}
    out = {**DEFAULTS, **mc}
    if isinstance(out["regions"], str):
        out["regions"] = [out["regions"]]
    return out


def check_config(mc, where, config_error):
    if mc is None or isinstance(mc, bool):
        return
    if not isinstance(mc, dict) or set(mc) - set(DEFAULTS):
        raise config_error(f"{where}: true, false or a mapping with {sorted(DEFAULTS)}")
    t = mc.get("tolerance_minutes", 5)
    if isinstance(t, bool) or not isinstance(t, (int, float)) or t <= 0:
        raise config_error(f"{where}.tolerance_minutes must be a number above 0")
    regions = mc.get("regions", ["us"])
    regions = [regions] if isinstance(regions, str) else regions
    if not isinstance(regions, list) or not regions or [r for r in regions if r not in AUDIBLE_HOSTS]:
        raise config_error(f"{where}.regions: one or more of {sorted(AUDIBLE_HOSTS)}")
    for k in ("enabled", "asin", "chapters"):
        if not isinstance(mc.get(k, True), bool):
            raise config_error(f"{where}.{k} must be true or false")


# ------------------------------------------------------------- numbers --
def numbers(text):
    """The volume numbers a title names: 'Warlock: Book Three' -> {3.0}. Years, bitrates and ASINs don't count."""
    s = ASIN_RE.sub(" ", text or "")
    s = re.sub(r"\b\d{2,3}\s*k(bps|bit/?s?)?\b|\bm4b\b|\bmp3\b|\d+(\.\d+)?\s*khz", " ", s, flags=re.I)
    out = set()
    for m in re.finditer(r"(?<![\w.])#?(\d{1,4}(?:\.\d+)?)(?![\w])", s):
        if not re.fullmatch(r"(19|20)\d\d", m.group(1)):
            out.add(float(m.group(1)))
    for m in re.finditer(r"\b(?:book|volume|vol\.?|part)\s+([a-z]+)\b", s, re.I):
        if m.group(1).lower() in WORDS:
            out.add(float(WORDS[m.group(1).lower()]))
    return out


def number_clash(have, p):
    """None (fits), 'soft' (the download doesn't name the volume the edition does) or 'hard' (they disagree)."""
    title = numbers(p["title"])
    if title - have:
        return "hard" if have else ("soft" if title != {1.0} else None)
    if have and not title and p.get("sequence"):
        seq = numbers(str(p["sequence"]))
        if seq and not seq & have:
            return "soft"
    return None


# ------------------------------------------------------------ chapters --
def chapter_list(api, asin, region):
    """{chapters: [(start, length, title)], total, intro, outro} in seconds through ABS's own lookup, or None."""
    try:
        d = api.get("/api/search/chapters", params={"asin": asin, "region": region}) or {}
    except Exception as e:                           # noqa: BLE001 - ABS down or old: no chapter list
        log.debug("chapter lookup %s/%s failed: %s", asin, region, e)
        return None
    chs = [(float(c.get("startOffsetMs") or 0) / 1000, float(c.get("lengthMs") or 0) / 1000,
            " ".join(str(c.get("title") or "").split())) for c in d.get("chapters") or []]
    if d.get("error") or not chs:
        return None
    return {"chapters": chs, "total": float(d.get("runtimeLengthMs") or 0) / 1000 or sum(c[1] for c in chs),
            "intro": float(d.get("brandIntroDurationMs") or 0) / 1000,
            "outro": float(d.get("brandOutroDurationMs") or 0) / 1000}


NUMWORD = r"(?:" + "|".join(list(WORDS) + ["thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred"]) + r")"


def _bare(title):
    s = re.sub(r"\d+", " ", norm_text(title))
    s = re.sub(rf"\b(chapter|chap|ch|track|part|section|disc|disk|cd|file|and|{NUMWORD})\b", " ", s)
    return " ".join(s.split())


def named(titles):
    """Do these chapter titles say something ('Class Day'), or only count ('001', 'Chapter 12', 'My Book - 03')?"""
    bare = [b for b in (_bare(t) for t in titles) if b]
    return len(titles) > 0 and len(set(bare)) >= max(2, 0.3 * len(titles))


def _spans(starts, total):
    return [(s, (starts[i + 1] if i + 1 < len(starts) else total) - s) for i, s in enumerate(starts)]


def _align(a, b, tol=2.0):
    """Pairs (i, j) of equally long chapters, in order (longest common subsequence on the lengths)."""
    n, m = len(a), len(b)
    t = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            t[i][j] = t[i + 1][j + 1] + 1 if abs(a[i] - b[j]) <= tol else max(t[i + 1][j], t[i][j + 1])
    out, i, j = [], 0, 0
    while i < n and j < m:
        if abs(a[i] - b[j]) <= tol and t[i][j] == t[i + 1][j + 1] + 1:
            out.append((i, j))
            i, j = i + 1, j + 1
        elif t[i + 1][j] >= t[i][j + 1]:
            i += 1
        else:
            j += 1
    return out


def plan_chapters(mine, total, aud, tolerance=30):
    """mine: the book's own chapters [(start, title)]. -> (new [(start, title)] or None, why).
    The book's own chapter times are kept wherever they line up with Audible's; only the names are taken over."""
    if not aud:
        return None, "Audible has no chapter list for it"
    names = [c[2] for c in aud["chapters"]]
    if len(mine) > 1 and named([t for _, t in mine]):
        return None, "its chapters already have names"
    if len(mine) > 1 and not named(names) and sum(bool(re.match(r"\s*chapter\b", t, re.I)) for _, t in mine) >= 0.8 * len(mine):
        return None, "Audible's chapters have no better names"
    if len(mine) > 1:
        spans = _spans([s for s, _ in mine], total)
        pairs = _align([d for _, d in spans], [c[1] for c in aud["chapters"]])
        if len(pairs) >= 0.8 * len(names):
            out, pi, pj, extra, missing = [], 0, 0, 0, 0
            for i, j in pairs + [(len(mine), len(names))]:
                gi, gj = i - pi, j - pj
                if gi == gj:                         # the same number in between: a pause cut or added
                    out += [(mine[pi + k][0], names[pj + k]) for k in range(gi)]
                elif gi == 0:                        # Audible has chapters the file doesn't
                    missing += gj
                elif gj == 0 and all(spans[pi + k][1] < 60 for k in range(gi)):
                    extra += gi                      # short extra tracks (an announcement): part of the next chapter
                    if j < len(names):
                        spans[i] = (spans[pi][0], 0)
                else:
                    out = None
                    break
                if i < len(mine):
                    out.append((spans[i][0], names[j]))
                pi, pj = i + 1, j + 1
            if out:
                note = f"names from Audible, times from the file ({len(pairs)} of {len(names)} chapters equally long)"
                if [norm_text(t) for _, t in out] == [norm_text(t) for _, t in mine]:
                    return None, "its chapter names are right already"
                return out, note + (f", {extra} short track(s) joined to the next chapter" if extra else "") \
                    + (f"; Audible has {missing} more, so the file may be shorter than the book" if missing else "")
    for shift, length in ((0.0, aud["total"]), (aud["intro"], aud["total"] - aud["intro"] - aud["outro"])):
        if abs(length - total) <= tolerance:
            out = []
            for start, _, title in aud["chapters"]:
                start = max(0.0, start - shift)
                if start >= total - 0.5:
                    continue
                if out and start - out[-1][0] < 0.5:
                    out[-1] = (out[-1][0], title)
                else:
                    out.append((start, title))
            if out:
                out[0] = (0.0, out[0][1])
                return out, f"Audible's chapters (same length within {abs(length - total):.0f} s)"
    return None, "its chapters don't line up with Audible's"


def as_abs(chapters, total):
    return [{"id": i, "start": round(s, 3), "end": round(chapters[i + 1][0] if i + 1 < len(chapters) else total, 3), "title": t}
            for i, (s, t) in enumerate(chapters)]


# -------------------------------------------------------------- finding --
class Finder:
    """Stands in for Audible in intake.identify: match() finds the edition for one download. After it, .result is
    {asin, title, region, minutes, file_minutes, sure, how} or None."""

    def __init__(self, api, cfg, timeout=20):
        self.api, self.cfg = api, cfg
        self.regions = {r: Audible(r, timeout) for r in cfg["regions"]}
        self.seen, self.lists = {}, {}
        self.minutes = self.result = None
        self.narrators, self.name, self.asins, self.mine = [], "", [], []

    def prepare(self, name, minutes, narrators=(), asins=(), chapters=()):
        """chapters: the files' own [(start seconds, title)], used to recognise the recording by its chapter lengths."""
        self.name, self.minutes, self.narrators, self.result = name, minutes, list(narrators), None
        self.asins, self.mine = [a for a in asins if a], list(chapters)

    def _search(self, region, title, author):
        k = (region, norm_text(title), norm_person(author or ""))
        if k not in self.seen:
            self.seen[k] = self.regions[region].search(title, author, num=50)
        return self.seen[k]

    def chapters(self, asin, region):
        if (asin, region) not in self.lists:
            self.lists[(asin, region)] = chapter_list(self.api, asin, region) if self.api is not None else None
        return self.lists[(asin, region)]

    def same_recording(self, cl):
        """At least 8 chapters, and 9 of 10 on both sides equally long in the same order. Chance can't do that."""
        if len(self.mine) < 8 or len(cl["chapters"]) < 8:
            return False
        a = [d for _, d in _spans([s for s, _ in self.mine], self.minutes * 60)]
        n = len(_align(a, [c[1] for c in cl["chapters"]], 1.0))
        return n >= 0.9 * max(len(a), len(cl["chapters"]))

    def match(self, titles, authors=(), asins=()):
        cfg, mins = self.cfg, self.minutes
        people = {norm_person(a) for a in authors}
        titles = [UNABRIDGED.sub("", t).strip() for t in [*titles, *title_candidates(self.name)] if t]
        titles = [t for t in dict.fromkeys(titles) if norm_person(t) not in people and norm_text(t)]
        have = set().union(*[numbers(t) for t in [*titles, self.name]]) if titles else set()
        queries = []
        for t in titles:
            short = re.sub(r"[\s,:;–-]*(?:\b(?:book|volume|vol\.?|part)\b\s*)?#?(?:\d+(?:\.\d+)?|\b(?:book|volume|part)\s+" + NUMWORD
                           + r")\s*$", "", t, flags=re.I).strip(" ,:-")
            queries += [t, t.split(":")[0].strip(), short]
        queries = [q for q in dict.fromkeys(queries) if len(norm_text(q)) >= 3][:6]
        given = list(dict.fromkeys([*asins, *self.asins, *ASIN_RE.findall(self.name)]))
        close = []
        for region, aud in self.regions.items():
            cands = {}
            for a in given:
                p = aud.by_asin(a)
                if p:
                    cands[p["asin"]] = dict(p, given=True)
            for q in queries:
                for p in self._search(region, q, authors[0] if authors else None):
                    if p.get("asin"):
                        cands.setdefault(p["asin"], p)
            fits = []
            for p in cands.values():
                if authors and not _overlap(p["authors"], authors):
                    continue
                # a query is often just the part before the ':', so what comes after it has to fit as well
                if not p.get("given") and not any(_same_title(p["title"], t) or same_short_title(p["title"], t) for t in titles) \
                        and not any(_same_title(p["title"], q) and all(same_short_title(p["title"], t) for t in titles
                                                                      if ":" in t and norm_text(t.split(":")[0]) == norm_text(q))
                                    for q in queries):
                    continue
                clash = number_clash(have, p)
                if clash == "hard":
                    continue
                off = abs(p["runtime"] - mins) if p.get("runtime") and mins else None
                others = bool(self.narrators) and bool(p["narrators"]) and not _overlap(p["narrators"], self.narrators) \
                    and not {norm_person(n) for n in self.narrators} & people
                fits.append(dict(p, region=region, off=off, clash=clash, others=others, how="length"))
            fits.sort(key=lambda p: (not p.get("given"), p["others"], p["off"] is None, p["off"] or 0))
            for p in [x for x in fits if x["off"] is None or x["off"] > cfg["tolerance_minutes"]][:4] if mins else []:
                cl = self.chapters(p["asin"], region)          # the listing's length can be wrong: ask its chapter list
                if cl and abs(cl["total"] / 60 - mins) <= cfg["tolerance_minutes"]:
                    p.update(off=abs(cl["total"] / 60 - mins), how="chapter list", chapter_minutes=round(cl["total"] / 60))
                elif cl and self.same_recording(cl):
                    p.update(off=0.0, others=False, how="chapters", chapter_minutes=round(cl["total"] / 60))
            good = [p for p in fits if p["off"] is not None and p["off"] <= cfg["tolerance_minutes"]
                    and (p["off"] <= 1.5 or not (p["clash"] or p["others"]))]
            if good:
                # a clearly closer length beats the rest; among equals the same narrators, then the one named in the download
                best = min(good, key=lambda p: (bool(p["clash"]), p["others"], not p.get("given"), round(p["off"], 1)))
                return self._done(best, True)
            close += [p for p in fits if not p["clash"]]
        if not close:
            return None
        return self._done(min(close, key=lambda p: (not p.get("given"), p["others"], p["off"] is None, p["off"] or 0)), False)

    def _done(self, p, sure):
        self.result = {"asin": p["asin"], "title": p["title"], "region": p["region"], "minutes": p.get("runtime"),
                       "file_minutes": round(self.minutes) if self.minutes else None, "sure": sure, "how": p["how"],
                       **({"chapter_minutes": p["chapter_minutes"]} if p.get("chapter_minutes") else {}),
                       "narrators": p.get("narrators") or []}
        return p


def describe(m):
    """One line for people about a Finder result."""
    from .lengths import hm
    if not m:
        return "no Audible edition found"
    aud, own = hm(m["minutes"] or 0) if m.get("minutes") else "no length given", hm(m["file_minutes"] or 0)
    where = f"Audible {m['region'].upper()} {m['asin']} '{m['title']}'"
    if not m["sure"]:
        return f"closest is {where}, but the lengths differ (Audible {aud}, files {own}); its ASIN isn't used"
    if m["how"] == "chapter list":
        return f"{where}: its chapter list is as long as the files ({own}); the listing itself says {aud}"
    if m["how"] == "chapters":
        return f"{where}: the same recording by its chapters, but Audible's is {aud} and the files are {own}"
    return f"{where} (Audible {aud}, files {own})"
