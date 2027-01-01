"""Install, update, roll back and remove the ReRdp application files. Runs as root.

Never touches sessions, accounts, homes or /var/lib/rerdp (the registry): an update keeps all of them.
Layout:  /usr/lib/rerdp/versions/<ver>/   one directory per installed version
         /usr/lib/rerdp/current           symlink to the active version (switched atomically)
         /usr/lib/rerdp/previous          name of the version that was active before (for rollback)
An update archive is validated and only whitelisted parts are unpacked; none of its scripts are executed.
"""
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

from . import paths

LIB = paths.LIB
LIBEXEC = paths.LIBEXEC
BIN = paths.BIN
POLICY = paths.POLICY
PROFILE_POLICY = paths.PROFILE_POLICY
POLKIT_RULE = paths.POLKIT_RULE


def _share_root():
    if not paths.ATOMIC:
        return "/usr/share"
    uid = os.environ.get("PKEXEC_UID") or os.environ.get("SUDO_UID")
    if uid and uid.isdigit():
        try:
            import pwd
            home = pwd.getpwuid(int(uid)).pw_dir
            return os.path.join(home, ".local", "share")
        except (KeyError, ValueError):
            pass
    return "/usr/local/share"


SHARE = _share_root()
DESKTOP = os.path.join(SHARE, "applications", "org.rerdp.ReRdp.desktop")
ICON = os.path.join(SHARE, "icons", "hicolor", "scalable", "apps", "org.rerdp.ReRdp.svg")
ICON_ROOT = os.path.join(SHARE, "icons", "hicolor")
DESKTOP_DIR = os.path.join(SHARE, "applications")
KEEP_VERSIONS = 2
MAX_FILES = 800
MAX_BYTES = 80 * 1024 * 1024
VERSION_RE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
ALLOWED = ("src/rerdp/", "data/")
REQUIRED = ("VERSION", "src/rerdp/__init__.py", "src/rerdp/helper.py", "src/rerdp/client.py", "src/rerdp/validate.py",
            "src/rerdp/registry.py", "src/rerdp/installer.py", "src/rerdp/loginhide.py", "src/rerdp/data/session-launcher.sh",
            "src/rerdp/data/keepalive.py",
            "data/org.rerdp.policy", "data/org.rerdp.profiles.policy",
            "data/50-rerdp-sessions.rules",
            "data/org.rerdp.ReRdp.desktop", "data/org.rerdp.ReRdp.svg")
PY = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable

WRAPPER = f"#!{PY} -I\nimport sys\nsys.path.insert(0, \"{LIB}/current\")\nfrom rerdp.helper import main\nsys.exit(main(role=\"%s\"))\n"
CLI = f"#!{PY}\nimport sys\nsys.path.insert(0, \"{LIB}/current\")\nfrom rerdp.__main__ import main\nmain()\n"


_COPY_IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")


class InstallError(Exception):
    pass


def vtuple(v):
    return tuple(int(x) for x in v.split("."))


def _write(path, data, mode):
    os.makedirs(os.path.dirname(path), mode=0o755, exist_ok=True)
    tmp = path + ".new"
    with open(tmp, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode())
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def current_version():
    try:
        return os.path.basename(os.readlink(os.path.join(LIB, "current")))
    except OSError:
        return None


def previous_version():
    try:
        with open(os.path.join(LIB, "previous")) as f:
            v = f.read().strip()
        return v if VERSION_RE.fullmatch(v) and os.path.isdir(os.path.join(LIB, "versions", v)) else None
    except OSError:
        return None


def read_archive(path):
    """Validate a release archive; unpack only the allowed parts into a temp dir. Returns (version, dir)."""
    try:
        tf = tarfile.open(path, "r:*")
    except (tarfile.TarError, OSError):
        raise InstallError("that file is not a readable ReRdp archive")
    tmp = tempfile.mkdtemp(prefix="rerdp-update-")
    try:
        with tf:
            members = tf.getmembers()
            if not members or len(members) > MAX_FILES:
                raise InstallError("archive is empty or has too many files")
            clean = []
            for m in members:
                n = posixpath.normpath(m.name)
                if n.startswith("/") or n == ".." or n.startswith("../") or "/../" in n or "\0" in m.name:
                    raise InstallError("archive contains unsafe paths")
                if not (m.isfile() or m.isdir()):
                    raise InstallError("archive contains links or special files")
                clean.append((m, n))
            tops = {n.split("/")[0] for _, n in clean if n != "."}
            strip = len(tops) == 1 and next(iter(tops)) not in ("VERSION", "src", "data")
            total = 0
            for m, n in clean:
                if strip:
                    n = n.split("/", 1)[1] if "/" in n else ""
                if not m.isfile() or not (n == "VERSION" or n.startswith(ALLOWED)):
                    continue
                total += m.size
                if total > MAX_BYTES:
                    raise InstallError("archive is too large")
                dest = os.path.join(tmp, n)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with tf.extractfile(m) as src, open(dest, "wb") as out:
                    shutil.copyfileobj(src, out)
                os.chmod(dest, 0o644)
        missing = [r for r in REQUIRED if not os.path.isfile(os.path.join(tmp, r))]
        if missing:
            raise InstallError("not a complete ReRdp release, missing: " + ", ".join(missing[:3]))
        with open(os.path.join(tmp, "VERSION")) as f:
            version = f.read().strip()
        if not VERSION_RE.fullmatch(version):
            raise InstallError("the archive's VERSION is not valid")
        with open(os.path.join(tmp, "src/rerdp/__init__.py")) as f:
            code = f.read()
        if f'__version__ = "{version}"' not in code:
            raise InstallError("VERSION does not match the code inside the archive")
        return version, tmp
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


def _install_tree(tree, version):
    vroot = os.path.join(LIB, "versions")
    os.makedirs(vroot, mode=0o755, exist_ok=True)
    vdir = os.path.join(vroot, version)
    stage = vdir + ".staging"
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)
    # Never install bytecode: a shipped .pyc leaks the build path and is version-specific.
    shutil.copytree(os.path.join(tree, "src", "rerdp"), os.path.join(stage, "rerdp"), ignore=_COPY_IGNORE)
    shutil.copytree(os.path.join(tree, "data"), os.path.join(stage, "data"))
    shutil.copyfile(os.path.join(tree, "VERSION"), os.path.join(stage, "VERSION"))
    for d, _, files in os.walk(stage):
        os.chmod(d, 0o755)
        for f in files:
            os.chmod(os.path.join(d, f), 0o644)
    # The bundled TigerVNC payload is executable, unlike the Python sources.
    for d, _, files in os.walk(os.path.join(stage, "rerdp", "data", "camera")):
        for f in files:
            os.chmod(os.path.join(d, f), 0o755)
    r = subprocess.run([PY, "-I", "-c", "import sys; sys.path.insert(0, sys.argv[1]); import rerdp.helper, rerdp.client, rerdp.installer",
                        stage], capture_output=True, text=True)
    if r.returncode:
        shutil.rmtree(stage, ignore_errors=True)
        raise InstallError("the new version does not load: " + r.stderr.strip()[-200:])
    old = vdir + ".old"
    shutil.rmtree(old, ignore_errors=True)
    if os.path.isdir(vdir):
        os.rename(vdir, old)
    os.rename(stage, vdir)
    shutil.rmtree(old, ignore_errors=True)
    return vdir


def _static_files(vdir):
    _write(os.path.join(LIBEXEC, "rerdp-session"), WRAPPER % "session", 0o755)
    _write(os.path.join(LIBEXEC, "rerdp-admin"), WRAPPER % "admin", 0o755)
    _write(os.path.join(LIBEXEC, "rerdp-profiles"), WRAPPER % "profiles", 0o755)
    _write(BIN, CLI, 0o755)
    replacements = {
        "org.rerdp.policy": [("/usr/libexec/rerdp", LIBEXEC)],
        "org.rerdp.profiles.policy": [("/usr/libexec/rerdp", LIBEXEC)],
        "org.rerdp.ReRdp.desktop": [("Exec=/usr/bin/rerdp", "Exec=" + BIN)],
    }
    for src, dst in (("org.rerdp.policy", POLICY), ("org.rerdp.profiles.policy", PROFILE_POLICY),
                     ("50-rerdp-sessions.rules", POLKIT_RULE),
                     ("org.rerdp.ReRdp.desktop", DESKTOP), ("org.rerdp.ReRdp.svg", ICON)):
        with open(os.path.join(vdir, "data", src), "rb") as f:
            data = f.read()
        if src.endswith((".policy", ".desktop")):
            text = data.decode()
            for old, new in replacements.get(src, ()):
                text = text.replace(old, new)
            data = text.encode()
        _write(dst, data, 0o644)
    manifest = [os.path.join(LIBEXEC, "rerdp-session"), os.path.join(LIBEXEC, "rerdp-admin"),
                os.path.join(LIBEXEC, "rerdp-profiles"), BIN, POLICY, PROFILE_POLICY, POLKIT_RULE,
                DESKTOP, ICON]
    if paths.ATOMIC:
        link = "/usr/local/bin/rerdp"
        try:
            os.makedirs("/usr/local/bin", mode=0o755, exist_ok=True)
            if os.path.lexists(link) and not os.path.islink(link):
                pass
            else:
                if os.path.lexists(link):
                    os.unlink(link)
                os.symlink(BIN, link)
                manifest.append(link)
        except OSError:
            pass
    _write(os.path.join(LIB, "install-manifest.txt"), "\n".join(manifest) + "\n", 0o644)


def _switch(version):
    cur = os.path.join(LIB, "current")
    before = current_version()
    tmp = cur + ".new"
    try:
        os.unlink(tmp)
    except OSError:
        pass
    os.symlink(os.path.join("versions", version), tmp)
    os.replace(tmp, cur)
    if before and before != version:
        _write(os.path.join(LIB, "previous"), before + "\n", 0o644)


def _prune():
    vroot = os.path.join(LIB, "versions")
    keep = {v for v in (current_version(), previous_version()) if v}
    found = sorted((d for d in os.listdir(vroot) if VERSION_RE.fullmatch(d)), key=vtuple, reverse=True)
    for d in found:
        if len(keep) >= KEEP_VERSIONS:
            break
        keep.add(d)
    for d in found:
        if d not in keep:
            shutil.rmtree(os.path.join(vroot, d), ignore_errors=True)


def migrate_state(state_dir="/var/lib/rerdp", marker="ReRdp-managed"):
    """Hide the session accounts that already exist from the login screen (new in 0.5.0). Idempotent, and it must
    never stop an install. (Updating from inside an older version runs the older, empty version of this step;
    cmd_start then hides each account the next time it starts.)"""
    try:
        import pwd
        from . import loginhide
        from .registry import Registry
        for s in Registry(state_dir).load():
            try:
                pw = pwd.getpwnam(s["username"])
            except KeyError:
                continue
            if pw.pw_gecos == marker and pw.pw_uid == s.get("uid"):
                loginhide.hide(s["username"])
    except Exception:
        pass


TIGERVNC_CHOICE = "/etc/rerdp/tigervnc"


def set_tigervnc_choice(patched):
    """Record whether sessions use the bundled patched TigerVNC or the system one."""
    _write(TIGERVNC_CHOICE, "patched\n" if patched else "official\n", 0o644)


def install_from_tree(tree):
    with open(os.path.join(tree, "VERSION")) as f:
        version = f.read().strip()
    if not VERSION_RE.fullmatch(version):
        raise InstallError("VERSION is not valid")
    vdir = _install_tree(tree, version)
    _static_files(vdir)
    migrate_state()
    _switch(version)
    _prune()
    for cmd in (["gtk-update-icon-cache", "-q", "-t", ICON_ROOT], ["update-desktop-database", "-q", DESKTOP_DIR]):
        if shutil.which(cmd[0]):
            subprocess.run(cmd, capture_output=True)
    return version


def package_managed():
    return os.path.exists(os.path.join(LIB, "package-managed"))


def update_from_archive(path):
    if package_managed():
        raise InstallError("ReRDP was installed by your system package manager; "
                           "update it with your package manager instead of an archive")
    version, tmp = read_archive(path)
    try:
        cur = current_version()
        if cur and vtuple(version) < vtuple(cur):
            raise InstallError(f"that archive ({version}) is older than the installed version ({cur}); use rollback instead")
        install_from_tree(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return {"version": version, "previous": cur}


def rollback():
    if package_managed():
        raise InstallError("ReRDP was installed by your system package manager; "
                           "manage versions with your package manager instead")
    prev = previous_version()
    if not prev:
        raise InstallError("there is no previous version to go back to")
    cur = current_version()
    _switch(prev)
    return {"version": prev, "previous": cur}


def uninstall():
    """Remove the application files only. Sessions, accounts and /var/lib/rerdp stay."""
    files = []
    try:
        files = [l.strip() for l in open(os.path.join(LIB, "install-manifest.txt")) if l.strip().startswith("/")]
    except OSError:
        pass
    for f in files:
        try:
            os.unlink(f)
        except OSError:
            pass
    for d in (LIBEXEC,):
        try:
            os.rmdir(d)
        except OSError:
            pass
    shutil.rmtree(LIB, ignore_errors=True)
    try:
        os.unlink(TIGERVNC_CHOICE)
    except OSError:
        pass
    return {"removed": len(files)}


def _main(argv):
    import argparse
    ap = argparse.ArgumentParser(prog="rerdp-installer")
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("install")
    i.add_argument("--tree", required=True)
    sub.add_parser("uninstall")
    sub.add_parser("rollback")
    a = ap.parse_args(argv)
    if os.geteuid() != 0:
        sys.exit("run as root")
    os.umask(0o022)
    try:
        if a.cmd == "install":
            print("installed version", install_from_tree(os.path.abspath(a.tree)))
        elif a.cmd == "uninstall":
            print("removed", uninstall()["removed"], "files; sessions and /var/lib/rerdp were kept")
        else:
            print("rolled back to", rollback()["version"])
    except InstallError as e:
        sys.exit("error: " + str(e))


if __name__ == "__main__":
    _main(sys.argv[1:])
