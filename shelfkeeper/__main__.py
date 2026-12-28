"""shelfkeeper - Kometa-style collections, artwork, metadata and folders for Audiobookshelf."""
import argparse
import logging
import os
import shutil
import sys
import threading
from logging.handlers import RotatingFileHandler

from . import __version__
from .runner import LOG_BUFFER, Runner, STEPS, safe_run

log = logging.getLogger("shelfkeeper")
EXAMPLE_CONFIG = "/app/config.example.yml"


def setup_logging(config_dir, debug):
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if debug else logging.INFO)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    root.addHandler(sh)
    log_dir = os.path.join(config_dir, "logs")
    os.makedirs(log_dir, exist_ok=True)
    fh = RotatingFileHandler(os.path.join(log_dir, "shelfkeeper.log"), maxBytes=5_000_000, backupCount=3)
    fh.setFormatter(fmt)
    root.addHandler(fh)
    LOG_BUFFER.setFormatter(fmt)
    root.addHandler(LOG_BUFFER)
    for noisy in ("urllib3", "PIL", "waitress"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def main():
    p = argparse.ArgumentParser(prog="shelfkeeper", description=__doc__)
    p.add_argument("--config", default=os.environ.get("SHELFKEEPER_CONFIG", "/config/config.yml"))
    p.add_argument("--web", action="store_true", help="start the web UI together with the scheduler")
    p.add_argument("--run", action="store_true", help="run once now and exit")
    p.add_argument("--dry-run", action="store_true", default=None,
                   help="log what would change, change nothing")
    p.add_argument("--library", action="append", help="only this library (repeatable)")
    p.add_argument("--only", action="append", choices=list(STEPS),
                   help="run only this step (repeatable)")
    p.add_argument("--folder", action="append", dest="folders", metavar="PATH",
                   help="folder correction for the books in this folder (relative to the library folder, or a "
                        "full path); repeatable; implies --only folders")
    p.add_argument("--book", action="append", dest="books", metavar="PATH",
                   help="match and clean up the metadata of the book(s) in this folder (relative to the library "
                        "folder, or a full path); repeatable; implies --only metadata")
    p.add_argument("--collections-only", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--covers-only", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--reset-covers", action="store_true",
                   help="restore every original cover shelfkeeper changed, then exit")
    p.add_argument("--undo-moves", action="store_true",
                   help="move back every folder from the last run that moved folders, then exit")
    p.add_argument("--conflicts", action="store_true",
                   help="list the books waiting in the review folder because their folder was taken, comparing "
                        "the two copies (length, bitrate, format), then exit")
    p.add_argument("--resolve-conflict", metavar="PATH",
                   help="resolve one conflict (its review-folder path, target path or item id) with --keep")
    p.add_argument("--keep", choices=["new", "old"],
                   help="with --resolve-conflict: new = the review copy replaces the library copy; "
                        "old = keep the library copy and remove the review copy (files too)")
    p.add_argument("--check-imports", type=float, metavar="DAYS",
                   help="show which Audible edition and chapter names fit the books imported in the last DAYS days, then "
                        "exit; changes nothing unless --apply is given")
    p.add_argument("--apply", action="store_true", help="with --check-imports: set the ASINs and chapter names")
    p.add_argument("--title", action="append", help="with --check-imports: only books whose folder contains this (repeatable)")
    p.add_argument("--debug", action="store_true")
    args = p.parse_args()

    config_dir = os.path.dirname(os.path.abspath(args.config))
    os.makedirs(config_dir, exist_ok=True)
    setup_logging(config_dir, args.debug)
    from . import verbose
    verbose.start(config_dir, forced=args.debug)
    log.info("shelfkeeper %s", __version__)

    first_start = False
    if not os.path.exists(args.config) and os.path.exists(EXAMPLE_CONFIG):
        shutil.copy(EXAMPLE_CONFIG, args.config)
        first_start = True
        log.info("no config found - wrote the example to %s (dry_run is on)", args.config)

    if args.conflicts or args.resolve_conflict:
        from .conflicts import ConflictError, cli
        from .api import ABSError
        from .items import ConfigError
        try:
            cli(args.config, args.dry_run, args.resolve_conflict, args.keep)
        except (ConflictError, ABSError, ConfigError) as e:
            log.error("%s", e)
            sys.exit(2)
        sys.exit(0)

    if args.check_imports:
        from .api import ABS
        from .config import load
        from .finish import recheck
        from .state import State
        cfg = load(args.config)
        recheck(ABS(cfg.url, cfg.token, timeout=60, dry_run=not args.apply), cfg, State(os.path.join(config_dir, "state")),
                args.check_imports, args.apply, args.title or ())
        sys.exit(0)

    if args.run or args.reset_covers or args.undo_moves:
        sys.exit(0 if safe_run(args) != "config error" else 2)

    runner = Runner(args.config, first_start=first_start)
    threading.Thread(target=runner.intake_forever, daemon=True, name="intake").start()
    if not args.web:
        runner.schedule_forever()
        return

    from waitress import serve
    from .webui import create_app

    threading.Thread(target=runner.schedule_forever, daemon=True, name="scheduler").start()
    from . import backups
    threading.Thread(target=backups.forever, args=(config_dir, os.path.abspath(args.config)), daemon=True, name="backups").start()
    port = int(os.environ.get("WEBUI_PORT", "8585"))
    from .auth import Auth
    a = Auth(os.path.join(config_dir, "state"))
    if a.method == "none":
        log.warning("web UI login is off (Settings > General > Security): anyone who can reach it can use it")
    elif a.needs_setup():
        log.warning("web UI: no login account yet - open the web UI to create one")
    log.info("web UI on http://0.0.0.0:%d", port)
    serve(create_app(runner, args.config), host="0.0.0.0", port=port, threads=8)


if __name__ == "__main__":
    main()
