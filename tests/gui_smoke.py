#!/usr/bin/env python3
"""GUI smoke test. Root, THROWAWAY system, needs Xvfb + ImageMagick. Drives the real window under a virtual
display (create with a short password, launch, settings dialogs, stop, delete) and saves screenshots to /tmp/rerdp-gui-shots.
   sudo python3 tests/gui_smoke.py
"""
import glob, os, pwd, shutil, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(HERE, "..", "src"))
SHOTS = os.environ.get("RERDP_SHOTS", "/tmp/rerdp-gui-shots")
MAIN = "guimain"
HOME = "/tmp/rerdp-guihome"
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
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def shot(name):
    os.makedirs(SHOTS, exist_ok=True)
    sh(["import", "-window", "root", os.path.join(SHOTS, f"gui-{name}.png")])


def main():
    if os.environ.get("RERDP_ALLOW_DESTRUCTIVE_TESTS") != "1":
        sys.exit("refusing to run: this test creates/deletes system accounts and ReRdp state; "
                 "set RERDP_ALLOW_DESTRUCTIVE_TESTS=1 only on a disposable system")
    assert os.geteuid() == 0, "run as root"
    if sh(["id", MAIN]).returncode == 0 or os.path.exists("/var/lib/rerdp/sessions.json") and "username" in open("/var/lib/rerdp/sessions.json").read():
        sys.exit("refusing to run: test account or ReRdp sessions already exist")
    sh(["useradd", "-m", MAIN])
    shutil.rmtree(HOME, ignore_errors=True)
    os.makedirs(HOME)
    os.environ.update(GDK_BACKEND="x11", GSK_RENDERER="cairo", HOME=HOME, XDG_CONFIG_HOME=HOME + "/.config",
                      SUDO_UID=str(pwd.getpwnam(MAIN).pw_uid), DISPLAY=":95", NO_AT_BRIDGE="1", PYTHONDONTWRITEBYTECODE="1")
    xvfb = subprocess.Popen(["Xvfb", ":95", "-ac", "-screen", "0", "1000x760x24"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(40):
        if sh(["xdpyinfo"]).returncode == 0:
            break
        time.sleep(0.25)
    sys.path.insert(0, SRC)
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib
    from rerdp import client, gui, settings
    original_apps = client.APPS
    client.APPS = tuple((app_id, label,
                         "touch /tmp/rerdp-gui-autostart-marker" if app_id == "cordial" else command,
                         delay) for app_id, label, command, delay in original_apps)

    app = gui.App()
    state = {"win": None}

    def wait(cond, secs):
        end = time.time() + secs
        while time.time() < end:
            if cond():
                return True
            yield 0.5
        return False

    def first_session():
        ss = client.sessions()
        return ss[0] if ss else None

    def script():
        win = app.win
        state["win"] = win
        yield 1.5
        check("window opens with the empty state", win.stack.get_visible_child_name() == "empty")
        shot("1-empty")

        win.on_create()
        yield 1.0
        d = win.dialog
        d.name.set_text("Macro 1"); d.pw.set_text("ab"); d.pw2.set_text("ab")
        d.submit()
        yield 0.5
        check("a short password is refused while the option is off", "8-128" in d.err.get_label(), d.err.get_label())
        shot("2-create-error")
        d.d.close()
        yield 0.5

        st = settings.load(); st["allow_short_passwords"] = True; settings.save(st)
        win.on_create()
        yield 1.0
        d = win.dialog
        d.name.set_text("Macro 1"); d.pw.set_text("ab"); d.pw2.set_text("ab"); d.desk.set_selected(1)
        yield 0.8
        shot("3-create")
        d.submit()
        ok = yield from wait(lambda: first_session() is not None, 40)
        check("session created from the window with a 2-character password", ok)
        s = first_session()
        check("a username was generated and the Xfce desktop was chosen", s and s["username"] == "rerdp1" and s["desktop"] == "xfce", s)
        yield 3.0
        check("the list shows the session", win.stack.get_visible_child_name() == "list")
        shot("4-list-stopped")

        win.open_session_settings(first_session())
        yield 1.0
        sw, wait_row = win.dialog.auto_rows["cordial"]
        check("session settings list Cordial and Revolution Macro startup apps", set(win.dialog.auto_rows) == {"cordial", "revo"})
        check("startup app rows have no editable command fields",
              all(len(row) == 2 for row in win.dialog.auto_rows.values()))
        check("Graphics defaults to automatic and Revo keeps its managed command",
              win.dialog.gpu_row.get_selected() == 1 and
              client.autostart_config("rerdp1")["revo"]["command"] == "flatpak run com.revolutionmacro.RevolutionMacro")
        sw.set_active(True)
        wait_row.set_value(0)
        yield 0.8
        shot("4b-startup-apps")
        saved = client.autostart_config("rerdp1")["cordial"]
        check("the startup app toggle and delay are saved", saved["enabled"] and
              saved["command"] == "touch /tmp/rerdp-gui-autostart-marker" and saved["delay"] == 0, saved)
        win.dialog.d.close()
        yield 0.5

        win.on_launch(first_session(), False)
        ok = yield from wait(lambda: (first_session() or {}).get("running"), 90)
        check("Launch starts the session", ok)
        yield 4.0
        viewers = sh(["pgrep", "-c", "vncviewer"]).stdout.strip()
        check("Launch opened a viewer window", viewers not in ("", "0"), viewers)
        ok = yield from wait(lambda: os.path.exists("/tmp/rerdp-gui-autostart-marker"), 90)
        check("the startup app ran inside the session when it started", ok)
        check("as the session's account", ok and os.stat("/tmp/rerdp-gui-autostart-marker").st_uid == pwd.getpwnam("rerdp1").pw_uid)
        client.APPS = original_apps
        sh(["pkill", "vncviewer"])
        yield 3.0
        check("the row now shows Running", any(x[3] for x in (win._sig or [])), win._sig)
        shot("5-list-running")

        win.open_session_settings(first_session())
        yield 1.0
        win.dialog.clip.set_active(True)
        yield 0.5
        check("the clipboard switch is saved per session", client.clipboard_enabled("rerdp1"))
        shot("6-session-settings")
        win.dialog.d.close()
        yield 0.5

        app.on_settings()
        yield 1.0
        check("settings dialog shows the short-password switch on", win.dialog.short.get_active())
        check("logging is on by default in the settings", win.dialog.logs.get_active() and settings.load()["save_logs"])
        shot("7-settings")
        win.dialog.d.close()
        yield 0.5

        win.on_stop(first_session())
        ok = yield from wait(lambda: not (first_session() or {}).get("running"), 40)
        check("Stop stops the session", ok)

        dlg = gui.SessionSettings(win, first_session())
        dlg.do_delete()
        ok = yield from wait(lambda: first_session() is None, 60)
        check("Delete removes the session", ok)
        try:
            pwd.getpwnam("rerdp1")
            gone = False
        except KeyError:
            gone = True
        check("and its account", gone)
        yield 2.5
        check("the window is back at the empty state", win.stack.get_visible_child_name() == "empty")
        shot("8-empty-again")

    gen = script()

    def tick():
        try:
            delay = next(gen)
        except StopIteration:
            app.quit()
            return False
        except Exception as e:
            check("test script ran without errors", False, repr(e))
            app.quit()
            return False
        GLib.timeout_add(int(delay * 1000), tick)
        return False

    GLib.timeout_add(1500, tick)
    try:
        app.run(None)
    finally:
        sh(["pkill", "-KILL", "-u", "rerdp1"])
        time.sleep(1)
        sh(["userdel", "-rf", "rerdp1"])
        sh(["userdel", "-rf", MAIN])
        xvfb.kill()
        shutil.rmtree("/var/lib/rerdp", ignore_errors=True)
        try:
            os.unlink("/tmp/rerdp-gui-autostart-marker")
        except OSError:
            pass
        shutil.rmtree("/run/rerdp", ignore_errors=True)
        shutil.rmtree(HOME, ignore_errors=True)
        for f in glob.glob("/tmp/.X1[0-9][0-9]-lock") + glob.glob("/tmp/.X11-unix/X1[0-9][0-9]") + ["/tmp/.X95-lock", "/tmp/.X11-unix/X95"]:
            try:
                os.unlink(f)
            except OSError:
                pass
    print(f"\nRESULT: {P} passed, {F} failed")
    return F == 0


sys.exit(0 if main() else 1)
