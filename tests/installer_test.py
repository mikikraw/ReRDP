#!/usr/bin/env python3
"""Installer / updater test. Root only, THROWAWAY system: installs ReRdp for real, updates, rolls back, uninstalls.
Refuses to run if ReRdp is already installed or has sessions.   sudo python3 tests/installer_test.py
"""
import glob, io, json, os, pwd, shutil, subprocess, sys, tarfile, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
MAIN, KEEP = "itmain", "itkeep"
V0 = open(os.path.join(ROOT, "VERSION")).read().strip()
_maj, _min, _pat = (int(x) for x in V0.split("."))
V1 = f"{_maj}.{_min + 1}.0"
VOLD, VMA, VMB, VBR = "0.0.1", f"{_maj}.{_min + 2}.0", f"{_maj}.{_min + 2}.1", f"{_maj}.{_min + 3}.0"
PW = "Sup3r-secret-one"
P = F = 0


def check(label, cond, extra=""):
    global P, F
    if cond:
        P += 1
        print("PASS ", label, flush=True)
    else:
        F += 1
        print("FAIL ", label, extra, flush=True)


def sh(cmd, **kw):
    kw.setdefault("text", True)
    return subprocess.run(cmd, capture_output=True, **kw)


def wrapper(role, *args, stdin=None):
    env = dict(os.environ, SUDO_UID=str(pwd.getpwnam(MAIN).pw_uid))
    p = sh([f"/usr/libexec/rerdp/rerdp-{role}", *args], input=stdin, env=env)
    try:
        return json.loads(p.stdout.strip().splitlines()[-1])
    except Exception:
        return {"ok": False, "error": "unparseable: " + p.stdout[-200:] + p.stderr[-200:]}


def cur():
    try:
        return os.path.basename(os.readlink("/usr/lib/rerdp/current"))
    except OSError:
        return None


def rerdp_version():
    return sh(["/usr/bin/rerdp", "version"]).stdout.strip()


def tree_copy(dst, version, mutate=None):
    shutil.copytree(ROOT, dst, ignore=shutil.ignore_patterns("__pycache__", "dist", "results", "*.tar.gz"))
    open(os.path.join(dst, "VERSION"), "w").write(version + "\n")
    init = os.path.join(dst, "src/rerdp/__init__.py")
    open(init, "w").write(f'"""ReRdp."""\n__version__ = "{version}"\n')
    if mutate:
        mutate(dst)


def build_archive(version, mutate=None):
    tmp = tempfile.mkdtemp()
    top = os.path.join(tmp, f"ReRdp-{version}")
    tree_copy(top, version, mutate)
    out = os.path.join(tmp, f"ReRdp-{version}.tar.gz")
    with tarfile.open(out, "w:gz") as tf:
        tf.add(top, arcname=f"ReRdp-{version}")
    return out


def evil_archive(kind):
    tmp = tempfile.mkdtemp()
    out = os.path.join(tmp, "evil.tar.gz")
    with tarfile.open(out, "w:gz") as tf:
        def add(name, data=b"x", typ=tarfile.REGTYPE, link=""):
            ti = tarfile.TarInfo(name)
            ti.size = len(data) if typ == tarfile.REGTYPE else 0
            ti.type = typ
            ti.linkname = link
            tf.addfile(ti, io.BytesIO(data) if typ == tarfile.REGTYPE else None)
        if kind == "traversal":
            add("ReRdp-9.9.9/../../evil-traversal")
        elif kind == "absolute":
            add("/tmp/evil-absolute")
        elif kind == "symlink":
            add("ReRdp-9.9.9/src/rerdp/link", typ=tarfile.SYMTYPE, link="/etc/passwd")
        elif kind == "hardlink":
            add("ReRdp-9.9.9/src/rerdp/hl", typ=tarfile.LNKTYPE, link="/etc/passwd")
        elif kind == "incomplete":
            add("ReRdp-9.9.9/VERSION", b"9.9.9\n")
    return out


def main():
    if os.environ.get("RERDP_ALLOW_DESTRUCTIVE_TESTS") != "1":
        sys.exit("refusing to run: this test installs/uninstalls ReRdp and creates/deletes system accounts; "
                 "set RERDP_ALLOW_DESTRUCTIVE_TESTS=1 only on a disposable system")
    assert os.geteuid() == 0, "run as root"
    if os.path.exists("/usr/lib/rerdp") or os.path.exists("/usr/bin/rerdp"):
        sys.exit("refusing to run: ReRdp is already installed on this machine")
    reg = "/var/lib/rerdp/sessions.json"
    if os.path.exists(reg) and json.load(open(reg)).get("sessions"):
        sys.exit("refusing to run: ReRdp sessions exist on this machine")
    for u in (MAIN, KEEP):
        if sh(["id", u]).returncode == 0:
            sys.exit(f"refusing to run: account {u} exists")
    sh(["useradd", "-m", MAIN])
    try:
        print("== install", flush=True)
        r = sh(["bash", os.path.join(ROOT, "install.sh"), "--yes", "--desktop", "none"])
        check("install.sh --yes succeeds", r.returncode == 0, r.stdout[-300:] + r.stderr[-300:])
        check("the tested version is active, wrappers and CLI in place",
              cur() == V0 and os.access("/usr/libexec/rerdp/rerdp-admin", os.X_OK) and rerdp_version() == V0)
        check("polkit policy is valid XML with both actions",
              sh(["xmllint", "--noout", "/usr/share/polkit-1/actions/org.rerdp.policy"]).returncode == 0
              and open("/usr/share/polkit-1/actions/org.rerdp.policy").read().count("<action id=") == 2)
        check("session mount denial rule is installed",
              os.path.exists("/etc/polkit-1/rules.d/50-rerdp-sessions.rules"))

        print("== a session that must survive updates", flush=True)
        r = wrapper("admin", "create", "--name", "Keep Me", "--user", KEEP, "--desktop", "xfce", stdin=PW + "\n")
        check("session created through the installed admin entry point", r["ok"], r)
        r = wrapper("session", "start", "--user", KEEP)
        check("session started through the installed session entry point", r["ok"], r)
        check("entry points refuse each other's verbs",
              not wrapper("session", "create", "--name", "X", "--user", "xx", stdin=PW + "\n")["ok"]
              and "not available" in wrapper("admin", "start", "--user", KEEP).get("error", ""))

        print(f"== update to {V1}", flush=True)
        a3 = build_archive(V1, lambda d: open(os.path.join(d, "src/rerdp/data/marker.txt"), "w").write("v3"))
        r = wrapper("admin", "update", "--archive", a3)
        check("update succeeds and reports old and new version", r.get("ok") and r.get("version") == V1 and r.get("previous") == V0, r)
        check("the new version is active, the old one kept for rollback", cur() == V1 and os.path.isdir(f"/usr/lib/rerdp/versions/{V0}")
              and open("/usr/lib/rerdp/previous").read().strip() == V0)
        check("the new files are really the ones running", rerdp_version() == V1
              and os.path.exists(f"/usr/lib/rerdp/versions/{V1}/rerdp/data/marker.txt"))
        sess = json.load(open(reg))["sessions"]
        check("registry, account and running session survived the update",
              len(sess) == 1 and sess[0]["username"] == KEEP and pwd.getpwnam(KEEP).pw_gecos == "ReRdp-managed"
              and any(s["running"] for s in wrapper("session", "list")["sessions"]))
        check("the new code can stop and start the same session", wrapper("session", "stop", "--user", KEEP)["ok"]
              and wrapper("session", "start", "--user", KEEP)["ok"])

        print("== rollback", flush=True)
        r = wrapper("admin", "rollback")
        check("rollback returns to the old version", r.get("ok") and cur() == V0 and rerdp_version() == V0
              and open("/usr/lib/rerdp/previous").read().strip() == V1, r)
        check("session untouched by rollback", len(json.load(open(reg))["sessions"]) == 1)

        print("== hostile and broken archives change nothing", flush=True)
        bad = {
            "path traversal": evil_archive("traversal"), "absolute path": evil_archive("absolute"),
            "symlink member": evil_archive("symlink"), "hardlink member": evil_archive("hardlink"),
            "incomplete release": evil_archive("incomplete"),
            "not an archive": "/etc/hostname",
            "older than installed": build_archive(VOLD),
            "version/code mismatch": build_archive(VMA, lambda d: open(os.path.join(d, "VERSION"), "w").write(VMB + "\n")),
            "code that does not load": build_archive(VBR, lambda d: open(os.path.join(d, "src/rerdp/helper.py"), "a").write("\nthis is not python\n")),
        }
        for label, path in bad.items():
            r = wrapper("admin", "update", "--archive", path)
            check(f"rejected: {label}", not r["ok"] and cur() == V0, r)
        check("nothing was written outside the install", not os.path.exists("/etc/evil-traversal")
              and not os.path.exists("/tmp/evil-absolute") and not glob.glob("/usr/lib/rerdp/versions/*.staging")
              and sorted(os.listdir("/usr/lib/rerdp/versions")) == sorted([V0, V1]) and glob.glob("/tmp/rerdp-update-*") == [])
        check("relative archive path is refused", not wrapper("admin", "update", "--archive", "relative.tar.gz")["ok"])

        print("== reinstall keeps everything, uninstall keeps sessions", flush=True)
        r = sh(["bash", os.path.join(ROOT, "install.sh"), "--yes", "--desktop", "none"])
        check("running install.sh again (reinstall) works and keeps the session",
              r.returncode == 0 and cur() == V0 and len(json.load(open(reg))["sessions"]) == 1, r.stdout[-200:])
        r = sh(["bash", os.path.join(ROOT, "install.sh"), "--uninstall", "--yes"])
        check("uninstall removes the application", r.returncode == 0 and not os.path.exists("/usr/lib/rerdp")
              and not os.path.exists("/usr/bin/rerdp") and not os.path.exists("/usr/libexec/rerdp/rerdp-admin")
              and not os.path.exists("/usr/share/polkit-1/actions/org.rerdp.policy")
              and not os.path.exists("/etc/polkit-1/rules.d/50-rerdp-sessions.rules"), r.stdout[-300:])
        check("uninstall keeps the registry and the account", os.path.exists(reg)
              and sh(["id", KEEP]).returncode == 0)
    finally:
        sh(["pkill", "-KILL", "-u", KEEP])
        time.sleep(1)
        sh(["userdel", "-rf", KEEP])
        sh(["userdel", "-rf", MAIN])
        shutil.rmtree("/var/lib/rerdp", ignore_errors=True)
        shutil.rmtree("/run/rerdp", ignore_errors=True)
        shutil.rmtree("/usr/lib/rerdp", ignore_errors=True)
        for f in glob.glob("/tmp/.X1[0-9][0-9]-lock") + glob.glob("/tmp/.X11-unix/X1[0-9][0-9]"):
            try:
                os.unlink(f)
            except OSError:
                pass
    print(f"\nRESULT: {P} passed, {F} failed")
    return F == 0


sys.exit(0 if main() else 1)
