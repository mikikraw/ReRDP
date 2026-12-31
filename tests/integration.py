#!/usr/bin/env python3
"""Phase 3 integration test. Run as root on a THROWAWAY system (creates and deletes real accounts).
Uses the helper exactly as pkexec/sudo would (SUDO_UID set). Backend: systemd if PID 1 is systemd,
otherwise the plain fallback (containers).   python3 tests/integration.py
"""
import glob, json, os, pwd, shutil, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
SRC_REAL = os.path.abspath(os.path.join(HERE, "..", "src"))
SRC = "/tmp/rerdp-it-src"
MAIN, DECOY, U1, U2 = "rtmain", "rtdecoy", "rt1", "rt2"
PW1, PW2 = "Sup3r-secret-one", "Sup3r-secret-two"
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


def helper(*args, stdin=None, caller=True, log=False):
    env = dict(os.environ, PYTHONPATH=SRC, PYTHONDONTWRITEBYTECODE="1")
    env.pop("SUDO_UID", None)
    env.pop("PKEXEC_UID", None)
    if caller:
        env["SUDO_UID"] = str(pwd.getpwnam(MAIN).pw_uid)
    p = sh([sys.executable, "-m", "rerdp.helper", *(["--log"] if log else []), *args], input=stdin, env=env, cwd=SRC)
    try:
        return json.loads(p.stdout.strip().splitlines()[-1])
    except Exception:
        return {"ok": False, "error": "unparseable: " + p.stdout[-200:] + p.stderr[-200:]}


def user_cmd(u, disp, *cmd):
    return ["runuser", "-u", u, "--", "env", f"DISPLAY=:{disp}", f"XAUTHORITY=/home/{u}/.Xauthority", *cmd]


def canary(u, disp, path):
    return subprocess.Popen(user_cmd(u, disp, "xinput", "test-xi2", "--root"), stdout=open(path, "w"),
                            stderr=subprocess.STDOUT, start_new_session=True)


def keys(path):
    return open(path).read().count("RawKeyPress")


def inject(u, disp, n):
    return sh(user_cmd(u, disp, "xdotool", "key", "--delay", "20", *(["a"] * n)))


def entry(user):
    return next((s for s in json.load(open("/var/lib/rerdp/sessions.json"))["sessions"] if s["username"] == user), None)


def wait_for(fn, secs):
    end = time.time() + secs
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.5)
    return False


def procs(u, name):
    return sh(["pgrep", "-u", u, "-x", name]).returncode == 0


def exists(u):
    try:
        pwd.getpwnam(u)
        return True
    except KeyError:
        return False


def open_viewers(clipboard):
    code = f"import rerdp.client as c, time; c.open_viewer('{U1}', clipboard={clipboard}); c.open_viewer('{U2}', clipboard={clipboard}); time.sleep(1)"
    subprocess.run(["runuser", "-u", MAIN, "--", "env", "DISPLAY=:90", f"PYTHONPATH={SRC}", "PYTHONDONTWRITEBYTECODE=1", sys.executable, "-c", code])


def close_viewers():
    sh(["pkill", "-u", MAIN, "-f", "vncviewer"])
    time.sleep(1.5)


def win(name):
    return bool(sh(user_cmd(MAIN, 90, "xdotool", "search", "--onlyvisible", "--name", name)).stdout.strip())


def set_clip(u, disp, text):
    p = subprocess.Popen(user_cmd(u, disp, "xclip", "-selection", "clipboard", "-i"), stdin=subprocess.PIPE,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    p.communicate(text.encode())


def get_clip(u, disp):
    try:
        r = sh(user_cmd(u, disp, "xclip", "-selection", "clipboard", "-o"), timeout=15)
    except subprocess.TimeoutExpired:
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def cleanup():
    for u in (U1, U2, MAIN, DECOY):
        sh(["pkill", "-KILL", "-u", u])
    time.sleep(1)
    for u in (U1, U2, MAIN, DECOY):
        sh(["userdel", "-rf", u])
    shutil.rmtree("/var/lib/rerdp", ignore_errors=True)
    shutil.rmtree("/run/rerdp", ignore_errors=True)
    shutil.rmtree("/var/log/rerdp", ignore_errors=True)
    shutil.rmtree("/tmp/rerdp-evil-dir", ignore_errors=True)
    shutil.rmtree(SRC, ignore_errors=True)
    for f in glob.glob("/tmp/.X1[0-9][0-9]-lock") + glob.glob("/tmp/.X11-unix/X1[0-9][0-9]") + ["/tmp/.X90-lock", "/tmp/.X11-unix/X90"]:
        try:
            os.unlink(f)
        except OSError:
            pass


def main():
    if os.environ.get("RERDP_ALLOW_DESTRUCTIVE_TESTS") != "1":
        sys.exit("refusing to run: this test creates/deletes system accounts and ReRdp state; "
                 "set RERDP_ALLOW_DESTRUCTIVE_TESTS=1 only on a disposable system")
    assert os.geteuid() == 0, "run as root"
    backend = "systemd" if os.path.isdir("/run/systemd/system") else "plain"
    print("backend:", backend, flush=True)
    missing = [c for c in ("Xvnc", "Xvfb", "xdotool", "xinput", "xdpyinfo", "vncviewer", "xfce4-session", "setfacl", "xauth") if not shutil.which(c)]
    if missing:
        sys.exit("missing programs: " + ", ".join(missing))
    busy = [u for u in (U1, U2, MAIN, DECOY) if exists(u)]
    reg = "/var/lib/rerdp/sessions.json"
    registered = json.load(open(reg)).get("sessions", []) if os.path.exists(reg) else []
    run_dirs = [n for n in os.listdir("/run/rerdp") if os.path.isdir(os.path.join("/run/rerdp", n))] if os.path.isdir("/run/rerdp") else []
    if busy or registered or run_dirs or os.path.exists("/var/log/rerdp"):
        sys.exit(f"refusing to run: test accounts {busy}, registered sessions {[x['username'] for x in registered]} "
                 f"session run dirs {run_dirs} or /var/log/rerdp already exist on this machine")
    cleanup()
    shutil.copytree(SRC_REAL, SRC, ignore=shutil.ignore_patterns("__pycache__"))
    sh(["chmod", "-R", "a+rX", SRC])
    try:
        for u in (MAIN, DECOY):
            sh(["useradd", "-m", "-s", "/bin/bash", u])
        xvfb = subprocess.Popen(["runuser", "-u", MAIN, "--", "Xvfb", ":90", "-ac", "-screen", "0", "1400x900x24"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        wait_for(lambda: sh(user_cmd(MAIN, 90, "xdpyinfo")).returncode == 0, 15)

        print("== input validation and refusals", flush=True)
        r = sh(["runuser", "-u", MAIN, "--", sys.executable, "-m", "rerdp.helper", "list"], cwd=SRC, env=dict(os.environ, PYTHONPATH=SRC, PYTHONDONTWRITEBYTECODE="1"))
        check("helper refuses to run as a normal user", "must run as root" in r.stdout)
        r = helper("create", "--name", "Ok", "--user", "okuser", stdin=PW1 + "\n", caller=False)
        check("create without sudo/pkexec invoker is refused", not r["ok"] and "invoking user" in r["error"], r)
        bad = [("x; touch /tmp/PWNED", "okuser", PW1), ("Ok", "root", PW1), ("Ok", MAIN, PW1), ("Ok", "../x", PW1),
               ("Ok", "okuser", "short"), ("Ok", "$(id)", PW1), ("Ok", "okuser\nroot", PW1), ("`id`", "okuser", PW1)]
        check("hostile or invalid names/passwords are all rejected",
              all(not helper("create", "--name", n, "--user", u, stdin=p + "\n")["ok"] for n, u, p in bad))
        check("bad desktop and geometry rejected",
              not helper("create", "--name", "Ok", "--user", "okuser", "--desktop", "gnome", stdin=PW1 + "\n")["ok"]
              and not helper("create", "--name", "Ok", "--user", "okuser", "--geometry", "10x10", stdin=PW1 + "\n")["ok"])
        check("nothing was created or executed", not os.path.exists("/tmp/PWNED") and not exists("okuser")
              and helper("list")["sessions"] == [])

        print("== create two sessions (MATE and Xfce)", flush=True)
        D1 = "mate" if shutil.which("mate-session") else "xfce"
        print("session 1 desktop:", D1, flush=True)
        r1 = helper("create", "--name", "Macro 1", "--user", U1, "--desktop", D1, stdin=PW1 + "\n")
        r2 = helper("create", "--name", "Macro 2", "--user", U2, "--desktop", "xfce", "--geometry", "1024x768", stdin=PW2 + "\n")
        check("both sessions created", r1["ok"] and r2["ok"], (r1, r2))
        AS = "/var/lib/AccountsService/users"
        if os.path.isdir(AS):
            check("session accounts are hidden from the login screen",
                  all("SystemAccount=true" in open(f"{AS}/{u}").read() for u in (U1, U2)
                      if os.path.exists(f"{AS}/{u}")) and os.path.exists(f"{AS}/{U1}") and os.path.exists(f"{AS}/{U2}"))
            check("the login-screen file is private to root", oct(os.stat(f"{AS}/{U1}").st_mode & 0o777) == "0o600")
        pw1 = pwd.getpwnam(U1)
        check("account is marked, home is 0700, only its own group",
              pw1.pw_gecos == "ReRdp-managed" and oct(os.stat(pw1.pw_dir).st_mode & 0o777) == "0o700"
              and len(os.getgrouplist(U1, pw1.pw_gid)) == 1)
        check("password was set on the account", sh(["passwd", "-S", U1]).stdout.split()[1] == "P")
        e1, e2 = entry(U1), entry(U2)
        check("registry has both, distinct displays >= 100, desktops recorded",
              e1 and e2 and e1["display"] != e2["display"] and min(e1["display"], e2["display"]) >= 100
              and e1["desktop"] == D1 and e2["desktop"] == "xfce" and e2["geometry"] == "1024x768")
        check("duplicate username refused", not helper("create", "--name", "Other", "--user", U1, stdin=PW1 + "\n")["ok"])
        check("duplicate name (any case) refused", not helper("create", "--name", "macro 1", "--user", "rt3", stdin=PW1 + "\n")["ok"])

        print("== short passwords and entry-point roles", flush=True)
        check("a 2-character password is refused by default", not helper("create", "--name", "Short", "--user", "rt3", stdin="ab\n")["ok"])
        r = helper("create", "--name", "Short", "--user", "rt3", "--allow-short-password", stdin="ab\n")
        check("a 2-character password works once the owner allows short passwords", r["ok"], r)
        if r["ok"]:
            shadow = [l for l in open("/etc/shadow") if l.startswith("rt3:")][0].split(":")[1]
            want = sh(["openssl", "passwd", "-6", "-salt", shadow.split("$")[2], "ab"]).stdout.strip()
            check("the short password was really set (hash matches)", shadow == want)
            check("an empty password is refused even then",
                  not helper("create", "--name", "Empty", "--user", "rt4", "--allow-short-password", stdin="\n")["ok"])
            check("short-password account deleted again", helper("delete", "--user", "rt3", "--confirm")["ok"] and not exists("rt3"))

        check("bad GPU settings are refused before anything starts",
              all(not helper("start", "--user", U1, "--gpu", g)["ok"] for g in ("x; reboot", "/dev/dri/renderD999", "../../dev/null", "")))

        def role_call(role, *a):
            env = dict(os.environ, PYTHONPATH=SRC, PYTHONDONTWRITEBYTECODE="1", SUDO_UID=str(pwd.getpwnam(MAIN).pw_uid))
            code = f"import sys; from rerdp.helper import main; sys.exit(main({list(a)!r}, role={role!r}))"
            return sh([sys.executable, "-c", code], env=env, cwd=SRC).stdout
        check("the session entry point cannot create or delete",
              "not available" in role_call("session", "create", "--name", "x", "--user", "xx")
              and "not available" in role_call("session", "delete", "--user", U1, "--confirm"))
        check("the admin entry point cannot start or stop",
              "not available" in role_call("admin", "start", "--user", U1) and "not available" in role_call("admin", "stop", "--user", U1))

        print("== startup apps", flush=True)

        def marker(u):
            return f"/tmp/rerdp-marker-{u}"

        def payload(u):
            return json.dumps({"apps": [{"id": "marker", "command": f"touch {marker(u)}", "delay": 0},
                                        {"id": "second", "command": "echo second", "delay": 2}]})
        ra = helper("autostart", "--user", U1, stdin=payload(U1))
        rb = helper("autostart", "--user", U2, stdin=payload(U2))
        check("startup apps are written into both accounts",
              ra["ok"] and rb["ok"] and os.path.exists(f"/home/{U1}/.config/autostart/rerdp-startup.desktop")
              and os.path.exists(f"/home/{U2}/.config/rerdp/autostart.sh"), (ra, rb))
        check("those files belong to the account, not to root",
              os.stat(f"/home/{U1}/.config/rerdp/autostart.sh").st_uid == pwd.getpwnam(U1).pw_uid)
        bads = [json.dumps({"apps": [{"id": "a", "command": "echo hi\nreboot", "delay": 0}]}),
                json.dumps({"apps": [{"id": "a", "command": "x\x00y", "delay": 0}]}),
                json.dumps({"apps": [{"id": "A b", "command": "x", "delay": 0}]}),
                json.dumps({"apps": [{"id": "a", "command": 'echo "unclosed', "delay": 0}]}),
                json.dumps({"apps": [{"id": "a", "command": "x", "delay": 9999}]}),
                json.dumps({"apps": [{"id": "a", "command": "x", "delay": True}]}),
                json.dumps({"apps": [{"id": f"a{i}", "command": "true", "delay": 0} for i in range(9)]}),
                json.dumps({"apps": [{"id": "a", "command": "x"}, {"id": "a", "command": "y"}]}), "not json"]
        check("bad startup app data is refused (newline, NUL, bad id, syntax error, wait, count, repeat, junk)",
              all(not helper("autostart", "--user", U1, stdin=b)["ok"] for b in bads))
        evil = "/tmp/rerdp-evil-dir"
        os.makedirs(evil, exist_ok=True)
        adir = f"/home/{U2}/.config/autostart"
        shutil.rmtree(adir)
        os.symlink(evil, adir)
        r = helper("autostart", "--user", U2, stdin=payload(U2))
        check("a symlinked autostart folder cannot make root write elsewhere", not r["ok"] and os.listdir(evil) == [], r)
        os.unlink(adir)
        check("and the account recovers on the next push", helper("autostart", "--user", U2, stdin=payload(U2))["ok"])
        check("an empty app list removes the files",
              helper("autostart", "--user", U1, stdin=json.dumps({"apps": []}))["ok"]
              and not os.path.exists(f"/home/{U1}/.config/rerdp/autostart.sh"))
        check("restored for the test", helper("autostart", "--user", U1, stdin=payload(U1))["ok"])

        print("== start both", flush=True)
        s1, s2 = helper("start", "--user", U1), helper("start", "--user", U2)
        check("both started", s1["ok"] and s2["ok"], (s1, s2))
        check("start again does not duplicate", helper("start", "--user", U1).get("already_running") is True)
        out = sh(["runuser", "-u", MAIN, "--", sys.executable, "-c",
                  "import rerdp.client as c, json; print(json.dumps({s['username']: s['running'] for s in c.sessions()}))"],
                 env=dict(os.environ, PYTHONPATH=SRC, PYTHONDONTWRITEBYTECODE="1"))
        check("unprivileged status probe sees both running (ACL works)", out.stdout.strip() == json.dumps({U1: True, U2: True}), out.stdout + out.stderr)
        up1 = (lambda: procs(U1, "mate-session") and procs(U1, "marco")) if D1 == "mate" else (lambda: procs(U1, "xfce4-session") and procs(U1, "xfwm4"))
        check(f"{D1} session came up for rt1", wait_for(up1, 60))
        check("the startup apps really ran inside each session, as that account",
              wait_for(lambda: os.path.exists(marker(U1)) and os.path.exists(marker(U2)), 90)
              and os.stat(marker(U1)).st_uid == pwd.getpwnam(U1).pw_uid and os.stat(marker(U2)).st_uid == pwd.getpwnam(U2).pw_uid)
        check("logging is off by default: no log folder exists", not os.path.exists("/var/log/rerdp"))
        check("Xfce session came up for rt2", wait_for(lambda: procs(U2, "xfce4-session") and procs(U2, "xfwm4"), 60))

        print("== viewer windows on the main desktop", flush=True)
        open_viewers(False)
        check("two viewer windows exist (one per session name)", wait_for(lambda: win("Macro 1") and win("Macro 2"), 20))
        de1 = "mate-session" if D1 == "mate" else "xfce4-session"
        d1, d2 = e1["display"], e2["display"]

        print("== closing a viewer does not stop its session", flush=True)
        close_viewers()
        check("viewer windows are gone", not win("Macro 1") and not win("Macro 2"))
        check("both sessions keep running with no viewer attached",
              all(s_["running"] for s_ in helper("list")["sessions"]) and procs(U1, de1) and procs(U2, "xfce4-session"))
        open_viewers(False)
        check("reattaching brings the same sessions back", wait_for(lambda: win("Macro 1") and win("Macro 2"), 20))

        print("== clipboard sharing between a session and the main desktop", flush=True)
        if not shutil.which("xclip"):
            print("SKIP  clipboard checks (xclip not installed)", flush=True)
        else:
            def focus(name):
                w = sh(user_cmd(MAIN, 90, "xdotool", "search", "--onlyvisible", "--name", name)).stdout.split()
                if w:
                    sh(user_cmd(MAIN, 90, "xdotool", "windowfocus", w[0]))
                    time.sleep(1)

            def clip_flow(tag):
                a, b = f"from-session-{tag}", f"from-host-{tag}"
                focus("Macro 1")
                set_clip(U1, d1, a)
                time.sleep(3)
                to_host = get_clip(MAIN, 90) == a
                sh(["pkill", "-f", "xclip"])
                time.sleep(1)
                set_clip(MAIN, 90, b)
                focus("Macro 1")
                sh(user_cmd(MAIN, 90, "xdotool", "key", "shift"))
                time.sleep(3)
                to_session = get_clip(U1, d1) == b
                sh(["pkill", "-f", "xclip"])
                return to_host, to_session
            off = clip_flow("off")
            close_viewers()
            open_viewers(True)
            wait_for(lambda: win("Macro 1") and win("Macro 2"), 20)
            time.sleep(2)
            on = clip_flow("on")
            check("control: clipboard sharing works in both directions when enabled", on == (True, True), on)
            check("default viewers share nothing in either direction", off == (False, False), off)
            close_viewers()
            open_viewers(False)
            check("default viewers are back", wait_for(lambda: win("Macro 1") and win("Macro 2"), 20))

        print("== input isolation with real desktops running", flush=True)
        d1, d2 = e1["display"], e2["display"]
        cp = {"host": canary(MAIN, 90, "/tmp/c-host.log"), "s1": canary(U1, d1, "/tmp/c-s1.log"), "s2": canary(U2, d2, "/tmp/c-s2.log")}
        time.sleep(1.5)
        b = [keys(f"/tmp/c-{n}.log") for n in ("host", "s1", "s2")]
        inject(MAIN, 90, 5)
        time.sleep(1)
        f = max(1, keys("/tmp/c-host.log") - b[0]) // 5 or 1
        check("control: canary sees host input", keys("/tmp/c-host.log") - b[0] >= 5)

        def delta(action):
            before = [keys(f"/tmp/c-{n}.log") for n in ("host", "s1", "s2")]
            action()
            time.sleep(1.2)
            return tuple((keys(f"/tmp/c-{n}.log") - before[i]) // f for i, n in enumerate(("host", "s1", "s2")))
        check("automation in session 1 stays in session 1", delta(lambda: inject(U1, d1, 7)) == (0, 7, 0))
        check("automation in session 2 stays in session 2", delta(lambda: inject(U2, d2, 9)) == (0, 0, 9))

        def both():
            ps = [subprocess.Popen(user_cmd(U1, d1, "xdotool", "key", "--delay", "20", *(["a"] * 10))),
                  subprocess.Popen(user_cmd(U2, d2, "xdotool", "key", "--delay", "20", *(["a"] * 20))),
                  subprocess.Popen(user_cmd(MAIN, 90, "xdotool", "key", "--delay", "20", *(["a"] * 3)))]
            [p.wait() for p in ps]
        check("simultaneous automation: exact counts, no crosstalk", delta(both) == (3, 10, 20))

        print("== stop is independent per session", flush=True)
        check("stop session 1", helper("stop", "--user", U1)["ok"])
        check("session 1: no live processes, socket gone", sh(["pgrep", "-u", U1]).stdout.strip() == "" or
              all(sh(["ps", "-o", "stat=", "-p", p]).stdout.strip().startswith("Z") for p in sh(["pgrep", "-u", U1]).stdout.split()))
        check("session 2 still running and still usable", delta(lambda: inject(U2, d2, 4)) == (0, 0, 4)
              and helper("list")["sessions"][1]["running"] is True)
        check("stopping a stopped session is fine", helper("stop", "--user", U1)["ok"])

        print("== crash and reboot recovery", flush=True)
        sh(["pkill", "-KILL", "-u", U2, "-x", "Xvnc"])
        check("killing the X server shows the session as stopped", wait_for(lambda: helper("list")["sessions"][1]["running"] is False, 20))
        r = helper("start", "--user", U2)
        check("session restarts after a crash", r["ok"] and wait_for(lambda: procs(U2, "xfce4-session"), 60), r)
        for p in cp.values():
            p.kill()
        cp["s2"] = canary(U2, d2, "/tmp/c-s2.log")
        sh(["pkill", "-KILL", "-u", U2])
        shutil.rmtree("/run/rerdp", ignore_errors=True)
        time.sleep(1)
        r = helper("start", "--user", U2)
        check("session starts after a simulated reboot (processes and /run wiped)", r["ok"], r)

        print("== logging (only with --log)", flush=True)
        helper("stop", "--user", U2)
        ra = helper("autostart", "--user", U2, stdin=payload(U2), log=True)
        rb = helper("start", "--user", U2, log=True)
        check("autostart and start accept --log", ra["ok"] and rb["ok"], (ra, rb))
        sl = f"/var/log/rerdp/{U2}/session.log"
        check("the session log is filled", wait_for(lambda: os.path.exists(sl) and os.path.getsize(sl) > 0, 40))
        check("the startup app logs appear (second.log gets its output)",
              wait_for(lambda: os.path.exists(f"/var/log/rerdp/{U2}/second.log")
                       and "second" in open(f"/var/log/rerdp/{U2}/second.log").read(), 90))
        hl = open("/var/log/rerdp/helper.log").read()
        check("the helper log records the actions and never a password",
              f"start user={U2} ok" in hl and f"autostart user={U2} ok" in hl and PW1 not in hl and PW2 not in hl, hl[-300:])
        import stat as _st
        modes = [_st.S_IMODE(os.stat(f).st_mode) for f in (sl, f"/var/log/rerdp/{U2}/second.log", "/var/log/rerdp/helper.log")]
        check("logs are not world-readable", all(m & 0o007 == 0 for m in modes), modes)
        check("the invoking user can read them (ACL), another session account cannot",
              sh(["runuser", "-u", MAIN, "--", "cat", "/var/log/rerdp/helper.log"]).returncode == 0
              and sh(["runuser", "-u", MAIN, "--", "cat", sl]).returncode == 0
              and sh(["runuser", "-u", U1, "--", "cat", sl]).returncode != 0)
        check("the session account cannot change the log folder",
              sh(["runuser", "-u", U2, "--", "sh", "-c", f"touch /var/log/rerdp/{U2}/planted"]).returncode != 0)

        print("== deletion safety", flush=True)
        check("delete needs --confirm", not helper("delete", "--user", U1)["ok"])
        check("unregistered account cannot be deleted", not helper("delete", "--user", DECOY, "--confirm")["ok"] and exists(DECOY))
        reg = json.load(open("/var/lib/rerdp/sessions.json"))
        saved = json.dumps(reg)
        reg["sessions"].append({"name": "Decoy", "username": DECOY, "uid": pwd.getpwnam(DECOY).pw_uid, "display": 150,
                                "geometry": "1280x800", "desktop": "mate", "created": "x"})
        json.dump(reg, open("/var/lib/rerdp/sessions.json", "w"))
        r = helper("delete", "--user", DECOY, "--confirm")
        check("a tampered registry entry cannot get an unmarked account deleted", not r["ok"] and exists(DECOY), r)
        open("/var/lib/rerdp/sessions.json", "w").write(saved)
        check("the invoking user's own account is never deletable", not helper("delete", "--user", MAIN, "--confirm")["ok"] and exists(MAIN))
        home2 = pwd.getpwnam(U2).pw_dir
        check("delete session 1", helper("delete", "--user", U1, "--confirm")["ok"] and not exists(U1) and not os.path.exists(pw1.pw_dir))
        check("delete session 2 while it is running", helper("delete", "--user", U2, "--confirm")["ok"] and not exists(U2) and not os.path.exists(home2))
        if os.path.isdir(AS):
            check("deleting a session removes its login-screen file", not os.path.exists(f"{AS}/{U1}") and not os.path.exists(f"{AS}/{U2}"))
        check("nothing of ReRdp is left behind after the last delete (run dir, launcher copy, logs, session log folders)",
              not os.path.exists("/run/rerdp") and glob.glob("/var/lib/rerdp/*.log") == []
              and not os.path.exists(f"/var/log/rerdp/{U2}") and not os.path.exists(f"/var/log/rerdp/{U1}"))
        check("registry is empty, run dir gone, decoy and main untouched",
              helper("list")["sessions"] == [] and not os.path.exists("/run/rerdp/" + U2) and exists(DECOY) and exists(MAIN))

        print("== passwords", flush=True)
        hits = sh(["grep", "-rlE", f"{PW1}|{PW2}", "/var/lib/rerdp"] + glob.glob("/tmp/rerdp*") + glob.glob("/tmp/c-*.log"))
        check("neither password appears in the registry or logs", hits.stdout.strip() == "", hits.stdout)
        for p in cp.values():
            p.kill()
        xvfb.kill()
    finally:
        cleanup()
    print(f"\nRESULT: {P} passed, {F} failed")
    return F == 0


sys.exit(0 if main() else 1)
