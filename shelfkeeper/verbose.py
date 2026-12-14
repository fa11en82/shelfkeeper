"""Verbose (debug) logging, switched on from the Log page: kept in config/state/logging.json, so it lasts
over a restart, and turned off by itself after VERBOSE_HOURS so a forgotten switch doesn't fill the log."""
import json
import logging
import os
import threading
import time

VERBOSE_HOURS = 24
_timer = None
_lock = threading.Lock()
_forced = False                     # --debug on the command line: always verbose


def _path(config_dir):
    return os.path.join(config_dir, "state", "logging.json")


def status(config_dir):
    try:
        with open(_path(config_dir), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    until = float(d.get("until") or 0)
    on = bool(d.get("verbose")) and until > time.time()
    return {"verbose": on or _forced, "until": until if on else None, "forced": _forced, "hours": VERBOSE_HOURS}


def _level(on):
    logging.getLogger().setLevel(logging.DEBUG if on or _forced else logging.INFO)


def set_verbose(config_dir, on):
    """Switch verbose logging on (for VERBOSE_HOURS) or off. Returns status()."""
    global _timer
    with _lock:
        until = time.time() + VERBOSE_HOURS * 3600 if on else 0
        os.makedirs(os.path.dirname(_path(config_dir)), exist_ok=True)
        tmp = _path(config_dir) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"verbose": bool(on), "until": until}, f)
        os.replace(tmp, _path(config_dir))
        _level(on)
        if _timer:
            _timer.cancel()
            _timer = None
        if on:
            _timer = threading.Timer(until - time.time(), lambda: set_verbose(config_dir, False))
            _timer.daemon = True
            _timer.start()
    logging.getLogger("shelfkeeper").info("verbose logging %s", f"on for {VERBOSE_HOURS} hours" if on else "off")
    return status(config_dir)


def start(config_dir, forced=False):
    """At startup: pick up a switch that was on before the restart."""
    global _forced, _timer
    _forced = forced
    st = status(config_dir)
    _level(st["verbose"])
    if st["until"] and not forced:
        _timer = threading.Timer(st["until"] - time.time(), lambda: set_verbose(config_dir, False))
        _timer.daemon = True
        _timer.start()
