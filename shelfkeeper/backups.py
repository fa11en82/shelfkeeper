"""Backups of config.yml (Settings -> Backups): made by hand or on a schedule, kept in config/backups/,
downloaded and restored from the web UI. Each save from the web UI also keeps the previous config in
config.yml.bak, as before.

Schedule (config/state/backups.json): off, daily, weekly (a weekday) or monthly (a day of the month), at a
time of day, keeping the newest `keep` backups. A scheduled backup is skipped when config.yml hasn't changed
since the newest one.
"""
import datetime as dt
import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time

log = logging.getLogger("shelfkeeper.web")

NAME_RE = re.compile(r"^config-\d{8}-\d{6}(-[a-z]+)?\.yml$")
SCHEDULES = ("off", "daily", "weekly", "monthly")
DEFAULTS = {"schedule": "off", "time": "03:00", "weekday": 0, "day": 1, "keep": 14, "last": 0}
_lock = threading.Lock()


def folder(config_dir):
    return os.path.join(config_dir, "backups")


def _settings_path(config_dir):
    return os.path.join(config_dir, "state", "backups.json")


def settings(config_dir):
    try:
        with open(_settings_path(config_dir), encoding="utf-8") as f:
            return {**DEFAULTS, **json.load(f)}
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save_settings(config_dir, new):
    s = settings(config_dir)
    sched = str(new.get("schedule", s["schedule"]))
    if sched not in SCHEDULES:
        raise ValueError(f"schedule must be one of {', '.join(SCHEDULES)}")
    t = str(new.get("time", s["time"])).strip()
    if not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", t):
        raise ValueError("time must be HH:MM, like 03:00")
    wd, day, keep = int(new.get("weekday", s["weekday"])), int(new.get("day", s["day"])), int(new.get("keep", s["keep"]))
    if not 0 <= wd <= 6:
        raise ValueError("weekday must be 0 (Monday) to 6 (Sunday)")
    if not 1 <= day <= 28:
        raise ValueError("day of the month must be 1 to 28")
    if not 1 <= keep <= 365:
        raise ValueError("keep must be 1 to 365")
    if (sched, t.zfill(5), wd, day) != (s["schedule"], s["time"], s["weekday"], s["day"]):
        s["last"] = time.time()                              # the first backup is at the next scheduled time
    s.update(schedule=sched, time=t.zfill(5), weekday=wd, day=day, keep=keep)
    _write_settings(config_dir, s)
    return s


def _write_settings(config_dir, s):
    p = _settings_path(config_dir)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(s, f, indent=1)
    os.replace(p + ".tmp", p)


def _hash(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def listing(config_dir):
    """Newest first: [{name, size, at, kind}]; kind is manual, scheduled, before-restore or upload."""
    d = folder(config_dir)
    out = []
    if os.path.isdir(d):
        for n in os.listdir(d):
            if NAME_RE.match(n):
                st = os.stat(os.path.join(d, n))
                kind = (n[:-4].split("-")[3] if n.count("-") >= 3 else "manual")
                out.append({"name": n, "size": st.st_size, "at": st.st_mtime, "kind": kind})
    return sorted(out, key=lambda b: b["name"], reverse=True)


def make(config_dir, config_path, kind="manual", only_if_changed=False):
    """Copy config.yml into the backups folder. -> the backup's name, or None when skipped (unchanged)."""
    with _lock:
        if not os.path.exists(config_path):
            raise ValueError("there's no config.yml to back up")
        d = folder(config_dir)
        os.makedirs(d, exist_ok=True)
        have = listing(config_dir)
        if only_if_changed and have and _hash(os.path.join(d, have[0]["name"])) == _hash(config_path):
            return None
        name = f"config-{time.strftime('%Y%m%d-%H%M%S')}" + ("" if kind == "manual" else f"-{kind}") + ".yml"
        shutil.copy2(config_path, os.path.join(d, name))
        os.utime(os.path.join(d, name))                      # the backup's time, not the config's
        _prune(config_dir)
        log.info("backup: config.yml saved as backups/%s (%s)", name, kind)
        return name


def _prune(config_dir):
    keep = settings(config_dir)["keep"]
    for b in listing(config_dir)[keep:]:
        os.remove(os.path.join(folder(config_dir), b["name"]))


def path_of(config_dir, config_path, name):
    """The file for a download: a backup's name, config.yml.bak or config.yml. None for anything else."""
    if name == "config.yml.bak":
        p = config_path + ".bak"
    elif name == "config.yml":
        p = config_path
    elif NAME_RE.match(name or ""):
        p = os.path.join(folder(config_dir), name)
    else:
        return None
    return p if os.path.isfile(p) else None


def delete(config_dir, name):
    if not NAME_RE.match(name or ""):
        raise ValueError("not a backup")
    p = os.path.join(folder(config_dir), name)
    if os.path.isfile(p):
        os.remove(p)


def last_due(s, now=None):
    """The most recent scheduled moment at or before now (a datetime), or None when off."""
    if s["schedule"] == "off":
        return None
    now = now or dt.datetime.now()
    h, m = (int(x) for x in s["time"].split(":"))
    at = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if s["schedule"] == "daily":
        return at if at <= now else at - dt.timedelta(days=1)
    if s["schedule"] == "weekly":
        at -= dt.timedelta(days=(at.weekday() - s["weekday"]) % 7)
        return at if at <= now else at - dt.timedelta(days=7)
    at = at.replace(day=s["day"])
    if at > now:
        prev = (at.replace(day=1) - dt.timedelta(days=1))
        at = prev.replace(day=s["day"], hour=h, minute=m)
    return at


def next_due(s, now=None):
    if s["schedule"] == "off":
        return None
    now = now or dt.datetime.now()
    if s["schedule"] != "monthly":
        return last_due(s, now + dt.timedelta(days=1 if s["schedule"] == "daily" else 7))
    last = last_due(s, now)
    y, m = (last.year + 1, 1) if last.month == 12 else (last.year, last.month + 1)
    return last.replace(year=y, month=m)


def tick(config_dir, config_path, now=None):
    """Make a scheduled backup when one is due. Returns the name made, or None."""
    s = settings(config_dir)
    due = last_due(s, now)
    if not due or s.get("last", 0) >= due.timestamp():
        return None
    try:
        name = make(config_dir, config_path, "scheduled", only_if_changed=True)
    except (OSError, ValueError) as e:
        log.error("backup: the scheduled backup of config.yml failed: %s", e)
        return None
    s["last"] = time.time()
    _write_settings(config_dir, s)
    if name is None:
        log.info("backup: config.yml unchanged since the newest backup; scheduled backup skipped")
    return name


def forever(config_dir, config_path):
    while True:
        try:
            tick(config_dir, config_path)
        except Exception as e:                                # never let the thread die
            log.error("backup: %s", e)
        time.sleep(60)
