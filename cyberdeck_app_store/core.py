"""Cyberdeck App Store - core logic (standard library + the openssl tool for Ed25519)."""
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import threading
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request
import ssl
from pathlib import Path

APP_NAME = "Cyberdeck App Store"
PKG_DIR = Path(__file__).resolve().parent
WHY_FREE_URL = "https://www.veteranprepper.org/p/why-its-free.html"

SAFE_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,80}$")
PKG_RE = re.compile(r"^[a-z0-9][a-z0-9+.-]{0,100}$")
FLATPAK_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,150}$")
FILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,150}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
ALLOWED_HOSTS = {"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}
MAX_DOWNLOAD = 4 * 1024 * 1024 * 1024
D = "$"


def version():
    """Single source of truth for the version."""
    for cand in (PKG_DIR / "VERSION", PKG_DIR.parent / "VERSION"):
        try:
            v = cand.read_text(encoding="utf-8").strip()
            if re.fullmatch(r"\d+\.\d+\.\d+", v):
                return v
        except OSError:
            pass
    return "0.0.0"


def config_dir():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(base) / "cyberdeck-app-store"


def cache_dir():
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return Path(base) / "cyberdeck-app-store"


def data_dir():
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return Path(base) / "cyberdeck-app-store"


def _read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2)
    os.replace(tmp, path)


def load_settings():
    s = _read_json(config_dir() / "settings.json", {})
    if not isinstance(s, dict):
        s = {}
    s.setdefault("theme", "system")
    if s["theme"] not in ("system", "light", "dark"):
        s["theme"] = "system"
    if not isinstance(s.get("background_checks"), bool):
        s["background_checks"] = True
    return s


def save_settings(patch):
    s = load_settings()
    if isinstance(patch, dict) and patch.get("theme") in ("system", "light", "dark"):
        s["theme"] = patch["theme"]
    if isinstance(patch, dict) and isinstance(patch.get("background_checks"), bool):
        s["background_checks"] = patch["background_checks"]
    _write_json(config_dir() / "settings.json", s)
    return s


def first_run_pending():
    return not (config_dir() / "first-run-done").exists()


def mark_first_run_done():
    d = config_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / "first-run-done").write_text(time.strftime("%Y-%m-%dT%H:%M:%S%z") + "\n", encoding="utf-8")


def _read(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def detect_environment():
    forced = os.environ.get("CYBERDECK_STORE_FAKE_ENV", "")
    machine = platform.machine().lower()
    arch = {"amd64": "x86_64", "x86_64": "x86_64", "aarch64": "aarch64", "arm64": "aarch64"}.get(machine, machine)
    model = (_read("/proc/device-tree/model") or _read("/sys/firmware/devicetree/base/model")).replace("\x00", "").strip()
    osrel = _read("/etc/os-release")
    profile = _read("/etc/cyberdeck/profile").strip().lower()
    pretty = ""
    for line in osrel.splitlines():
        if line.startswith("PRETTY_NAME="):
            pretty = line.split("=", 1)[1].strip().strip('"')
    is_pi = "raspberry pi" in model.lower()
    is_cyberdeck = "cyberdeck" in osrel.lower()
    edition = "desktop"
    phone_markers = [profile, pretty.lower(), _read("/etc/cyberdeck/edition").strip().lower()]
    if any("phone" in m for m in phone_markers) or Path("/etc/cyberdeck/phone-edition").exists():
        edition = "phone"
    elif is_pi or profile == "pi":
        edition = "pi"
    elif profile == "lite" or "lite" in pretty.lower():
        edition = "lite"
    elif profile == "wsl" or "microsoft" in _read("/proc/version").lower():
        edition = "wsl"
    has_flatpak = shutil.which("flatpak") is not None
    has_apt = shutil.which("apt-get") is not None
    has_waydroid = shutil.which("waydroid") is not None
    if forced:
        parts = {p.strip().lower() for p in forced.split(",") if p.strip()}
        for e in ("pi", "lite", "phone", "wsl", "desktop"):
            if e in parts:
                edition = e
        if "pi" in parts:
            is_pi = True
        if "noflatpak" in parts:
            has_flatpak = False
        if "flatpak" in parts:
            has_flatpak = True
        if "nowaydroid" in parts:
            has_waydroid = False
        if "waydroid" in parts:
            has_waydroid = True
        if "aarch64" in parts:
            arch = "aarch64"
        if "x86_64" in parts:
            arch = "x86_64"
    apk_supported = (not is_pi) and edition != "pi" and (has_waydroid or edition == "phone")
    label = {"desktop": "Cyberdeck OS", "lite": "Cyberdeck OS Lite", "pi": "Cyberdeck OS for Raspberry Pi",
             "phone": "Cyberdeck OS Phone Edition", "wsl": "Cyberdeck OS for WSL2"}.get(edition, "Cyberdeck OS")
    if not is_cyberdeck and edition == "desktop":
        label = pretty or "Linux"
    return {
        "arch": arch, "edition": edition, "edition_label": label, "is_pi": is_pi, "is_cyberdeck": is_cyberdeck,
        "model": model, "pretty": pretty, "flatpak": has_flatpak, "apt": has_apt, "waydroid": has_waydroid,
        "apk": apk_supported, "pkexec": shutil.which("pkexec") is not None,
    }


class CatalogError(Exception):
    pass


def verify_signature(data: bytes, sig: bytes, pub: Path) -> bool:
    if not pub.exists() or not sig or len(sig) != 64:
        return False
    with tempfile.TemporaryDirectory(prefix="cas-verify-") as td:
        dp = Path(td) / "d"
        sp = Path(td) / "s"
        dp.write_bytes(data)
        sp.write_bytes(sig)
        try:
            r = subprocess.run(["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", str(pub), "-rawin",
                                "-in", str(dp), "-sigfile", str(sp)],
                               capture_output=True, timeout=20, env={"PATH": SAFE_PATH}, shell=False)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return r.returncode == 0


def load_catalog(data_path=None):
    d = Path(data_path) if data_path else PKG_DIR / "data"
    cat_p, sig_p, pub_p = d / "catalog.json", d / "catalog.json.sig", d / "catalog-signing.pub"
    try:
        raw = cat_p.read_bytes()
        sig = sig_p.read_bytes()
    except OSError as e:
        raise CatalogError("The catalog files are missing.") from e
    if not verify_signature(raw, sig, pub_p):
        raise CatalogError("The catalog signature does not match. The store refuses to use an unsigned or changed catalog.")
    try:
        cat = json.loads(raw.decode("utf-8"))
    except ValueError as e:
        raise CatalogError("The catalog is not readable.") from e
    if cat.get("schema") != 1 or not isinstance(cat.get("apps"), list):
        raise CatalogError("The catalog format is not supported.")
    for app in cat["apps"]:
        validate_app(app)
    from . import release_feed
    return release_feed.merge_feed(cat, data_path)


def validate_app(app):
    if not ID_RE.match(str(app.get("id", ""))):
        raise CatalogError("A catalog entry has a bad id.")
    kind = app.get("kind")
    if kind not in ("flatpak", "apt", "archive", "apk", "coming-soon"):
        raise CatalogError("A catalog entry has an unknown kind.")
    if kind == "apt" and not PKG_RE.match(str(app.get("package", ""))):
        raise CatalogError("A catalog entry has a bad package name.")
    if app.get("flatpak_id") and not FLATPAK_RE.match(app["flatpak_id"]):
        raise CatalogError("A catalog entry has a bad Flatpak id.")
    for art in (app.get("artifacts") or {}).values():
        if not FILE_RE.match(str(art.get("filename", ""))):
            raise CatalogError("A catalog entry has a bad file name.")
        if not SHA_RE.match(str(art.get("sha256", ""))):
            raise CatalogError("A catalog entry has a bad SHA-256 value.")
        u = urllib.parse.urlsplit(str(art.get("url", "")))
        if u.scheme != "https" or u.hostname not in ALLOWED_HOSTS:
            raise CatalogError("A catalog entry points to an address the store does not trust.")
        if art.get("format") not in ("flatpak-bundle", "tar-installer", "apk", "deb"):
            raise CatalogError("A catalog entry has an unknown file format.")
        if art.get("installer") and not FILE_RE.match(art["installer"]):
            raise CatalogError("A catalog entry has a bad installer name.")


def pick_artifact(app, env):
    arts = app.get("artifacts") or {}
    if env["is_pi"] and "pi" in arts:
        return arts["pi"]
    return arts.get(env["arch"]) or arts.get("any")


def app_visible(app, env):
    kind = app.get("kind")
    if kind == "flatpak" and not env["flatpak"]:
        return False
    if kind == "apk" and not env["apk"]:
        return False
    if kind == "apt" and not env["apt"]:
        return False
    if app.get("artifacts") and not pick_artifact(app, env):
        return False
    return True


def run(args, timeout=120, env_extra=None, input_text=None):
    """Run a fixed argument list. Never uses a shell."""
    if not isinstance(args, (list, tuple)) or not all(isinstance(a, str) for a in args):
        raise ValueError("arguments must be a list of strings")
    env = {"PATH": SAFE_PATH, "HOME": os.path.expanduser("~"), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
           "DEBIAN_FRONTEND": "noninteractive"}
    for k in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR", "USER", "DISPLAY", "WAYLAND_DISPLAY",
              "DBUS_SESSION_BUS_ADDRESS", "XAUTHORITY"):
        if k in os.environ:
            env[k] = os.environ[k]
    if env_extra:
        env.update(env_extra)
    try:
        p = subprocess.run(list(args), capture_output=True, text=True, timeout=timeout, env=env, input=input_text, shell=False)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "The command takes too long and stops."
    except OSError as e:
        return 127, "", str(e)


def run_stream(args, timeout=3600, on_line=None, env_extra=None):
    """Run a fixed argument list and hand each output line to on_line as it arrives.

    stdin is /dev/null, so a child can never sit waiting for typed input. On timeout the
    whole child process tree is stopped (pkexec itself needs root to signal, but its
    unprivileged parent is stopped and the caller gets 124).
    """
    if not isinstance(args, (list, tuple)) or not all(isinstance(a, str) for a in args):
        raise ValueError("arguments must be a list of strings")
    env = {"PATH": SAFE_PATH, "HOME": os.path.expanduser("~"), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
           "DEBIAN_FRONTEND": "noninteractive"}
    for k in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR", "USER", "DISPLAY", "WAYLAND_DISPLAY",
              "DBUS_SESSION_BUS_ADDRESS", "XAUTHORITY"):
        if k in os.environ:
            env[k] = os.environ[k]
    if env_extra:
        env.update(env_extra)
    try:
        p = subprocess.Popen(list(args), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             env=env, shell=False)
    except OSError as e:
        return 127, "", str(e)
    chunks = {"out": [], "err": []}

    def pump(stream, key):
        buf = b""
        try:
            fd = stream.fileno()
            while True:
                data = os.read(fd, 4096)
                if not data:
                    break
                chunks[key].append(data)
                buf += data
                buf = buf.replace(b"\r\n", b"\n")
                while True:
                    idx = [i for i in (buf.find(b"\n"), buf.find(b"\r")) if i >= 0]
                    if not idx:
                        break
                    i = min(idx)
                    line = buf[:i].decode("utf-8", "replace").strip()
                    buf = buf[i + 1:]
                    if line and on_line:
                        try:
                            on_line(key, line)
                        except Exception:
                            pass
            tail = buf.decode("utf-8", "replace").strip()
            if tail and on_line:
                try:
                    on_line(key, tail)
                except Exception:
                    pass
        except OSError:
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass

    threads = [threading.Thread(target=pump, args=(p.stdout, "out"), daemon=True),
               threading.Thread(target=pump, args=(p.stderr, "err"), daemon=True)]
    for t in threads:
        t.start()
    timed_out = False
    try:
        rc = p.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _stop_tree(p.pid)
        try:
            rc = p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            rc = 124
    for t in threads:
        t.join(timeout=5)
    so = b"".join(chunks["out"]).decode("utf-8", "replace")
    se = b"".join(chunks["err"]).decode("utf-8", "replace")
    if timed_out:
        return 124, so, (se + "\nThe command takes too long and stops.").strip()
    return rc, so, se


def _stop_tree(pid):
    """Stop pid and its descendants (children first), using only signals to our own processes."""
    kids = {}
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            stat = (d / "stat").read_text()
            ppid = int(stat[stat.rfind(")") + 2:].split()[1])
        except (OSError, ValueError, IndexError):
            continue
        kids.setdefault(ppid, []).append(int(d.name))
    order = []
    stack = [pid]
    while stack:
        cur = stack.pop()
        order.append(cur)
        stack.extend(kids.get(cur, []))
    import signal
    for target in reversed(order):
        try:
            os.kill(target, signal.SIGTERM)
        except OSError:
            pass


def _vkey(v):
    return tuple(int(x) if x.isdigit() else 0 for x in re.split(r"[.\-+~]", v or ""))


def flatpak_installed():
    out = {}
    if not shutil.which("flatpak"):
        return out
    rc, so, _ = run(["flatpak", "list", "--app", "--columns=application,version"], timeout=60)
    if rc != 0:
        return out
    for line in so.splitlines():
        parts = line.split("\t")
        if parts and parts[0].strip():
            fid = parts[0].strip()
            v = parts[1].strip() if len(parts) > 1 else ""
            prev = out.get(fid)
            if prev is None or _vkey(v) > _vkey(prev):
                out[fid] = v
    return out


def apt_installed(packages):
    res = {}
    if not packages or not shutil.which("dpkg-query"):
        return res
    fmt = "-f=" + D + "{Package}\t" + D + "{Version}\t" + D + "{db:Status-Status}\n"
    rc, so, _ = run(["dpkg-query", "-W", fmt] + list(packages), timeout=60)
    for line in so.splitlines():
        parts = line.split("\t")
        if len(parts) == 3 and parts[2] == "installed":
            res[parts[0]] = parts[1]
    return res


def apt_candidates(packages):
    res = {}
    if not packages or not shutil.which("apt-cache"):
        return res
    rc, so, _ = run(["apt-cache", "policy"] + list(packages), timeout=60)
    cur = None
    for line in so.splitlines():
        if line and not line[0].isspace():
            cur = line.rstrip(":")
        elif cur and "Candidate:" in line:
            c = line.split(":", 1)[1].strip()
            res[cur] = "" if c == "(none)" else c
    return res


def waydroid_packages():
    if not shutil.which("waydroid"):
        return None
    rc, so, se = run(["waydroid", "app", "list"], timeout=30)
    if rc != 0:
        return None
    pk = set()
    for line in so.splitlines():
        if "packageName:" in line:
            pk.add(line.split("packageName:", 1)[1].strip())
    return pk


def archive_installed_version(app):
    for p in app.get("detect_paths") or []:
        fp = Path(os.path.expanduser(p))
        if fp.exists():
            rx = app.get("detect_version_regex")
            if rx:
                m = re.search(rx, _read(fp))
                if m:
                    return m.group(1)
            return "installed"
    return None


def installed_records():
    d = _read_json(data_dir() / "installed.json", {})
    return d if isinstance(d, dict) else {}


def save_installed_record(app_id, rec):
    d = installed_records()
    d[app_id] = rec
    _write_json(data_dir() / "installed.json", d)


def describe_apps(cat, env):
    apps = []
    for a in cat["apps"]:
        if app_visible(a, env):
            apps.append(a)
        elif a.get("suite") and a.get("kind") == "apk":
            # Android apps stay listed on systems without Android support, as a download link,
            # so the Cyberdeck category shows every release in the signed feed.
            a = dict(a)
            a["link_only"] = True
            apps.append(a)
    fp = flatpak_installed()
    apt_pkgs = [a["package"] for a in apps if a["kind"] == "apt"]
    ai = apt_installed(apt_pkgs)
    ac = apt_candidates(apt_pkgs)
    wd = waydroid_packages() if env["apk"] else None
    recs = installed_records()
    out = []
    for a in apps:
        art = pick_artifact(a, env)
        item = {
            "id": a["id"], "name": a["name"], "tagline": a.get("tagline", ""), "summary": a.get("summary", ""),
            "category": a.get("category", "utilities"), "kind": a["kind"], "suite": bool(a.get("suite")),
            "featured": bool(a.get("featured")), "developer": a.get("developer", ""), "license": a.get("license", ""),
            "homepage": a.get("homepage", ""), "icon": a.get("icon", "*"), "color": a.get("color", "#3b5bdb"),
            "version": a.get("version", ""), "installed": False, "installed_version": "", "update": False,
            "format": (art or {}).get("format", {"apt": "deb", "flatpak": "flatpak"}.get(a["kind"], "")),
            "size": (art or {}).get("size", 0), "sha256": (art or {}).get("sha256", ""),
            "filename": (art or {}).get("filename", ""), "source": "",
        }
        if a["kind"] == "flatpak":
            fid = a.get("flatpak_id", "")
            item["source"] = "Flatpak bundle from GitHub" if art else "Flathub (Flatpak)"
            if fid in fp:
                item["installed"] = True
                item["installed_version"] = fp[fid]
                if a.get("version") and _vkey(a["version"]) > _vkey(fp[fid]):
                    item["update"] = True
        elif a["kind"] == "apt":
            item["source"] = "Debian package (apt)"
            item["version"] = ac.get(a["package"], "")
            if a["package"] in ai:
                item["installed"] = True
                item["installed_version"] = ai[a["package"]]
        elif a["kind"] == "archive":
            item["source"] = "Linux archive from GitHub"
            v = archive_installed_version(a)
            if v:
                item["installed"] = True
                item["installed_version"] = "" if v == "installed" else v
                if v != "installed" and a.get("version") and _vkey(a["version"]) > _vkey(v):
                    item["update"] = True
        elif a["kind"] == "apk" and a.get("link_only"):
            item["kind"] = "link"
            item["format"] = "apk"
            item["feed"] = True
            item["link_only"] = True
            item["release_type"] = a.get("release_type", "mobile")
            item["download_url"] = a.get("feed_download_url") or ((art or {}).get("url", ""))
            item["source"] = "Android APK download from the signed release feed"
        elif a["kind"] == "apk":
            item["source"] = "Android APK from GitHub"
            rec = recs.get(a["id"])
            if wd is not None and a.get("apk_package") in wd:
                item["installed"] = True
            elif rec and rec.get("downloaded"):
                item["downloaded"] = True
        elif a["kind"] == "coming-soon":
            item["source"] = "Coming soon"
        elif a["kind"] in ("extension", "bot", "link"):
            item["source"] = {"extension": "Browser extension from the signed release feed",
                              "bot": "Bot from the signed release feed"}.get(a["kind"], "Release from the signed release feed")
            item["download_url"] = a.get("download_url", "")
            item["release_type"] = a.get("release_type", "")
            item["install_method"] = a.get("install_method", "")
            item["sha256"] = a.get("sha256", "")
            item["feed"] = True
            item["platforms"] = a.get("platforms") or []
        if a.get("suite"):
            item["release_type"] = item.get("release_type") or a.get("release_type", "software")
            if a.get("feed_newer"):
                item["feed_newer"] = True
                item["download_url"] = a.get("feed_download_url", "")
            if a.get("feed_newer") and item["installed"] and item["installed_version"] and _vkey(a["version"]) > _vkey(item["installed_version"]):
                item["update"] = True
        out.append(item)
    order = {a["id"]: i for i, a in enumerate(cat["apps"])}
    out.sort(key=lambda x: (not x["suite"], order[x["id"]] if x["suite"] else 0, x["name"].lower()))
    return out


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        u = urllib.parse.urlsplit(newurl)
        if u.scheme != "https" or u.hostname not in ALLOWED_HOSTS:
            raise CatalogError("The download redirects to an address the store does not trust.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def tls_context():
    ctx = ssl.create_default_context()
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download_verified(art, progress=None):
    url = art["url"]
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or u.hostname not in ALLOWED_HOSTS:
        raise CatalogError("The download address is not trusted.")
    dl = cache_dir() / "downloads"
    dl.mkdir(parents=True, exist_ok=True)
    dest = dl / art["filename"]
    if dest.exists() and sha256_file(dest) == art["sha256"]:
        return dest
    tmp = dl / (art["filename"] + ".part")
    opener = urllib.request.build_opener(_SafeRedirect, urllib.request.HTTPSHandler(context=tls_context()))
    req = urllib.request.Request(url, headers={"User-Agent": "CyberdeckAppStore/" + version()})
    h = hashlib.sha256()
    total = 0
    expected = int(art.get("size") or 0)
    try:
        with opener.open(req, timeout=60) as r, open(tmp, "wb") as f:
            while True:
                chunk = r.read(1024 * 256)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_DOWNLOAD or (expected and total > expected):
                    raise CatalogError("The download is larger than the catalog says, so the store stops it.")
                h.update(chunk)
                f.write(chunk)
                if progress:
                    progress(total, expected)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    if h.hexdigest() != art["sha256"]:
        tmp.unlink(missing_ok=True)
        raise CatalogError("The SHA-256 check fails, so the store deletes the download and installs nothing.")
    os.replace(tmp, dest)
    return dest


def safe_extract(tar_path, dest):
    dest = Path(dest).resolve()
    with tarfile.open(tar_path, "r:*") as tf:
        members = tf.getmembers()
        for m in members:
            if m.issym() or m.islnk() or m.isdev() or m.isfifo():
                raise CatalogError("The archive holds links or special files, so the store does not unpack it.")
            target = (dest / m.name).resolve()
            if not str(target).startswith(str(dest) + os.sep) and target != dest:
                raise CatalogError("The archive tries to write outside its folder, so the store does not unpack it.")
        try:
            tf.extractall(dest, members=members, filter="data")
        except TypeError:
            tf.extractall(dest, members=members)
