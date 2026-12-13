"""Notifications: Discord, ntfy, Pushover, Apprise and plain webhooks.

Each target in settings.notifications picks the events it wants:
  import  a download was put in the library
  review  a download is waiting for review on the Dashboard
  error   a run logged errors (or a download failed to import)
  run     a run finished (a short summary; off unless asked for)
  missing a book you don't have yet appeared in one of your series (libraries.<name>.missing)
"""
import logging
import re

import requests

log = logging.getLogger("shelfkeeper.notify")

EVENTS = ("import", "review", "error", "run", "missing")
DEFAULT_EVENTS = ("import", "review", "error", "missing")
RETIRED_EVENTS = {"grab"}          # Prowlarr grabs (removed in 1.7.0): accepted in old configs, never sent
TITLES = {"import": "Imported", "review": "Needs review", "error": "Errors", "run": "Run finished",
          "missing": "New in your series"}

TYPES = {
    "discord": ({"webhook"}, {"username"}),
    "ntfy": ({"topic"}, {"url", "token", "username", "password", "priority", "tags"}),
    "pushover": ({"app_token", "user_key"}, {"priority", "device", "sound"}),
    "apprise": ({"url"}, {"key", "urls", "tag", "token"}),
    "webhook": ({"url"}, {"headers"}),
}
COMMON = {"type", "events", "name"}
TIMEOUT = 20


def check_config(targets, where, error):
    """Validate settings.notifications. Raises `error` (ConfigError) on a problem."""
    if targets in (None, []):
        return
    if not isinstance(targets, list):
        raise error(f"{where}: expected a list of targets")
    for i, t in enumerate(targets):
        w = f"{where}[{i}]"
        if not isinstance(t, dict):
            raise error(f"{w}: expected a mapping")
        kind = t.get("type")
        if kind not in TYPES:
            raise error(f"{w}: type must be one of {sorted(TYPES)}")
        need, opt = TYPES[kind]
        extra = set(t) - need - opt - COMMON
        if extra:
            raise error(f"{w}: unknown key(s) {sorted(extra)}; allowed: {sorted(need | opt | COMMON)}")
        missing = [k for k in sorted(need) if not t.get(k)]
        if missing:
            raise error(f"{w}: {kind} needs {', '.join(missing)}")
        ev = t.get("events", list(DEFAULT_EVENTS))
        if isinstance(ev, str):
            ev = [ev]
        bad = set(ev) - set(EVENTS) - RETIRED_EVENTS
        if bad:
            raise error(f"{w}.events: unknown {sorted(bad)}; allowed: {list(EVENTS)}")
        if kind == "apprise" and not (t.get("key") or t.get("urls")):
            raise error(f"{w}: apprise needs key (a saved Apprise config) or urls")
        if kind == "webhook" and t.get("headers") is not None and not isinstance(t["headers"], dict):
            raise error(f"{w}.headers: expected 'Header: value' pairs")


def _plain(text):
    """Markdown-ish lines -> plain text (for services that don't render Markdown)."""
    return re.sub(r"\*\*(.+?)\*\*", r"\1", text).replace("`", "")


def _html(text):
    t = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    return re.sub(r"`(.+?)`", r"<i>\1</i>", t)


def _label(t):
    return t.get("name") or t["type"]


class Notifier:
    def __init__(self, targets=None, dry=False):
        self.targets = []
        for t in targets or []:
            ev = t.get("events", list(DEFAULT_EVENTS))
            self.targets.append({**t, "events": {ev} if isinstance(ev, str) else set(ev)})
        self.dry = dry

    def with_discord(self, webhook):
        """A copy that also posts to an intake.discord_webhook (the older, intake-only setting)."""
        n = Notifier(dry=self.dry)
        n.targets = list(self.targets)
        if webhook and not any(t["type"] == "discord" and t.get("webhook") == webhook for t in n.targets):
            n.targets.append({"type": "discord", "webhook": webhook, "events": {"import", "review"},
                              "name": "intake discord_webhook"})
        return n

    def wants(self, event):
        return any(event in t["events"] for t in self.targets)

    def send(self, event, lines, title=None):
        """Send lines (Markdown: **bold**, `code`) to every target that wants this event.
        Never raises; returns how many targets accepted it."""
        if not lines or self.dry:
            return 0
        title = title or f"shelfkeeper: {TITLES.get(event, event)}"
        sent = 0
        for t in self.targets:
            if event not in t["events"]:
                continue
            try:
                getattr(self, "_" + t["type"])(t, event, title, list(lines))
                sent += 1
            except requests.RequestException as e:
                # the exception text holds the URL, which usually holds a token: log only its kind
                log.warning("notification to %s failed: %s", _label(t), type(e).__name__)
            except ValueError as e:
                log.warning("notification to %s failed: %s", _label(t), e)
        return sent

    # ------------------------------------------------------------ services --
    @staticmethod
    def _check(r):
        if r.status_code >= 400:
            raise ValueError(f"HTTP {r.status_code}")

    def _discord(self, t, event, title, lines):
        # Discord allows 2000 characters a message: split on line boundaries
        chunk, chunks = [], []
        for line in [f"**{title}**"] + lines:
            line = line[:1900]
            if chunk and len("\n".join(chunk + [line])) > 1900:
                chunks.append(chunk)
                chunk = []
            chunk.append(line)
        chunks.append(chunk)
        for c in chunks:
            self._check(requests.post(t["webhook"], json={"username": t.get("username", "shelfkeeper"),
                                                          "content": "\n".join(c)}, timeout=TIMEOUT))

    def _ntfy(self, t, event, title, lines):
        body = {"topic": t["topic"], "title": title, "message": "\n".join(lines)[:4000], "markdown": True}
        if t.get("priority") is not None:
            body["priority"] = int(t["priority"])
        elif event == "error":
            body["priority"] = 4
        tags = t.get("tags") or {"import": ["books"], "review": ["mag"], "error": ["warning"], "run": [],
                               "missing": ["new"]}.get(event, [])
        if tags:
            body["tags"] = tags if isinstance(tags, list) else [tags]
        headers = {}
        auth = None
        if t.get("token"):
            headers["Authorization"] = f"Bearer {t['token']}"
        elif t.get("username"):
            auth = (t["username"], t.get("password", ""))
        url = (t.get("url") or "https://ntfy.sh").rstrip("/")
        self._check(requests.post(url, json=body, headers=headers, auth=auth, timeout=TIMEOUT))

    def _pushover(self, t, event, title, lines):
        data = {"token": t["app_token"], "user": t["user_key"], "title": title[:250],
                "message": _html("\n".join(lines))[:1024], "html": 1,
                "priority": int(t.get("priority", 1 if event == "error" else 0))}
        for k in ("device", "sound"):
            if t.get(k):
                data[k] = t[k]
        self._check(requests.post("https://api.pushover.net/1/messages.json", data=data, timeout=TIMEOUT))

    def _apprise(self, t, event, title, lines):
        """An Apprise API server (https://github.com/caronc/apprise-api)."""
        base = t["url"].rstrip("/")
        body = {"title": title, "body": "\n".join(lines), "format": "markdown",
                "type": "failure" if event == "error" else "info"}
        if t.get("key"):
            url = f"{base}/notify/{t['key']}"
            if t.get("tag"):
                body["tag"] = t["tag"]
        else:
            url = f"{base}/notify/"
            body["urls"] = t["urls"] if isinstance(t["urls"], str) else ", ".join(t["urls"])
        headers = {"Authorization": f"Bearer {t['token']}"} if t.get("token") else {}
        self._check(requests.post(url, json=body, headers=headers, timeout=TIMEOUT))

    def _webhook(self, t, event, title, lines):
        body = {"event": event, "title": title, "lines": [_plain(x) for x in lines],
                "text": _plain("\n".join(lines))}
        self._check(requests.post(t["url"], json=body, headers=t.get("headers") or {}, timeout=TIMEOUT))


class ErrorCollector(logging.Handler):
    """Collects the ERROR lines logged during one run, for the 'error' notification."""

    def __init__(self):
        super().__init__(logging.ERROR)
        self.lines = []

    def emit(self, record):
        if record.name.startswith("shelfkeeper.notify"):
            return
        try:
            self.lines.append(record.getMessage())
        except Exception:  # noqa: BLE001
            pass
