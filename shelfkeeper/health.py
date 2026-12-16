"""The Overview page: one status per function (green / red / off) with its latest errors.

Errors are caught from the log as they happen and kept in state/errors.json for 7 days, so they survive a
restart. A function is red while it has an error from the last 24 hours that you haven't cleared on its page.
"""
import json
import logging
import os
import threading
import time

ERROR_DAYS = 7
RED_HOURS = 24

# function id -> (label, the loggers whose errors count against it)
FUNCTIONS = {
    "intake": ("Downloads (intake)", ("shelfkeeper.intake", "shelfkeeper.convert")),
    "metadata": ("Metadata", ("shelfkeeper.metadata", "shelfkeeper.enrich", "shelfkeeper.lengths")),
    "folders": ("Folders", ("shelfkeeper.folders", "shelfkeeper.conflicts")),
    "files": ("Files", ("shelfkeeper.files",)),
    "collections": ("Collections", ("shelfkeeper.collections",)),
    "covers": ("Covers", ("shelfkeeper.artwork",)),
    "missing": ("Suggestions", ("shelfkeeper.series",)),
    "wanted": ("Wanted", ("shelfkeeper.wanted", "shelfkeeper.watch")),
    "import": ("Bulk import", ("shelfkeeper.bulk",)),
    "ebooks": ("Ebooks", ("shelfkeeper.ebooks",)),
    "notifications": ("Notifications", ("shelfkeeper.notify",)),
    "runs": ("Runs", ("shelfkeeper", "shelfkeeper.api", "shelfkeeper.web")),
}


def function_of(logger_name):
    for fid, (_, names) in FUNCTIONS.items():
        if logger_name in names:
            return fid
    return "runs"


class ErrorLog(logging.Handler):
    """Errors per function, in state/errors.json."""

    def __init__(self, state_dir):
        super().__init__(level=logging.ERROR)
        self.path = os.path.join(state_dir, "errors.json")
        self._lock = threading.Lock()
        self.data = {"errors": [], "cleared": {}}
        try:
            with open(self.path, encoding="utf-8") as f:
                self.data.update(json.load(f))
        except (OSError, ValueError):
            pass

    def emit(self, record):
        try:
            msg = record.getMessage()
        except Exception:  # noqa: BLE001
            msg = str(record.msg)
        with self._lock:
            now = time.time()
            errs = [e for e in self.data["errors"] if now - e["at"] < ERROR_DAYS * 86400][-499:]
            errs.append({"at": now, "fn": function_of(record.name), "msg": msg[:400]})
            self.data["errors"] = errs
            self._save()

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def recent(self, fid, hours=RED_HOURS):
        """This function's errors from the last `hours` that weren't cleared, newest first."""
        now = time.time()
        since = max(now - hours * 3600, self.data["cleared"].get(fid, 0))
        with self._lock:
            return [e for e in reversed(self.data["errors"]) if e["fn"] == fid and e["at"] > since]

    def clear(self, fid):
        with self._lock:
            self.data["cleared"][fid] = time.time()
            self._save()


_installed = {}


def install(state_dir):
    """One ErrorLog per state folder, on the shelfkeeper logger (so it sees every module's errors)."""
    if state_dir not in _installed:
        h = ErrorLog(state_dir)
        logging.getLogger("shelfkeeper").addHandler(h)
        _installed[state_dir] = h
    return _installed[state_dir]
