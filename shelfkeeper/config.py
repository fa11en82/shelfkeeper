"""Load and validate config.yml."""
import os
import re
from dataclasses import dataclass, field

import yaml

from .items import validate_filter, parse_sort, ConfigError, GROUP_TYPES, _as_list
from .metadata import MISSING_CHECKS
from .intake import check_config as _check_intake
from .notify import check_config as _check_notify
from .files import check_config as _check_files
from .series import check_config as _check_missing
from .watch import check_config as _check_watch
from .wanted import REMOVED_NOTE as _PROWLARR_REMOVED, check_search as _check_search

ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")

DEFAULT_SETTINGS = {
    "schedule": ["03:00"],          # daily run times (HH:MM, container TZ)
    "run_on_start": True,
    "dry_run": False,
    "delete_removed_collections": True,   # delete collections we created that left the config
    "delete_below_minimum": True,         # delete our collections that fall under minimum_items
    "asset_directory": "/config/assets",
    "request_timeout": 60,
    "store_banners": None,          # a store's banner on a new cover: keep | replace (not set: replace with artwork_filter_url, else keep)
    "artwork_filter_url": None,     # a service of your own that may change an image found online before it's saved
    "notifications": [],            # see notify.py and the guide
    "scan_watch": True,             # tell you when ABS can't read a file (scanwatch.py, needs an admin API key)
    "step_schedules": {},           # step: [HH:MM, ...] (own times) | "manual" (on command only) | "run" (main run)
}
SCHEDULABLE_STEPS = ("metadata", "folders", "files", "collections", "covers", "missing", "search", "ebooks")
# Steps that only run when you ask (Run now, --only) unless step_schedules says otherwise. Renaming folders
# of books already in the library changes paths other tools may use, so it never happens on its own by default.
DEFAULT_STEP_SCHEDULES = {"metadata": "manual", "folders": "manual"}

COLLECTION_KEYS = {"filter", "sort", "limit", "description", "minimum_items", "sync_mode"}
DYNAMIC_KEYS = {"type", "name", "filter", "exclude", "include", "min_items", "sort",
                "limit", "description", "sync_mode"}
OVERLAY_KEYS = {"name", "filter", "text", "image", "image_width", "position", "font",
                "font_size", "color", "background", "padding", "margin", "radius", "banner"}
POSITIONS = {"top-left", "top", "top-right", "left", "center", "right",
             "bottom-left", "bottom", "bottom-right"}
ENRICH_KEYS = {"enabled", "sources", "fields", "filter", "original_year", "original_year_tag",
               "hardcover_token", "contact_email", "max_per_run", "retry_days"}
MATCH_KEYS = {"enabled", "providers", "when_missing", "filter", "override_cover", "square_covers",
              "override_details", "retry_unmatched_days", "max_per_run", "rematch", "length_check"}
CLEANUP_KEYS = {"enabled", "filter", "genre_map", "drop_genres", "split_genres", "genre_case",
                "max_genres", "tag_map", "drop_tags", "add_tags", "author_map", "narrator_map",
                "series_map", "publisher_map", "language_map", "normalize_initials",
                "strip_title_patterns"}
FOLDER_KEYS = {"enabled", "filter", "template", "template_no_sequence", "template_no_series",
               "path_map", "max_moves_per_run", "scan_wait_seconds", "verify_minutes", "scope", "review_folder"}
LIBRARY_KEYS = {"authors", "collections", "dynamic_collections", "overlays", "assets", "metadata", "folders", "files", "intake", "missing",
                "search", "watch"}


def _check_metadata(m, where):
    _check_keys(m, {"match", "cleanup", "scope", "enrich"}, where)
    if m.get("enrich"):
        e = m["enrich"]
        _check_keys(e, ENRICH_KEYS, f"{where}.enrich")
        from .enrich import FIELDS, SOURCES
        for k, allowed in (("sources", SOURCES), ("fields", FIELDS)):
            bad = [x for x in (e.get(k) if isinstance(e.get(k), list) else [e[k]] if e.get(k) else []) if x not in allowed]
            if bad:
                raise ConfigError(f"{where}.enrich.{k}: unknown {', '.join(map(str, bad))} (use {' '.join(allowed)})")
        if e.get("original_year", "tag") not in ("tag", "year"):
            raise ConfigError(f"{where}.enrich.original_year: 'tag' (add a tag) or 'year' (replace the year)")
        if "{year}" not in str(e.get("original_year_tag", "{year}")):
            raise ConfigError(f"{where}.enrich.original_year_tag must contain {{year}}")
    if m.get("scope", "selected") not in ("selected", "library"):
        raise ConfigError(f"{where}.scope: 'selected' (only books you point it at) or 'library' (every book)")
    if m.get("match"):
        mc = m["match"]
        _check_keys(mc, MATCH_KEYS, f"{where}.match")
        if mc.get("square_covers", "pad") not in ("pad", "crop", False):
            raise ConfigError(f"{where}.match.square_covers: pad (whole cover on a blurred square), crop, or false")
        from .lengths import check_config as _check_lengths
        probs = _check_lengths(mc.get("length_check"), f"{where}.match.length_check")
        if probs:
            raise ConfigError("; ".join(probs))
        bad = set(_as_list(mc.get("when_missing", []))) - set(MISSING_CHECKS)
        if bad:
            raise ConfigError(f"{where}.match.when_missing: unknown {sorted(bad)}; "
                              f"allowed: {sorted(MISSING_CHECKS)}")
        if mc.get("filter") is not None:
            validate_filter(mc["filter"], f"{where}.match.filter")
    if m.get("cleanup"):
        cc = m["cleanup"]
        _check_keys(cc, CLEANUP_KEYS, f"{where}.cleanup")
        if cc.get("genre_case", "none") not in ("none", "title"):
            raise ConfigError(f"{where}.cleanup.genre_case must be 'none' or 'title'")
        for p in _as_list(cc.get("strip_title_patterns") or []):
            try:
                re.compile(p)
            except re.error as e:
                raise ConfigError(f"{where}.cleanup.strip_title_patterns: bad regex '{p}': {e}") from e
        if cc.get("filter") is not None:
            validate_filter(cc["filter"], f"{where}.cleanup.filter")


def _check_folders(fc, where):
    _check_keys(fc, FOLDER_KEYS, where)
    if fc.get("scope", "selected") not in ("selected", "library"):
        raise ConfigError(f"{where}.scope: 'selected' (only folders you point it at) or 'library' (every book)")
    if fc.get("filter") is not None:
        validate_filter(fc["filter"], f"{where}.filter")
    if fc.get("path_map") is not None and not isinstance(fc["path_map"], dict):
        raise ConfigError(f"{where}.path_map: expected 'ABS path: container path' pairs")


@dataclass
class LibraryConfig:
    name: str
    collections: dict = field(default_factory=dict)
    dynamic_collections: list = field(default_factory=list)
    overlays: list = field(default_factory=list)
    assets: bool = True
    metadata: dict = field(default_factory=dict)
    authors: dict = field(default_factory=dict)
    folders: dict = field(default_factory=dict)
    files: dict = field(default_factory=dict)
    missing: object = None
    intake: dict = field(default_factory=dict)
    search: dict = field(default_factory=dict)
    watch: dict = field(default_factory=dict)


@dataclass
class Config:
    url: str
    token: str
    settings: dict
    libraries: dict
    config_dir: str
    ebooks: dict = field(default_factory=dict)     # top-level ebooks: section (Calibre / CWA), see ebooks.py


def _sub_env(obj):
    if isinstance(obj, str):
        def rep(m):
            val = os.environ.get(m.group(1))
            if val is None:
                if m.group(2) is not None:
                    return m.group(2)
                raise ConfigError(f"environment variable {m.group(1)} is not set")
            return val
        return ENV_RE.sub(rep, obj)
    if isinstance(obj, dict):
        return {k: _sub_env(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sub_env(v) for v in obj]
    return obj


def _check_keys(d, allowed, where):
    if not isinstance(d, dict):
        raise ConfigError(f"{where}: expected a mapping")
    extra = set(d) - allowed
    if extra:
        raise ConfigError(f"{where}: unknown key(s) {sorted(extra)}; allowed: {sorted(allowed)}")


def _check_common(d, where):
    if d.get("filter") is not None:
        validate_filter(d["filter"], f"{where}.filter")
    if "sort" in d:
        parse_sort(d["sort"], where)
    if d.get("sync_mode", "sync") not in ("sync", "append"):
        raise ConfigError(f"{where}: sync_mode must be 'sync' or 'append'")


def load(path):
    if not os.path.exists(path):
        raise ConfigError(f"config file not found: {path}")
    with open(path, encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    raw = _sub_env(raw)

    abs_cfg = raw.get("abs") or {}
    url = abs_cfg.get("url") or os.environ.get("ABS_URL")
    token = abs_cfg.get("token") or os.environ.get("ABS_TOKEN")
    if not url or not token:
        raise ConfigError("abs.url and abs.token (or ABS_URL / ABS_TOKEN env vars) are required")

    settings = dict(DEFAULT_SETTINGS)
    settings.update(raw.get("settings") or {})
    if isinstance(settings["schedule"], str):
        settings["schedule"] = [settings["schedule"]]
    if settings["store_banners"] not in (None, "keep", "replace"):
        raise ConfigError("settings.store_banners: keep (leave a store's banner on new covers) or replace")
    for t in settings["schedule"]:
        if not re.fullmatch(r"\d{1,2}:\d{2}", str(t)):
            raise ConfigError(f"settings.schedule: '{t}' is not HH:MM")
    _check_notify(settings.get("notifications"), "settings.notifications", ConfigError)
    if settings.get("prowlarr") is not None:
        raise ConfigError(f"settings.prowlarr: {_PROWLARR_REMOVED}. Delete the prowlarr section "
                          "(and PROWLARR_API_KEY from .env).")
    own = settings.get("step_schedules") or {}
    if not isinstance(own, dict):
        raise ConfigError("settings.step_schedules: expected 'step: [HH:MM, ...]' pairs")
    own = {**DEFAULT_STEP_SCHEDULES, **own}
    for st, times in list(own.items()):
        if st not in SCHEDULABLE_STEPS:
            raise ConfigError(f"settings.step_schedules: '{st}' must be one of {list(SCHEDULABLE_STEPS)} "
                              "(intake has its own interval_minutes)")
        if isinstance(times, str) and times.strip().lower() in ("manual", "run"):
            own[st] = times.strip().lower()
            continue
        times = [times] if isinstance(times, str) else list(times or [])
        if not times:
            raise ConfigError(f"settings.step_schedules.{st}: give HH:MM time(s), 'manual' or 'run'")
        for t in times:
            if not re.fullmatch(r"\d{1,2}:\d{2}", str(t)):
                raise ConfigError(f"settings.step_schedules.{st}: '{t}' is not HH:MM, 'manual' or 'run'")
        own[st] = times
    settings["step_schedules"] = own
    from .artsources import check_sources
    check_sources(settings.get("artwork_sources"), ConfigError)

    libraries = {}
    for lib_name, lc in (raw.get("libraries") or {}).items():
        lc = lc or {}
        _check_keys(lc, LIBRARY_KEYS, f"libraries.{lib_name}")
        if lc.get("metadata"):
            _check_metadata(lc["metadata"], f"libraries.{lib_name}.metadata")
        if lc.get("authors"):
            from .authors import check as _check_authors
            if not isinstance(lc["authors"], dict):
                raise ConfigError(f"libraries.{lib_name}.authors: expected settings (see the guide)")
            try:
                _check_authors(lc["authors"], f"libraries.{lib_name}.authors")
            except ValueError as e:
                raise ConfigError(str(e))
        if lc.get("folders"):
            _check_folders(lc["folders"], f"libraries.{lib_name}.folders")
        if lc.get("files"):
            _check_files(lc["files"], f"libraries.{lib_name}.files")
        if lc.get("missing"):
            _check_missing(lc["missing"], f"libraries.{lib_name}.missing")
        if lc.get("intake"):
            _check_intake(lc["intake"], f"libraries.{lib_name}.intake", ConfigError)
        if lc.get("watch") is not None:
            _check_watch(lc["watch"], f"libraries.{lib_name}.watch")
        if lc.get("search") is not None:
            _check_search(lc["search"], f"libraries.{lib_name}.search", ConfigError)
        cols = lc.get("collections") or {}
        for cname, c in cols.items():
            c = c or {}
            cols[cname] = c
            where = f"libraries.{lib_name}.collections.{cname}"
            _check_keys(c, COLLECTION_KEYS, where)
            _check_common(c, where)
        dyns = lc.get("dynamic_collections") or []
        for i, d in enumerate(dyns):
            where = f"libraries.{lib_name}.dynamic_collections[{i}]"
            _check_keys(d, DYNAMIC_KEYS, where)
            if d.get("type") not in GROUP_TYPES:
                raise ConfigError(f"{where}: type must be one of {sorted(GROUP_TYPES)}")
            _check_common(d, where)
        ovs = lc.get("overlays") or []
        for i, o in enumerate(ovs):
            where = f"libraries.{lib_name}.overlays[{i}]"
            _check_keys(o, OVERLAY_KEYS, where)
            if not o.get("text") and not o.get("image"):
                raise ConfigError(f"{where}: needs 'text' or 'image'")
            if o.get("position", "top-right") not in POSITIONS:
                raise ConfigError(f"{where}: position must be one of {sorted(POSITIONS)}")
            if o.get("filter") is not None:
                validate_filter(o["filter"], f"{where}.filter")
        libraries[lib_name] = LibraryConfig(
            name=lib_name,
            collections=cols,
            dynamic_collections=dyns,
            overlays=ovs,
            assets=bool(lc.get("assets", True)),
            metadata=lc.get("metadata") or {},
            authors=lc.get("authors") or {},
            folders=lc.get("folders") or {},
            files=lc.get("files") or {},
            missing=lc.get("missing") or None,
            intake=lc.get("intake") or {},
            search=lc.get("search") or {},
            watch=lc.get("watch") or {},
        )
    if not libraries:
        raise ConfigError("no libraries configured")
    ebooks = raw.get("ebooks") or {}
    if ebooks:
        from .ebooks import check_config as _check_ebooks
        _check_ebooks(ebooks, ConfigError)

    return Config(url=url, token=token, settings=settings, libraries=libraries,
                  config_dir=os.path.dirname(os.path.abspath(path)), ebooks=ebooks)
