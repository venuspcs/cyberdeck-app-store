"""Install, remove and update actions for Cyberdeck App Store."""
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path

from . import core

JOBS = {}
JOBS_LOCK = threading.Lock()
ACTION_LOCK = threading.Lock()


def _job_update(jid, **kw):
    with JOBS_LOCK:
        JOBS[jid].update(kw)


def job_status(jid):
    with JOBS_LOCK:
        j = JOBS.get(jid)
        return dict(j) if j else None


def start_job(kind, fn):
    jid = uuid.uuid4().hex
    with JOBS_LOCK:
        # keep the job list small
        if len(JOBS) > 50:
            for k in list(JOBS)[:-25]:
                if JOBS[k].get("state") in ("done", "error"):
                    JOBS.pop(k, None)
        JOBS[jid] = {"id": jid, "kind": kind, "state": "running", "progress": 0, "message": "Starting", "log": ""}

    def runner():
        if not ACTION_LOCK.acquire(blocking=False):
            _job_update(jid, state="error", message="Another install or update is running. Wait for it to finish, then try again.")
            return
        try:
            msg = fn(jid)
            _job_update(jid, state="done", progress=100, message=msg or "Done")
        except core.CatalogError as e:
            _job_update(jid, state="error", message=str(e))
        except Exception as e:  # never leak a traceback into the UI
            _job_update(jid, state="error", message="Something goes wrong: " + type(e).__name__)
        finally:
            ACTION_LOCK.release()

    threading.Thread(target=runner, daemon=True).start()
    return jid


def _find_app(cat, app_id):
    if not isinstance(app_id, str) or not core.ID_RE.match(app_id):
        raise core.CatalogError("That app id is not valid.")
    for a in cat["apps"]:
        if a["id"] == app_id:
            return a
    raise core.CatalogError("That app is not in the catalog.")


def _progress_cb(jid, base, span, label):
    def cb(done, total):
        pct = base + (span * done / total if total else 0)
        _job_update(jid, progress=int(pct), message=label + " " + _human(done) + (" of " + _human(total) if total else ""))
    return cb


def _human(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%.0f " % n if unit == "B" else "%.1f " % n) + unit
        n /= 1024
    return str(n)


def _tail(text, n=1500):
    text = "\n".join(l for l in (text or "").splitlines() if PRIV_START not in l).strip()
    return text[-n:]


# ------------------------------------------------------------------ elevation
ELEVATE_CALLS = []  # records each elevation in this process (tests count password prompts)


def elevated(args, timeout=3600, on_line=None):
    """Run a root action through pkexec. Only runs when the user clicks an action in the store."""
    return elevated_script('exec "$@"', list(args), timeout=timeout, on_line=on_line)


PRIV_START = "cyberdeck-app-store: admin access granted"
# Printed by the root script as soon as pkexec grants admin access, so the store can tell
# "waiting for the password" apart from "password accepted, now working".
PRIV_MARK = 'echo "%s" >&2; ' % PRIV_START


def elevated_script(script, args=(), timeout=3600, on_line=None):
    """Run several root steps inside ONE pkexec call, so one click asks for the password at most once.

    The script is a fixed string written by the store. Values such as package names only arrive as
    positional arguments ("$@"), never inside the script text, and each one is validated first.
    """
    args = list(args)
    sh = ["/bin/sh", "-c", PRIV_MARK + script, "cyberdeck-app-store"] + args
    if os.geteuid() == 0:
        ELEVATE_CALLS.append(sh)
        return core.run_stream(sh, timeout=timeout, on_line=on_line)
    pkexec = shutil.which("pkexec")
    if not pkexec:
        return 126, "", "pkexec is missing, so the store cannot ask for the admin password."
    ELEVATE_CALLS.append([pkexec] + sh)
    return core.run_stream([pkexec] + sh, timeout=timeout, on_line=on_line)


_PROGRESS_SKIP = ("CAS_", "Reading database", "(Reading database", "Selecting previously", "Preparing to unpack")


def progress_reporter(jid, waiting, working, base=15, span=60, needs_marker=True):
    """Build an on_line callback that moves the job message from the password prompt to live progress."""
    state = {"granted": not needs_marker, "pct": base + 3}

    def on_line(key, line):
        if PRIV_START in line:
            if not state["granted"]:
                state["granted"] = True
                _job_update(jid, progress=base + 3, message=working)
            return
        if not state["granted"] or line.startswith(_PROGRESS_SKIP):
            # Output before the marker comes from pkexec itself (for example a dismissed prompt).
            return
        m = re.match(r"^Progress:\s*(?:\[\s*\d+%\]\s*)?(.*)", line)
        text = (m.group(1) if m else line).strip()
        if not text:
            return
        pm = re.search(r"\[\s*(\d+)%\]", line)
        if pm:
            state["pct"] = max(state["pct"], base + 3 + int(span * min(100, int(pm.group(1))) / 100 * 0.9))
        _job_update(jid, progress=int(state["pct"]), message=working + ": " + text[:140],
                    log=_append_log(jid, line))
    return on_line


def _append_log(jid, line):
    with JOBS_LOCK:
        old = JOBS.get(jid, {}).get("log", "")
    lines = (old.splitlines() + [line])[-12:]
    return "\n".join(lines)


APT_CONF = "-o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold"
# One privileged script for Update all: refresh lists, then upgrade allowing new dependency
# packages (new kernel versions pulled in by the kernel metapackages), then system Flatpaks.
UPDATE_ALL_SCRIPT = (
    "export DEBIAN_FRONTEND=noninteractive; rc=0; "
    "if [ \"$1\" = apt ] || [ \"$1\" = both ]; then "
    "apt-get update; apt-get -y --with-new-pkgs upgrade " + APT_CONF + "; rc=$?; fi; "
    "if [ \"$1\" = flatpak ] || [ \"$1\" = both ]; then flatpak update --system -y --noninteractive || rc=$?; fi; "
    "exit $rc"
)
APT_ONE_SCRIPT = (
    "export DEBIAN_FRONTEND=noninteractive; apt-get update; exec apt-get " + APT_CONF + " \"$@\""
)


def _elevation_message(rc, so, se):
    if rc in (126, 127):
        return "The admin password prompt is cancelled or not available, so nothing changes."
    return None


# ------------------------------------------------------------------ flatpak helpers
def _flatpak_scope(flatpak_id):
    rc, so, _ = core.run(["flatpak", "info", "--user", flatpak_id], timeout=30)
    if rc == 0:
        return "--user"
    rc, so, _ = core.run(["flatpak", "info", "--system", flatpak_id], timeout=30)
    if rc == 0:
        return "--system"
    return None


def _has_flathub():
    rc, so, _ = core.run(["flatpak", "remotes", "--columns=name"], timeout=30)
    return rc == 0 and "flathub" in so.split()


# ------------------------------------------------------------------ install / remove
def install_app(cat, env, app_id, jid):
    app = _find_app(cat, app_id)
    if not core.app_visible(app, env):
        raise core.CatalogError("This app is not available on this system.")
    kind = app["kind"]
    if kind == "coming-soon":
        raise core.CatalogError(app["name"] + " is coming soon.")
    art = core.pick_artifact(app, env)

    if kind == "apt":
        pkg = app["package"]
        _job_update(jid, progress=10, message="Waiting for the admin password, then installing " + app["name"])
        rc, so, se = elevated_script(APT_ONE_SCRIPT, ["install", "-y", "--no-install-recommends", pkg],
                                     on_line=progress_reporter(jid, "", "Password accepted. Installing " + app["name"], 10, 80))
        m = _elevation_message(rc, so, se)
        if m:
            raise core.CatalogError(m)
        if rc != 0:
            raise core.CatalogError("The install does not finish. " + _tail(se or so, 400))
        return app["name"] + " is on this device now."

    if kind == "flatpak" and not art:
        fid = app["flatpak_id"]
        if not _has_flathub():
            raise core.CatalogError("The Flathub source is not set up on this system.")
        _job_update(jid, progress=10, message="Installing " + app["name"] + " from Flathub")
        rc, so, se = core.run(["flatpak", "install", "--user", "-y", "--noninteractive", "flathub", fid], timeout=3600)
        if rc != 0:
            raise core.CatalogError("The install does not finish. " + _tail(se or so, 400))
        return app["name"] + " is on this device now."

    if not art:
        raise core.CatalogError("There is no download for this processor type.")

    path = core.download_verified(art, _progress_cb(jid, 0, 70, "Downloading and checking"))
    _job_update(jid, progress=72, message="SHA-256 check passes. Installing")

    if art["format"] == "flatpak-bundle":
        rc, so, se = core.run(["flatpak", "install", "--user", "-y", "--noninteractive", "--bundle", str(path)], timeout=3600)
        if rc != 0:
            raise core.CatalogError("The Flatpak install does not finish. " + _tail(se or so, 400))
        return app["name"] + " " + app.get("version", "") + " is on this device now. SHA-256 check passes."

    if art["format"] == "tar-installer":
        tmp = Path(tempfile.mkdtemp(prefix="cas-unpack-", dir=str(core.cache_dir())))
        try:
            core.safe_extract(path, tmp)
            installer = art.get("installer", "install.sh")
            found = [p for p in tmp.rglob(installer) if p.is_file() and not p.is_symlink()]
            if len(found) != 1:
                raise core.CatalogError("The archive does not hold the expected installer.")
            rc, so, se = core.run(["sh", str(found[0])], timeout=1800)
            if rc != 0:
                raise core.CatalogError("The installer does not finish. " + _tail(se or so, 400))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        return app["name"] + " " + app.get("version", "") + " is on this device now. SHA-256 check passes."

    if art["format"] == "deb":
        _job_update(jid, progress=75, message="Waiting for the admin password, then installing " + app["name"])
        rc, so, se = elevated_script(APT_ONE_SCRIPT, ["install", "-y", str(path)],
                                     on_line=progress_reporter(jid, "", "Password accepted. Installing " + app["name"], 75, 20))
        m = _elevation_message(rc, so, se)
        if m:
            raise core.CatalogError(m)
        if rc != 0:
            raise core.CatalogError("The install does not finish. " + _tail(se or so, 400))
        return app["name"] + " is on this device now. SHA-256 check passes."

    if art["format"] == "apk":
        wd_ready = core.waydroid_packages()
        if wd_ready is None:
            dest = core.data_dir() / "apk"
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, dest / art["filename"])
            core.save_installed_record(app_id, {"downloaded": True, "file": str(dest / art["filename"]), "version": app.get("version", "")})
            return ("SHA-256 check passes and the APK is saved in " + str(dest) +
                    ". Android apps need Waydroid, which is not ready yet. Open Waydroid Setup, then install the APK with the Android App Installer.")
        _job_update(jid, progress=80, message="Installing the APK with Waydroid")
        rc, so, se = core.run(["waydroid", "app", "install", str(path)], timeout=600)
        if rc != 0:
            raise core.CatalogError("Waydroid does not install the APK. " + _tail(se or so, 400))
        core.save_installed_record(app_id, {"downloaded": True, "installed": True, "version": app.get("version", "")})
        return app["name"] + " is in your Android apps now. SHA-256 check passes."

    raise core.CatalogError("This file format is not supported.")


def remove_app(cat, env, app_id, jid):
    app = _find_app(cat, app_id)
    kind = app["kind"]
    if kind == "apt":
        _job_update(jid, progress=10, message="Waiting for the admin password, then removing " + app["name"])
        rc, so, se = elevated_script(APT_ONE_SCRIPT, ["remove", "-y", app["package"]],
                                     on_line=progress_reporter(jid, "", "Password accepted. Removing " + app["name"], 10, 80))
        m = _elevation_message(rc, so, se)
        if m:
            raise core.CatalogError(m)
        if rc != 0:
            raise core.CatalogError("The removal does not finish. " + _tail(se or so, 400))
        return app["name"] + " is no longer on this device."
    if kind == "flatpak":
        fid = app["flatpak_id"]
        scope = _flatpak_scope(fid)
        if scope is None:
            raise core.CatalogError(app["name"] + " is not on this device.")
        if scope == "--user":
            rc, so, se = core.run(["flatpak", "uninstall", "--user", "-y", "--noninteractive", fid], timeout=1800)
        else:
            rc, so, se = elevated(["flatpak", "uninstall", "--system", "-y", "--noninteractive", fid],
                                  on_line=progress_reporter(jid, "", "Password accepted. Removing " + app["name"], 10, 80))
        m = _elevation_message(rc, so, se)
        if m:
            raise core.CatalogError(m)
        if rc != 0:
            raise core.CatalogError("The removal does not finish. " + _tail(se or so, 400))
        return app["name"] + " is no longer on this device."
    raise core.CatalogError("Remove this app from its own uninstaller or from Discover.")


# ------------------------------------------------------------------ updates
def check_updates(env):
    result = {"system": [], "apps": [], "flatpak_apps": [], "notes": [], "checked_at": time.strftime("%H:%M")}
    if env["apt"]:
        rc, so, se = core.run(["apt", "list", "--upgradable"], timeout=120)
        if rc != 0:
            # fallback: simulation of apt-get upgrade (never installs anything)
            rc2, so2, _ = core.run(["apt-get", "-s", "upgrade"], timeout=120)
            sim = []
            for line in so2.splitlines():
                m2 = re.match(r"^Inst\s+(\S+)\s+\[([^\]]+)\]\s+\((\S+)", line)
                if m2:
                    sim.append({"name": m2.group(1), "new": m2.group(3), "old": m2.group(2), "source": "Debian"})
            if rc2 == 0:
                result["system"].extend(sim)
                so = ""
            else:
                result["notes"].append("The Debian update list is not readable right now.")
        for line in so.splitlines():
            # name/suite new-version arch [upgradable from: old-version]
            m = re.match(r"^([^/\s]+)/\S+\s+(\S+)\s+\S+\s+\[upgradable from: ([^\]]+)\]", line)
            if m:
                result["system"].append({"name": m.group(1), "new": m.group(2), "old": m.group(3), "source": "Debian"})
    if env["flatpak"]:
        rc, so, se = core.run(["flatpak", "remote-ls", "--updates", "--app", "--columns=application,version,name"], timeout=180)
        if rc != 0:
            result["notes"].append("Flatpak cannot reach its update source right now.")
        for line in so.splitlines():
            parts = line.split("\t")
            if parts and parts[0].strip():
                result["flatpak_apps"].append({"name": (parts[2].strip() if len(parts) > 2 and parts[2].strip() else parts[0].strip()),
                                               "id": parts[0].strip(), "new": parts[1].strip() if len(parts) > 1 else "",
                                               "source": "Flatpak"})
    result["releases"] = []
    try:
        from . import release_feed
        release_feed.refresh_feed()
        cat = core.load_catalog()
        described = core.describe_apps(cat, env)
        for item in described:
            if item.get("update"):
                result["apps"].append({"name": item["name"], "id": item["id"], "old": item["installed_version"],
                                       "new": item["version"], "source": "Cyberdeck Suite"})
        from . import release_feed
        if cat.get("feed_error"):
            result["notes"].append(cat["feed_error"])
        result["releases"] = release_feed.release_updates(cat, described)
        result["feed_generated_at"] = cat.get("feed_generated_at", "")
        result["feed_source"] = cat.get("feed_source", "")
        result["feed_ok"] = bool(cat.get("feed_products")) and not cat.get("feed_error")
        for r in result["releases"]:
            if r["status"] == "update" and not any(a["id"] == r["id"] for a in result["apps"]):
                result["apps"].append({"name": r["name"], "id": r["id"], "old": r["installed"], "new": r["latest"],
                                       "source": "Cyberdeck Suite"})
    except core.CatalogError as e:
        result["notes"].append(str(e))
    return result


def refresh_lists(jid):
    _job_update(jid, progress=10, message="Waiting for the admin password, then refreshing the package lists")
    rc, so, se = elevated_script("export DEBIAN_FRONTEND=noninteractive; exec apt-get update", [], timeout=1800,
                                 on_line=progress_reporter(jid, "", "Password accepted. Refreshing the package lists", 10, 80))
    m = _elevation_message(rc, so, se)
    if m:
        raise core.CatalogError(m)
    if rc != 0:
        raise core.CatalogError("The refresh does not finish. " + _tail(se or so, 400))
    return "The package lists are current."


def _system_flatpaks_present():
    rc, so, _ = core.run(["flatpak", "list", "--system", "--columns=application"], timeout=60)
    return rc == 0 and bool(so.strip())


def _kept_back_reason(output):
    lines = [l.strip() for l in (output or "").splitlines()]
    picked = []
    grab = False
    for l in lines:
        if "kept back" in l or "not upgraded" in l or "phased" in l.lower():
            picked.append(l)
            grab = "kept back" in l
            continue
        if grab:
            if l and not l.startswith(("0 ", "1 ")) and "upgraded" not in l:
                picked.append(l)
                continue
            grab = False
    return " ".join(picked)[:600]


def update_system(env, jid):
    """Update all. Every privileged step runs inside one pkexec call, then a live re-check decides the message."""
    _job_update(jid, progress=5, message="Checking what is upgradable")
    before = check_updates(env)
    before_sys = {u["name"] for u in before["system"]}
    before_fp = {u["id"] for u in before["flatpak_apps"]}
    before_apps = {u["id"] for u in before["apps"]}
    do_apt = bool(env["apt"]) and bool(before_sys)
    sys_fp = bool(env["flatpak"]) and _system_flatpaks_present()
    mode = "both" if (do_apt and sys_fp) else ("apt" if do_apt else ("flatpak" if sys_fp else "none"))
    out = ""
    if mode != "none":
        _job_update(jid, progress=15, message="Waiting for the admin password once, then updating")
        rc, so, se = elevated_script(UPDATE_ALL_SCRIPT, [mode],
                                     on_line=progress_reporter(jid, "", "Password accepted. Updating", 15, 45))
        out = (so or "") + "\n" + (se or "")
        m = _elevation_message(rc, so, se)
        if m:
            raise core.CatalogError(m)
        apt_failed = rc != 0
    else:
        apt_failed = False
        rc = 0
    if env["flatpak"]:
        # user Flatpaks never need the admin password
        _job_update(jid, progress=60, message="Updating Flatpak apps for this user")
        core.run_stream(["flatpak", "update", "--user", "-y", "--noninteractive"], timeout=3600,
                        on_line=progress_reporter(jid, "", "Updating Flatpak apps for this user", 60, 25, needs_marker=False))
    _job_update(jid, progress=85, message="Checking again to confirm what is updated")
    after = run_update_check(env, "after-update").get("result", {})
    after_sys = {u["name"] for u in after.get("system", [])}
    after_fp = {u["id"] for u in after.get("flatpak_apps", [])}
    after_apps = {u["id"] for u in after.get("apps", [])}
    updated = len(before_sys - after_sys) + len(before_fp - after_fp)
    kept = sorted(before_sys & after_sys)
    fp_left = sorted(before_fp & after_fp)
    suite_left = sorted(before_apps & after_apps)
    if apt_failed and not updated:
        raise core.CatalogError("The system update does not finish. " + _tail(out, 400))
    parts = []
    if updated:
        parts.append("%d item(s) are up to date now." % updated)
    if kept:
        reason = _kept_back_reason(out)
        parts.append("%d kept back by APT: %s.%s" % (len(kept), ", ".join(kept), (" " + reason) if reason else ""))
    if fp_left:
        parts.append("%d Flatpak update(s) still waiting: %s." % (len(fp_left), ", ".join(fp_left)))
    if suite_left:
        parts.append("%d Cyberdeck Suite update(s) install from their own Update button." % len(suite_left))
    if not updated and not kept and not fp_left and not suite_left:
        return "Nothing is left to update."
    if updated and not kept and not fp_left:
        return " ".join(parts)
    if not updated and (kept or fp_left):
        return "No update installs. " + " ".join(parts)
    return " ".join(parts)


def update_one(cat, env, app_id, jid):
    app = _find_app(cat, app_id)
    if app["kind"] == "flatpak" and app.get("artifacts"):
        return install_app(cat, env, app_id, jid)
    if app["kind"] == "flatpak":
        fid = app["flatpak_id"]
        scope = _flatpak_scope(fid) or "--user"
        if scope == "--user":
            rc, so, se = core.run(["flatpak", "update", "--user", "-y", "--noninteractive", fid], timeout=3600)
        else:
            _job_update(jid, progress=10, message="Waiting for the admin password, then updating " + app["name"])
            rc, so, se = elevated(["flatpak", "update", "--system", "-y", "--noninteractive", fid],
                                  on_line=progress_reporter(jid, "", "Password accepted. Updating " + app["name"], 10, 80))
        if rc != 0:
            raise core.CatalogError("The update does not finish. " + _tail(se or so, 400))
        return app["name"] + " is up to date."
    if app["kind"] == "apt":
        _job_update(jid, progress=10, message="Waiting for the admin password, then updating " + app["name"])
        rc, so, se = elevated_script(APT_ONE_SCRIPT, ["install", "-y", "--only-upgrade", app["package"]],
                                     on_line=progress_reporter(jid, "", "Password accepted. Updating " + app["name"], 10, 80))
        if rc != 0:
            raise core.CatalogError("The update does not finish. " + _tail(se or so, 400))
        return app["name"] + " is up to date."
    if app["kind"] == "archive":
        return install_app(cat, env, app_id, jid)
    raise core.CatalogError("This app has no update action.")


# ------------------------------------------------------------------ update cache and background checks
CHECK_LOCK = threading.Lock()
CHECK_STATE = {"checking": False, "started": 0.0}


def cache_path():
    return core.config_dir() / "last-update-check.json"


def update_total(result):
    if not isinstance(result, dict):
        return 0
    return sum(len(result.get(k) or []) for k in ("system", "apps", "flatpak_apps"))


def update_fingerprint(result):
    import hashlib
    keys = []
    for k in ("system", "apps", "flatpak_apps"):
        for u in result.get(k) or []:
            keys.append("%s:%s:%s" % (k, u.get("id") or u.get("name"), u.get("new")))
    return hashlib.sha256("\n".join(sorted(keys)).encode("utf-8")).hexdigest()


def load_cached_updates():
    d = core._read_json(cache_path(), None)
    if not isinstance(d, dict) or not isinstance(d.get("result"), dict):
        return None
    return d


def run_update_check(env, source):
    """Run a check (no elevation), save it to the cache, and return the cache record."""
    with CHECK_LOCK:
        CHECK_STATE["checking"] = True
        CHECK_STATE["started"] = time.time()
    try:
        result = check_updates(env)
    finally:
        with CHECK_LOCK:
            CHECK_STATE["checking"] = False
    prev = load_cached_updates() or {}
    rec = {
        "checked_epoch": int(time.time()),
        "checked_iso": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "source": source,
        "total": update_total(result),
        "fingerprint": update_fingerprint(result),
        "notified_fingerprint": prev.get("notified_fingerprint", ""),
        "result": result,
    }
    core._write_json(cache_path(), rec)
    return rec


def start_launch_check():
    """Non-blocking update check when the store opens."""
    def work():
        try:
            run_update_check(core.detect_environment(), "launch")
        except Exception:
            pass
    t = threading.Thread(target=work, daemon=True)
    t.start()
    return t


def updates_status():
    rec = load_cached_updates()
    with CHECK_LOCK:
        checking = CHECK_STATE["checking"]
    out = {"checking": checking, "background_checks": core.load_settings()["background_checks"],
           "cached": rec is not None}
    if rec:
        out.update(rec["result"])
        out["checked_epoch"] = rec.get("checked_epoch")
        out["checked_iso"] = rec.get("checked_iso")
        out["total"] = rec.get("total", update_total(rec["result"]))
        out["source"] = rec.get("source", "")
    return out


def _notify(total, result):
    ns = shutil.which("notify-send")
    if not ns:
        return False
    names = []
    for k in ("apps", "system", "flatpak_apps"):
        names.extend(u.get("name", "") for u in result.get(k) or [])
    body = ", ".join(n for n in names[:6] if n)
    if len(names) > 6:
        body += " and %d more" % (len(names) - 6)
    title = "%d update is ready" % total if total == 1 else "%d updates are ready" % total
    rc, _, _ = core.run([ns, "--app-name=Cyberdeck App Store", "--icon=cyberdeck-app-store", title, body], timeout=20)
    return rc == 0


def background_check(notify=True):
    """CLI background check. Never elevates, never opens a window. Always returns 0."""
    try:
        if not core.load_settings()["background_checks"]:
            print("Background update checks are off.")
            return 0
        rec = run_update_check(core.detect_environment(), "background")
        total = rec["total"]
        msg = "%d update available" % total if total == 1 else "%d updates available" % total
        if total > 0 and notify:
            if rec.get("notified_fingerprint") == rec["fingerprint"]:
                msg += "; the same set already has a notification, so none is sent again"
            elif _notify(total, rec["result"]):
                rec["notified_fingerprint"] = rec["fingerprint"]
                core._write_json(cache_path(), rec)
                msg += "; notification sent"
            else:
                msg += "; notify-send is not available"
        elif total == 0:
            if rec.get("notified_fingerprint"):
                rec["notified_fingerprint"] = ""
                core._write_json(cache_path(), rec)
        print(msg + ".")
    except Exception as e:
        print("The background update check cannot finish: " + type(e).__name__)
    return 0


# ------------------------------------------------------------------ repo items (APT packages and Flatpak apps from the index)
def _repo_item(key):
    from . import index
    if not isinstance(key, str):
        raise core.CatalogError("That item is not valid.")
    it = index.find_item(key)
    if not it or it["source"] not in ("apt", "flatpak"):
        raise core.CatalogError("That item is not in the repo index.")
    if it["source"] == "apt" and not core.PKG_RE.match(it["id"]):
        raise core.CatalogError("That package name is not valid.")
    if it["source"] == "flatpak" and not core.FLATPAK_RE.match(it["id"]):
        raise core.CatalogError("That Flatpak id is not valid.")
    return it


def repo_states(items):
    """Annotate index items with installed / update state."""
    apt_names = [i["id"] for i in items if i["source"] == "apt" and core.PKG_RE.match(i["id"])]
    inst = core.apt_installed(apt_names) if apt_names else {}
    fp = core.flatpak_installed() if any(i["source"] == "flatpak" for i in items) else {}
    cand = core.apt_candidates(list(inst)) if inst else {}
    fp_updates = set()
    if fp:
        rec = load_cached_updates() or {}
        for u in (rec.get("result") or {}).get("flatpak_apps", []):
            fp_updates.add(u.get("id"))
    out = []
    for i in items:
        d = dict(i)
        d["installed"] = False
        d["installed_version"] = ""
        d["update"] = False
        if i["source"] == "apt" and i["id"] in inst:
            d["installed"] = True
            d["installed_version"] = inst[i["id"]]
            c = cand.get(i["id"], "")
            if c and core._vkey(c) > core._vkey(inst[i["id"]]):
                d["update"] = True
        elif i["source"] == "flatpak" and i["id"] in fp:
            d["installed"] = True
            d["installed_version"] = fp[i["id"]]
            if i["id"] in fp_updates:
                d["update"] = True
        out.append(d)
    return out


def repo_action(env, key, action, jid):
    it = _repo_item(key)
    name = it["name"]
    if it["source"] == "apt":
        pkg = it["id"]
        if action == "install":
            _job_update(jid, progress=10, message="Waiting for the admin password, then installing " + name)
            rc, so, se = elevated_script(APT_ONE_SCRIPT, ["install", "-y", pkg],
                                         on_line=progress_reporter(jid, "", "Password accepted. Installing " + name, 10, 80))
        elif action == "update":
            _job_update(jid, progress=10, message="Waiting for the admin password, then updating " + name)
            rc, so, se = elevated_script(APT_ONE_SCRIPT, ["install", "-y", "--only-upgrade", pkg],
                                         on_line=progress_reporter(jid, "", "Password accepted. Updating " + name, 10, 80))
        elif action == "remove":
            _job_update(jid, progress=10, message="Waiting for the admin password, then removing " + name)
            rc, so, se = elevated_script(APT_ONE_SCRIPT, ["remove", "-y", pkg],
                                         on_line=progress_reporter(jid, "", "Password accepted. Removing " + name, 10, 80))
        else:
            raise core.CatalogError("That action is not supported.")
    else:
        fid = it["id"]
        remote = it.get("remote") or ""
        if action == "install":
            if not remote or not core.FLATPAK_RE.match(remote):
                raise core.CatalogError("The Flatpak source for this app is not known.")
            _job_update(jid, progress=10, message="Installing " + name)
            rc, so, se = core.run(["flatpak", "install", "--user", "-y", "--noninteractive", remote, fid], timeout=3600)
        elif action in ("remove", "update"):
            scope = _flatpak_scope(fid)
            if scope is None:
                raise core.CatalogError(name + " is not on this device.")
            verb = "uninstall" if action == "remove" else "update"
            if scope == "--user":
                rc, so, se = core.run(["flatpak", verb, "--user", "-y", "--noninteractive", fid], timeout=3600)
            else:
                rc, so, se = elevated(["flatpak", verb, "--system", "-y", "--noninteractive", fid],
                                      on_line=progress_reporter(jid, "", "Password accepted. Working on " + name, 10, 80))
        else:
            raise core.CatalogError("That action is not supported.")
    m = _elevation_message(rc, so, se)
    if m:
        raise core.CatalogError(m)
    if rc != 0:
        raise core.CatalogError("The action does not finish. " + _tail(se or so, 400))
    if action == "remove":
        return name + " is no longer on this device."
    if action == "update":
        return name + " is up to date."
    return name + " is on this device now."
