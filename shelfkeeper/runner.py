"""One run of every step, plus a scheduler and a lock so only one run happens at a time."""
import datetime as dt
import json
import logging
import sqlite3
import os
import threading
import time
import types
from collections import deque

from .api import ABS, ABSError
from .artwork import AssetIndex, process_covers, reset_covers
from .collections import sync_collections
from .config import load
from .files import run_embed, run_merge
from .folders import PathMap, run_folders, undo_moves
from .intake import IntakeError, run_intake
from .items import Book, ConfigError, mark_finished
from .folders import pick_targets
from .authors import AuthorRules
from .enrich import run_enrich
from .metadata import run_matching, run_cleanup
from .notify import ErrorCollector, Notifier
from .series import run_missing
from .wanted import run_search
from .state import State

log = logging.getLogger("shelfkeeper")

STEPS = ("intake", "metadata", "folders", "files", "collections", "covers", "missing", "search", "ebooks")


def main_steps(settings):
    """The steps of the main run: all but those with their own times or 'manual' in step_schedules."""
    own = settings.get("step_schedules") or {}
    return [st for st in STEPS if own.get(st, "run") == "run"]


# ------------------------------------------------------------ log buffer --
class LogBuffer(logging.Handler):
    """Keeps recent log lines in memory for the web UI."""

    def __init__(self, size=5000):
        super().__init__()
        self.lines = deque(maxlen=size)
        self.seq = 0
        self._lock = threading.Lock()

    def emit(self, record):
        try:
            msg = self.format(record)
        except Exception:  # noqa: BLE001
            return
        with self._lock:
            self.seq += 1
            self.lines.append((self.seq, record.levelname, msg))

    def since(self, after):
        with self._lock:
            return [{"seq": s, "level": lv, "text": m} for s, lv, m in self.lines if s > after], self.seq


LOG_BUFFER = LogBuffer()


def make_args(config, **kw):
    d = dict(config=config, run=True, dry_run=None, library=None, only=None,
             collections_only=False, covers_only=False, reset_covers=False,
             undo_moves=False, debug=False, folders=None, books=None)
    d.update(kw)
    return types.SimpleNamespace(**d)


# -------------------------------------------------------------- one run --
def run_once(args, info=None):
    """One run. `info` (a dict) gets the run's notifier and whether it was the quiet intake check."""
    info = {} if info is None else info
    cfg = load(args.config)
    settings = cfg.settings
    if args.dry_run is not None:
        settings["dry_run"] = bool(args.dry_run)
    dry = settings["dry_run"]
    started = time.time()
    quiet = set(args.only or []) == {"intake"}      # the frequent download check logs only what it does
    notifier = Notifier(settings.get("notifications"), dry)
    info.update(notifier=notifier, quiet=quiet, dry=dry)
    (log.debug if quiet else log.info)("=== run started%s ===", " (DRY RUN - nothing will be changed)" if dry else "")

    api = ABS(cfg.url, cfg.token, timeout=settings["request_timeout"], dry_run=dry)
    state = State(os.path.join(cfg.config_dir, "state"))

    if args.reset_covers:
        reset_covers(api, state, dry)
        if not dry:
            state.save()
        return

    only = set(args.only or [])
    if args.collections_only:
        only.add("collections")
    if args.covers_only:
        only.add("covers")
    targets = getattr(args, "folders", None) or None
    book_targets = getattr(args, "books", None) or None
    if (targets or book_targets) and not only:
        # pointing at folders means: fix those folders; pointing at books: update their metadata
        only = ({"folders"} if targets else set()) | ({"metadata"} if book_targets else set())
    if not only:        # a plain run is the main run: steps on their own times or on command only are left out
        only = set(main_steps(settings))
    manual = [st for st, v in (settings.get("step_schedules") or {}).items() if v == "manual" and st not in only]

    def want(step):
        return not only or step in only

    # ebooks (Calibre library run by Calibre-Web Automated): hand finished downloads to CWA, then the library checks
    ec = cfg.ebooks
    if ec and not args.library and not args.undo_moves:
        from . import ebooks
        if want("intake") and ec.get("intake"):
            try:
                ebooks.run_intake(ec, state, dry, notifier)
            except (IntakeError, OSError, sqlite3.Error) as e:
                ebooks.log.error("ebooks intake: %s", e)
        if not quiet and want("ebooks") and ec.get("checks", True) is not False:
            try:
                ebooks.run_checks(ec, state)
            except (IntakeError, OSError, sqlite3.Error) as e:
                ebooks.log.error("ebooks checks: %s", e)
        if not dry:
            state.save()
    if only and only <= {"ebooks"}:                # an ebooks-only run doesn't touch Audiobookshelf
        log.info("=== run finished in %.1fs ===", time.time() - started)
        return

    libs = {lib["name"]: lib for lib in api.libraries()}

    # scan watch: files ABS's scanner couldn't read (its log), every run, the download check too
    if settings.get("scan_watch", True) and not args.undo_moves:
        from .scanwatch import run_scan_watch
        run_scan_watch(api, libs, state, dry, notifier,
                       {n: PathMap((l.folders or {}).get("path_map")) for n, l in cfg.libraries.items()})
        if not dry:
            state.save()

    if args.undo_moves:
        if undo_moves(state, dry) and not dry:
            for name in cfg.libraries:
                if name in libs:
                    api.scan_library(libs[name]["id"], name)
        return


    from .finish import finish_imports, unfinished
    assets_root = settings["asset_directory"]
    for name, lib_cfg in cfg.libraries.items():
        if args.library and name not in args.library:
            continue
        library = libs.get(name)
        if library is None:
            log.error("library '%s' not found in Audiobookshelf (have: %s)", name, ", ".join(libs))
            continue
        if library.get("mediaType", "book") != "book":
            log.warning("library '%s' is not a book library, skipped", name)
            continue
        try:
            # 0. intake: copy finished downloads into the library
            if want("intake") and lib_cfg.intake:
                pm = PathMap(lib_cfg.folders.get("path_map") if lib_cfg.folders else None)
                lib_folders = [pm.local(f["fullPath"].rstrip("/"))
                               for f in api.get_library(library["id"]).get("folders", [])]
                try:
                    if run_intake(api, library, lib_folders, lib_cfg.intake, state, dry, notifier, lib_cfg.authors) and not dry and not quiet:
                        log.info("waiting 60s for the library scan")
                        time.sleep(60)
                except IntakeError as e:
                    log.error("[%s] intake: %s", name, e)
            if want("intake") and (lib_cfg.intake or unfinished(state, name)):    # bulk imports need no intake section
                finish_imports(api, cfg, library, lib_cfg.intake or {}, state, dry)     # ASIN, chapter names, custom cover
            if quiet:
                continue

            def load_books():
                bs = [Book.from_api(i) for i in api.items(library["id"])]
                return mark_finished(api, [b for b in bs if not b.missing])

            books = load_books()
            log.info("[%s] %d books", name, len(books))

            # 1. metadata: match against providers, then rule-based cleanup
            if "metadata" in manual and (lib_cfg.metadata or lib_cfg.authors):
                log.info("[%s] metadata: updated only on command (Dashboard > Fix metadata, or --book PATH)", name)
            rules = AuthorRules(lib_cfg.authors, books) if lib_cfg.authors else None
            if want("metadata") and (lib_cfg.metadata or lib_cfg.authors):
                mbooks, chosen = books, False
                if book_targets:
                    pm = PathMap(lib_cfg.folders.get("path_map") if lib_cfg.folders else None)
                    mbooks, chosen = pick_targets(books, book_targets, pm, name, "metadata"), True
                    log.info("[%s] metadata: %d book(s) in the %d path(s) given", name, len(mbooks), len(book_targets))
                elif lib_cfg.metadata.get("scope", "selected") == "selected":
                    log.info("[%s] metadata: nothing to do - point it at the books to update (Dashboard > "
                             "Fix metadata, or --book PATH)", name)
                    mbooks = []
                if mbooks:
                    changed = run_matching(api, mbooks, lib_cfg.metadata.get("match"), state, dry, chosen, name)
                    if changed:
                        books = load_books()
                        ids = {b.id for b in mbooks}
                        mbooks = [b for b in books if b.id in ids]
                    if run_enrich(api, mbooks, lib_cfg.metadata.get("enrich"), state, dry, chosen) and not dry:
                        books = load_books()
                        ids = {b.id for b in mbooks}
                        mbooks = [b for b in books if b.id in ids]
                    if not dry:
                        state.save()
                    if run_cleanup(api, mbooks, lib_cfg.metadata.get("cleanup"), dry, rules) and not dry:
                        books = load_books()
                        if rules:
                            rules = AuthorRules(lib_cfg.authors, books)

            # 2. folders: rename into the template layout, then let ABS rescan
            if "folders" in manual and lib_cfg.folders and lib_cfg.folders.get("enabled", True):
                log.info("[%s] folders: renamed only on command (Dashboard > Fix folders, or --folder PATH)", name)
            if want("folders") and lib_cfg.folders:
                if run_folders(api, library, books, lib_cfg.folders, state, dry, targets, rules) and not dry:
                    books = load_books()     # run_folders waited for the scan and checked the moves

            # 3. files: merge multi-file books into one m4b, then write the metadata into the files' tags
            if want("files") and lib_cfg.files:
                if run_merge(api, library, books, lib_cfg.files.get("merge_m4b"), state, dry,
                             PathMap((lib_cfg.folders or {}).get("path_map"))) and not dry:
                    books = load_books()
                run_embed(api, library, books, lib_cfg.files.get("embed_metadata"), state, dry,
                          PathMap((lib_cfg.folders or {}).get("path_map")))

            # 4. collections
            if want("collections"):
                rule_names = sync_collections(api, library, books, lib_cfg, state, settings)
                from .lists import sync_lists
                sync_lists(api, library, books, state, rule_names, dry)      # your collections (web UI)

            # 5. artwork
            if want("covers"):
                assets = None
                if lib_cfg.assets:
                    lib_assets = os.path.join(assets_root, name)
                    assets = AssetIndex(lib_assets if os.path.isdir(lib_assets) else assets_root)
                if lib_cfg.overlays or (assets and assets.map) or state.covers:
                    process_covers(api, library, books, lib_cfg, state, settings, cfg.config_dir, assets)

            # 6. missing: books of your series you don't have yet (Audible catalog), and the
            #    Suggestions page (suggest.py), rebuilt at most once a day
            if want("missing") and lib_cfg.missing:
                run_missing(api, library, books, lib_cfg.missing, state, dry, notifier)
            if want("missing"):
                _suggestions(state, name, books, lib_cfg)

            # 7. search: keep the wanted list up to date (watched series and authors, missing books,
            #    what's arrived). Nothing is searched for or downloaded (Prowlarr removed in 1.7.0).
            if want("search") and (state.data.get("wanted", {}).get(name) or lib_cfg.search.get("want_missing")
                                   or lib_cfg.watch or (state.data.get("follow") or {}).get(name)):
                run_search(cfg, library, books, state, dry, notifier)
        except ABSError as e:
            log.error("[%s] %s", name, e)
        finally:
            if not dry:
                state.save()
    (log.debug if quiet else log.info)("=== run finished in %.1fs ===", time.time() - started)


def _suggestions(state, name, books, lib_cfg):
    """Rebuild a library's suggestions when they're a day old. They only read Audible's catalog, so they're
    kept in dry run too (in a fresh copy of state.json, so nothing else of a dry run is saved)."""
    import requests
    from . import booksearch, suggest
    if not suggest.stale(state, name):
        return
    try:
        fresh = State(os.path.dirname(state.path))
        region, lang = booksearch.library_settings(lib_cfg)
        suggest.build(fresh, name, books, region, lang)
        fresh.save()
        state.data["suggestions"] = fresh.data["suggestions"]
        if fresh.data.get("universes"):
            state.data["universes"] = fresh.data["universes"]
    except requests.RequestException as e:
        log.warning("[%s] suggestions: Audible's catalog didn't answer (%s); trying again next run", name, e)


_last_notifier = None    # from the last config that loaded: still tells you when the config breaks


def safe_run(args, label="run"):
    """Run and never raise. Returns 'ok', 'config error' or 'error'.
    Sends the 'error' notification if anything was logged as an error, and the 'run' summary."""
    global _last_notifier
    info = {}
    errors = ErrorCollector()
    logging.getLogger().addHandler(errors)
    started = time.time()
    result = "error"
    try:
        run_once(args, info)
        result = "ok"
    except ConfigError as e:
        log.error("config error: %s", e)
        result = "config error"
    except ABSError as e:
        log.error("Audiobookshelf error: %s", e)
    except Exception:  # noqa: BLE001
        log.exception("unexpected error")
    finally:
        logging.getLogger().removeHandler(errors)
    notifier = info.get("notifier")
    if notifier is not None and not notifier.dry:
        _last_notifier = notifier
    notifier = notifier or _last_notifier
    if notifier is None or info.get("dry"):
        return result
    if errors.lines:
        shown = [f"`{x[:300]}`" for x in errors.lines[:10]]
        if len(errors.lines) > 10:
            shown.append(f"... and {len(errors.lines) - 10} more (see the log)")
        notifier.send("error", [f"**{label}** logged {len(errors.lines)} error(s):"] + shown)
    if not info.get("quiet"):
        notifier.send("run", [f"**{label}** finished in {time.time() - started:.0f}s: {result}"
                              + (f", {len(errors.lines)} error(s)" if errors.lines else "")])
    return result


def safe_job(config_path, label, fn):
    """Run fn(cfg, api, state, notifier) like a run: never raises, errors are notified. Returns the result."""
    errors = ErrorCollector()
    logging.getLogger().addHandler(errors)
    result, notifier = "error", None
    try:
        cfg = load(config_path)
        notifier = Notifier(cfg.settings.get("notifications"))
        api = ABS(cfg.url, cfg.token, timeout=cfg.settings["request_timeout"])
        state = State(os.path.join(cfg.config_dir, "state"))
        fn(cfg, api, state, notifier)
        result = "ok"
    except ConfigError as e:
        log.error("config error: %s", e)
        result = "config error"
    except (ABSError, IntakeError) as e:
        log.error("%s: %s", label, e)
    except Exception:  # noqa: BLE001
        log.exception("%s: unexpected error", label)
    finally:
        logging.getLogger().removeHandler(errors)
    if notifier is not None and errors.lines:
        notifier.send("error", [f"**{label}** logged {len(errors.lines)} error(s):"]
                      + [f"`{x[:300]}`" for x in errors.lines[:10]])
    return result


def next_run(times):
    now = dt.datetime.now()
    candidates = []
    for t in times:
        h, m = map(int, str(t).split(":"))
        c = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if c <= now:
            c += dt.timedelta(days=1)
        candidates.append(c)
    return min(candidates)


# ----------------------------------------------------------------- jobs --
def job_list(cfg):
    """The scheduled jobs: the main run, steps with their own schedule, and the download check."""
    own = cfg.settings.get("step_schedules") or {}
    main = main_steps(cfg.settings)
    jobs = [{"id": "run", "label": "Scheduled run", "steps": main, "times": cfg.settings["schedule"]}]
    whole = {"folders": any(l.folders and l.folders.get("scope", "selected") == "library" for l in cfg.libraries.values()),
             "metadata": any(l.metadata and l.metadata.get("scope", "selected") == "library" for l in cfg.libraries.values())}
    for st in STEPS:
        if st in whole and not whole[st] and own.get(st, "run") == "manual":
            continue        # it fixes only what you point it at (the Fix folders / Fix metadata box), not a job
        if own.get(st, "run") == "manual":
            jobs.append({"id": st, "label": f"{st.capitalize()}", "steps": [st], "times": [], "manual": True})
        elif own.get(st, "run") != "run":
            jobs.append({"id": st, "label": f"{st.capitalize()}", "steps": [st], "times": own[st]})
    intake = [int(l.intake.get("interval_minutes", 10)) for l in cfg.libraries.values() if l.intake]
    if (cfg.ebooks or {}).get("intake"):
        intake.append(int(cfg.ebooks["intake"].get("interval_minutes", 10)))
    if intake:
        every = min(intake)
        jobs.append({"id": "intake", "label": "Download check (intake)", "steps": ["intake"], "every": every})
    return jobs


class Runner:
    def __init__(self, config_path, first_start=False):
        self.config_path = config_path
        self.first_start = first_start   # the example config was just written: no start-up run (1.34.1)
        self._lock = threading.Lock()
        self.current = None
        self.last = None
        self.next_run = None
        self.last_intake = None
        self.job_last = {}           # job id -> last run record
        self.job_next = {}           # job id -> next time (epoch)
        self._jobs = None
        self._jobs_file = os.path.join(os.path.dirname(os.path.abspath(config_path)), "state", "jobs.json")
        self.paused = self._load_paused()

    # ------------------------------------------------------------ pausing --
    def _load_paused(self):
        try:
            with open(self._jobs_file, encoding="utf-8") as f:
                return set(json.load(f).get("paused") or [])
        except (OSError, ValueError):
            return set()

    def set_paused(self, job_id, paused):
        (self.paused.add if paused else self.paused.discard)(job_id)
        os.makedirs(os.path.dirname(self._jobs_file), exist_ok=True)
        tmp = self._jobs_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"paused": sorted(self.paused)}, f)
        os.replace(tmp, self._jobs_file)
        log.info("job '%s' %s", job_id, "paused: it won't run on its schedule" if paused else "resumed")

    def jobs(self):
        """The jobs with their state, for the web UI."""
        try:
            self._jobs = job_list(load(self.config_path))
        except ConfigError:
            pass
        out = []
        for j in self._jobs or []:
            out.append({**j, "paused": j["id"] in self.paused, "next": None if j["id"] in self.paused or j.get("manual")
                        else self.job_next.get(j["id"]), "last": self.job_last.get(j["id"]),
                        "running": bool(self.current and self.current.get("job") == j["id"])})
        return out

    @property
    def busy(self):
        return self._lock.locked()

    def start(self, label, job=None, **kw):
        """Start a run in the background. False if one is already running."""
        if not self._lock.acquire(blocking=False):
            return False
        threading.Thread(target=self._go, args=(label, kw, job), daemon=True).start()
        return True

    def start_job(self, label, fn, wait=False):
        """Run fn(cfg, api, state, notifier) in the background under the run lock. False if busy; with wait it then runs
        when the current run is done."""
        got = self._lock.acquire(blocking=False)
        if not got and not wait:
            return False

        def go():
            if not got:
                self._lock.acquire()
            try:
                self.current = {"label": label, "started": time.time()}
                result = safe_job(self.config_path, label, fn)
                self.last = {"label": label, "started": self.current["started"], "finished": time.time(),
                             "result": result}
            finally:
                self.current = None
                self._lock.release()
        threading.Thread(target=go, daemon=True).start()
        return got

    def run_now(self, label, job=None, **kw):
        """Run in this thread, waiting for any run already in progress."""
        self._lock.acquire()
        self._go(label, kw, job)

    def _go(self, label, kw, job=None):
        try:
            self.current = {"label": label, "started": time.time(), "job": job}
            result = safe_run(make_args(self.config_path, **kw), label)
            rec = {"label": label, "started": self.current["started"], "finished": time.time(), "result": result}
            if kw.get("only") == ["intake"]:
                self.last_intake = rec
            else:
                self.last = rec
            if job:
                self.job_last[job] = rec
        finally:
            self.current = None
            self._lock.release()

    def run_job(self, job_id):
        """'Run now' for a job. False if a run is in progress."""
        j = next((x for x in self.jobs() if x["id"] == job_id), None)
        if j is None:
            raise KeyError(job_id)
        only = None if j["steps"] == list(STEPS) else j["steps"]
        return self.start(f"manual: {j['label'].lower()}", job=job_id, only=only)

    def _load_jobs(self):
        try:
            self._jobs = job_list(load(self.config_path))
        except ConfigError as e:
            log.debug("schedule: config error (%s); keeping the last schedule", e)
        return self._jobs or [{"id": "run", "label": "Scheduled run", "steps": list(STEPS), "times": ["03:00"]}]

    def intake_forever(self):
        """Check for finished downloads every intake.interval_minutes (skipped while a run is busy)."""
        last = 0.0
        while True:
            time.sleep(30)
            j = next((x for x in self._load_jobs() if x["id"] == "intake"), None)
            if j is None or "intake" in self.paused:
                self.job_next.pop("intake", None)
                continue
            every = j["every"] * 60
            self.job_next["intake"] = (last or time.time()) + every
            if every <= 0 or time.time() - last < every:
                continue
            if self._lock.acquire(blocking=False):
                last = time.time()
                self._go("intake", {"only": ["intake"]}, "intake")

    def schedule_forever(self):
        try:
            if self.first_start:
                log.info("first start: no run yet. Set up the config (web UI: Settings > Config file, then Validate and "
                         "Save), then click Run on Runs & jobs; scheduled runs start from the next scheduled time")
            elif load(self.config_path).settings["run_on_start"] and "run" not in self.paused:
                main = next(j for j in self._load_jobs() if j["id"] == "run")
                self.run_now("scheduled (start)", job="run",
                             only=None if main["steps"] == list(STEPS) else main["steps"])
        except ConfigError as e:
            log.error("config error: %s", e)
        logged = None
        while True:
            timed = [j for j in self._load_jobs() if j.get("times")]   # re-read every loop: edits apply
            for j in timed:
                self.job_next[j["id"]] = next_run(j["times"]).timestamp()
            for gone in set(self.job_next) - {j["id"] for j in timed} - {"intake"}:
                self.job_next.pop(gone, None)
            due = [j for j in timed if j["id"] not in self.paused]
            self.next_run = self.job_next.get("run") if "run" not in self.paused else None
            if not due:
                time.sleep(30)
                continue
            j = min(due, key=lambda x: self.job_next[x["id"]])
            nxt = dt.datetime.fromtimestamp(self.job_next[j["id"]])
            if (j["id"], nxt) != logged:
                log.info("next scheduled: %s at %s", j["label"].lower(), nxt.strftime("%Y-%m-%d %H:%M"))
                logged = (j["id"], nxt)
            remaining = (nxt - dt.datetime.now()).total_seconds()
            if remaining > 30:
                time.sleep(30)
                continue
            time.sleep(max(0.0, remaining))
            self.run_now("scheduled" if j["id"] == "run" else f"scheduled: {j['id']}", job=j["id"],
                         only=None if j["steps"] == list(STEPS) else j["steps"])
