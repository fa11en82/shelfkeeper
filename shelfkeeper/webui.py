"""Small web UI: status, run buttons, live log, config editor, history."""
import json
import logging
import os
import re
import shutil
import time

import requests

import datetime as dt

from flask import Flask, Response, jsonify, redirect, request, send_file, session

from .intake import history as intake_history, resolve as intake_resolve, IntakeError
from . import wanted
from . import finish
from . import bulk
from .series import report_rows as missing_rows
from . import __version__
from .api import ABS, ABSError
from .config import load
from .items import ConfigError
from .notify import EVENTS, Notifier
from .runner import LOG_BUFFER, STEPS
from .state import State
from . import health
from .tokens import CALENDAR_PATH, Tokens
from .auth import Auth, AuthError, request_is_local, REMEMBER_DAYS

log = logging.getLogger("shelfkeeper.web")
HERE = os.path.dirname(os.path.abspath(__file__))


def create_app(runner, config_path):
    app = Flask(__name__, static_folder=None)
    config_dir = os.path.dirname(os.path.abspath(config_path))
    state_dir = os.path.join(config_dir, "state")
    auth_ = Auth(state_dir)
    app.secret_key = auth_.secret_key()
    app.config.update(SESSION_COOKIE_NAME="shelfkeeper_session", SESSION_COOKIE_HTTPONLY=True,
                      SESSION_COOKIE_SAMESITE="Lax", PERMANENT_SESSION_LIFETIME=dt.timedelta(days=REMEMBER_DAYS))
    # reachable without logging in: the login page and what it needs
    OPEN = {"/login", "/logo.svg", "/icon.svg", "/api/auth/state", "/api/login", "/api/setup", "/api/logout"}

    def _client():
        return request.remote_addr or ""

    def _logged_in():
        return bool(session.get("user")) and session.get("user") == auth_.username and session.get("rev") == auth_.rev

    def _login_needed():
        """None when the request may go on, else why not: setup | login | basic."""
        if auth_.method == "none":
            return None
        if auth_.needs_setup():
            return "setup"
        if auth_.required == "disabled_for_local_addresses" and \
                request_is_local(request.remote_addr, request.headers.get("X-Forwarded-For")):
            return None
        if auth_.method == "basic":
            a = request.authorization
            if a is not None and a.type == "basic":
                if auth_.wait_for(_client()):
                    return "basic"
                if auth_.check(a.username, a.password):
                    auth_.succeeded(_client())
                    return None
                auth_.failed(_client())
            return "basic"
        return None if _logged_in() else "login"

    tokens = Tokens(state_dir)
    errlog = health.install(state_dir)
    abs_check = {"at": 0, "ok": None, "detail": ""}

    @app.before_request
    def guard():
        request.environ["shelfkeeper.token"] = None
        if request.path == CALENDAR_PATH and request.args.get("key") and request.method == "GET":
            # calendar apps can't send headers: a Calendar app connection's key in the address, for this one feed only
            t = tokens.check(request.args["key"].strip())
            if t is None or t.get("app") != "calendar":
                return Response("invalid calendar key", 401, mimetype="text/plain")
            request.environ["shelfkeeper.token"] = t["name"]
            return None
        auth = request.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            # scripts: an API token instead of the password. Browsers never send this on their own,
            # so the X-Shelfkeeper header isn't needed.
            if not request.path.startswith("/api/") or request.path.startswith(("/api/tokens", "/api/backups")):
                return jsonify(error="API tokens can't be used here"), 403
            t = tokens.check(auth[7:].strip())
            if t is None:
                return jsonify(error="invalid API token"), 401
            if t.get("app") == "calendar" and request.path != CALENDAR_PATH:
                return jsonify(error="a Calendar app key only works for the release calendar"), 403
            if t.get("read_only") and request.method != "GET":
                return jsonify(error="this API token is read-only"), 403
            request.environ["shelfkeeper.token"] = t["name"]
            return None
        if request.path not in OPEN:
            why = _login_needed()
            if why == "basic":
                return Response("Login required", 401, {"WWW-Authenticate": 'Basic realm="shelfkeeper"'})
            if why:
                if request.path.startswith("/api/"):
                    return jsonify(error="log in first" if why == "login" else "create the login account first",
                                   login=True, setup=why == "setup"), 401
                nxt = request.full_path.rstrip("?") if request.path != "/" else "/"
                return redirect("/login" + ("?next=" + requests.utils.quote(nxt, safe="") if nxt != "/" else ""))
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

    # ------------------------------------------------------------- login --
    @app.get("/login")
    def login_page():
        if auth_.method == "basic" and not auth_.needs_setup():
            return redirect("/")
        return send_file(os.path.join(HERE, "web", "login.html"))

    @app.get("/api/auth/state")
    def auth_state():
        return jsonify(method=auth_.method, setup=auth_.needs_setup(),
                       logged_in=auth_.method != "basic" and not auth_.needs_setup() and _login_needed() is None,
                       user=session.get("user") if _logged_in() else None)

    @app.post("/api/login")
    def login():
        if auth_.needs_setup():
            return jsonify(ok=False, error="create the login account first", setup=True), 400
        wait = auth_.wait_for(_client())
        if wait:
            return jsonify(ok=False, error=f"Too many failed logins. Try again in {wait} seconds."), 429
        b = request.get_json(silent=True) or {}
        if not auth_.check(str(b.get("username", "")), str(b.get("password", ""))):
            auth_.failed(_client())
            log.warning("failed web UI login from %s", _client())
            return jsonify(ok=False, error="Incorrect username or password."), 401
        auth_.succeeded(_client())
        session.clear()
        session["user"], session["rev"] = auth_.username, auth_.rev
        session.permanent = bool(b.get("remember"))
        log.info("web UI login: %s from %s", auth_.username, _client())
        return jsonify(ok=True)

    @app.post("/api/setup")
    def setup():
        if not auth_.needs_setup():
            return jsonify(ok=False, error="there is a login account already"), 403
        b = request.get_json(silent=True) or {}
        try:
            auth_.save(method="forms", username=str(b.get("username", "")), password=str(b.get("password", "")))
        except AuthError as e:
            return jsonify(ok=False, error=str(e)), 400
        session.clear()
        session["user"], session["rev"] = auth_.username, auth_.rev
        log.info("web UI login account created: %s from %s", auth_.username, _client())
        return jsonify(ok=True)

    @app.post("/api/logout")
    def logout():
        session.clear()
        return jsonify(ok=True)

    @app.get("/api/settings/security")
    def security_get():
        return jsonify(auth_.public())

    @app.put("/api/settings/security")
    def security_put():
        if request.environ.get("shelfkeeper.token"):
            return jsonify(ok=False, error="API tokens can't change the login"), 403
        b = request.get_json(silent=True) or {}
        if auth_.source != "none" and not auth_.check(auth_.username, str(b.get("current_password", ""))):
            auth_.failed(_client())
            return jsonify(ok=False, error="Your current password is wrong."), 403
        new_user = b.get("username")
        new_user = str(new_user).strip() if new_user not in (None, "") else None
        new_pw = str(b["password"]) if b.get("password") else None
        if auth_.source == "environment" and new_pw is None and (new_user or auth_.username):
            new_pw = str(b.get("current_password", ""))     # move the environment account into Settings
        try:
            auth_.save(method=b.get("method"), required=b.get("required"),
                       username=new_user if (new_user or new_pw) else None, password=new_pw)
        except AuthError as e:
            return jsonify(ok=False, error=str(e)), 400
        if _logged_in() or session.get("user"):
            session["user"], session["rev"] = auth_.username, auth_.rev     # this browser stays logged in
        log.info("web UI security settings saved (method %s, required %s)", auth_.method, auth_.required)
        return jsonify(ok=True, **auth_.public())

    @app.get("/<any('logo.svg', 'icon.svg'):name>")
    def image(name):
        return send_file(os.path.join(HERE, "web", name), mimetype="image/svg+xml")

    # ------------------------------------------------------------ status --
    @app.get("/api/status")
    def status():
        try:
            c = load(config_path)
            cfg = {"ok": True, "dry_run": c.settings["dry_run"], "schedule": c.settings["schedule"],
                   "libraries": list(c.libraries), "url": c.url,
                   "manual_steps": [st for st, v in c.settings["step_schedules"].items() if v == "manual"]}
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
            folders = [str(x).strip() for x in (body.get("folders") or []) if str(x).strip()][:2000]
            books = [str(x).strip() for x in (body.get("books") or []) if str(x).strip()][:2000]
            kw["only"] = only or ((["folders"] if folders else []) + (["metadata"] if books else [])) or None
            kw["folders"] = folders or None
            kw["books"] = books or None
            if body.get("library"):
                kw["library"] = [str(body["library"])]
            if (folders or books) and not only:
                label = "manual: " + " and ".join(x for x in (f"fix {len(folders)} folder(s)" if folders else "",
                                                              f"update metadata of {len(books)} book(s)" if books else "") if x)
            else:
                label = "manual: " + (", ".join(only) if only and len(only) < len(STEPS) else
                                      "all steps" if only else "main run")
        if kw["dry_run"]:
            label += " (dry run)"
        if request.environ.get("shelfkeeper.token"):
            label = f"api ({request.environ['shelfkeeper.token']}): " + label.removeprefix("manual: ")
        if not runner.start(label, **kw):
            return jsonify(error="a run is already in progress"), 409
        return jsonify(started=label)

    @app.get("/api/folders/no-author")
    def folders_no_author():
        """Book folders sitting straight in the library folder, with no author folder above them."""
        from .items import Book
        try:
            cfg = load(config_path)
            api = ABS(cfg.url, cfg.token, timeout=cfg.settings["request_timeout"], dry_run=True)
            want = request.args.get("library") or None
            out = []
            for lib in api.libraries():
                if lib["name"] not in cfg.libraries or (want and lib["name"] != want):
                    continue
                for it in api.items(lib["id"]):
                    b = Book.from_api(it)
                    if not b.missing and not b.is_file and b.rel_path and "/" not in b.rel_path.strip("/"):
                        out.append({"library": lib["name"], "path": b.rel_path, "title": b.title,
                                    "author": ", ".join(b.authors)})
        except (ConfigError, ABSError) as e:
            return jsonify(ok=False, error=str(e)), 400
        return jsonify(ok=True, folders=sorted(out, key=lambda x: x["path"].lower()))

    @app.get("/api/metadata/needs-match")
    def metadata_needs_match():
        """Books missing what metadata.match.when_missing lists (default: an ASIN), with their folder paths."""
        from .items import Book, _as_list
        from .metadata import MISSING_CHECKS
        from .lengths import audible_runtimes, length_cfg, verdict
        try:
            cfg = load(config_path)
            api = ABS(cfg.url, cfg.token, timeout=cfg.settings["request_timeout"], dry_run=True)
            want = request.args.get("library") or None
            out = []
            for lib in api.libraries():
                lc = cfg.libraries.get(lib["name"])
                if lc is None or (want and lib["name"] != want):
                    continue
                mc = (lc.metadata or {}).get("match") or {}
                checks = [MISSING_CHECKS[m] for m in _as_list(mc.get("when_missing", ["asin"]))]
                books = [Book.from_api(it) for it in api.items(lib["id"])]
                books = [b for b in books if not b.missing and b.rel_path]
                # matched to the wrong edition (Audible's length more than tolerance_minutes from the files)
                lcfg = length_cfg(mc)
                rt = audible_runtimes([b.asin for b in books if b.asin], lcfg["regions"], state_dir) if lcfg else {}
                for b in books:
                    v, why = verdict(b, rt, lcfg) if lcfg else (None, "")
                    if v == "off" or any(c(b) for c in checks):
                        out.append({"library": lib["name"], "path": b.rel_path, "title": b.title,
                                    "author": ", ".join(b.authors), "why": why if v == "off" else "missing"})
        except (ConfigError, ABSError) as e:
            return jsonify(ok=False, error=str(e)), 400
        return jsonify(ok=True, books=sorted(out, key=lambda x: x["path"].lower()))

    @app.get("/api/authors/changes")
    def authors_changes():
        """Books whose author list or author folder the libraries.<name>.authors rules would change."""
        from .authors import AuthorRules
        from .folders import target_parts
        from .items import Book
        try:
            cfg = load(config_path)
            api = ABS(cfg.url, cfg.token, timeout=cfg.settings["request_timeout"], dry_run=True)
            want = request.args.get("library") or None
            out = []
            for lib in api.libraries():
                lc = cfg.libraries.get(lib["name"])
                if lc is None or not lc.authors or (want and lib["name"] != want):
                    continue
                books = [Book.from_api(it) for it in api.items(lib["id"])]
                rules = AuthorRules(lc.authors, books)
                for b in books:
                    if b.missing or not b.rel_path or len(b.authors) < 2:
                        continue
                    new = rules.for_book(b).order(b.authors)
                    folder = "/".join(target_parts(b, lc.folders or {}, rules)[:1])
                    plain = "/".join(target_parts(b, lc.folders or {}, None, rules.tops)[:1])
                    # only what the rules change: the author list, or a move the rules cause (not one the
                    # folder template alone would make, and not "stays where it is")
                    top = b.rel_path.strip("/").split("/")[0] if "/" in b.rel_path.strip("/") else ""
                    if new != b.authors or (folder != top and folder != plain):
                        out.append({"library": lib["name"], "path": b.rel_path, "title": b.title,
                                    "authors": b.authors, "new_authors": new, "folder": folder})
        except (ConfigError, ABSError) as e:
            return jsonify(ok=False, error=str(e)), 400
        return jsonify(ok=True, books=sorted(out, key=lambda x: x["path"].lower()))

    # ------------------------------------------------------------ tokens --
    @app.get("/api/tokens")
    def token_list():
        return jsonify(tokens=tokens.list(), password_set=auth_.method != "none" and auth_.source != "none")

    @app.post("/api/tokens")
    def token_create():
        body = request.get_json(silent=True) or {}
        token, rec = tokens.create(str(body.get("name") or ""), bool(body.get("read_only")), str(body.get("app") or "other"))
        log.info("connection '%s' (%s) added%s", rec["name"], rec["app"], " (read-only)" if rec["read_only"] else "")
        return jsonify(ok=True, token=token, record=rec)

    @app.delete("/api/tokens/<token_id>")
    def token_revoke(token_id):
        if not tokens.revoke(token_id):
            return jsonify(ok=False, error="no such token"), 404
        log.info("connection %s removed (its token no longer works)", token_id)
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
        levels = {"INFO": ("INFO", "WARNING", "ERROR", "CRITICAL"), "WARNING": ("WARNING", "ERROR", "CRITICAL"),
                  "ERROR": ("ERROR", "CRITICAL")}.get(level)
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

    # ----------------------------------------------------------- backups --
    @app.get("/api/backups")
    def backups_get():
        from . import backups
        s = backups.settings(config_dir)
        nxt = backups.next_due(s)
        bak = config_path + ".bak"
        return jsonify(ok=True, settings={k: s[k] for k in ("schedule", "time", "weekday", "day", "keep")},
                       last=s.get("last") or None, next=nxt.timestamp() if nxt else None,
                       backups=backups.listing(config_dir),
                       bak=({"at": os.path.getmtime(bak), "size": os.path.getsize(bak)} if os.path.isfile(bak) else None))

    @app.post("/api/backups")
    def backups_make():
        from . import backups
        try:
            return jsonify(ok=True, name=backups.make(config_dir, config_path, "manual"))
        except (OSError, ValueError) as e:
            return jsonify(ok=False, error=str(e)), 400

    @app.put("/api/backups/settings")
    def backups_settings():
        from . import backups
        try:
            s = backups.save_settings(config_dir, request.get_json(silent=True) or {})
        except (TypeError, ValueError) as e:
            return jsonify(ok=False, error=str(e)), 400
        nxt = backups.next_due(s)
        log.info("backups: schedule set to %s", s["schedule"] if s["schedule"] == "off" else
                 f"{s['schedule']} at {s['time']}, keeping {s['keep']}")
        return jsonify(ok=True, next=nxt.timestamp() if nxt else None)

    @app.get("/api/backups/download")
    def backups_download():
        from . import backups
        name = request.args.get("name") or ""
        p = backups.path_of(config_dir, config_path, name)
        if p is None:
            return jsonify(ok=False, error="no such backup"), 404
        return send_file(p, mimetype="text/yaml", as_attachment=True, download_name=name)

    @app.post("/api/backups/delete")
    def backups_delete():
        from . import backups
        try:
            backups.delete(config_dir, str((request.get_json(silent=True) or {}).get("name") or ""))
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400
        return jsonify(ok=True)

    @app.post("/api/backups/restore")
    def backups_restore():
        """Restore config.yml from a backup (name) or an uploaded file (text). The current config is backed up
        first (kind before-restore) and kept in config.yml.bak; the new one is checked before it's written."""
        from . import backups
        body = request.get_json(silent=True) or {}
        name, text = str(body.get("name") or ""), body.get("text")
        if name:
            p = backups.path_of(config_dir, config_path, name)
            if p is None or name == "config.yml":
                return jsonify(ok=False, error="no such backup"), 404
            with open(p, encoding="utf-8") as f:
                text = f.read()
        if not isinstance(text, str) or not text.strip():
            return jsonify(ok=False, error="nothing to restore"), 400
        err, _ = _validate(text)
        if err:
            return jsonify(ok=False, error=f"that file isn't a valid config: {err}"), 400
        if os.path.exists(config_path):
            backups.make(config_dir, config_path, "beforerestore")
        res = _write_text(text, f"config restored from {name or 'an uploaded file'}")
        return res

    @app.get("/api/changelog")
    def changelog():
        """CHANGELOG.md as sections, for the What's new window: [{version, date, body}], newest first."""
        from . import __version__
        here = os.path.dirname(HERE)
        for p in (os.path.join(here, "CHANGELOG.md"), "/app/CHANGELOG.md"):
            if os.path.isfile(p):
                with open(p, encoding="utf-8") as f:
                    text = f.read()
                break
        else:
            return jsonify(ok=True, version=__version__, sections=[])
        out = []
        for m in re.finditer(r"^## (\S+)(?: \(([^)]*)\))?\n(.*?)(?=^## |\Z)", text, re.M | re.S):
            out.append({"version": m.group(1), "date": m.group(2) or "", "body": m.group(3).strip()})
        return jsonify(ok=True, version=__version__, sections=out)

    # ---------------------------------------------------------- settings --
    def _read_text():
        if not os.path.exists(config_path):
            return ""
        with open(config_path, encoding="utf-8") as f:
            return f.read()

    def _write_text(text, what):
        err, _ = _validate(text)
        if err:
            return jsonify(ok=False, error=err), 400
        if os.path.exists(config_path):
            shutil.copy(config_path, config_path + ".bak")
        tmp = config_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, config_path)
        log.info("settings: %s saved from the web UI (previous config in config.yml.bak)", what)
        return jsonify(ok=True)

    @app.get("/api/settings")
    def settings_get():
        """The Settings page: general settings and notification agents as written in config.yml
        (${ENV} references are shown as they are, never their values)."""
        from .notify import AGENTS, DEFAULT_EVENTS, TITLES
        from .settings_edit import raw_settings, GENERAL_KEYS
        try:
            s = raw_settings(_read_text())
        except Exception as e:  # noqa: BLE001  (YAML syntax error: Settings → Config file shows it)
            return jsonify(ok=False, error=f"config.yml can't be read: {e}"), 400
        return jsonify(ok=True, version=__version__, config_path=config_path,
                       general={k: s.get(k) for k in GENERAL_KEYS},
                       notifications=s.get("notifications") or [],
                       agents={k: {"label": a["label"], "fields": [
                           {"key": f[0], "label": f[1], "kind": f[2], "required": f[3], "help": f[4]}
                           for f in a["fields"]]} for k, a in AGENTS.items()},
                       events=[{"key": e, "label": TITLES.get(e, e), "default": e in DEFAULT_EVENTS} for e in EVENTS])

    @app.put("/api/settings/general")
    def settings_general():
        from .settings_edit import set_setting, GENERAL_KEYS
        body = request.get_json(silent=True) or {}
        text = _read_text()
        for k in GENERAL_KEYS:
            if k in body:
                v = body[k]
                if k == "schedule" and isinstance(v, str):
                    v = [x.strip() for x in v.split(",") if x.strip()]
                if k == "store_banners" and v not in ("keep", "replace"):
                    return jsonify(ok=False, error="store_banners is keep or replace"), 400
                text = set_setting(text, k, v)
        return _write_text(text, "general settings")

    @app.put("/api/settings/notifications")
    def settings_notifications():
        """Save one agent: {type, target} replaces the first target of that type (or adds one);
        {type, remove: true} removes it. Other targets are kept as they are."""
        from .notify import AGENTS
        from .settings_edit import raw_settings, set_setting
        body = request.get_json(silent=True) or {}
        kind = body.get("type")
        if kind not in AGENTS:
            return jsonify(ok=False, error="unknown notification type"), 400
        text = _read_text()
        targets = list(raw_settings(text).get("notifications") or [])
        at = next((i for i, t in enumerate(targets) if isinstance(t, dict) and t.get("type") == kind), None)
        if body.get("remove"):
            if at is not None:
                targets.pop(at)
        else:
            got = {k: v for k, v in (body.get("target") or {}).items() if v not in (None, "", []) and k != "type"}
            order = ["name", *[f[0] for f in AGENTS[kind]["fields"]], "enabled", "events"]
            t = {"type": kind, **{k: got[k] for k in order if k in got},
                 **{k: v for k, v in got.items() if k not in order}}
            if at is None:
                targets.append(t)
            else:
                targets[at] = t
        text = set_setting(text, "notifications", targets, remove=not targets)
        return _write_text(text, f"{kind} notifications")

    # ----------------------------------------------------- notifications --
    @app.post("/api/notify/test")
    def notify_test():
        """Test every saved target, or (with {target}) one target from the Settings form, unsaved."""
        from .config import _sub_env
        from .notify import check_config
        body = request.get_json(silent=True) or {}
        if body.get("target"):
            t = {k: v for k, v in body["target"].items() if v not in (None, "", [])}
            try:
                t = _sub_env(t)
                check_config([t], "test", ConfigError)
            except ConfigError as e:
                return jsonify(ok=False, error=str(e)), 400
            targets = [{**t, "enabled": True}]
        else:
            try:
                targets = load(config_path).settings.get("notifications") or []
            except ConfigError as e:
                return jsonify(ok=False, error=str(e)), 400
        targets = [t for t in targets if t.get("enabled") is not False]
        if not targets:
            return jsonify(ok=False, error="no enabled agents saved (Settings > Notifications)"), 400
        # every target gets one message, whatever events it picked
        n = Notifier([{**t, "events": list(EVENTS)} for t in targets])
        sent = n.send("run", ["✅ Test message from **shelfkeeper**. Notifications work."], title="shelfkeeper: test")
        total = len(targets)
        # a Discord webhook of its own for a notification type gets a test message too (named for its type)
        from .notify import TITLES
        for t in targets:
            seen = {t.get("webhook_run") or t.get("webhook")}
            for ev in EVENTS:
                url = t.get(f"webhook_{ev}") if t.get("type") == "discord" else None
                if not url or url in seen:
                    continue
                seen.add(url); total += 1
                sent += Notifier([{**t, "events": [ev]}]).send(
                    ev, [f"✅ Test message from **shelfkeeper** for **{TITLES[ev]}**. This channel gets them."],
                    title="shelfkeeper: test")
        log.info("test notification: %d of %d webhook(s)/target(s) accepted it", sent, total)
        return jsonify(ok=sent == total, sent=sent, total=total,
                       error=None if sent == total else "some targets failed; the log says which")

    # ------------------------------------------------------------ intake --
    QBIT_STATES = {"stalledDL": "stalled: no peers sending", "pausedDL": "paused", "stoppedDL": "paused",
                   "queuedDL": "queued", "metaDL": "getting metadata", "forcedMetaDL": "getting metadata",
                   "checkingDL": "checking", "checkingResumeData": "checking", "allocating": "allocating space",
                   "moving": "moving", "error": "error in the client", "missingFiles": "files missing in the client",
                   "downloading": "downloading", "forcedDL": "downloading"}

    @app.get("/api/intake/pending")
    def intake_pending():
        """Downloads in the client's intake category that aren't in the library yet: still downloading,
        finished but not here yet (syncing, settling), or ready for the next download check."""
        from . import clients
        from .folders import PathMap
        from .intake import DEFAULTS, FINAL, _ready, client_config
        try:
            cfg = load(config_path)
        except ConfigError as e:
            return jsonify(ok=False, error=str(e)), 400
        st, given = State(state_dir).data.get("intake") or {}, finish.answers(state_dir)
        out, errors, configured = [], [], False
        for name, lc in cfg.libraries.items():
            if not lc.intake or lc.intake.get("enabled") is False:
                continue
            configured = True
            ic = {**DEFAULTS, **lc.intake}
            try:
                dc = clients.make(client_config(ic))
                items = dc.items(ic["category"])
            except (IntakeError, KeyError, OSError) as e:
                errors.append(f"{name}: {e}")
                continue
            pm = PathMap(ic.get("path_map"))
            for t in items:
                prev = st.get(t["id"]) or {}
                if prev.get("status") in FINAL:
                    continue
                choice = given.get(t["id"], {}).get("choice") if prev.get("status") == "artwork" else None
                if prev.get("status") == "artwork" and t["done"] and not choice:
                    continue                                 # on the "Add your artwork?" card
                row = {"library": name, "id": t["id"], "name": t["name"], "size": t["size"], "client": dc.label,
                       "progress": t["progress"], "eta": t["eta"], "speed": t["speed"], "client_state": t["state"]}
                if not t["done"]:
                    friendly = QBIT_STATES.get(t["state"], t["state"] or "downloading")
                    bad = t["state"] in ("error", "missingFiles") or "error" in (t["state"] or "").lower()
                    row.update(status="error" if bad else "stalled" if t["state"] == "stalledDL" else "downloading",
                               detail=friendly)
                else:
                    try:
                        ok, why = _ready(pm.local(t["path"]), t, ic["settle_minutes"])
                    except OSError as e:
                        ok, why = False, f"can't read it here: {e}"
                    row.update(status="ready" if ok else "waiting",
                               detail=({"image": "your artwork is saved: ", "none": "no custom artwork: "}.get(choice, "ready: ")
                                       + "goes in on the next download check") if ok else why)
                out.append(row)
        order = {"error": 0, "stalled": 1, "downloading": 2, "waiting": 3, "ready": 4}
        out.sort(key=lambda r: (order.get(r["status"], 9), -r["progress"], r["name"].lower()))
        return jsonify(ok=not errors, configured=configured, downloads=out, errors=errors,
                       every=min((int(l.intake.get("interval_minutes", 10)) for l in cfg.libraries.values()
                                  if l.intake), default=None),
                       last_check=(runner.last_intake or {}).get("finished"))

    # ---- custom artwork before the import (intake.ask_artwork, finish.py)
    def _waiting_art():
        rows = [r for r in intake_history(State(state_dir).data) if r.get("status") == "artwork"]
        given = finish.answers(state_dir)
        return [{**r, "answer": (given.get(r["hash"]) or {}).get("choice")} for r in rows]

    def _art_row(h):
        """The waiting download h, or a book of the last bulk import scan ('bulk:<path>') that can still be imported."""
        if h.startswith("bulk:"):
            scan, r = bulk.find_row(h)
            return r and {"hash": h, "name": r["path"], "title": r["art_title"], "authors": r.get("authors"),
                          "local": os.path.join(scan["path"], r["path"])}
        return next((r for r in _waiting_art() if r["hash"] == h and not r["answer"]), None)

    def _import_answered(h=""):
        """Import what was just answered now instead of at the next check (when nothing else is running).
        A bulk import starts only with its own button."""
        return False if h.startswith("bulk:") else runner.start("intake", job="intake", only=["intake"])

    @app.get("/api/intake/artwork")
    def intake_artwork():
        rows = [{"id": r["hash"], "name": r["name"], "title": r.get("title") or r["name"], "authors": r.get("authors") or [],
                 "dest": r.get("dest"), "library": r.get("library"), "at": r.get("at"), "match": r.get("match_text") or "",
                 "sure": bool((r.get("match") or {}).get("sure")), "asin": (r.get("match") or {}).get("asin") or "",
                 "region": (r.get("match") or {}).get("region") or "us", "answer": r["answer"],
                 "cover": os.path.exists(finish.current_cover(state_dir, r["hash"]))} for r in _waiting_art()]
        return jsonify(ok=True, books=sorted(rows, key=lambda r: (r["title"] or "").lower()))

    @app.get("/api/intake/artwork/cover")
    def intake_artwork_cover():
        h = request.args.get("id", "")
        if h.startswith("bulk:"):                   # your image when you chose one, else the cover the book brings
            from . import artsources
            from .intake import _audio_files
            row, given, data = _art_row(h), finish.answers(state_dir).get(h) or {}, None
            if row and given.get("file"):
                with open(os.path.join(state_dir, finish.FOLDER, given["file"]), "rb") as f:
                    data = artsources.thumbnail(f.read(), 400)[0]
            elif row:
                data = finish.own_cover(row["local"], _audio_files(row["local"]))
            return Response(data, mimetype="image/jpeg", headers={"Cache-Control": "no-store"}) if data else (
                jsonify(ok=False, error="no cover"), 404)
        p = finish.current_cover(state_dir, h)
        return send_file(p, mimetype="image/jpeg", max_age=600) if os.path.exists(p) else (jsonify(ok=False, error="no cover"), 404)

    @app.post("/api/intake/artwork")
    def intake_artwork_answer():
        """{"ids": [...] or "all"}: no custom artwork; {"id", "src", "rel"}: an image from an artwork source.
        For a book of the bulk import scan (id "bulk:...") no custom artwork takes your image off again."""
        from . import artsources
        body = request.get_json(silent=True) or {}
        waiting = {r["hash"] for r in _waiting_art() if not r["answer"]}
        ids = [body["id"]] if body.get("id") else sorted(waiting) if body.get("ids") == "all" else [str(i) for i in body.get("ids") or []]
        ids = [i for i in ids if i in waiting or i.startswith("bulk:") and _art_row(i)]
        if not ids:
            return jsonify(ok=False, error="that download isn't waiting for artwork any more"), 404
        try:
            if body.get("src"):
                src, rel = str(body["src"]), str(body.get("rel") or "")
                with open(artsources.source_path(load(config_path).settings, src, rel), "rb") as f:
                    finish.answer(state_dir, ids[0], f.read(), src, rel)
                ids = ids[:1]
            else:
                for i in ids:
                    (finish.forget if i.startswith("bulk:") else finish.answer)(state_dir, i)
        except (ValueError, OSError, ConfigError) as e:
            return jsonify(ok=False, error=str(e)), 400
        return jsonify(ok=True, answered=len(ids), started=_import_answered(ids[0]))

    @app.post("/api/intake/artwork/upload")
    def intake_artwork_upload():
        """The image itself is the request's body; ?id= is the download."""
        h = request.args.get("id", "")
        if not _art_row(h):
            return jsonify(ok=False, error="that download isn't waiting for artwork any more"), 404
        if (request.content_length or 0) > finish.MAX_IMAGE:
            return jsonify(ok=False, error="the image is larger than 40 MB"), 413
        try:
            finish.answer(state_dir, h, request.get_data())
        except (ValueError, OSError) as e:
            return jsonify(ok=False, error=str(e)), 400
        return jsonify(ok=True, answered=1, started=_import_answered(h))

    # ---- artwork found online (onlineart.py)
    @app.get("/api/artwork/online")
    def artwork_online():
        from . import onlineart
        q = request.args
        try:
            return jsonify(ok=True, filter=onlineart.replaces_banners(load(config_path).settings), **onlineart.search(q.get("title", ""), q.get("author", ""), q.get("asin", ""), q.get("region", "us")))
        except (ValueError, ConfigError) as e:
            return jsonify(ok=False, error=str(e)), 400

    @app.post("/api/artwork/online")
    def artwork_online_use():
        """Download an image ({"url"}) into the artwork folder and use it for a waiting download or a book of the bulk
        import scan ({"id"}), or a book in
        your library ({"target"}: a key from /api/artwork/books)."""
        from . import artsources, onlineart
        body = request.get_json(silent=True) or {}
        h, target, url = str(body.get("id") or ""), str(body.get("target") or ""), str(body.get("url") or "")
        try:
            settings = load(config_path).settings
            if h:
                row = _art_row(h)
                if not row:
                    return jsonify(ok=False, error="that download isn't waiting for artwork any more"), 404
                m = row.get("match") or {}
                author, title, asin = (row.get("authors") or [""])[0], row.get("title") or row["name"], m.get("asin") if m.get("sure") else ""
            else:
                b = _target(target)
                if not b:
                    return jsonify(ok=False, error="that book isn't in your library any more"), 404
                author, title, asin = (b.get("authors") or [""])[0], b["title"], b.get("asin") or ""
            if settings["dry_run"]:
                return jsonify(ok=False, error="dry run is on: nothing is downloaded or changed"), 409
            data = onlineart.fetch(url)
            if onlineart.replaces_banners(settings):
                data = onlineart.without_banner(data, settings, title, author, asin or "")
            src, rel = onlineart.save(settings, data, author, title, asin)
            if h:
                finish.answer(state_dir, h, data, src, rel)
                return jsonify(ok=True, saved=rel, started=_import_answered(h))
            if b["kind"] == "ebook":
                if not src:
                    return jsonify(ok=False, error="set up an artwork source with Rename on apply first (Covers page)"), 400
                pair = [{"src": src, "rel": rel, "target": target}]
                job = lambda cfg, api, state, n: artsources.apply(api, cfg, state, pair, False)
            else:
                job = lambda cfg, api, state, n: artsources.set_image(api, cfg, state, target, data, src, rel)
        except (ValueError, OSError, ConfigError, ABSError, requests.RequestException) as e:
            return jsonify(ok=False, error=str(e)), 400
        return jsonify(ok=True, saved=rel or "", started=runner.start_job("artwork: set 1 cover", job, wait=True))

    def _target(key):
        from . import artsources
        cfg = load(config_path)
        return artsources.find_target(ABS(cfg.url, cfg.token, timeout=30), cfg, state_dir, key)

    @app.post("/api/artwork/upload")
    def artwork_upload():
        """The image itself is the request's body; ?target= is the audiobook (a key from /api/artwork/books or /plain)."""
        from . import artsources, onlineart
        target, data = request.args.get("target", ""), None
        if (request.content_length or 0) > finish.MAX_IMAGE:
            return jsonify(ok=False, error="the image is larger than 40 MB"), 413
        try:
            settings, data = load(config_path).settings, request.get_data()
            finish.image_ext(data)
            t = _target(target)
            if not t or t["kind"] != "audio":
                return jsonify(ok=False, error="that audiobook isn't in your library any more"), 404
            if settings["dry_run"]:
                return jsonify(ok=False, error="dry run is on: nothing is changed"), 409
            src, rel = onlineart.save(settings, data, (t.get("authors") or [""])[0], t["title"], t.get("asin") or "")
        except (ValueError, OSError, ConfigError, ABSError) as e:
            return jsonify(ok=False, error=str(e)), 400
        return jsonify(ok=True, started=runner.start_job(
            "artwork: set 1 cover", lambda cfg, api, state, n: artsources.set_image(api, cfg, state, target, data, src, rel), wait=True))

    # ---- audiobooks without custom artwork
    last_clean = {}

    @app.get("/api/artwork/plain")
    def artwork_plain():
        """Audiobooks without custom artwork: ?q= words, banner=1 only those with a store's banner, offset, limit, fresh=1."""
        from . import artsources
        from .onlineart import replaces_banners
        a = request.args
        try:
            cfg = load(config_path)
            out = artsources.plain_books(ABS(cfg.url, cfg.token, timeout=60), cfg, state_dir, a.get("q", ""), a.get("banner") == "1",
                                         max(0, int(a.get("offset", 0))), max(1, min(int(a.get("limit", 24)), 200)), a.get("fresh") == "1")
        except (ValueError, ConfigError, ABSError) as e:
            return jsonify(ok=False, error=str(e)), 400
        return jsonify(ok=True, filter=True, replace=replaces_banners(cfg.settings), last_clean=last_clean or None, **out)

    @app.post("/api/artwork/banners")
    def artwork_banners():
        from . import artsources
        if not runner.start_job("artwork: look for store banners", lambda cfg, api, state, n: artsources.find_banners(api, cfg, state.dir)):
            return jsonify(ok=False, error="a run is in progress; try again when it's done"), 409
        return jsonify(ok=True)

    @app.post("/api/artwork/clean")
    def artwork_clean():
        """{"targets": [...]} or {"all": true} (every audiobook found with a banner): clean the covers they have now."""
        from . import artsources
        body = request.get_json(silent=True) or {}
        keys = [str(k) for k in body.get("targets") or []][:5000]
        if not keys and body.get("all") is not True:
            return jsonify(ok=False, error="pick the books"), 400

        def job(cfg, api, state, n):
            ks = keys or [r["target"] for r in artsources.plain_books(api, cfg, state.dir, banner=True, limit=10**6, fresh=True)["books"]]
            dry = cfg.settings["dry_run"]
            c, s_, f = artsources.clean_covers(api, cfg, state, ks, dry)
            last_clean.clear()
            last_clean.update(at=time.time(), changed=c, same=s_, failed=f, dry_run=dry)
        return jsonify(ok=True, started=runner.start_job(f"artwork: clean {len(keys) or 'all'} cover(s)", job, wait=True))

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

    @app.get("/api/folders/conflicts/compare")
    def conflict_compare():
        """Compare the two copies of a book whose folder was taken."""
        from .conflicts import ConflictError, compare
        try:
            return jsonify(ok=True, **compare(load(config_path), State(state_dir), request.args.get("id", "")))
        except (ConflictError, ABSError, ConfigError) as e:
            return jsonify(ok=False, error=str(e)), 400

    @app.post("/api/folders/conflicts/resolve")
    def conflict_resolve():
        """keep: new (the review copy replaces the library copy) or old (remove the review copy)."""
        from .conflicts import ConflictError, resolve
        body = request.get_json(silent=True) or {}
        if not runner._lock.acquire(blocking=False):
            return jsonify(ok=False, error="a run is in progress; try again in a moment"), 409
        try:
            cfg = load(config_path)
            msg = resolve(cfg, State(state_dir), str(body.get("id", "")), str(body.get("keep", "")),
                          cfg.settings["dry_run"])
            return jsonify(ok=True, message=msg)
        except (ConflictError, ABSError, ConfigError, OSError) as e:
            return jsonify(ok=False, error=str(e)), 400
        finally:
            runner._lock.release()

    @app.post("/api/metadata/suggestions/<any(apply, dismiss):action>")
    def match_suggestions(action):
        """Apply suggested Audible editions (match each book to it, details replaced) or dismiss them.
        Body: {"ids": [...] or "all", "dry_run": bool (default: settings.dry_run)}."""
        from .lengths import apply_suggestions, dismiss_suggestions, load_suggestions
        body = request.get_json(silent=True) or {}
        live = {k for k, v in load_suggestions(state_dir).items() if not v.get("dismissed")}
        ids = live if body.get("ids") == "all" else [str(i) for i in (body.get("ids") or []) if str(i) in live]
        if not ids:
            return jsonify(ok=False, error="no such suggestion"), 404
        if action == "dismiss":
            if not runner._lock.acquire(blocking=False):
                return jsonify(ok=False, error="a run is in progress; try again in a moment"), 409
            try:
                return jsonify(ok=True, dismissed=dismiss_suggestions(state_dir, ids))
            finally:
                runner._lock.release()
        dry = body.get("dry_run")
        ids = sorted(ids)

        def job(cfg, api, state, notifier):
            d = cfg.settings.get("dry_run", False) if dry is None else bool(dry)
            api.dry_run = d
            mc = {}
            for lc in cfg.libraries.values():
                mc = ((lc.metadata or {}).get("match") or {}) or mc
            done, failed = apply_suggestions(api, state_dir, ids, d, bool(mc.get("override_cover", False)))
            log.info("suggestions: %s%d applied, %d failed", "[dry-run] " if d else "", done, failed)
        label = f"apply {len(ids)} match suggestion(s)" + (" (dry run)" if dry else "")
        if not runner.start_job(label, job):
            return jsonify(ok=False, error="a run is already in progress"), 409
        return jsonify(ok=True, started=label)

    @app.post("/api/folders/review/dismiss")
    def folder_review_dismiss():
        """Take a book off the folder review list (it stays where it is)."""
        body = request.get_json(silent=True) or {}
        if not runner._lock.acquire(blocking=False):
            return jsonify(ok=False, error="a run is in progress; try again in a moment"), 409
        try:
            st = State(state_dir)
            if st.data.setdefault("folder_review", {}).pop(str(body.get("id", "")), None) is None:
                return jsonify(ok=False, error="not on the review list"), 404
            st.save()
            return jsonify(ok=True)
        finally:
            runner._lock.release()

    # ------------------------------------------------------------ wanted --
    @app.get("/api/wanted")
    def wanted_list():
        from .watch import follow_rows
        st = State(state_dir).data
        watched = []
        try:
            cfg = load(config_path)
            for lib, lc in cfg.libraries.items():
                watched += [{"library": lib, "series": str(x)} for x in (lc.watch or {}).get("series") or []]
        except Exception:                                   # a broken config doesn't hide the list
            pass
        return jsonify(wanted=wanted.rows(st), follow=follow_rows(st), watched=watched)

    @app.post("/api/follow")
    def follow_add():
        """Follow a series: its future books go on the wanted list by themselves (search step)."""
        from .watch import follow
        body = request.get_json(silent=True) or {}
        lib = str(body.get("library") or "")
        if not lib:
            return jsonify(ok=False, error="no library"), 400
        return _edit_wanted(lambda state: {"follow": follow(state, lib, str(body.get("asin") or ""),
                                                            str(body.get("title") or ""), str(body.get("source") or "web"),
                                                            body.get("unnumbered"))})

    @app.get("/api/logging")
    def logging_get():
        from . import verbose
        return jsonify(ok=True, **verbose.status(os.path.dirname(os.path.abspath(config_path))))

    @app.post("/api/logging")
    def logging_set():
        from . import verbose
        on = bool((request.get_json(silent=True) or {}).get("verbose"))
        return jsonify(ok=True, **verbose.set_verbose(os.path.dirname(os.path.abspath(config_path)), on))

    @app.get("/api/collections/abs")
    def collections_abs():
        """Every collection in Audiobookshelf for the libraries in the config, and who made it."""
        from .collections import universe_rules
        try:
            cfg = load(config_path)
            api = ABS(cfg.url, cfg.token, timeout=cfg.settings["request_timeout"], dry_run=True)
            st = State(state_dir)
            out = []
            for lib in api.libraries():
                if lib["name"] not in cfg.libraries:
                    continue
                managed = st.collections(lib["id"])
                kept = {v.get("id") for v in (st.data.get("lists") or {}).get(lib["name"], {}).values() if v.get("id")}
                uirules = (st.data.get("ui_rules") or {}).get(lib["name"]) or {}
                lc = cfg.libraries[lib["name"]]
                uni = universe_rules(st.data, lib["name"])
                for c in api.collections(lib["id"]):
                    m = managed.get(c.get("name"))
                    rule = ("universe" if c.get("name") in uni else "config" if c.get("name") in (lc.collections or {})
                            else "web" if c.get("name") in uirules else "dynamic" if m else "")
                    out.append({"library": lib["name"], "name": c.get("name") or "", "books": len(c.get("books") or []),
                                "description": c.get("description") or "",
                                "made_by": ("shelfkeeper, adopted" if m.get("adopted") else "shelfkeeper") if m
                                else "you, kept here" if c.get("id") in kept else "you (in ABS)",
                                "rule": rule, "updated": (c.get("lastUpdate") or 0) / 1000 or None})
            return jsonify(ok=True, collections=sorted(out, key=lambda c: (c["library"], c["name"].lower())))
        except (ConfigError, ABSError) as e:
            return jsonify(ok=False, error=str(e)), 502
        except requests.RequestException as e:
            return jsonify(ok=False, error=f"Audiobookshelf didn't answer: {e}"), 502

    @app.post("/api/collections/universe")
    def universe_add():
        """Make a collection of every book of a series universe (Collections page -> Suggested collections).
        It's created in ABS by the next collections step (not in dry run)."""
        body = request.get_json(silent=True) or {}
        lib, name = str(body.get("library") or ""), " ".join(str(body.get("name") or "").split())
        series = [str(x) for x in body.get("series") or [] if str(x).strip()]
        if not lib or not name or not series:
            return jsonify(ok=False, error="library, name and series are needed"), 400

        def go(state):
            u = state.data.setdefault("universes", {}).setdefault(lib, {})
            u[name] = {"series": sorted(set(series)), "asin": str(body.get("asin") or ""), "added": time.time()}
        return _edit_wanted(go)

    @app.post("/api/collections/universe/remove")
    def universe_remove():
        body = request.get_json(silent=True) or {}
        lib, name = str(body.get("library") or ""), str(body.get("name") or "")

        def go(state):
            (state.data.get("universes") or {}).get(lib, {}).pop(name, None)
        return _edit_wanted(go)

    @app.post("/api/follow/remove")
    def follow_remove():
        from .watch import unfollow
        body = request.get_json(silent=True) or {}
        return _edit_wanted(lambda state: unfollow(state, str(body.get("library") or ""), str(body.get("asin") or "")))

    def _edit_wanted(fn):
        if not runner._lock.acquire(blocking=False):          # never edit state.json during a run
            return jsonify(ok=False, error="a run is in progress; try again in a moment"), 409
        try:
            state = State(state_dir)
            out = fn(state)
            state.save()
            return jsonify(ok=True, **(out or {}))
        except (KeyError, ValueError) as e:
            return jsonify(ok=False, error=str(e).strip("'")), 400
        finally:
            runner._lock.release()

    # ------------------------------------------------------- suggestions --
    @app.get("/api/suggestions")
    def suggestions_list():
        from . import suggest
        st = State(state_dir).data
        return jsonify(ok=True, **suggest.view(st, _with_wanted(missing_rows(st), st.get("wanted") or {})))

    @app.post("/api/suggestions/refresh")
    def suggestions_refresh():
        """Rebuild one library's suggestions now (reads ABS and Audible's catalog; about half a minute)."""
        from . import booksearch, suggest
        from .items import Book
        lib = str((request.get_json(silent=True) or {}).get("library") or "")
        if not runner._lock.acquire(blocking=False):
            return jsonify(ok=False, error="a run is in progress; try again in a moment"), 409
        try:
            cfg = load(config_path)
            lc = cfg.libraries.get(lib)
            if lc is None:
                return jsonify(ok=False, error=f"no library '{lib}' in the config"), 400
            api = ABS(cfg.url, cfg.token, timeout=cfg.settings["request_timeout"], dry_run=True)
            lid = next((x["id"] for x in api.libraries() if x["name"] == lib), None)
            if lid is None:
                return jsonify(ok=False, error=f"Audiobookshelf has no library '{lib}'"), 400
            books = [Book.from_api(it) for it in api.items(lid)]
            region, lang = booksearch.library_settings(lc)
            state = State(state_dir)
            data = suggest.build(state, lib, books, region, lang)
            state.save()
            return jsonify(ok=True, because=len(data["because"]), authors=len(data["authors"]))
        except (ConfigError, ABSError) as e:
            return jsonify(ok=False, error=str(e)), 400
        except requests.RequestException as e:
            return jsonify(ok=False, error=f"Audible's catalog didn't answer: {e}"), 502
        finally:
            runner._lock.release()

    @app.post("/api/suggestions/dismiss")
    def suggestions_dismiss():
        from . import suggest
        body = request.get_json(silent=True) or {}
        lib, asins = str(body.get("library") or ""), body.get("asins") or [body.get("asin")]
        return _edit_wanted(lambda state: [suggest.dismiss(state, lib, str(a)) for a in asins if a] and None)

    @app.post("/api/suggestions/undismiss")
    def suggestions_undismiss():
        lib = str((request.get_json(silent=True) or {}).get("library") or "")

        def go(state):
            (state.data.setdefault("suggestions", {}).setdefault(lib, {}))["dismissed"] = []
        return _edit_wanted(go)

    @app.get("/api/wanted/calendar.ics")
    def wanted_calendar():
        return Response(wanted.ics(State(state_dir).data), mimetype="text/calendar",
                        headers={"Content-Disposition": 'inline; filename="shelfkeeper-releases.ics"'})

    @app.get("/api/wanted/search")
    def wanted_search():
        """Audible's catalog by title, author or series, marked with what the library has and what's listed."""
        from . import booksearch
        from .items import Book
        lib, kind, q, sasin = (request.args.get(k, "") for k in ("library", "by", "q", "series"))
        try:
            cfg = load(config_path)
            lc = cfg.libraries.get(lib)
            if lc is None:
                return jsonify(ok=False, error=f"no library '{lib}' in the config"), 400
            region, lang = booksearch.library_settings(lc)
            results, note = booksearch.search(kind, q, region, lang, series_asin=sasin.strip())
            api = ABS(cfg.url, cfg.token, timeout=cfg.settings["request_timeout"], dry_run=True)

            def books():
                lid = next((x["id"] for x in api.libraries() if x["name"] == lib), None)
                return [Book.from_api(it) for it in api.items(lid)] if lid else []
            asins, titles = booksearch.owned(lib, books)
            booksearch.mark(results, State(state_dir), lib, asins, titles)
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400
        except (ConfigError, ABSError) as e:
            return jsonify(ok=False, error=str(e)), 400
        except requests.RequestException as e:
            return jsonify(ok=False, error=f"Audible's catalog didn't answer: {e}"), 502
        return jsonify(ok=True, results=results, note=note, region=region, language=lang)

    def _wanted_book(b):
        return {"asin": str(b.get("asin") or "").strip(), "title": str(b.get("title") or "").strip(),
                "authors": wanted.book_authors(b), "series": str(b.get("series") or "").strip(),
                "sequence": str(b.get("sequence") or "").strip(), "release_date": str(b.get("release_date") or "")}

    @app.post("/api/wanted")
    def wanted_add():
        """One book ({book}) or several ({books: [...]}, e.g. every search result you don't have)."""
        body = request.get_json(silent=True) or {}
        lib = str(body.get("library") or "")
        many = isinstance(body.get("books"), list)
        books = [_wanted_book(b) for b in (body["books"] if many else [body.get("book") or {}]) if isinstance(b, dict)]
        try:
            if lib not in load(config_path).libraries:
                return jsonify(ok=False, error=f"no library '{lib}' in the config"), 400
        except ConfigError as e:
            return jsonify(ok=False, error=str(e)), 400
        if not books or any(not b["title"] for b in books):
            return jsonify(ok=False, error="give the book's title"), 400
        source = str(body.get("source") or "added by hand")

        def go(state):
            out = []
            for book in books:
                k, e, new = wanted.add(state, lib, book, source)
                if new:
                    log.info("[%s] wanted: added '%s'", lib, book["title"])
                out.append({"key": k, "new": new, "status": e["status"]})
            return {"added": sum(1 for o in out if o["new"]), "books": out} if many else out[0]
        return _edit_wanted(go)

    @app.post("/api/wanted/<any(skip, unskip, remove):action>")
    def wanted_action(action):
        body = request.get_json(silent=True) or {}
        lib, key = str(body.get("library") or ""), str(body.get("key") or "")
        return _edit_wanted(lambda state: wanted.set_status(state, lib, key, action))

    # ------------------------------------------------------- bulk import --
    @app.get("/api/import")
    def import_state():
        scan, given = bulk.BULK.snapshot(), finish.answers(state_dir)
        for r in (scan or {}).get("rows", []):
            r["key"] = bulk.key_of(scan, r)
            r["artwork"] = (given.get(r["key"]) or {}).get("at") or 0        # when you chose an image, 0 = none
        return jsonify(scan=scan, error=bulk.BULK.error, busy=runner.busy, progress=bulk.BULK.progress)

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
        mode = str(body.get("mode") or "hardlink")
        dry = bool(body.get("dry_run", True))
        to_m4b = bool(body.get("convert", False))
        if not ids:
            return jsonify(ok=False, error="tick the books to import"), 400
        if mode not in bulk.MODES:
            return jsonify(ok=False, error="unknown mode"), 400
        label = f"bulk import: {len(ids)} books ({mode}{', to m4b' if to_m4b else ''})" + (" (dry run)" if dry else "")
        if not runner.start_job(label, lambda cfg, api, state, n: bulk.run_import(api, cfg, state, ids, mode, dry, n,
                                                                                   to_m4b)):
            return jsonify(ok=False, error="a run is in progress; try again when it's done"), 409
        return jsonify(ok=True)

    # ----------------------------------------------------------- history --
    @app.get("/api/overview")
    def overview():
        """One status per function for the Overview page: ok (green), bad (red, with its recent errors) or off."""
        from .lengths import load_suggestions
        try:
            cfg = load(config_path)
            cfg_err = None
        except ConfigError as e:
            cfg, cfg_err = None, str(e)
        st = State(state_dir).data
        libs = list(cfg.libraries.values()) if cfg else []
        has = lambda attr: any(getattr(l, attr) for l in libs)
        now = time.time()
        # Audiobookshelf reachable? checked at most once a minute
        if cfg and now - abs_check["at"] > 60:
            try:
                n = len(ABS(cfg.url, cfg.token, timeout=10).libraries())
                abs_check.update(ok=True, detail=f"{cfg.url} - {n} libraries")
            except (ABSError, Exception) as e:  # noqa: BLE001
                abs_check.update(ok=False, detail=f"{cfg.url}: {str(e)[:200]}")
            abs_check["at"] = now
        jobs = {j["id"]: j for j in runner.jobs()}
        running = runner.current or {}

        def ago(t):
            if not t:
                return "never"
            m = int((now - t) / 60)
            return "just now" if m < 1 else f"{m} min ago" if m < 60 else f"{m // 60} h ago" if m < 2880 else f"{m // 1440} days ago"

        intake_rows = intake_history(st)
        review = sum(1 for r in intake_rows if r.get("status") == "review")
        given = finish.answers(state_dir)
        art = sum(1 for r in intake_rows if r.get("status") == "artwork" and r["hash"] not in given)
        eb_review = sum(1 for v in (st.get("ebook_intake") or {}).values() if v.get("status") == "review")
        from . import artsources
        try:
            covers_review = artsources.to_review(state_dir)
        except (OSError, KeyError, ValueError):
            covers_review = 0
        sugg = sum(1 for v in load_suggestions(state_dir).values() if not v.get("dismissed"))
        unmatched = sum(1 for v in (st.get("matches") or {}).values() if v.get("result") == "unmatched")
        folder_review = len(st.get("folder_review") or {})
        moves = 0
        ml = os.path.join(state_dir, "moves.jsonl")
        if os.path.exists(ml):
            with open(ml, encoding="utf-8") as f:
                moves = sum(1 for line in f if line.strip())
        cols = sum(len(c) for c in (st.get("collections") or {}).values())
        # collections made on the Collections page (hand-picked, rules, universes) count as switched on too
        names = {getattr(l, "name", None) for l in libs} | set(cfg.libraries if cfg else [])
        web_cols = any((st.get(k) or {}).get(n) for k in ("lists", "ui_rules", "universes") for n in names)
        wanted_rows = wanted.rows(st)
        missing = missing_rows(st)
        targets = 0
        if cfg:
            try:
                targets = len(Notifier(cfg.settings.get("notifications")).targets)
            except Exception:  # noqa: BLE001
                targets = 0
        last_job = lambda jid: (jobs.get(jid) or {}).get("last")
        li = runner.last_intake

        def step_line(step):
            j = last_job(step) or (runner.last if runner.last and step in (jobs.get("run") or {}).get("steps", []) else None)
            sched = jobs.get(step)
            how = "on command" if (sched and sched.get("manual")) else \
                ("in the scheduled run" if step in (jobs.get("run") or {}).get("steps", []) else "own schedule")
            return f"{how} - last {ago(j['finished']) if j else 'never'}"

        info = {
            "intake": (has("intake"), (f"checks every {jobs['intake']['every']} min - last check {ago(li['finished']) if li else 'never'}"
                                       if "intake" in jobs else "not set up"),
                       {"waiting for review": review, "waiting for your artwork": art}, li and li.get("result") not in (None, "ok")),
            "metadata": (has("metadata") or has("authors"), "on command (Fix metadata)",
                         {"match suggestions": sugg, "with no match": unmatched}, False),
            "folders": (has("folders"), "on command (Fix folders)",
                        {"in the review folder": folder_review, "folders moved": moves}, False),
            "files": (has("files"), step_line("files"), {}, False),
            "collections": (has("collections") or has("dynamic_collections") or web_cols, step_line("collections"),
                            {"collections managed": cols}, False),
            "covers": (bool(libs), step_line("covers"), {"images to review": covers_review, "covers changed": len(st.get("covers") or {})}, False),
            "missing": (bool(libs), step_line("missing"),
                        {"series with missing books": len(missing),
                         "suggestions": sum(len(v.get("because") or []) for v in (st.get("suggestions") or {}).values())}, False),
            "wanted": (bool(libs), "your list - nothing is downloaded",
                       {"wanted": sum(1 for r in wanted_rows if r.get("status") == "wanted"),
                        "not out yet": sum(1 for r in wanted_rows if r.get("status") == "waiting")}, False),
            "import": (bool(libs), "a mounted folder, on command", {}, False),
            "ebooks": (bool(cfg and cfg.ebooks), _ebook_line(cfg, st, jobs, ago),
                       {"waiting for review": sum(1 for v in (st.get("ebook_intake") or {}).values()
                                                  if v.get("status") == "review"),
                        **{k: v for k, v in ((st.get("ebooks") or {}).get("checks") or {}).get("counts", {}).items()
                           if k in ("dead", "unlisted")}}, False),
            "notifications": (targets > 0, f"{targets} agent(s)" if targets else "no agents set up", {}, False),
            "runs": (bool(cfg), (f"last {runner.last['label']}: {runner.last['result']}, {ago(runner.last['finished'])}"
                                 if runner.last else "no run since start"),
                     {}, runner.last and runner.last.get("result") != "ok"),
        }
        busy_steps = set((jobs.get(running.get("job")) or {}).get("steps", [])) if running else set()
        out = []
        for fid, (label, _) in health.FUNCTIONS.items():
            on, line, counts, failed = info[fid]
            errs = errlog.recent(fid)
            status = "bad" if (errs or failed) else "off" if not on else "ok"
            if not on:
                line = "not set up (see Settings → Config file)"
            if running and status == "ok" and (fid == "runs" or fid in busy_steps):
                status = "run"
            out.append({"id": fid, "label": label, "status": status, "line": line,
                        "counts": {k: v for k, v in counts.items() if v}, "errors": errs[:10],
                        "error_count": len(errs)})
        waiting = [{"id": i, "n": n, "what": w} for i, n, w in (
            ("intake", art, "waiting for your choice of artwork"), ("intake", review, "to review: already in the library, or no audio files"),
            ("ebooks", eb_review, "to review: already in your ebook library"),
            ("metadata", sugg, "with a better matching edition"), ("folders", folder_review, "in the review folder"),
            ("covers", covers_review, "matched to a book: set or dismiss")) if n]
        return jsonify(
            functions=out, waiting=waiting,
            abs={"ok": abs_check["ok"], "detail": abs_check["detail"]} if cfg else {"ok": False, "detail": "config error"},
            config={"ok": cfg_err is None, "error": cfg_err, "dry_run": cfg.settings["dry_run"] if cfg else None},
            running=runner.current, next_run=runner.next_run, version=__version__)

    @app.get("/api/stats")
    def stats_page():
        """The Statistics page: built in the background and kept 30 minutes (?refresh=1 rebuilds)."""
        from . import stats
        try:
            load(config_path)
        except ConfigError as e:
            return jsonify(ok=False, error=str(e)), 400
        r = stats.get(lambda: load(config_path), lambda: State(state_dir).data,
                      refresh=request.args.get("refresh") == "1")
        return jsonify(ok=True, **r)

    @app.get("/api/ebooks")
    def ebooks_page():
        """The Ebooks page: the last library check, ebook downloads, and the settings in use."""
        from . import ebooks
        try:
            cfg = load(config_path)
        except ConfigError as e:
            return jsonify(ok=False, error=str(e)), 400
        ec = cfg.ebooks or {}
        st = State(state_dir).data
        ic = ec.get("intake") or {}
        return jsonify(ok=True, configured=bool(ec), library=ec.get("library"), ingest_folder=ec.get("ingest_folder"),
                       cwa_url=ec.get("cwa_url"), intake=bool(ic) and ic.get("enabled", True) is not False,
                       category=ic.get("category", ebooks.INTAKE_DEFAULTS["category"]) if ic else None,
                       checks=(st.get("ebooks") or {}).get("checks"),
                       downloads=ebooks.history(st)[:300])

    @app.get("/api/ebooks/pending")
    def ebooks_pending():
        from . import ebooks
        try:
            cfg = load(config_path)
        except ConfigError as e:
            return jsonify(ok=False, error=str(e)), 400
        if not (cfg.ebooks or {}).get("intake"):
            return jsonify(ok=True, configured=False, downloads=[])
        try:
            return jsonify(ok=True, configured=True, downloads=ebooks.pending(cfg.ebooks, State(state_dir)))
        except (IntakeError, OSError) as e:
            return jsonify(ok=False, configured=True, downloads=[], error=str(e))

    @app.post("/api/ebooks/resolve")
    def ebooks_resolve():
        from . import ebooks
        body = request.get_json(silent=True) or {}
        if not runner._lock.acquire(blocking=False):
            return jsonify(ok=False, error="a run is in progress; try again in a moment"), 409
        try:
            ebooks.resolve(load(config_path), State(state_dir), str(body.get("hash", "")), str(body.get("action", "")))
            return jsonify(ok=True)
        except (IntakeError, ConfigError) as e:
            return jsonify(ok=False, error=str(e)), 400
        finally:
            runner._lock.release()

    # -------------------------------------------------- your collections --
    book_cache = {}

    def _lib_books(cfg, lib_name, fresh=False):
        """[Book] of one ABS library, cached 2 minutes for the Collections page."""
        from .items import Book
        hit = book_cache.get(lib_name)
        if hit and not fresh and time.time() - hit[0] < 120:
            return hit[1]
        api_ = ABS(cfg.url, cfg.token, timeout=cfg.settings["request_timeout"], dry_run=True)
        lib = next((l for l in api_.libraries() if l["name"] == lib_name), None)
        if lib is None:
            raise ConfigError(f"library '{lib_name}' not found in Audiobookshelf")
        from .items import mark_finished
        books = mark_finished(api_, [b for b in (Book.from_api(i) for i in api_.items(lib["id"])) if not b.missing])
        book_cache[lib_name] = (time.time(), books)
        return books

    def _brief(b):
        return {"id": b.id, "title": b.title, "authors": b.authors, "asin": b.asin or "",
                "series": ", ".join(f"{s.name}{' #' + s.sequence if s.sequence else ''}" for s in b.series[:2]),
                "cover": bool(b.cover_path)}

    @app.get("/api/lists")
    def lists_view():
        from . import lists as L
        try:
            cfg = load(config_path)
        except ConfigError as e:
            return jsonify(ok=False, error=str(e)), 400
        lib = request.args.get("library") or next(iter(cfg.libraries), "")
        st = State(state_dir).data
        out, err = [], None
        try:
            by_id = {b.id: b for b in _lib_books(cfg, lib)}
        except (ConfigError, ABSError, requests.RequestException) as e:
            by_id, err = {}, str(e)
        for name, l in sorted(L.lists(st, lib).items(), key=lambda kv: kv[0].lower()):
            items = [_brief(by_id[i]) if i in by_id else {"id": i, "title": "(not in the library any more)", "authors": []}
                     for i in l.get("items") or []]
            out.append({"name": name, "description": l.get("description") or "", "items": items,
                        "pending": l.get("pending") or [], "imported": bool(l.get("imported")),
                        "in_abs": bool(l.get("id")), "unsynced": not l.get("id") or (l.get("items") or []) != (l.get("base") or [])})
        rules = [{"name": n, **spec} for n, spec in sorted(L.ui_rules(st, lib).items(), key=lambda kv: kv[0].lower())]
        from .collections import _universe_books, universe_rules
        managed = {}
        for per_lib in (st.get("collections") or {}).values():   # keyed by ABS library id
            managed.update(per_lib)
        universes = [{"name": n, "series": u.get("series") or [],
                      "books": len(_universe_books(list(by_id.values()), u.get("series") or [], n)) if by_id else None,
                      "in_abs": n in managed}
                     for n, u in sorted(universe_rules(st, lib).items(), key=lambda kv: kv[0].lower())]
        return jsonify(ok=True, library=lib, libraries=list(cfg.libraries), lists=out, rules=rules, universes=universes,
                       config_rules=sorted((cfg.libraries.get(lib).collections or {}) if lib in cfg.libraries else []),
                       forgotten=(st.get("lists_forgotten") or {}).get(lib, []),
                       dry_run=cfg.settings["dry_run"], error=err)

    @app.get("/api/lists/books")
    def lists_books():
        from .ebooks import fold
        try:
            cfg = load(config_path)
            books = _lib_books(cfg, request.args.get("library") or next(iter(cfg.libraries), ""))
        except (ConfigError, ABSError, requests.RequestException) as e:
            return jsonify(ok=False, error=str(e)), 400
        words = fold(request.args.get("q", "")).split()
        if not words:
            return jsonify(ok=True, books=[])
        hits = [b for b in books if all(w in fold(f"{b.title} {' '.join(b.authors)} {' '.join(s.name or '' for s in b.series)} {b.asin or ''}")
                                        for w in words)]
        return jsonify(ok=True, books=[_brief(b) for b in hits[:50]], more=len(hits) > 50)

    @app.post("/api/collections/preview")
    def collections_preview():
        from . import lists as L
        from .collections import _finish, _single_series
        from .items import matches
        body = request.get_json(silent=True) or {}
        spec = body.get("spec") or {}
        try:
            cfg = load(config_path)
            L.check_rule(body.get("name") or "preview", spec, ConfigError)
            books = _lib_books(cfg, body.get("library") or next(iter(cfg.libraries), ""))
        except (ConfigError, ABSError, requests.RequestException) as e:
            return jsonify(ok=False, error=str(e)), 400
        sel = [b for b in books if matches(b, spec.get("filter"))]
        d = _finish(sel, spec, _single_series(spec.get("filter")), {"value": body.get("name") or ""})
        by_id = {b.id: b for b in sel}
        return jsonify(ok=True, count=len(d.ids), minimum=d.minimum, description=d.description,
                       books=[_brief(by_id[i]) for i in d.ids[:60]])

    def _lists_job(label, lib_name, edit, kind="list", names=None):
        """Run edit(state, owned) under the run lock, then sync that library's collections with ABS."""
        from . import lists as L
        from .collections import sync_collections
        from .items import Book

        def job(cfg, api, state, notifier):
            dry = cfg.settings.get("dry_run", False)
            api.dry_run = dry
            lib = next((l for l in api.libraries() if l["name"] == lib_name), None)
            if lib is None or lib_name not in cfg.libraries:
                raise ConfigError(f"library '{lib_name}' isn't in both the config and Audiobookshelf")
            from .items import mark_finished
            books = mark_finished(api, [b for b in (Book.from_api(i) for i in api.items(lib["id"])) if not b.missing])
            owned = (*L._owned(books), {b.id for b in books})
            edit(api, lib, state, owned, dry)
            state.save()                            # your edit is kept even in dry run; ABS follows dry run
            if kind == "rule":
                rule_names = sync_collections(api, lib, books, cfg.libraries[lib_name], state, cfg.settings)
            else:
                from .collections import build_desired, universe_rules
                rule_names = set(build_desired(books, cfg.libraries[lib_name], universe_rules(state.data, lib_name),
                                               L.ui_rules(state.data, lib_name)))
            L.sync_lists(api, lib, books, state, rule_names, dry, only=names)
            state.save()
            book_cache.pop(lib_name, None)
        if not runner.start_job(label + (" (dry run)" if load(config_path).settings["dry_run"] else ""), job):
            return jsonify(ok=False, error="a run is in progress; try again in a moment"), 409
        return jsonify(ok=True, started=label)

    def _body_lib(body):
        cfg = load(config_path)
        lib = str(body.get("library") or next(iter(cfg.libraries), ""))
        if lib not in cfg.libraries:
            raise ConfigError(f"library '{lib}' isn't in the config")
        return cfg, lib

    @app.post("/api/lists/save")
    def lists_save():
        """Create or change one of your collections. {library, kind: list|rule, name, old_name, description, spec}."""
        from . import lists as L
        body = request.get_json(silent=True) or {}
        try:
            cfg, lib = _body_lib(body)
            name = str(body.get("name") or "").strip()
            old = str(body.get("old_name") or "").strip() or None
            kind = body.get("kind", "list")
            if not name:
                raise ConfigError("give the collection a name")
            if name in (cfg.libraries[lib].collections or {}):
                raise ConfigError(f"'{name}' is a collection in config.yml; pick another name")
            st = State(state_dir).data
            convert = kind == "rule" and bool(body.get("convert"))   # a hand-picked collection becomes a rule collection
            if convert and (not old or old not in L.lists(st, lib)):
                raise ConfigError(f"no hand-picked collection '{old}' to turn into a rule collection")
            if kind == "rule":
                spec = {k: v for k, v in (body.get("spec") or {}).items() if v not in (None, "", [])}
                if body.get("description") is not None:
                    spec["description"] = body["description"] or None
                    spec = {k: v for k, v in spec.items() if v is not None}
                L.check_rule(name, spec, ConfigError)
                if name != old and (name in L.ui_rules(st, lib) or name in L.lists(st, lib)):
                    raise ConfigError(f"you already have a collection called '{name}'")
                if convert and name in L.ui_rules(st, lib):
                    raise ConfigError(f"you already have a rule collection called '{name}'")
            else:
                if name != old and (name in L.lists(st, lib) or name in L.ui_rules(st, lib)):
                    raise ConfigError(f"you already have a collection called '{name}'")
                if old and old not in L.lists(st, lib):
                    raise ConfigError(f"no collection '{old}'")
        except ConfigError as e:
            return jsonify(ok=False, error=str(e)), 400

        def edit(api, library, state, owned, dry):
            if kind == "rule":
                rules = state.data.setdefault("ui_rules", {}).setdefault(lib, {})
                if convert:
                    # The same Audiobookshelf collection carries on, now filled by the rules. One you made in ABS
                    # (imported) stays adopted: removing the rule later never deletes it.
                    lst = L.lists(state.data, lib).pop(old)
                    if lst.get("id"):
                        if old != name:
                            api.update_collection(lst["id"], old, new_name=name)
                        state.collections(library["id"])[name] = {"id": lst["id"], "adopted": bool(lst.get("imported"))}
                    log.info("[%s] collection '%s' is a rule collection now%s", lib, name,
                             f" (was '{old}')" if old != name else "")
                elif old and old != name:
                    rules.pop(old, None)
                rules[name] = spec
                return
            ls = L.lists(state.data, lib)
            if old:
                lst = ls.pop(old)
                lst["description"] = str(body.get("description") or "")
                ls[name] = lst
            else:
                lst = ls.setdefault(name, L.new_list(str(body.get("description") or "")))
                L.add_books(lst, body.get("books") or [], owned)
        return _lists_job(f"collection '{name}': {'turn into rules' if convert else 'save' if old else 'create'}", lib, edit, kind,
                          None if kind == "rule" else [name])

    @app.post("/api/lists/add")
    def lists_add():
        """Add books to one of your collections (made if new). {library, name, books: [{item_id} | {asin, title,
        authors}], source}. Books not in the library wait until they are."""
        from . import lists as L
        body = request.get_json(silent=True) or {}
        try:
            cfg, lib = _body_lib(body)
            name = str(body.get("name") or "").strip()
            if not name:
                raise ConfigError("pick or name a collection")
            if name in (cfg.libraries[lib].collections or {}) or name in L.ui_rules(State(state_dir).data, lib):
                raise ConfigError(f"'{name}' is a rule collection; books can be added only to hand-picked ones")
            books = [b for b in body.get("books") or [] if isinstance(b, dict) and (b.get("item_id") or b.get("title"))][:500]
            if not books:
                raise ConfigError("no books to add")
        except ConfigError as e:
            return jsonify(ok=False, error=str(e)), 400
        for b in books:
            b.setdefault("source", body.get("source") or "")

        def edit(api, library, state, owned, dry):
            lst = L.lists(state.data, lib).setdefault(name, L.new_list(str(body.get("description") or "")))
            a, p = L.add_books(lst, books, owned)
            log.info("[%s] collection '%s': %d book(s) added, %d waiting until they're in the library", lib, name, a, p)
        return _lists_job(f"collection '{name}': add {len(books)} book(s)", lib, edit, "list", [name])

    @app.post("/api/lists/edit")
    def lists_edit():
        """{library, name, remove: [item ids], remove_pending: [index], move: {id, by}} on a hand-picked collection."""
        from . import lists as L
        body = request.get_json(silent=True) or {}
        try:
            cfg, lib = _body_lib(body)
            name = str(body.get("name") or "")
            if name not in L.lists(State(state_dir).data, lib):
                raise ConfigError(f"no collection '{name}'")
        except ConfigError as e:
            return jsonify(ok=False, error=str(e)), 400
        rm = {str(x) for x in body.get("remove") or []}
        rmp = {int(x) for x in body.get("remove_pending") or [] if str(x).isdigit()}
        mv = body.get("move") or {}

        def edit(api, library, state, owned, dry):
            lst = L.lists(state.data, lib)[name]
            lst["items"] = [i for i in lst["items"] if i not in rm]
            lst["pending"] = [p for i, p in enumerate(lst["pending"]) if i not in rmp]
            if mv.get("id") in lst["items"]:
                i = lst["items"].index(mv["id"])
                j = max(0, min(len(lst["items"]) - 1, i + int(mv.get("by") or 0)))
                lst["items"].insert(j, lst["items"].pop(i))
        return _lists_job(f"collection '{name}': edit", lib, edit, "list", [name])

    @app.post("/api/lists/delete")
    def lists_delete():
        """{library, name, kind: list|rule, mode: delete|forget}."""
        from . import lists as L
        body = request.get_json(silent=True) or {}
        try:
            cfg, lib = _body_lib(body)
        except ConfigError as e:
            return jsonify(ok=False, error=str(e)), 400
        name, kind, mode = str(body.get("name") or ""), body.get("kind", "list"), body.get("mode", "delete")
        st = State(state_dir).data
        if (kind == "rule" and name not in L.ui_rules(st, lib)) or (kind != "rule" and name not in L.lists(st, lib)):
            return jsonify(ok=False, error=f"no collection '{name}'"), 404

        def edit(api, library, state, owned, dry):
            if kind == "rule":
                state.data["ui_rules"][lib].pop(name, None)     # the collections step deletes the collection it made
                return
            lst = L.lists(state.data, lib).pop(name)
            if mode == "forget":
                L.forgotten(state.data, lib).append(name)
                log.info("[%s] collection '%s' is no longer kept here (left in Audiobookshelf)", lib, name)
            elif lst.get("id"):
                api.delete_collection(lst["id"], name)
                log.info("[%s] deleted collection '%s'", lib, name)
        return _lists_job(f"collection '{name}': {mode}", lib, edit, kind, [] if kind != "rule" else None)

    @app.post("/api/lists/import")
    def lists_import():
        """Import your Audiobookshelf collections (all, or those forgotten earlier when {"again": [...]})."""
        from . import lists as L
        body = request.get_json(silent=True) or {}
        try:
            cfg, lib = _body_lib(body)
        except ConfigError as e:
            return jsonify(ok=False, error=str(e)), 400
        again = [str(x) for x in body.get("again") or []]

        def edit(api, library, state, owned, dry):
            f = L.forgotten(state.data, lib)
            f[:] = [n for n in f if n not in again]
        return _lists_job("import collections from Audiobookshelf", lib, edit, "list", [])

    # ------------------------------------------------------------ artwork --
    def _img(data, w):
        from . import artsources
        try:
            body, _ = artsources.thumbnail(data, max(60, min(int(w), 1200))) if w else (data, None)
        except Exception:  # noqa: BLE001 - not an image Pillow can read
            return jsonify(ok=False, error="not an image"), 415
        resp = Response(body, mimetype="image/jpeg" if w else "application/octet-stream")
        resp.headers["Cache-Control"] = "private, max-age=600"
        return resp

    @app.get("/api/artwork")
    def artwork_view():
        from . import artsources
        try:
            cfg = load(config_path)
        except ConfigError as e:
            return jsonify(ok=False, error=str(e)), 400
        ec = cfg.ebooks or {}
        return jsonify(ok=True, dry_run=cfg.settings["dry_run"], ebooks=bool(ec.get("library")),
                       cwa_ready=bool(ec.get("cwa_url") and ec.get("cwa_username") and ec.get("cwa_password")),
                       libraries=list(cfg.libraries), **artsources.view(state_dir, cfg.settings))

    @app.post("/api/artwork/scan")
    def artwork_scan():
        from . import artsources
        if not runner.start_job("artwork: scan sources", lambda cfg, api, state, n: artsources.scan(api, cfg, state.dir)):
            return jsonify(ok=False, error="a run is in progress; try again when it's done"), 409
        return jsonify(ok=True)

    @app.get("/api/artwork/image")
    def artwork_image():
        from . import artsources
        try:
            p = artsources.source_path(load(config_path).settings, request.args.get("src", ""), request.args.get("rel", ""))
            with open(p, "rb") as f:
                data = f.read()
        except (ValueError, OSError, ConfigError) as e:
            return jsonify(ok=False, error=str(e)), 404
        if request.args.get("info"):
            from PIL import Image
            import io as _io
            try:
                w, h = Image.open(_io.BytesIO(data)).size
            except Exception:  # noqa: BLE001
                w = h = None
            return jsonify(ok=True, width=w, height=h, size=len(data))
        if request.args.get("full"):
            return send_file(p, max_age=600)
        return _img(data, request.args.get("w", 320))

    @app.get("/api/artwork/cover/<any(audio, ebook):kind>/<item_id>")
    def artwork_cover(kind, item_id):
        from . import artsources
        try:
            cfg = load(config_path)
            if kind == "audio":
                data = ABS(cfg.url, cfg.token, timeout=20).get_cover_raw(item_id)
            else:
                t = next((x for x in (artsources.load_scan(state_dir) or {}).get("targets", [])
                          if x["kind"] == "ebook" and str(x["id"]) == item_id), None)
                if not t:
                    raise ValueError("not in the last scan")
                with open(artsources.ebook_cover_path(cfg, t["path"]), "rb") as f:
                    data = f.read()
        except (ValueError, OSError, ConfigError, ABSError) as e:
            return jsonify(ok=False, error=str(e)), 404
        if not data:
            return jsonify(ok=False, error="no cover"), 404
        if request.args.get("info"):
            f = artsources.img_facts(data) or {}
            return jsonify(ok=True, width=f.get("w"), height=f.get("h"), size=len(data))
        return _img(data, request.args.get("w", 320))

    @app.get("/api/artwork/books")
    def artwork_books():
        from . import artsources
        return jsonify(ok=True, books=artsources.search_books(state_dir, request.args.get("q", "")))

    @app.get("/api/artwork/images")
    def artwork_images():
        from . import artsources
        try:
            settings = load(config_path).settings
        except ConfigError as e:
            return jsonify(ok=False, error=str(e)), 400
        return jsonify(ok=True, images=artsources.search_images(state_dir, settings, request.args.get("q", "")))

    def _pairs(body):
        out = []
        for p in body.get("pairs") or []:
            if isinstance(p, dict) and p.get("src") and p.get("rel") and p.get("target"):
                out.append({"src": str(p["src"]), "rel": str(p["rel"]), "target": str(p["target"])})
        return out[:5000]

    @app.post("/api/artwork/<any(apply, remove):action>")
    def artwork_apply(action):
        from . import artsources
        body = request.get_json(silent=True) or {}
        dry = body.get("dry_run")
        if action == "apply":
            items = _pairs(body)
            if not items:
                return jsonify(ok=False, error="pick an image and a book"), 400
        else:
            items = [str(x) for x in body.get("targets") or []][:5000]
            if not items:
                return jsonify(ok=False, error="pick the covers to remove"), 400

        def job(cfg, api, state, notifier):
            d = cfg.settings.get("dry_run", False) if dry is None else bool(dry)
            api.dry_run = d
            fn = artsources.apply if action == "apply" else artsources.remove
            done, failed = fn(api, cfg, state, items, d)
            log.info("artwork: %s%d cover(s) %s, %d failed", "[dry-run] " if d else "", done,
                     "set" if action == "apply" else "removed", failed)
        label = f"artwork: {'set' if action == 'apply' else 'remove'} {len(items)} cover(s)" + (" (dry run)" if dry else "")
        if not runner.start_job(label, job):
            return jsonify(ok=False, error="a run is in progress; try again in a moment"), 409
        return jsonify(ok=True, started=label)

    @app.post("/api/artwork/dismiss")
    def artwork_dismiss():
        from . import artsources
        body = request.get_json(silent=True) or {}
        items = _pairs(body)
        if not items:
            return jsonify(ok=False, error="nothing to dismiss"), 400
        return jsonify(ok=True, dismissed=artsources.dismiss(state_dir, items, undo=bool(body.get("undo"))))

    @app.put("/api/artwork/sources")
    def artwork_sources():
        from .settings_edit import set_setting
        body = request.get_json(silent=True) or {}
        srcs = []
        for s_ in body.get("sources") or []:
            path = str((s_ or {}).get("path") or "").strip()
            if path:
                srcs.append({"name": str(s_.get("name") or "").strip() or os.path.basename(path.rstrip("/")) or path,
                             "path": path, **({"rename": True} if s_.get("rename") else {}),
                             **({"pending": str(s_["pending"]).strip()} if s_.get("rename") and str(s_.get("pending") or "").strip() else {})})
        text = set_setting(_read_text(), "artwork_sources", srcs, remove=not srcs)
        return _write_text(text, "artwork sources")

    @app.get("/api/summary")
    def summary():
        """The Overview as flat numbers, for dashboards (Homepage, Home Assistant, Uptime Kuma)."""
        o = overview().get_json()
        fn = {f["id"]: f for f in o["functions"]}
        c = lambda fid, k: int((fn.get(fid) or {}).get("counts", {}).get(k, 0) or 0)
        problems = [f["label"] for f in o["functions"] if f["status"] == "bad"]
        if o["abs"]["ok"] is False:
            problems.insert(0, "Audiobookshelf")
        if not o["config"]["ok"]:
            problems.insert(0, "config")
        return jsonify(status="problem" if problems else "running" if o["running"] else "ok",
                       problems=len(problems), problem_list=problems, abs="ok" if o["abs"]["ok"] else "down",
                       mode="dry run" if o["config"].get("dry_run") else "live", version=o["version"],
                       running=(o["running"] or {}).get("label") or "",
                       downloads_to_review=c("intake", "waiting for review"), match_suggestions=c("metadata", "match suggestions"),
                       unmatched=c("metadata", "with no match"), review_folder=c("folders", "in the review folder"),
                       wanted=c("wanted", "wanted"), not_out_yet=c("wanted", "not out yet"),
                       series_with_missing_books=c("missing", "series with missing books"))

    @app.post("/api/overview/clear")
    def overview_clear():
        """Mark a function's errors as seen: it turns green again until the next error."""
        fid = str((request.get_json(silent=True) or {}).get("id", ""))
        if fid not in health.FUNCTIONS:
            return jsonify(ok=False, error="unknown function"), 404
        errlog.clear(fid)
        return jsonify(ok=True)

    def _suggestions():
        from .lengths import load_suggestions
        return load_suggestions(state_dir)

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
            folder_review=sorted(({"id": k, **v} for k, v in (st.get("folder_review") or {}).items()),
                                 key=lambda r: r.get("title", "").lower()),
            match_suggestions=sorted(({"id": k, **v} for k, v in _suggestions().items() if not v.get("dismissed")),
                                     key=lambda r: (r.get("path") or r.get("title") or "").lower()),
            missing=_with_wanted(missing_rows(st), st.get("wanted") or {}),
            wanted=wanted.rows(st),
        )

    return app


def _ebook_line(cfg, st, jobs, ago):
    if not (cfg and cfg.ebooks):
        return "not set up"
    ch = (st.get("ebooks") or {}).get("checks")
    parts = [f"{ch['books']} books, checked {ago(ch['at'])}" if ch else "not checked yet"]
    if (cfg.ebooks.get("intake") or {}) and "intake" in jobs:
        parts.append(f"downloads every {jobs['intake']['every']} min")
    return " - ".join(parts)


def _with_wanted(rows, wanted_lists):
    """Mark the missing books that are on the wanted list."""
    for r in rows:
        for m in r["missing"]:
            if wanted.key_for(m) in (wanted_lists.get(r["library"]) or {}):
                m["wanted"] = True
    return rows
