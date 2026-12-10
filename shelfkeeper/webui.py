"""Small web UI: status, run buttons, live log, config editor, history."""
import hmac
import json
import logging
import os
import re
import shutil
import time

from flask import Flask, Response, jsonify, request, send_file

from .intake import history as intake_history, resolve as intake_resolve, IntakeError
from . import bulk
from .series import report_rows as missing_rows
from . import __version__
from .config import load
from .items import ConfigError
from .notify import EVENTS, Notifier
from .runner import LOG_BUFFER, STEPS
from .state import State
from .tokens import Tokens

log = logging.getLogger("shelfkeeper.web")
HERE = os.path.dirname(os.path.abspath(__file__))


def create_app(runner, config_path):
    app = Flask(__name__, static_folder=None)
    config_dir = os.path.dirname(os.path.abspath(config_path))
    state_dir = os.path.join(config_dir, "state")
    user = os.environ.get("WEBUI_USER", "admin")
    password = os.environ.get("WEBUI_PASSWORD", "")

    tokens = Tokens(state_dir)

    @app.before_request
    def guard():
        request.environ["shelfkeeper.token"] = None
        auth = request.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            # scripts: an API token instead of the password. Browsers never send this on their own,
            # so the X-Shelfkeeper header isn't needed.
            if not request.path.startswith("/api/") or request.path.startswith("/api/tokens"):
                return jsonify(error="API tokens can't be used here"), 403
            t = tokens.check(auth[7:].strip())
            if t is None:
                return jsonify(error="invalid API token"), 401
            if t.get("read_only") and request.method != "GET":
                return jsonify(error="this API token is read-only"), 403
            request.environ["shelfkeeper.token"] = t["name"]
            return None
        if password:
            a = request.authorization
            ok = a is not None and hmac.compare_digest(a.username or "", user) \
                and hmac.compare_digest(a.password or "", password)
            if not ok:
                return Response("Login required", 401,
                                {"WWW-Authenticate": 'Basic realm="shelfkeeper"'})
        # blocks cross-site form posts: browsers can't add custom headers without CORS
        if request.method != "GET" and request.headers.get("X-Shelfkeeper") != "1":
            return jsonify(error="missing X-Shelfkeeper header"), 400
        return None

    @app.after_request
    def no_cache(resp):
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/")
    def index():
        return send_file(os.path.join(HERE, "web", "index.html"))

    @app.get("/<any('logo.svg', 'icon.svg'):name>")
    def image(name):
        return send_file(os.path.join(HERE, "web", name), mimetype="image/svg+xml")

    # ------------------------------------------------------------ status --
    @app.get("/api/status")
    def status():
        try:
            c = load(config_path)
            cfg = {"ok": True, "dry_run": c.settings["dry_run"], "schedule": c.settings["schedule"],
                   "libraries": list(c.libraries), "url": c.url}
        except ConfigError as e:
            cfg = {"ok": False, "error": str(e)}
        return jsonify(version=__version__, running=runner.current, last=runner.last,
                       last_intake=runner.last_intake,
                       next_run=runner.next_run, config=cfg, steps=list(STEPS), now=time.time())

    @app.post("/api/run")
    def run():
        body = request.get_json(silent=True) or {}
        action = body.get("action", "run")
        if action not in ("run", "undo_moves", "reset_covers"):
            return jsonify(error="unknown action"), 400
        only = [s for s in body.get("only") or [] if s in STEPS]
        dry = body.get("dry_run")
        kw = {"dry_run": None if dry is None else bool(dry)}
        if action == "undo_moves":
            kw["undo_moves"] = True
            label = "undo folder moves"
        elif action == "reset_covers":
            kw["reset_covers"] = True
            label = "reset covers"
        else:
            kw["only"] = only or None
            if body.get("library"):
                kw["library"] = [str(body["library"])]
            label = "manual: " + (", ".join(only) if only and len(only) < len(STEPS) else "all steps")
        if kw["dry_run"]:
            label += " (dry run)"
        if request.environ.get("shelfkeeper.token"):
            label = f"api ({request.environ['shelfkeeper.token']}): " + label.removeprefix("manual: ")
        if not runner.start(label, **kw):
            return jsonify(error="a run is already in progress"), 409
        return jsonify(started=label)

    # ------------------------------------------------------------ tokens --
    @app.get("/api/tokens")
    def token_list():
        return jsonify(tokens=tokens.list(), password_set=bool(password))

    @app.post("/api/tokens")
    def token_create():
        body = request.get_json(silent=True) or {}
        token, rec = tokens.create(str(body.get("name") or ""), bool(body.get("read_only")))
        log.info("API token '%s' created%s", rec["name"], " (read-only)" if rec["read_only"] else "")
        return jsonify(ok=True, token=token, record=rec)

    @app.delete("/api/tokens/<token_id>")
    def token_revoke(token_id):
        if not tokens.revoke(token_id):
            return jsonify(ok=False, error="no such token"), 404
        log.info("API token %s revoked", token_id)
        return jsonify(ok=True)

    # -------------------------------------------------------------- jobs --
    @app.get("/api/jobs")
    def jobs():
        return jsonify(jobs=runner.jobs(), busy=runner.busy)

    @app.post("/api/jobs/<job_id>/<any('run', 'pause', 'resume'):action>")
    def job_action(job_id, action):
        if job_id not in {j["id"] for j in runner.jobs()}:
            return jsonify(ok=False, error="unknown job"), 404
        if action == "run":
            if not runner.run_job(job_id):
                return jsonify(ok=False, error="a run is already in progress"), 409
        else:
            runner.set_paused(job_id, action == "pause")
        return jsonify(ok=True)

    @app.get("/api/logs/search")
    def log_search():
        q = (request.args.get("q") or "").strip().lower()
        level = request.args.get("level") or ""
        levels = {"WARNING": ("WARNING", "ERROR", "CRITICAL"), "ERROR": ("ERROR", "CRITICAL")}.get(level)
        try:
            limit = max(1, min(int(request.args.get("limit", 500)), 2000))
        except ValueError:
            limit = 500
        line_re = re.compile(r"^\S+ \S+ (\w+)\s")
        log_dir = os.path.join(config_dir, "logs")
        files = sorted((f for f in os.listdir(log_dir) if f.startswith("shelfkeeper.log")),
                       key=lambda f: int(f.rsplit(".", 1)[1]) if f[-1].isdigit() else 0) if os.path.isdir(log_dir) else []
        found = []                         # newest file first; lines kept oldest -> newest within the result
        for name in files:
            try:
                with open(os.path.join(log_dir, name), encoding="utf-8", errors="replace") as f:
                    lines = f.read().splitlines()
            except OSError:
                continue
            hits = []
            for line in lines:
                m = line_re.match(line)
                lv = m.group(1) if m else ""
                if levels and lv not in levels:
                    continue
                if q and q not in line.lower():
                    continue
                hits.append({"level": lv, "text": line})
            found = hits + found
            if len(found) >= limit:
                break
        return jsonify(lines=found[-limit:], total=len(found), more=len(found) > limit)

    @app.get("/api/logs")
    def logs():
        try:
            after = int(request.args.get("after", 0))
        except ValueError:
            after = 0
        lines, last = LOG_BUFFER.since(after)
        return jsonify(lines=lines[-1000:], last=last)

    # ------------------------------------------------------------ config --
    def _validate(text):
        tmp = os.path.join(config_dir, ".config.check.yml")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        try:
            c = load(tmp)
            return None, c
        except ConfigError as e:
            return str(e), None
        except Exception as e:  # noqa: BLE001  (YAML syntax errors etc.)
            return f"{type(e).__name__}: {e}", None
        finally:
            os.remove(tmp)

    @app.get("/api/config")
    def get_config():
        if not os.path.exists(config_path):
            return jsonify(text="", exists=False)
        with open(config_path, encoding="utf-8") as f:
            return jsonify(text=f.read(), exists=True)

    @app.post("/api/config/validate")
    def validate_config():
        err, c = _validate((request.get_json(silent=True) or {}).get("text", ""))
        if err:
            return jsonify(ok=False, error=err)
        return jsonify(ok=True, libraries=list(c.libraries), dry_run=c.settings["dry_run"])

    @app.put("/api/config")
    def save_config():
        text = (request.get_json(silent=True) or {}).get("text", "")
        err, _ = _validate(text)
        if err:
            return jsonify(ok=False, error=err), 400
        if os.path.exists(config_path):
            shutil.copy(config_path, config_path + ".bak")
        tmp = config_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, config_path)
        log.info("config saved from the web UI (previous version in config.yml.bak)")
        return jsonify(ok=True)

    # ----------------------------------------------------- notifications --
    @app.post("/api/notify/test")
    def notify_test():
        try:
            targets = load(config_path).settings.get("notifications") or []
        except ConfigError as e:
            return jsonify(ok=False, error=str(e)), 400
        if not targets:
            return jsonify(ok=False, error="no targets under settings.notifications"), 400
        # every target gets one message, whatever events it picked
        n = Notifier([{**t, "events": list(EVENTS)} for t in targets])
        sent = n.send("run", ["✅ Test message from **shelfkeeper**. Notifications work."], title="shelfkeeper: test")
        log.info("test notification: %d of %d target(s) accepted it", sent, len(targets))
        return jsonify(ok=sent == len(targets), sent=sent, total=len(targets),
                       error=None if sent == len(targets) else "some targets failed; the log says which")

    # ------------------------------------------------------------ intake --
    @app.post("/api/intake/resolve")
    def intake_resolve_ep():
        body = request.get_json(silent=True) or {}
        if not runner._lock.acquire(blocking=False):          # never edit state.json during a run
            return jsonify(ok=False, error="a run is in progress; try again in a moment"), 409
        try:
            intake_resolve(load(config_path), State(state_dir), str(body.get("hash", "")), str(body.get("action", "")))
            return jsonify(ok=True)
        except (IntakeError, ConfigError) as e:
            return jsonify(ok=False, error=str(e)), 400
        finally:
            runner._lock.release()

    # ------------------------------------------------------- bulk import --
    @app.get("/api/import")
    def import_state():
        return jsonify(scan=bulk.BULK.snapshot(), error=bulk.BULK.error, busy=runner.busy)

    @app.post("/api/import/scan")
    def import_scan():
        body = request.get_json(silent=True) or {}
        lib, path = str(body.get("library") or ""), str(body.get("path") or "").strip()
        if not lib or not path:
            return jsonify(ok=False, error="pick a library and a folder"), 400
        if not runner.start_job(f"bulk import: scan {path}",
                                lambda cfg, api, state, n: bulk.scan_job(api, cfg, lib, path)):
            return jsonify(ok=False, error="a run is in progress; try again when it's done"), 409
        return jsonify(ok=True)

    @app.post("/api/import/run")
    def import_run():
        body = request.get_json(silent=True) or {}
        ids = [str(x) for x in body.get("ids") or []]
        mode = str(body.get("mode") or "copy")
        dry = bool(body.get("dry_run", True))
        if not ids:
            return jsonify(ok=False, error="tick the books to import"), 400
        if mode not in bulk.MODES:
            return jsonify(ok=False, error="unknown mode"), 400
        label = f"bulk import: {len(ids)} books ({mode})" + (" (dry run)" if dry else "")
        if not runner.start_job(label, lambda cfg, api, state, n: bulk.run_import(api, cfg, state, ids, mode, dry, n)):
            return jsonify(ok=False, error="a run is in progress; try again when it's done"), 409
        return jsonify(ok=True)

    # ----------------------------------------------------------- history --
    @app.get("/api/state")
    def state():
        st = State(state_dir).data
        collections = []
        for lib_id, cols in st.get("collections", {}).items():
            for name, m in cols.items():
                collections.append({"library": lib_id, "name": name,
                                    "owner": "adopted" if m.get("adopted") else "created"})
        matches = st.get("matches", {})
        unmatched = sorted(
            ({"title": v.get("title") or k, "author": v.get("author", ""), "at": v.get("at")}
             for k, v in matches.items() if v.get("result") == "unmatched"),
            key=lambda x: x["title"].lower())
        moves = []
        moves_log = os.path.join(state_dir, "moves.jsonl")
        if os.path.exists(moves_log):
            with open(moves_log, encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        try:
                            moves.append(json.loads(line))
                        except ValueError:
                            pass
        for m in moves:
            for k in ("from", "to"):
                if m.get("root") and m[k].startswith(m["root"]):
                    m[k] = m[k][len(m["root"]):].lstrip("/")
        return jsonify(
            collections=sorted(collections, key=lambda c: c["name"].lower()),
            covers=len(st.get("covers", {})),
            matched=sum(1 for v in matches.values() if v.get("result") == "matched"),
            unmatched=unmatched,
            moves=list(reversed(moves))[:300],
            moves_total=len(moves),
            intake=intake_history(st)[:300],
            missing=missing_rows(st),
        )

    return app
