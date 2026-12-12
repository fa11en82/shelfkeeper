"""Missing books: which books of your series you don't have yet, from Audible's catalog.

For each series in the library, one of its books' ASIN gives Audible's series,
the series lists its books, and every numbered book whose number isn't in the
library is reported (released or coming soon). Results are kept in state.json
and refreshed every refresh_days, so a run makes only a few catalog calls.
"""
import logging
import re
import time

import requests

from .intake import AUDIBLE_HOSTS, ROLE_RE, norm_text
from .items import ConfigError, _seq_num, matches, validate_filter

log = logging.getLogger("shelfkeeper.series")

KEYS = {"enabled", "filter", "audible_region", "refresh_days", "include_unreleased", "ignore_series",
        "max_lookups_per_run", "language"}
SITES = {"us": "audible.com", "uk": "audible.co.uk", "ca": "audible.ca", "au": "audible.com.au",
         "de": "audible.de", "fr": "audible.fr", "it": "audible.it", "es": "audible.es",
         "jp": "audible.co.jp", "in": "audible.in"}
SEQ_RE = re.compile(r"^\d+(\.\d+)?$")
BATCH = 50


def check_config(mc, where):
    if mc is True:
        return
    if not isinstance(mc, dict):
        raise ConfigError(f"{where}: expected a mapping (or true)")
    extra = set(mc) - KEYS
    if extra:
        raise ConfigError(f"{where}: unknown key(s) {sorted(extra)}; allowed: {sorted(KEYS)}")
    if mc.get("audible_region", "us") not in AUDIBLE_HOSTS:
        raise ConfigError(f"{where}.audible_region must be one of {sorted(AUDIBLE_HOSTS)}")
    if mc.get("filter") is not None:
        validate_filter(mc["filter"], f"{where}.filter")
    if not isinstance(mc.get("ignore_series", []), list):
        raise ConfigError(f"{where}.ignore_series: expected a list of series names")


SERIES_NOISE = re.compile(r"^the |(?: (?:series|saga|trilogy|duology|cycle|sequence|novels|books))+$")


def _series_key(name):
    """Looser series key: 'The Mistborn Saga' and 'Mistborn' both give 'mistborn'."""
    k = norm_text(name)
    loose = SERIES_NOISE.sub("", SERIES_NOISE.sub("", k)).strip()
    return loose or k


def pick_series(found, name):
    """The one of Audible's series of a book ([{asin, title, sequence}]) that is the library's series
    `name`. Audible's names often differ a little ('The Mistborn Saga' for 'Mistborn'), and a book
    is often in a wider series too ('The Cosmere'). None when it isn't clear which one."""
    if not found:
        return None
    key = norm_text(name or "")
    for s in found:                                   # 1. the same name
        if norm_text(s.get("title") or "") == key:
            return s
    loose = _series_key(name or "")
    same = [s for s in found if _series_key(s.get("title") or "") == loose]
    if len(same) == 1:                                # 2. the same name without 'The' / 'Saga' / 'Series'
        return same[0]
    words = f" {loose} "
    part = [s for s in found if loose and (words in f" {_series_key(s.get('title') or '')} "
                                           or f" {_series_key(s.get('title') or '')} " in words)]
    if len(part) == 1:                                # 3. one name inside the other
        return part[0]
    return found[0] if len(found) == 1 else None      # 4. the book is in one series only


class Catalog:
    """Audible's public catalog: a book's series, a series' books, and product details."""

    def __init__(self, region="us", timeout=20):
        self.base = f"https://{AUDIBLE_HOSTS[region]}/1.0/catalog/products"
        self.timeout = timeout

    def _get(self, path="", **params):
        r = requests.get(self.base + path, params=params, timeout=self.timeout)
        if r.status_code == 404:
            return {}
        if r.status_code >= 400:
            raise requests.RequestException(f"HTTP {r.status_code}")
        return r.json()

    def book_series(self, asin):
        """[{asin, title, sequence}] for a book."""
        p = self._get(f"/{asin}", response_groups="series").get("product") or {}
        return [s for s in p.get("series") or [] if s.get("asin")]

    def series_books(self, series_asin):
        """[{asin, sequence}] for a series."""
        p = self._get(f"/{series_asin}", response_groups="relationships").get("product") or {}
        return [{"asin": r["asin"], "sequence": str(r.get("sequence") or "")}
                for r in p.get("relationships") or []
                if r.get("relationship_to_product") == "child" and r.get("relationship_type") == "series"
                and r.get("asin")]

    def products(self, asins):
        """{asin: {title, authors, release_date, language}}"""
        out = {}
        for i in range(0, len(asins), BATCH):
            chunk = asins[i:i + BATCH]
            d = self._get(asins=",".join(chunk), num_results=len(chunk), response_groups="product_desc,product_attrs,contributors")
            for p in d.get("products") or []:
                if p.get("asin") and p.get("title"):
                    out[p["asin"]] = {
                        "title": p["title"],
                        "authors": [ROLE_RE.sub("", a.get("name", "")).strip() for a in p.get("authors") or []],
                        "release_date": p.get("release_date") or p.get("issue_date") or "",
                        "language": (p.get("language") or "").lower(),
                    }
        return out


def _series_groups(books, mc):
    """{series name: [(book, sequence)]} for the books the filter lets through."""
    ignore = {norm_text(s) for s in mc.get("ignore_series") or []}
    groups = {}
    for b in books:
        if not matches(b, mc.get("filter")):
            continue
        for s in b.series:
            if s.name and norm_text(s.name) not in ignore:
                groups.setdefault(s.name, []).append((b, s.sequence))
    return groups


def run_missing(api, library, books, mc, state, dry, notifier=None):
    """Refresh the missing-books report for this library. Returns how many series were looked up."""
    if mc is None or mc is False:
        return 0
    if mc is True:
        mc = {}
    if not mc.get("enabled", True):
        return 0
    name = library["name"]
    region = mc.get("audible_region", "us")
    cat = Catalog(region)
    report = state.data.setdefault("missing", {}).setdefault(name, {})
    site = SITES[region]
    first = not report
    refresh = float(mc.get("refresh_days", 7)) * 86400
    unreleased = mc.get("include_unreleased", True)
    lang = (mc.get("language") or "").lower()
    groups = _series_groups(books, mc)
    for gone in set(report) - set(groups):       # series no longer in the library (or now ignored)
        report.pop(gone, None)
    due = [s for s in sorted(groups) if time.time() - (report.get(s) or {}).get("checked", 0) > refresh]
    limit = int(mc.get("max_lookups_per_run", 50))
    if not due:
        log.debug("[%s] missing books: every series checked in the last %s days", name, mc.get("refresh_days", 7))
        return 0
    log.info("[%s] missing books: checking %d series on Audible%s", name, min(len(due), limit),
             f" ({len(due) - limit} more next run)" if len(due) > limit else "")
    today = time.strftime("%Y-%m-%d")
    new_lines, looked = [], 0
    for sname in due[:limit]:
        members = groups[sname]
        owned_asins = {b.asin for b, _ in members if b.asin}
        owned_seq = {_seq_num(q) for _, q in members if q}
        prev = report.get(sname) or {}
        entry = {"checked": time.time(), "owned": len(members), "missing": [], "series_asin": prev.get("series_asin")}
        try:
            if not entry["series_asin"]:
                for b, _ in members:
                    if not b.asin:
                        continue
                    pick = pick_series(cat.book_series(b.asin), sname)
                    if pick:
                        entry["series_asin"] = pick["asin"]
                        break
            if not entry["series_asin"]:
                entry["note"] = "no book in this series has an ASIN that Audible knows" \
                    if not owned_asins else "Audible doesn't list this series"
            else:
                kids = [k for k in cat.series_books(entry["series_asin"])
                        if SEQ_RE.match(k["sequence"]) and k["asin"] not in owned_asins
                        and _seq_num(k["sequence"]) not in owned_seq]
                info = cat.products([k["asin"] for k in kids]) if kids else {}
                seen_seq = set()
                for k in sorted(kids, key=lambda k: _seq_num(k["sequence"])):
                    p = info.get(k["asin"])
                    if not p:
                        continue
                    if lang and p["language"] and p["language"] != lang:
                        continue
                    n = _seq_num(k["sequence"])
                    if n in seen_seq:            # other editions of the same number
                        continue
                    seen_seq.add(n)
                    upcoming = bool(p["release_date"]) and p["release_date"] > today
                    if upcoming and not unreleased:
                        continue
                    entry["missing"].append({"asin": k["asin"], "sequence": k["sequence"], "title": p["title"],
                                             "url": f"https://www.{site}/pd/{k['asin']}",
                                             "authors": p["authors"], "release_date": p["release_date"],
                                             "upcoming": upcoming})
        except (requests.RequestException, ValueError) as e:
            log.warning("[%s] missing books: Audible lookup for '%s' failed (tried again next run): %s",
                        name, sname, type(e).__name__ if isinstance(e, requests.ConnectionError) else e)
            continue
        looked += 1
        known = {m["asin"] for m in prev.get("missing") or []}
        fresh = [m for m in entry["missing"] if m["asin"] not in known]
        if fresh and prev and not first:
            for m in fresh:
                new_lines.append(f"📚 **{m['title']}** ({sname} #{m['sequence']})"
                                 + (f", out {m['release_date']}" if m["upcoming"] else ""))
        if not dry:
            report[sname] = entry
        if entry["missing"]:
            log.info("[%s] missing books: '%s': you have %d, missing %s", name, sname, len(members),
                     ", ".join(f"#{m['sequence']}" + (" (upcoming)" if m["upcoming"] else "") for m in entry["missing"]))
    if not dry:
        state.save()
    if notifier is not None and new_lines:
        notifier.send("missing", new_lines, title=f"shelfkeeper: {name}: new in your series")
    total = sum(len(v.get("missing") or []) for v in report.values())
    log.info("[%s] missing books: %d series checked; %d books missing across %d series", name, looked, total,
             sum(1 for v in report.values() if v.get("missing")))
    return looked


def report_rows(state_data):
    """Rows for the web UI: one per series with missing books."""
    rows = []
    for lib, series in (state_data.get("missing") or {}).items():
        for sname, v in series.items():
            if v.get("missing"):
                rows.append({"library": lib, "series": sname, "owned": v.get("owned"),
                             "checked": v.get("checked"), "missing": v["missing"]})
    return sorted(rows, key=lambda r: r["series"].lower())
