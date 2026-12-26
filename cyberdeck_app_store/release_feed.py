"""Unified Release System feed for Cyberdeck App Store.

Loads the signed release-catalog.json made by the Unified Release System, checks its Ed25519
signature with the store's own catalog-signing.pub, and turns every release that the store
catalog does not already carry (browser extensions, bots, Cyberdeck OS, the store itself,
other releases) into Cyberdeck category entries. Also reports newer versions for the Updates view.
"""
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from . import core

FEED_SCHEMA = "unified-release-catalog/1"
LINK_KINDS = ("extension", "bot", "link")
LINK_HOSTS = {"github.com", "x.ai", "grok-bot.directory", "www.veteranprepper.org", "theneighborhood.site",
              "chromewebstore.google.com", "addons.mozilla.org"}
TYPE_LABEL = {"software": "Software", "os": "Operating system", "mobile": "Mobile / web app",
              "extension": "Browser extension", "bot": "Bot"}
TYPE_ICON = {"software": "\U0001F4E6", "os": "\U0001F4BF", "mobile": "\U0001F4F1", "extension": "\U0001F9E9", "bot": "\U0001F916"}
EXT_DIRS = ["~/.config/google-chrome", "~/.config/chromium", "~/.config/BraveSoftware/Brave-Browser",
            "~/.config/microsoft-edge", "~/.mozilla/firefox"]


FEED_URL = "https://github.com/venuspcs/unified-release-system/releases/latest/download/release-catalog.json"
FEED_SIG_URL = FEED_URL + ".sig"
FEED_MAX_BYTES = 2 * 1024 * 1024
REFRESH_EVERY = 15 * 60
REFRESH_RETRY = 5 * 60
_REFRESH = {"last": 0.0, "running": False, "result": ""}
_REFRESH_LOCK = threading.Lock()


def cache_feed_dir():
    return core.cache_dir() / "release-feed"


class FeedError(Exception):
    pass


def _verify_pair(raw, sig, pub):
    if not core.verify_signature(raw, sig, pub):
        raise FeedError("The release feed signature does not match. The store ignores an unsigned or changed feed.")
    try:
        feed = json.loads(raw.decode("utf-8"))
    except ValueError as e:
        raise FeedError("The release feed is not readable.") from e
    if feed.get("schema") != FEED_SCHEMA or not isinstance(feed.get("products"), list):
        raise FeedError("The release feed format is not supported.")
    for p in feed["products"]:
        if not core.ID_RE.match(str(p.get("id", ""))):
            raise FeedError("A release feed entry has a bad id.")
        for k in ("download_url", "homepage", "repo", "release_url"):
            u = p.get(k)
            if u:
                s = urllib.parse.urlsplit(str(u))
                if s.scheme != "https" or s.hostname not in LINK_HOSTS:
                    raise FeedError("A release feed entry points to an address the store does not trust.")
    return feed


def _read_pair(fp, sp):
    try:
        return fp.read_bytes(), sp.read_bytes()
    except OSError as e:
        raise FeedError("The release feed signature file is missing.") from e


def _generated(feed):
    try:
        return datetime.fromisoformat(str(feed.get("generated_at", ""))).timestamp()
    except (ValueError, TypeError):
        return 0.0


def load_feed(data_path=None):
    """Return the newest signed feed among the bundled copy and the downloaded copy, or None.

    Both copies must pass the Ed25519 check with the store's catalog-signing.pub. A downloaded copy
    that fails the check is ignored. If the bundled copy fails, FeedError is raised only when no
    valid downloaded copy exists.
    """
    d = Path(data_path) if data_path else core.PKG_DIR / "data"
    pub = d / "catalog-signing.pub"
    best = None
    bundled_error = None
    fp = d / "release-catalog.json"
    if fp.exists():
        try:
            raw, sig = _read_pair(fp, d / "release-catalog.json.sig")
            feed = _verify_pair(raw, sig, pub)
            feed["_source"] = "bundled"
            best = feed
        except FeedError as e:
            bundled_error = e
    c = cache_feed_dir()
    if (c / "release-catalog.json").exists():
        try:
            raw, sig = _read_pair(c / "release-catalog.json", c / "release-catalog.json.sig")
            feed = _verify_pair(raw, sig, pub)
            if best is None or _generated(feed) > _generated(best):
                feed["_source"] = "downloaded"
                best = feed
        except FeedError:
            pass
    if best is None:
        if bundled_error:
            raise bundled_error
        return None
    return best


def _fetch(url):
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or u.hostname not in core.ALLOWED_HOSTS:
        raise FeedError("The release feed address is not trusted.")
    opener = urllib.request.build_opener(core._SafeRedirect, urllib.request.HTTPSHandler(context=core.tls_context()))
    req = urllib.request.Request(url, headers={"User-Agent": "CyberdeckAppStore/" + core.version()})
    with opener.open(req, timeout=20) as r:
        data = r.read(FEED_MAX_BYTES + 1)
    if len(data) > FEED_MAX_BYTES:
        raise FeedError("The release feed is larger than expected.")
    return data


def refresh_feed(force=False, data_path=None):
    """Download the latest signed release feed from the Unified Release System release on GitHub.

    The download is kept only when its Ed25519 signature verifies and it is not older than the feed
    the store already uses. Returns a short status string. Never raises.
    """
    if os.environ.get("CYBERDECK_STORE_NO_FEED_REFRESH") == "1":
        return "off"
    now = time.time()
    with _REFRESH_LOCK:
        if _REFRESH["running"]:
            return "running"
        wait = REFRESH_EVERY if _REFRESH["result"] == "ok" else REFRESH_RETRY
        if not force and _REFRESH["last"] and now - _REFRESH["last"] < wait:
            return "recent"
        _REFRESH["running"] = True
    result = "error"
    try:
        d = Path(data_path) if data_path else core.PKG_DIR / "data"
        raw = _fetch(FEED_URL)
        sig = _fetch(FEED_SIG_URL)
        feed = _verify_pair(raw, sig, d / "catalog-signing.pub")
        try:
            current = load_feed(data_path)
        except FeedError:
            current = None
        if current is not None and _generated(feed) < _generated(current):
            result = "older"
        else:
            c = cache_feed_dir()
            c.mkdir(parents=True, exist_ok=True)
            for name, data in (("release-catalog.json", raw), ("release-catalog.json.sig", sig)):
                tmp = c / (name + ".tmp")
                tmp.write_bytes(data)
                os.replace(tmp, c / name)
            result = "ok"
    except Exception:
        result = "error"
    finally:
        with _REFRESH_LOCK:
            _REFRESH["running"] = False
            _REFRESH["last"] = time.time()
            _REFRESH["result"] = result
    return result


def start_feed_refresh():
    threading.Thread(target=refresh_feed, daemon=True).start()


def _safe_url(u):
    try:
        s = urllib.parse.urlsplit(str(u or ""))
    except ValueError:
        return ""
    return u if s.scheme == "https" and s.hostname in LINK_HOSTS else ""


def _release_type_of(a):
    if a.get("kind") == "apk":
        return "mobile"
    return "software"


def feed_entry_to_app(p):
    t = p.get("type", "software")
    kind = "extension" if t == "extension" else ("bot" if t == "bot" else "link")
    plats = ", ".join(p.get("platforms") or [])
    return {
        "id": p["id"], "name": p["name"], "suite": True, "featured": False, "category": "suite",
        "kind": kind, "release_type": t,
        "tagline": (TYPE_LABEL.get(t, "Release") + (" for " + plats if plats else "")),
        "summary": p.get("summary", ""), "developer": "VeteranPrepper", "license": p.get("license", "Free"),
        "homepage": _safe_url(p.get("homepage")) or _safe_url(p.get("repo")),
        "download_url": _safe_url(p.get("download_url")) or _safe_url(p.get("release_url")),
        "version": p.get("version") or "", "sha256": p.get("sha256") or "",
        "install_method": p.get("install_method", ""), "update_check": p.get("update_check") or {},
        "icon": TYPE_ICON.get(t, "\U0001F4E6"), "color": {"extension": "#6d28d9", "bot": "#0f6e6b"}.get(kind, "#374151"),
        "artifacts": {}, "feed": True, "platforms": p.get("platforms") or [],
    }


def merge_feed(catalog, data_path=None):
    """Return the catalog with feed releases merged in. A bad feed never breaks the store.

    Feed releases the store catalog does not carry become Cyberdeck category entries. Releases the
    store already carries keep their install action, and take the feed version when the signed feed
    lists a newer one, so the Updates view and the detail page agree.
    """
    if not catalog:
        return catalog
    try:
        feed = load_feed(data_path)
    except FeedError as e:
        catalog = dict(catalog)
        catalog["feed_error"] = str(e)
        return catalog
    if not feed:
        return catalog
    catalog = dict(catalog)
    products = {p["id"]: p for p in feed["products"]}
    apps = []
    for a in catalog["apps"]:
        a = dict(a)
        if a.get("suite"):
            p = products.get(a["id"])
            a["release_type"] = p.get("type") if p else _release_type_of(a)
            if p:
                a["feed_download_url"] = _safe_url(p.get("download_url")) or _safe_url(p.get("release_url"))
                fv = p.get("version") or ""
                if fv and a.get("version") and _vkey(fv) > _vkey(a["version"]):
                    # newer than the bundled store catalog: offer the download from the signed feed
                    a["catalog_version"] = a["version"]
                    a["version"] = fv
                    a["feed_newer"] = True
        apps.append(a)
    have = {a["id"] for a in apps}
    for p in feed["products"]:
        if p["id"] in have:
            continue
        apps.append(feed_entry_to_app(p))
        have.add(p["id"])
    catalog["apps"] = apps
    catalog["feed_versions"] = {p["id"]: p.get("version") for p in feed["products"]}
    catalog["feed_generated_at"] = feed.get("generated_at", "")
    catalog["feed_source"] = feed.get("_source", "bundled")
    catalog["feed_products"] = feed["products"]
    return catalog


def _vkey(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v or "")))


def _extension_versions(name_hint):
    """Find installed browser extension versions whose manifest name matches (best effort, read only)."""
    found = []
    hint = name_hint.lower()
    for base in EXT_DIRS:
        b = Path(os.path.expanduser(base))
        if not b.is_dir():
            continue
        for mf in list(b.glob("*/Extensions/*/*/manifest.json")) + list(b.glob("*/extensions/*.json")):
            try:
                m = json.loads(mf.read_text(encoding="utf-8", errors="replace"))
            except Exception:
                continue
            nm = str(m.get("name", ""))
            if nm.lower() == hint and m.get("version"):
                found.append(str(m["version"]))
    return found


def _flatpak_versions_by_name():
    out = {}
    if not core.shutil.which("flatpak"):
        return out
    rc, so, _ = core.run(["flatpak", "list", "--app", "--columns=application,version,name"], timeout=60)
    if rc != 0:
        return out
    for line in so.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and parts[2].strip():
            out.setdefault(parts[2].strip().lower(), []).append(parts[1].strip())
    return out


def _store_installed_version():
    if core.shutil.which("dpkg-query"):
        v = core.apt_installed(["cyberdeck-app-store"]).get("cyberdeck-app-store")
        if v:
            return v
    return core.version()


def _os_installed_version():
    osrel = core._read("/etc/os-release")
    if "cyberdeck" not in osrel.lower():
        return ""
    for line in osrel.splitlines():
        if line.startswith("VERSION_ID="):
            return line.split("=", 1)[1].strip().strip('"')
    return ""


def release_updates(catalog, described):
    """Updates view rows for every release in the signed feed."""
    rows = []
    products = (catalog or {}).get("feed_products") or []
    by_id = {d["id"]: d for d in described or []}
    apps_by_id = {a["id"]: a for a in (catalog or {}).get("apps", [])}
    fp_names = None
    for p in products:
        latest = p.get("version") or ""
        d = by_id.get(p["id"], {})
        a = apps_by_id.get(p["id"], {})
        installed = d.get("installed_version") or ""
        if not installed and p["id"] == "cyberdeck-app-store":
            installed = _store_installed_version()
        if not installed and p["id"] == "cyberdeck-os":
            installed = _os_installed_version()
        if not installed and p.get("type") == "extension":
            vs = _extension_versions(p["name"].split(" (")[0])
            installed = max(vs, key=_vkey) if vs else ""
        if not installed and (p.get("store") or {}).get("kind") == "flatpak" and not d:
            if fp_names is None:
                fp_names = _flatpak_versions_by_name()
            vs = [v for v in fp_names.get(p["name"].lower(), []) if v]
            installed = max(vs, key=_vkey) if vs else ""
        status = "latest"
        if installed and latest and _vkey(latest) > _vkey(installed):
            status = "update"
        elif installed:
            status = "current"
        elif (p.get("update_check") or {}).get("method") == "hosted":
            status = "hosted"
        installable = bool(a) and not a.get("feed") and a.get("kind") in ("flatpak", "archive", "apt") and not a.get("feed_newer")
        rows.append({"id": p["id"], "name": p["name"], "type": p.get("type"), "type_label": TYPE_LABEL.get(p.get("type"), "Release"),
                     "installed": installed, "latest": latest, "status": status,
                     "action": "update" if (status == "update" and installable and d.get("installed")) else "open",
                     "url": _safe_url(p.get("download_url")) or _safe_url(p.get("homepage")),
                     "platforms": p.get("platforms") or []})
    return rows
