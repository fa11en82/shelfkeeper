"""Notifications: Discord, email, Gotify, LunaSea, ntfy, Pushbullet, Pushover, Slack, Telegram, Apprise
and webhooks (the agents of the *arr / Seerr family, plus Apprise).

Each target in settings.notifications picks the events it wants:
  import  a download was put in the library
  review  a download is waiting for review on the Dashboard
  error   a run logged errors (or a download failed to import)
  run     a run finished (a short summary; off unless asked for)
  missing a book you don't have yet appeared in one of your series (libraries.<name>.missing)
  unreadable  Audiobookshelf can't read a file (its scan left it out), and later when it can (scanwatch.py)
"""
import json
import logging
import re
import smtplib
import ssl
from email.message import EmailMessage

import requests

log = logging.getLogger("shelfkeeper.notify")

EVENTS = ("import", "review", "error", "run", "missing", "unreadable")
DEFAULT_EVENTS = ("import", "review", "error", "missing", "unreadable")
RETIRED_EVENTS = {"grab"}          # Prowlarr grabs (removed in 1.7.0): accepted in old configs, never sent
TITLES = {"import": "Imported", "review": "Needs review", "error": "Errors", "run": "Run finished",
          "missing": "New in your series", "unreadable": "ABS can't read a file"}

# Every agent and its settings, in the order the web UI shows them. Each field:
# (key, label, kind, required, help). kind: text | password | number | bool | select:<a>|<b> | list
AGENTS = {
    "discord": {"label": "Discord", "fields": [
        ("webhook", "Webhook URL", "password", True, "Server Settings > Integrations > Webhooks"),
        ("username", "Bot username", "text", False, "default: shelfkeeper"),
        ("avatar_url", "Bot avatar URL", "text", False, "default: the shelfkeeper icon"),
        ("embed", "Send as an embed", "bool", False, "a coloured card instead of plain text"),
        ("webhook_import", "Webhook for Imported", "password", False, "another channel for this type; empty: the Webhook URL"),
        ("webhook_review", "Webhook for Needs review", "password", False, "empty: the Webhook URL"),
        ("webhook_error", "Webhook for Errors", "password", False, "empty: the Webhook URL"),
        ("webhook_run", "Webhook for Run finished", "password", False, "empty: the Webhook URL"),
        ("webhook_missing", "Webhook for New in your series", "password", False, "empty: the Webhook URL"),
        ("webhook_unreadable", "Webhook for ABS can't read a file", "password", False, "empty: the Webhook URL"),
    ]},
    "email": {"label": "Email", "fields": [
        ("host", "SMTP host", "text", True, "e.g. smtp.gmail.com"),
        ("port", "SMTP port", "number", False, "default 587 (starttls), 465 (ssl), 25 (none)"),
        ("security", "Encryption", "select:starttls|ssl|none", False, "default starttls"),
        ("username", "SMTP user", "text", False, ""),
        ("password", "SMTP password", "password", False, "an app password for Gmail and the like"),
        ("from", "Sender address", "text", True, ""),
        ("sender_name", "Sender name", "text", False, "default: shelfkeeper"),
        ("to", "Recipients", "list", True, "one or more addresses, comma-separated"),
    ]},
    "gotify": {"label": "Gotify", "fields": [
        ("url", "Server URL", "text", True, "e.g. https://gotify.example.com"),
        ("token", "Application token", "password", True, "Apps > create an app > token"),
        ("priority", "Priority", "number", False, "0-10; errors default to 8, the rest to 5"),
    ]},
    "lunasea": {"label": "LunaSea", "fields": [
        ("webhook", "Webhook URL", "password", True, "LunaSea > Settings > Notifications > device or user webhook"),
        ("profile", "Profile name", "text", False, "only if you use more than one profile"),
    ]},
    "ntfy": {"label": "ntfy", "fields": [
        ("url", "Server URL", "text", False, "default https://ntfy.sh"),
        ("topic", "Topic", "text", True, ""),
        ("token", "Access token", "password", False, "or username and password"),
        ("username", "Username", "text", False, ""),
        ("password", "Password", "password", False, ""),
        ("priority", "Priority", "number", False, "1-5; errors default to 4"),
        ("tags", "Tags", "list", False, "emoji shortcodes, comma-separated"),
    ]},
    "pushbullet": {"label": "Pushbullet", "fields": [
        ("access_token", "Access token", "password", True, "pushbullet.com > Settings > Access tokens"),
        ("channel_tag", "Channel tag", "text", False, "post to a channel instead of your own devices"),
    ]},
    "pushover": {"label": "Pushover", "fields": [
        ("app_token", "Application token", "password", True, "pushover.net > Create an application"),
        ("user_key", "User or group key", "password", True, ""),
        ("priority", "Priority", "number", False, "-2 to 2; errors default to 1"),
        ("device", "Device", "text", False, "only this device"),
        ("sound", "Sound", "text", False, ""),
    ]},
    "slack": {"label": "Slack", "fields": [
        ("webhook", "Webhook URL", "password", True, "an Incoming Webhook of a Slack app"),
    ]},
    "telegram": {"label": "Telegram", "fields": [
        ("bot_token", "Bot token", "password", True, "from @BotFather"),
        ("chat_id", "Chat ID", "text", True, "your user, group or channel ID"),
        ("thread_id", "Topic (thread) ID", "text", False, "for a topic in a group with topics"),
        ("silent", "Send silently", "bool", False, "no sound"),
    ]},
    "webhook": {"label": "Webhook", "fields": [
        ("url", "Webhook URL", "password", True, ""),
        ("auth_header", "Authorization header", "password", False, "sent as Authorization: <value>"),
        ("payload", "JSON payload", "json", False, "optional template; {{event}} {{subject}} {{message}} "
                                                     "{{lines}} are filled in. Empty: the default payload"),
        ("headers", "Extra headers", "map", False, "Header: value pairs (config.yml)"),
    ]},
    "apprise": {"label": "Apprise", "fields": [
        ("url", "Apprise API URL", "text", True, "your Apprise API server"),
        ("key", "Config key", "text", False, "a saved Apprise config; or urls"),
        ("urls", "Apprise URLs", "list", False, "used when there's no key"),
        ("tag", "Tag", "text", False, ""),
        ("token", "Token", "password", False, ""),
    ]},
}
TYPES = {k: ({f[0] for f in a["fields"] if f[3]}, {f[0] for f in a["fields"] if not f[3]}) for k, a in AGENTS.items()}
COMMON = {"type", "events", "name", "enabled"}
COLOURS = {"import": 0x15803D, "review": 0xB45309, "error": 0xB91C1C, "run": 0x0F766E, "missing": 0x2563EB, "unreadable": 0xB91C1C}
TIMEOUT = 20
# Discord's avatar for the bot when avatar_url isn't set: the shelfkeeper icon (Discord needs a PNG on the web)
DEFAULT_AVATAR = "https://raw.githubusercontent.com/fa11en82/shelfkeeper/main/docs/icon-256.png"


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
        if kind == "webhook" and t.get("payload") not in (None, ""):
            p = t["payload"]
            if isinstance(p, str):
                try:
                    json.loads(_fill(p, "run", "subject", ["line"]))
                except ValueError as e:
                    raise error(f"{w}.payload: not valid JSON ({e})") from None
            elif not isinstance(p, (dict, list)):
                raise error(f"{w}.payload: expected a JSON template")
        if kind == "email" and t.get("security") not in (None, "starttls", "ssl", "none"):
            raise error(f"{w}.security must be starttls, ssl or none")
        if t.get("enabled") not in (None, True, False):
            raise error(f"{w}.enabled must be true or false")


def _plain(text):
    """Markdown-ish lines -> plain text (for services that don't render Markdown)."""
    return re.sub(r"\*\*(.+?)\*\*", r"\1", text).replace("`", "")


def _html(text):
    t = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    return re.sub(r"`(.+?)`", r"<i>\1</i>", t)


def _label(t):
    return t.get("name") or t["type"]


def _fill(template, event, subject, lines):
    """A webhook payload template with {{event}} {{subject}} {{message}} {{lines}} filled in (JSON-escaped)."""
    text = _plain("\n".join(lines))
    vals = {"event": event, "notification_type": event, "subject": subject, "message": text,
            "lines": [_plain(x) for x in lines]}

    def rep(m):
        v = vals.get(m.group(1))
        if v is None:
            return m.group(0)
        if isinstance(v, list):
            return json.dumps(v, ensure_ascii=False)
        return json.dumps(v, ensure_ascii=False)[1:-1]     # inside the template's own quotes
    return re.sub(r"{{\s*(\w+)\s*}}", rep, template)


class Notifier:
    def __init__(self, targets=None, dry=False):
        self.targets = []
        for t in targets or []:
            if t.get("enabled") is False:
                continue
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
        base = {"username": t.get("username") or "shelfkeeper", "avatar_url": t.get("avatar_url") or DEFAULT_AVATAR}
        url = t.get(f"webhook_{event}") or t["webhook"]          # a channel of its own for this type, if set
        if t.get("embed"):
            body = "\n".join(lines)[:4000]
            self._check(requests.post(url, json={**base, "embeds": [
                {"title": title[:256], "description": body, "color": COLOURS.get(event, 0x0F766E)}]},
                timeout=TIMEOUT))
            return
        for c in chunks:
            self._check(requests.post(url, json={**base, "content": "\n".join(c)}, timeout=TIMEOUT))

    def _email(self, t, event, title, lines):
        msg = EmailMessage()
        msg["Subject"] = title
        msg["From"] = f'{t.get("sender_name") or "shelfkeeper"} <{t["from"]}>'
        to = t["to"] if isinstance(t["to"], list) else [x.strip() for x in str(t["to"]).split(",") if x.strip()]
        msg["To"] = ", ".join(to)
        msg.set_content(_plain("\n".join(lines)))
        msg.add_alternative("<html><body style='font-family:sans-serif'><h3>" + _html(title) + "</h3><p>" +
                            _html("\n".join(lines)).replace("\n", "<br>") + "</p></body></html>", subtype="html")
        sec = t.get("security") or "starttls"
        port = int(t.get("port") or {"ssl": 465, "none": 25}.get(sec, 587))
        try:
            if sec == "ssl":
                s = smtplib.SMTP_SSL(t["host"], port, timeout=TIMEOUT, context=ssl.create_default_context())
            else:
                s = smtplib.SMTP(t["host"], port, timeout=TIMEOUT)
                if sec == "starttls":
                    s.starttls(context=ssl.create_default_context())
            with s:
                if t.get("username"):
                    s.login(t["username"], t.get("password") or "")
                s.send_message(msg)
        except (smtplib.SMTPException, OSError) as e:
            raise ValueError(f"email: {type(e).__name__}") from None

    def _gotify(self, t, event, title, lines):
        prio = t.get("priority")
        body = {"title": title, "message": "\n".join(lines),
                "priority": int(prio) if prio is not None else (8 if event in ("error", "unreadable") else 5),
                "extras": {"client::display": {"contentType": "text/markdown"}}}
        self._check(requests.post(t["url"].rstrip("/") + "/message", json=body,
                                  headers={"X-Gotify-Key": t["token"]}, timeout=TIMEOUT))

    def _lunasea(self, t, event, title, lines):
        body = {"notification_type": event, "event": event, "subject": title, "message": _plain("\n".join(lines))}
        if t.get("profile"):
            body["profile"] = t["profile"]
        self._check(requests.post(t["webhook"], json=body, timeout=TIMEOUT))

    def _pushbullet(self, t, event, title, lines):
        body = {"type": "note", "title": title, "body": _plain("\n".join(lines))}
        if t.get("channel_tag"):
            body["channel_tag"] = t["channel_tag"]
        self._check(requests.post("https://api.pushbullet.com/v2/pushes", json=body,
                                  headers={"Access-Token": t["access_token"]}, timeout=TIMEOUT))

    def _slack(self, t, event, title, lines):
        text = re.sub(r"\*\*(.+?)\*\*", r"*\1*", "\n".join(lines))      # Slack's mrkdwn: *bold*
        self._check(requests.post(t["webhook"], json={"text": f"*{title}*\n{text}"[:3900]}, timeout=TIMEOUT))

    def _telegram(self, t, event, title, lines):
        body = {"chat_id": t["chat_id"], "text": f"<b>{_html(title)}</b>\n" + _html("\n".join(lines))[:3900],
                "parse_mode": "HTML", "disable_web_page_preview": True,
                "disable_notification": bool(t.get("silent"))}
        if t.get("thread_id"):
            body["message_thread_id"] = int(t["thread_id"])
        self._check(requests.post(f"https://api.telegram.org/bot{t['bot_token']}/sendMessage", json=body,
                                  timeout=TIMEOUT))

    def _ntfy(self, t, event, title, lines):
        body = {"topic": t["topic"], "title": title, "message": "\n".join(lines)[:4000], "markdown": True}
        if t.get("priority") is not None:
            body["priority"] = int(t["priority"])
        elif event in ("error", "unreadable"):
            body["priority"] = 4
        tags = t.get("tags") or {"import": ["books"], "review": ["mag"], "error": ["warning"], "run": [],
                               "missing": ["new"], "unreadable": ["warning"]}.get(event, [])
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
                "priority": int(t.get("priority", 1 if event in ("error", "unreadable") else 0))}
        for k in ("device", "sound"):
            if t.get(k):
                data[k] = t[k]
        self._check(requests.post("https://api.pushover.net/1/messages.json", data=data, timeout=TIMEOUT))

    def _apprise(self, t, event, title, lines):
        """An Apprise API server (https://github.com/caronc/apprise-api)."""
        base = t["url"].rstrip("/")
        body = {"title": title, "body": "\n".join(lines), "format": "markdown",
                "type": "failure" if event in ("error", "unreadable") else "info"}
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
        headers = dict(t.get("headers") or {})
        if t.get("auth_header"):
            headers["Authorization"] = t["auth_header"]
        p = t.get("payload")
        if p not in (None, ""):
            tpl = p if isinstance(p, str) else json.dumps(p)
            body = json.loads(_fill(tpl, event, title, lines))
        else:
            body = {"event": event, "title": title, "lines": [_plain(x) for x in lines],
                    "text": _plain("\n".join(lines))}
        self._check(requests.post(t["url"], json=body, headers=headers, timeout=TIMEOUT))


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
