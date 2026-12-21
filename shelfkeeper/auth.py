"""Web UI login, the way the *arr apps do it (1.28.0).

Settings > General > Security picks:
  method    forms  a login page, then a session cookie ("Remember me" keeps it for 30 days)
            basic  the browser's own login box (HTTP Basic)
            none   no login: only when something in front of shelfkeeper already asks for one
  required  enabled                      every request needs the login
            disabled_for_local_addresses requests from your own network don't (private, loopback and
                                         link-local addresses; through a reverse proxy, every address in
                                         X-Forwarded-For must be one too, so the internet never counts as local)

The account (one username and password) is kept in config/state/auth.json, the password only as a salted
scrypt/pbkdf2 hash (werkzeug). Until one exists, WEBUI_USER and WEBUI_PASSWORD from the environment are the
account (older setups keep working); with neither, the web UI asks you to create one before anything else,
like Sonarr does on its first start.

Logins that fail are slowed down per address: after 5 in a row, that address waits 30 s, doubling each time
(at most 15 min). Changing the password ends every other session (each session carries the account's rev).
"""
import ipaddress
import json
import os
import secrets
import threading
import time

from werkzeug.security import check_password_hash, generate_password_hash

METHODS = ("forms", "basic", "none")
REQUIRED = ("enabled", "disabled_for_local_addresses")
REMEMBER_DAYS = 30
MAX_FAILS = 5


class AuthError(ValueError):
    pass


def is_local(addr):
    try:
        ip = ipaddress.ip_address((addr or "").strip())
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_private or ip.is_loopback or ip.is_link_local


def request_is_local(remote_addr, forwarded_for):
    """The peer and every address a proxy passed on must be local."""
    hops = [h for h in (forwarded_for or "").split(",") if h.strip()]
    return is_local(remote_addr) and all(is_local(h) for h in hops)


class Auth:
    def __init__(self, state_dir):
        os.makedirs(state_dir, exist_ok=True)          # a new install: before the first run makes it
        self.path = os.path.join(state_dir, "auth.json")
        self.key_path = os.path.join(state_dir, "session.key")
        self._lock = threading.Lock()
        self._fails = {}            # address: [count, locked until, lock seconds]
        self.data = {}
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as f:
                self.data = json.load(f)

    # ------------------------------------------------------------ account --
    @property
    def method(self):
        m = self.data.get("method") or "forms"
        return m if m in METHODS else "forms"

    @property
    def required(self):
        r = self.data.get("required") or "enabled"
        return r if r in REQUIRED else "enabled"

    @property
    def username(self):
        if self.data.get("hash"):
            return self.data.get("username", "")
        if os.environ.get("WEBUI_PASSWORD"):
            return os.environ.get("WEBUI_USER", "admin")
        return ""

    @property
    def source(self):
        """Where the account comes from: settings | environment | none."""
        if self.data.get("hash"):
            return "settings"
        return "environment" if os.environ.get("WEBUI_PASSWORD") else "none"

    @property
    def rev(self):
        return self.data.get("rev", 0) if self.data.get("hash") else -1

    def needs_setup(self):
        return self.method != "none" and self.source == "none"

    def check(self, username, password):
        if self.data.get("hash"):
            return (secrets.compare_digest(username or "", self.data.get("username", ""))
                    & check_password_hash(self.data["hash"], password or ""))
        env = os.environ.get("WEBUI_PASSWORD")
        if env:
            return (secrets.compare_digest(username or "", os.environ.get("WEBUI_USER", "admin"))
                    & secrets.compare_digest(password or "", env))
        return False

    def save(self, method=None, required=None, username=None, password=None):
        with self._lock:
            d = dict(self.data)
            if method is not None:
                if method not in METHODS:
                    raise AuthError(f"method must be one of {', '.join(METHODS)}")
                d["method"] = method
            if required is not None:
                if required not in REQUIRED:
                    raise AuthError(f"required must be one of {', '.join(REQUIRED)}")
                d["required"] = required
            if username is not None or password is not None:
                username = (username if username is not None else self.username).strip()
                if not username:
                    raise AuthError("the username can't be empty")
                if password is None:                 # renaming keeps the password
                    if not d.get("hash"):
                        raise AuthError("set a password too")
                elif len(password) < 6:
                    raise AuthError("use a password of at least 6 characters")
                else:
                    d["hash"] = generate_password_hash(password)
                    d["rev"] = d.get("rev", 0) + 1   # other sessions end
                d["username"] = username
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f, indent=1)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
            self.data = d

    def public(self):
        return {"method": self.method, "required": self.required, "username": self.username,
                "source": self.source, "methods": list(METHODS), "required_options": list(REQUIRED)}

    # -------------------------------------------------------- session key --
    def secret_key(self):
        if os.path.exists(self.key_path):
            with open(self.key_path, "rb") as f:
                k = f.read()
            if len(k) >= 32:
                return k
        k = secrets.token_bytes(48)
        with open(self.key_path, "wb") as f:
            f.write(k)
        os.chmod(self.key_path, 0o600)
        return k

    # --------------------------------------------------------- throttling --
    def wait_for(self, addr):
        """Seconds this address must still wait before another try (0: go ahead)."""
        f = self._fails.get(addr)
        return max(0, int(f[1] - time.time()) + 1) if f and f[1] > time.time() else 0

    def failed(self, addr):
        with self._lock:
            f = self._fails.setdefault(addr, [0, 0, 15])
            f[0] += 1
            if f[0] >= MAX_FAILS:
                f[2] = min(f[2] * 2, 900)
                f[1] = time.time() + f[2]
                f[0] = 0
            if len(self._fails) > 5000:              # don't grow without bound
                self._fails.clear()

    def succeeded(self, addr):
        self._fails.pop(addr, None)
