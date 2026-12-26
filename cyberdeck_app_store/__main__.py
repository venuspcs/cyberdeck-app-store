"""Cyberdeck App Store launcher and local UI server."""
import hmac
import json
import mimetypes
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import core, actions, index

WEB = core.PKG_DIR / "web"
MAX_BODY = 16 * 1024


class State:
    token = secrets.token_urlsafe(32)
    port = 0
    catalog = None
    catalog_error = None
    start_view = "store"
    last_seen = time.time()
    server = None


def reload_catalog():
    try:
        State.catalog = core.load_catalog()
        State.catalog_error = None
    except core.CatalogError as e:
        State.catalog = None
        State.catalog_error = str(e)


class Handler(BaseHTTPRequestHandler):
    server_version = "CyberdeckAppStore/" + core.version()
    sys_version = ""

    def log_message(self, fmt, *args):
        pass

    # ---------------------------------------------------------- helpers
    def _host_ok(self):
        host = (self.headers.get("Host") or "").strip().lower()
        return host in ("127.0.0.1:%d" % State.port, "localhost:%d" % State.port)

    def _token_ok(self):
        t = self.headers.get("X-Store-Token") or ""
        return hmac.compare_digest(t, State.token)

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                         "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json_body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if n < 0 or n > MAX_BODY:
            return None
        if n == 0:
            return {}
        try:
            data = json.loads(self.rfile.read(n).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        return data if isinstance(data, dict) else None

    # ---------------------------------------------------------- GET
    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"error": "Forbidden"})
        u = urllib.parse.urlsplit(self.path)
        path = u.path
        if path in ("/", "/index.html"):
            q = urllib.parse.parse_qs(u.query)
            t = (q.get("t") or [""])[0]
            if not hmac.compare_digest(t, State.token):
                return self._send(403, "Open Cyberdeck App Store from its menu launcher.", "text/plain; charset=utf-8")
            html = (WEB / "index.html").read_text(encoding="utf-8").replace("__CAS_TOKEN__", State.token)
            return self._send(200, html, "text/html; charset=utf-8",
                              {"Set-Cookie": "cas_session=%s; Path=/; HttpOnly; SameSite=Strict" % State.token})
        if path.startswith("/static/"):
            name = path[len("/static/"):]
            if name not in ("app.js", "app.css", "icon.svg", "theme.js"):
                return self._send(404, {"error": "No such page"})
            fp = WEB / name
            ctype = {"app.js": "text/javascript; charset=utf-8", "app.css": "text/css; charset=utf-8",
                     "icon.svg": "image/svg+xml", "theme.js": "text/javascript; charset=utf-8"}[name]
            return self._send(200, fp.read_bytes(), ctype)
        if path.startswith("/api/"):
            if not self._token_ok():
                return self._send(403, {"error": "Forbidden"})
            State.last_seen = time.time()
            return self._api_get(path, urllib.parse.parse_qs(u.query))
        return self._send(404, {"error": "No such page"})

    def _api_get(self, path, q):
        env = core.detect_environment()
        if path == "/api/bootstrap":
            reload_catalog()
            apps = core.describe_apps(State.catalog, env) if State.catalog else []
            return self._send(200, {
                "version": core.version(), "name": core.APP_NAME, "env": env, "apps": apps,
                "catalog_ok": State.catalog is not None, "catalog_error": State.catalog_error,
                "catalog_version": (State.catalog or {}).get("catalog_version", ""),
                "start_view": State.start_view, "settings": core.load_settings(), "why_free": core.WHY_FREE_URL,
            })
        if path == "/api/apps":
            reload_catalog()
            if not State.catalog:
                return self._send(200, {"apps": [], "catalog_ok": False, "catalog_error": State.catalog_error})
            return self._send(200, {"apps": core.describe_apps(State.catalog, env), "catalog_ok": True})
        if path == "/api/updates":
            if (q.get("refresh") or [""])[0] == "1":
                actions.run_update_check(env, "manual")
            return self._send(200, actions.updates_status())
        if path == "/api/updates-status":
            return self._send(200, actions.updates_status())
        if path == "/api/index":
            return self._send(200, index.status())
        if path == "/api/browse":
            def one(k, d=""):
                return (q.get(k) or [d])[0]
            cat_id = one("category") or None
            if cat_id and cat_id not in index.CAT_IDS:
                return self._send(400, {"error": "Unknown category"})
            src = one("source") or None
            if src and src not in ("cyberdeck", "apt", "flatpak"):
                return self._send(400, {"error": "Unknown source"})
            try:
                off = int(one("offset", "0"))
                lim = int(one("limit", "60"))
            except ValueError:
                return self._send(400, {"error": "Bad page"})
            res = index.query(category=cat_id, q=one("q")[:100], source=src, offset=off, limit=lim,
                              apps_only=one("apps") == "1")
            suite = {}
            if State.catalog:
                for a in core.describe_apps(State.catalog, env):
                    suite[a["id"]] = a
            items = []
            repo = [i for i in res["items"] if i["source"] != "cyberdeck"]
            states = {i["key"]: i for i in actions.repo_states(repo)}
            for i in res["items"]:
                if i["source"] == "cyberdeck":
                    a = suite.get(i["id"])
                    if a:
                        items.append(dict(a, key=i["key"], source="cyberdeck", category="cyberdeck"))
                else:
                    items.append(states.get(i["key"], i))
            res["items"] = items
            return self._send(200, res)
        if path == "/api/job":
            jid = (q.get("id") or [""])[0]
            if not core.ID_RE.match(jid or "x") or len(jid) != 32:
                return self._send(400, {"error": "Bad job id"})
            j = actions.job_status(jid)
            return self._send(200 if j else 404, j or {"error": "No such job"})
        return self._send(404, {"error": "No such page"})

    # ---------------------------------------------------------- POST
    def do_POST(self):
        if not self._host_ok() or not self._token_ok():
            return self._send(403, {"error": "Forbidden"})
        origin = self.headers.get("Origin")
        if origin and origin not in ("http://127.0.0.1:%d" % State.port, "http://localhost:%d" % State.port):
            return self._send(403, {"error": "Forbidden"})
        State.last_seen = time.time()
        path = urllib.parse.urlsplit(self.path).path
        body = self._json_body()
        if body is None:
            return self._send(400, {"error": "Bad request"})
        env = core.detect_environment()
        if path == "/api/index-refresh":
            index.start_indexing(force=True)
            return self._send(200, index.status())
        if path == "/api/repo-action":
            key = body.get("key")
            act = body.get("action")
            if act not in ("install", "remove", "update"):
                return self._send(400, {"error": "Unknown action"})
            jid = actions.start_job("repo-" + act, lambda j: actions.repo_action(env, key, act, j))
            return self._send(200, {"job": jid})
        if path == "/api/settings":
            return self._send(200, core.save_settings(body))
        if path == "/api/quit":
            threading.Thread(target=self._shutdown, daemon=True).start()
            return self._send(200, {"ok": True})
        if path == "/api/open-why-free":
            _open_url(core.WHY_FREE_URL)
            return self._send(200, {"ok": True})
        if path == "/api/open-homepage":
            reload_catalog()
            app_id = body.get("id")
            for a in (State.catalog or {}).get("apps", []):
                if a["id"] == app_id:
                    hp = a.get("homepage", "")
                    if hp.startswith("https://"):
                        _open_url(hp)
                        return self._send(200, {"ok": True})
            return self._send(404, {"error": "No page"})
        if path == "/api/open-download":
            reload_catalog()
            app_id = body.get("id")
            target = None
            for a in (State.catalog or {}).get("apps", []):
                if a["id"] == app_id:
                    target = a
            feed_p = None
            for fp in (State.catalog or {}).get("feed_products") or []:
                if fp.get("id") == app_id:
                    feed_p = fp
            if target is not None or feed_p is not None:
                from . import release_feed
                u = ""
                if feed_p is not None:
                    u = release_feed._safe_url(feed_p.get("download_url")) or release_feed._safe_url(feed_p.get("release_url"))
                if not u and target is not None:
                    u = release_feed._safe_url(target.get("download_url")) or release_feed._safe_url(target.get("feed_download_url"))
                    if not u:
                        art = core.pick_artifact(target, core.detect_environment()) or {}
                        u = release_feed._safe_url(art.get("url"))
                    if not u:
                        u = release_feed._safe_url(target.get("homepage"))
                if u.startswith("https://"):
                    _open_url(u)
                    return self._send(200, {"ok": True})
            return self._send(404, {"error": "No download"})
        if path in ("/api/install", "/api/remove", "/api/update-app", "/api/update-system", "/api/refresh"):
            reload_catalog()
            if path in ("/api/install", "/api/remove", "/api/update-app") and not State.catalog:
                return self._send(409, {"error": State.catalog_error or "The catalog is not available."})
            cat = State.catalog
            app_id = body.get("id")
            if path == "/api/install":
                jid = actions.start_job("install", lambda j: actions.install_app(cat, env, app_id, j))
            elif path == "/api/remove":
                jid = actions.start_job("remove", lambda j: actions.remove_app(cat, env, app_id, j))
            elif path == "/api/update-app":
                jid = actions.start_job("update", lambda j: actions.update_one(cat, env, app_id, j))
            elif path == "/api/update-system":
                jid = actions.start_job("update-system", lambda j: actions.update_system(env, j))
            else:
                jid = actions.start_job("refresh", lambda j: actions.refresh_lists(j))
            return self._send(200, {"job": jid})
        return self._send(404, {"error": "No such page"})

    def _shutdown(self):
        time.sleep(0.3)
        State.server.shutdown()


def _open_url(url):
    for opener in ("xdg-open", "gio"):
        p = shutil.which(opener)
        if p:
            args = [p, url] if opener == "xdg-open" else [p, "open", url]
            subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             env={"PATH": core.SAFE_PATH, "HOME": os.path.expanduser("~"),
                                  **{k: os.environ[k] for k in ("DISPLAY", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "XDG_CURRENT_DESKTOP") if k in os.environ}})
            return True
    try:
        webbrowser.open(url)
    except Exception:
        return False
    return True


def _find_browser():
    for b in ("google-chrome", "google-chrome-stable", "brave-browser", "chromium", "chromium-browser", "microsoft-edge"):
        p = shutil.which(b)
        if p:
            return p
    return None


def serve(open_window=True):
    State.start_view = "about" if core.first_run_pending() else "store"
    if State.start_view == "about":
        core.mark_first_run_done()
    reload_catalog()
    from . import release_feed
    release_feed.start_feed_refresh()
    actions.start_launch_check()
    index.start_indexing()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.daemon_threads = True
    State.port = srv.server_address[1]
    State.server = srv
    url = "http://127.0.0.1:%d/?t=%s" % (State.port, State.token)
    profile = core.cache_dir() / "browser-profile"
    proc = None
    if open_window:
        browser = _find_browser()
        if browser:
            profile.mkdir(parents=True, exist_ok=True)
            proc = subprocess.Popen([browser, "--app=" + url, "--user-data-dir=" + str(profile), "--no-first-run",
                                     "--no-default-browser-check", "--class=cyberdeck-app-store",
                                     "--window-size=1280,820"],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            _open_url(url)
    else:
        print(url, flush=True)

    def watchdog():
        # stop the server when the window is gone and the UI stops polling
        while True:
            time.sleep(5)
            if proc is not None and proc.poll() is not None and time.time() - State.last_seen > 10:
                srv.shutdown()
                return
            if proc is None and time.time() - State.last_seen > 3600 * 6:
                srv.shutdown()
                return
    threading.Thread(target=watchdog, daemon=True).start()
    signal.signal(signal.SIGTERM, lambda *a: threading.Thread(target=srv.shutdown, daemon=True).start())
    try:
        srv.serve_forever()
    finally:
        srv.server_close()
    return 0


def cli(argv):
    if "--version" in argv or "-V" in argv:
        print("%s %s" % (core.APP_NAME, core.version()))
        return 0
    if "--check-catalog" in argv:
        try:
            cat = core.load_catalog()
        except core.CatalogError as e:
            print("CATALOG FAIL: %s" % e)
            return 1
        env = core.detect_environment()
        vis = [a["id"] for a in core.describe_apps(cat, env)]
        print("CATALOG OK: signature verified (Ed25519), %d apps, %d visible here" % (len(cat["apps"]), len(vis)))
        if cat.get("feed_error"):
            print("RELEASE FEED IGNORED: " + cat["feed_error"])
        elif cat.get("feed_products"):
            print("RELEASE FEED OK: signature verified (Ed25519), %d releases, %s copy from %s"
                  % (len(cat["feed_products"]), cat.get("feed_source", "bundled"), cat.get("feed_generated_at", "")))
        print("visible: " + ", ".join(vis))
        return 0
    if "--detect" in argv:
        print(json.dumps(core.detect_environment(), indent=2))
        return 0
    if "--list" in argv:
        cat = core.load_catalog()
        env = core.detect_environment()
        for a in core.describe_apps(cat, env):
            state = "update" if a["update"] else ("on this device" if a["installed"] else "-")
            print("%-18s %-12s %-10s %-16s %s" % (a["id"], a["kind"], a["version"] or "-", state, a["installed_version"]))
        return 0
    if "--index" in argv:
        index.start_indexing(force="--force" in argv)
        while True:
            st = index.status()
            if st["status"] in ("ready", "error"):
                break
            time.sleep(0.2)
        st.pop("categories", None)
        print(json.dumps(st, indent=2))
        return 0 if st["status"] == "ready" else 1
    if "--search" in argv:
        i = argv.index("--search")
        term = argv[i + 1] if i + 1 < len(argv) else ""
        index.start_indexing()
        while index.status()["status"] not in ("ready", "error"):
            time.sleep(0.2)
        r = index.query(q=term, limit=15)
        print("%d results for %s" % (r["total"], term))
        for it in r["items"]:
            print("  %-40s %-10s %-12s %s" % (it["name"][:40], it["source"], it["category"], it["id"]))
        return 0
    if "--check-updates-bg" in argv:
        return actions.background_check(notify="--no-notify" not in argv)
    if "--check-updates" in argv:
        print(json.dumps(actions.check_updates(core.detect_environment()), indent=2))
        return 0
    if "--serve" in argv:
        return serve(open_window=False)
    if "--help" in argv or "-h" in argv:
        print("Usage: cyberdeck-app-store [--version] [--check-catalog] [--detect] [--list] [--check-updates] [--check-updates-bg] [--serve]")
        return 0
    return serve(open_window=True)


def main():
    sys.exit(cli(sys.argv[1:]))


if __name__ == "__main__":
    main()
