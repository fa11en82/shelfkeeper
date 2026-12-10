"""API tokens for scripts: `Authorization: Bearer sk_...` instead of the web UI password.

Only a SHA-256 of each token is stored (config/state/tokens.json); the token
itself is shown once, when it's created. A read-only token can only GET.
"""
import hashlib
import hmac
import json
import os
import secrets
import threading
import time

PREFIX = "sk_"


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Tokens:
    def __init__(self, state_dir):
        self.path = os.path.join(state_dir, "tokens.json")
        self._lock = threading.Lock()

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                return json.load(f).get("tokens") or []
        except (OSError, ValueError):
            return []

    def _save(self, tokens):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"tokens": tokens}, f, indent=1)
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    def list(self):
        return [{k: t.get(k) for k in ("id", "name", "read_only", "created", "last_used", "hint")}
                for t in self._load()]

    def create(self, name, read_only=False):
        """Returns (token, record). The token isn't stored and can't be shown again."""
        token = PREFIX + secrets.token_urlsafe(32)
        rec = {"id": secrets.token_hex(6), "name": (name or "token").strip()[:60], "read_only": bool(read_only),
               "created": time.time(), "last_used": None, "hint": token[-4:], "sha256": _hash(token)}
        with self._lock:
            tokens = self._load()
            tokens.append(rec)
            self._save(tokens)
        return token, {k: v for k, v in rec.items() if k != "sha256"}

    def revoke(self, token_id):
        with self._lock:
            tokens = self._load()
            keep = [t for t in tokens if t["id"] != token_id]
            if len(keep) == len(tokens):
                return False
            self._save(keep)
            return True

    def check(self, token):
        """The token's record if it's valid, else None. Notes when it was last used (once a minute at most)."""
        if not token or not token.startswith(PREFIX):
            return None
        h = _hash(token)
        with self._lock:
            tokens = self._load()
            for t in tokens:
                if hmac.compare_digest(t.get("sha256", ""), h):
                    if not t.get("last_used") or time.time() - t["last_used"] > 60:
                        t["last_used"] = time.time()
                        self._save(tokens)
                    return t
        return None
