"""Repo indexer: Cyberdeck catalog + AppStream (DEP-11 / Flatpak XML) + all APT packages + Flatpak remotes."""
import glob
import gzip
import hashlib
import json
import os
import re
import shutil
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from . import core

CATEGORIES = [
    ("cyberdeck", "Cyberdeck"),
    ("utilities", "Accessories"),
    ("development", "Development"),
    ("education", "Education"),
    ("games", "Games"),
    ("graphics", "Graphics"),
    ("internet", "Internet"),
    ("multimedia", "Multimedia"),
    ("office", "Office"),
    ("science", "Science & Engineering"),
    ("system", "System"),
]
CAT_IDS = [c for c, _ in CATEGORIES]

FREEDESKTOP = {
    "games": {"Game", "ActionGame", "AdventureGame", "ArcadeGame", "BoardGame", "BlocksGame", "CardGame", "KidsGame",
              "LogicGame", "RolePlaying", "Shooter", "Simulation", "SportsGame", "StrategyGame", "Emulator"},
    "graphics": {"Graphics", "2DGraphics", "3DGraphics", "VectorGraphics", "RasterGraphics", "Photography", "Scanning",
                 "OCR", "Publishing", "Viewer"},
    "internet": {"Network", "WebBrowser", "Email", "Chat", "InstantMessaging", "IRCClient", "FileTransfer", "P2P",
                 "News", "Feed", "RemoteAccess", "Telephony", "VideoConference", "WebDevelopment"},
    "multimedia": {"AudioVideo", "Audio", "Video", "Player", "Music", "Midi", "Mixer", "Sequencer", "Tuner",
                   "TV", "AudioVideoEditing", "Recorder", "DiscBurning"},
    "office": {"Office", "WordProcessor", "Spreadsheet", "Presentation", "Calendar", "Finance", "Database",
               "ProjectManagement", "Chart", "FlowChart", "ContactManagement", "Dictionary"},
    "development": {"Development", "IDE", "RevisionControl", "GUIDesigner", "Building", "Debugger", "Translation",
                    "Profiling"},
    "education": {"Education", "Languages", "Art", "Construction", "Music", "Languages", "Teaching"},
    "science": {"Science", "Math", "Engineering", "Astronomy", "Biology", "Chemistry", "Physics", "Electronics",
                "Geology", "Geography", "Geoscience", "Robotics", "ComputerScience", "DataVisualization",
                "Electricity", "NumericalAnalysis", "MedicalSoftware"},
    "system": {"System", "Settings", "PackageManager", "Monitor", "Security", "Filesystem", "Core"},
    "utilities": {"Utility", "Accessibility", "Archiving", "Calculator", "Clock", "TextEditor", "FileTools",
                  "FileManager", "TerminalEmulator", "TextTools", "DesktopUtility", "Printing"},
}
PRIORITY = ["cyberdeck", "games", "development", "education", "science", "graphics", "multimedia", "office",
            "internet", "system", "utilities"]

DEB_SECTION = {
    "games": "games", "graphics": "graphics", "sound": "multimedia", "video": "multimedia",
    "net": "internet", "web": "internet", "mail": "internet", "comm": "internet", "news": "internet",
    "science": "science", "math": "science", "electronics": "science",
    "education": "education",
    "devel": "development", "libdevel": "development", "python": "development", "perl": "development",
    "ruby": "development", "rust": "development", "golang": "development", "java": "development",
    "javascript": "development", "php": "development", "lisp": "development", "ocaml": "development",
    "haskell": "development", "gnu-r": "development", "interpreters": "development", "vcs": "development",
    "editors": "development", "introspection": "development",
    "admin": "system", "kernel": "system", "shells": "system",
    "text": "office",
    "utils": "utilities", "x11": "utilities", "fonts": "utilities", "accessibility": "utilities",
}

INDEX_VERSION = 4
STATE = {"status": "idle", "index": None, "built_at": 0, "error": "", "progress": ""}
LOCK = threading.Lock()


def _cat_from_freedesktop(cats):
    hits = set()
    for c in cats:
        for target, names in FREEDESKTOP.items():
            if c in names:
                hits.add(target)
    for p in PRIORITY:
        if p in hits:
            return p
    return "utilities"


def _cat_from_section(section):
    s = (section or "").split("/")[-1].strip().lower()
    return DEB_SECTION.get(s, "utilities")


def _open_text(path):
    if str(path).endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return open(path, "r", encoding="utf-8", errors="replace")


def dep11_files():
    out = []
    for d in ("/var/lib/swcatalog/yaml", "/var/lib/swcatalog/yaml-3", "/var/lib/app-info/yaml", "/usr/share/app-info/yaml"):
        out.extend(sorted(glob.glob(os.path.join(d, "*.yml.gz"))))
        out.extend(sorted(glob.glob(os.path.join(d, "*.yml"))))
    seen, res = set(), []
    for p in out:
        rp = os.path.realpath(p)
        if rp not in seen and os.path.isfile(rp):
            seen.add(rp)
            res.append(rp)
    return res


def parse_dep11(path):
    """Minimal DEP-11 reader: pulls Type, ID, Package, English Name/Summary and Categories."""
    items = []
    cur = None
    block = None  # which multi-line field we are inside
    want_lang = False

    def finish():
        if cur and cur.get("type") in ("desktop-application", "console-application", "desktop") and cur.get("pkg"):
            items.append(cur)

    with _open_text(path) as f:
        for raw in f:
            line = raw.rstrip("\n")
            if line.startswith("---") or line.startswith("..."):
                continue
            if line.startswith("Type: "):
                finish()
                cur = {"type": line[6:].strip(), "cats": []}
                block = None
                continue
            if cur is None:
                continue
            if line and not line[0].isspace() and not line.startswith("- "):
                key, _, val = line.partition(":")
                key = key.strip()
                val = val.strip()
                block = key if not val else None
                if key == "ID":
                    cur["id"] = val
                elif key == "Package":
                    cur["pkg"] = val
                elif key == "Categories":
                    block = "Categories"
                continue
            s = line.strip()
            if block == "Categories" and s.startswith("- "):
                cur["cats"].append(s[2:].strip().strip(chr(39) + chr(34)))
            elif block in ("Name", "Summary") and ":" in s:
                lang, _, val = s.partition(":")
                lang = lang.strip()
                if lang in ("C", "en", "en_US", "en_GB") and block.lower() not in cur:
                    cur[block.lower()] = val.strip().strip(chr(39) + chr(34))
    finish()
    return items


def flatpak_appstream_files():
    roots = ["/var/lib/flatpak/appstream"]
    data_home = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    roots.append(os.path.join(data_home, "flatpak", "appstream"))
    out = []
    for r in roots:
        for remote in sorted(glob.glob(os.path.join(r, "*"))):
            active = os.path.join(remote, "*", "active")
            for a in sorted(glob.glob(active)):
                for name in ("appstream.xml.gz", "appstream.xml"):
                    p = os.path.join(a, name)
                    if os.path.isfile(p):
                        out.append((os.path.basename(remote), p))
                        break
    return out


def _local_text(el, tag):
    plain = None
    for ch in el.findall(tag):
        lang = ch.get("{http://www.w3.org/XML/1998/namespace}lang")
        if lang is None:
            plain = (ch.text or "").strip()
            break
    return plain or ""


def parse_flatpak_xml(remote, path):
    items = []
    try:
        with _open_text(path) as f:
            for event, el in ET.iterparse(f, events=("end",)):
                if el.tag != "component":
                    continue
                ctype = el.get("type", "")
                cid = (el.findtext("id") or "").strip()
                if ctype in ("desktop-application", "desktop", "console-application") and cid:
                    ref = cid
                    bundle = el.find("bundle")
                    if bundle is not None and bundle.get("type") == "flatpak" and bundle.text:
                        ref = bundle.text.strip()
                    parts = ref.split("/")
                    app_id = parts[1] if parts[0] in ("app", "runtime") and len(parts) > 1 else parts[0]
                    branch = parts[3] if len(parts) >= 4 else ""
                    cats = [c.text.strip() for c in el.findall("categories/category") if c.text]
                    items.append({"id": app_id, "name": _local_text(el, "name") or app_id,
                                  "summary": _local_text(el, "summary"), "cats": cats, "remote": remote,
                                  "branch": branch})
                el.clear()
    except (ET.ParseError, OSError):
        pass
    return items


def apt_packages():
    """All packages from every enabled APT repo, via apt-cache dumpavail."""
    pkgs = {}
    if not shutil.which("apt-cache"):
        return pkgs
    rc, so, _ = core.run(["apt-cache", "dumpavail"], timeout=180)
    if rc != 0:
        return pkgs
    cur = {}

    def finish():
        name = cur.get("Package")
        if not name:
            return
        prev = pkgs.get(name)
        if prev is None or core._vkey(cur.get("Version", "")) > core._vkey(prev.get("Version", "")):
            pkgs[name] = dict(cur)

    desc_next = False
    for line in so.split("\n"):
        if not line:
            finish()
            cur = {}
            desc_next = False
            continue
        if line[0] in " \t":
            continue
        k, _, v = line.partition(":")
        k = k.strip()
        if k in ("Package", "Version", "Section", "Architecture"):
            cur[k] = v.strip()
            desc_next = False
        elif k == "Description":
            cur["Description"] = v.strip()
    finish()
    return pkgs


def flatpak_remote_apps():
    apps = {}
    if not shutil.which("flatpak"):
        return apps
    rc, so, _ = core.run(["flatpak", "remote-ls", "--app", "--columns=application,version,name,description,origin"], timeout=240)
    if rc != 0:
        return apps
    for line in so.split("\n"):
        parts = line.split("\t")
        if parts and parts[0].strip():
            fid = parts[0].strip()
            if fid in apps:
                continue
            apps[fid] = {"version": parts[1].strip() if len(parts) > 1 else "",
                         "name": parts[2].strip() if len(parts) > 2 else fid,
                         "summary": parts[3].strip() if len(parts) > 3 else "",
                         "remote": parts[4].strip() if len(parts) > 4 else ""}
    return apps


def _stamp():
    h = hashlib.sha256()
    paths = dep11_files() + [p for _, p in flatpak_appstream_files()]
    paths += glob.glob("/var/lib/apt/lists/*Packages*")
    for p in sorted(paths):
        try:
            st = os.stat(p)
            h.update(("%s:%d:%d;" % (p, st.st_mtime_ns, st.st_size)).encode())
        except OSError:
            pass
    h.update(str(INDEX_VERSION).encode())
    feed_paths = [core.PKG_DIR / "data" / "catalog.json", core.PKG_DIR / "data" / "release-catalog.json",
                  core.cache_dir() / "release-feed" / "release-catalog.json", core.PKG_DIR / "VERSION"]
    for p in feed_paths:
        try:
            st = os.stat(p)
            h.update(("%s:%d:%d;" % (p, st.st_mtime_ns, st.st_size)).encode())
        except OSError:
            pass
    return h.hexdigest()


def cache_file():
    return core.cache_dir() / "repo-index.json"


def build_index(env, catalog):
    t0 = time.time()
    items = []
    sources = {"cyberdeck": 0, "apt": 0, "flatpak": 0}
    suite_pkgs, suite_fps = set(), set()

    # 1. Cyberdeck catalog (signed) -> Cyberdeck category
    if catalog:
        for a in catalog["apps"]:
            if not a.get("suite"):
                continue
            if not core.app_visible(a, env) and not (a.get("suite") and a.get("kind") == "apk"):
                continue
            if a.get("package"):
                suite_pkgs.add(a["package"])
            if a.get("flatpak_id"):
                suite_fps.add(a["flatpak_id"])
            items.append({"key": "suite:" + a["id"], "id": a["id"], "name": a["name"], "summary": a.get("tagline", ""),
                          "category": "cyberdeck", "source": "cyberdeck", "kind": a["kind"], "version": a.get("version", ""),
                          "app": True, "order": sources["cyberdeck"]})
            sources["cyberdeck"] += 1

    # 2. AppStream metadata for Debian packages
    app_meta = {}
    for p in dep11_files():
        try:
            for it in parse_dep11(p):
                app_meta.setdefault(it["pkg"], it)
        except OSError:
            continue

    # 3. All APT packages
    apt = apt_packages() if env.get("apt") else {}
    for name, info in apt.items():
        if name in suite_pkgs:
            continue
        meta = app_meta.get(name)
        if meta:
            cat = _cat_from_freedesktop(meta.get("cats", []))
            disp = meta.get("name") or name
            summ = meta.get("summary") or info.get("Description", "")
            is_app = True
        else:
            cat = _cat_from_section(info.get("Section", ""))
            disp = name
            summ = info.get("Description", "")
            is_app = False
        items.append({"key": "apt:" + name, "id": name, "name": disp, "summary": summ, "category": cat,
                      "source": "apt", "kind": "apt", "version": info.get("Version", ""), "app": is_app,
                      "section": info.get("Section", "")})
        sources["apt"] += 1

    # 4. Flatpak remotes
    if env.get("flatpak"):
        fp_meta = {}
        for remote, p in flatpak_appstream_files():
            for it in parse_flatpak_xml(remote, p):
                fp_meta.setdefault(it["id"], it)
        remote_apps = flatpak_remote_apps()
        all_ids = set(remote_apps) | set(fp_meta)
        for fid in all_ids:
            if fid in suite_fps or fid.endswith(".Debug") or fid.endswith(".Sources") or ".Locale" in fid:
                continue
            m = fp_meta.get(fid, {})
            r = remote_apps.get(fid, {})
            if not remote_apps and not m:
                continue
            if remote_apps and fid not in remote_apps:
                continue  # metadata for something the remote no longer offers
            items.append({"key": "flatpak:" + fid, "id": fid, "name": m.get("name") or r.get("name") or fid,
                          "summary": m.get("summary") or r.get("summary", ""),
                          "category": _cat_from_freedesktop(m.get("cats", [])) if m else "utilities",
                          "source": "flatpak", "kind": "flatpak", "version": r.get("version", ""),
                          "app": True, "remote": r.get("remote") or m.get("remote", "")})
            sources["flatpak"] += 1

    for it in items:
        it["_n"] = it["name"].lower()
        it["_i"] = it["id"].lower()
        it["_s"] = (it.get("summary") or "").lower()
    cats = {c: 0 for c in CAT_IDS}
    app_cats = {c: 0 for c in CAT_IDS}
    for it in items:
        cats[it["category"]] = cats.get(it["category"], 0) + 1
        if it.get("app"):
            app_cats[it["category"]] = app_cats.get(it["category"], 0) + 1
    return {"index_version": INDEX_VERSION, "stamp": _stamp(), "built_at": int(time.time()),
            "build_seconds": round(time.time() - t0, 2), "sources": sources, "categories": cats, "app_categories": app_cats,
            "appstream_files": len(dep11_files()) + len(flatpak_appstream_files()), "items": items}


def load_cache():
    try:
        with open(cache_file(), "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and d.get("index_version") == INDEX_VERSION and isinstance(d.get("items"), list):
            for it in d["items"]:
                it["_n"] = it["name"].lower()
                it["_i"] = it["id"].lower()
                it["_s"] = (it.get("summary") or "").lower()
            return d
    except (OSError, ValueError):
        pass
    return None


def save_cache(idx):
    p = cache_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    slim = dict(idx)
    slim["items"] = [{k: v for k, v in it.items() if not k.startswith("_")} for it in idx["items"]]
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(slim, f, separators=(",", ":"))
    os.replace(tmp, p)


def _build_worker(force=False):
    try:
        env = core.detect_environment()
        try:
            cat = core.load_catalog()
        except core.CatalogError:
            cat = None
        cached = None if force else load_cache()
        if cached and cached.get("stamp") == _stamp():
            with LOCK:
                STATE.update(status="ready", index=cached, built_at=cached.get("built_at", 0), error="")
            return
        if cached:
            with LOCK:
                STATE.update(status="refreshing", index=cached, built_at=cached.get("built_at", 0))
        idx = build_index(env, cat)
        save_cache(idx)
        with LOCK:
            STATE.update(status="ready", index=idx, built_at=idx["built_at"], error="")
    except Exception as e:
        with LOCK:
            STATE.update(status="error" if STATE["index"] is None else "ready", error=type(e).__name__)


def start_indexing(force=False):
    with LOCK:
        if STATE["status"] in ("building", "refreshing"):
            return
        STATE["status"] = "building" if STATE["index"] is None else "refreshing"
    threading.Thread(target=_build_worker, args=(force,), daemon=True).start()


def get_index():
    with LOCK:
        return STATE["index"], STATE["status"], STATE["error"]


def status():
    idx, st, err = get_index()
    out = {"status": st, "error": err, "categories": [{"id": c, "label": l} for c, l in CATEGORIES]}
    if idx:
        out.update(sources=idx["sources"], counts=idx["categories"], app_counts=idx.get("app_categories"), built_at=idx["built_at"],
                   total=len(idx["items"]), build_seconds=idx.get("build_seconds"), appstream_files=idx.get("appstream_files"))
    return out


SOURCE_LABEL = {"cyberdeck": "Cyberdeck", "apt": "Debian / APT", "flatpak": "Flatpak"}


def query(category=None, q="", source=None, offset=0, limit=60, apps_only=False):
    idx, st, err = get_index()
    if not idx:
        return {"status": st, "items": [], "total": 0, "offset": 0}
    q = (q or "").strip().lower()[:100]
    terms = [t for t in re.split(r"\s+", q) if t]
    res = []
    for it in idx["items"]:
        if category and it["category"] != category:
            continue
        if source and it["source"] != source:
            continue
        if apps_only and not it.get("app") and not terms:
            continue
        if terms:
            hay_n, hay_i, hay_s = it["_n"], it["_i"], it["_s"]
            if not all((t in hay_n) or (t in hay_i) or (t in hay_s) for t in terms):
                continue
            if hay_n == q or hay_i == q:
                rank = 0
            elif hay_n.startswith(q) or hay_i.startswith(q):
                rank = 1
            elif q in hay_n or q in hay_i:
                rank = 2
            else:
                rank = 3
        else:
            rank = 0 if it.get("app") or it["source"] == "cyberdeck" else 1
        order = it.get("order", 0) if (it["source"] == "cyberdeck" and not terms) else 0
        res.append((rank, 0 if it["source"] == "cyberdeck" else 1, order, it["_n"], it))
    res.sort(key=lambda x: (x[0], x[1], x[2], x[3]))
    total = len(res)
    offset = max(0, int(offset))
    limit = max(1, min(int(limit), 200))
    page = [x[4] for x in res[offset:offset + limit]]
    return {"status": st, "total": total, "offset": offset, "limit": limit,
            "items": [{k: v for k, v in it.items() if not k.startswith("_")} for it in page]}


def find_item(key):
    idx, _, _ = get_index()
    if not idx or not isinstance(key, str) or len(key) > 220:
        return None
    for it in idx["items"]:
        if it["key"] == key:
            return {k: v for k, v in it.items() if not k.startswith("_")}
    return None
