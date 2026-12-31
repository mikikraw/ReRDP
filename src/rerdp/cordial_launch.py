"""Apply ReRDP's raw camera and automatic titlebar policy, then start Cordial."""
import argparse
import json
import os
import pwd
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

APP_ID = "io.github.luohoa97.Cordial"
LEGACY_APP_IDS = ("io.github.luohua97.Cordial", "io.github.luoha97.Cordial")


def installed_app_id(flatpak=None):
    """Return the installed Cordial Flatpak id, trying the current and older ids."""
    flatpak = flatpak or ("/usr/bin/flatpak" if os.path.exists("/usr/bin/flatpak")
                          else shutil.which("flatpak"))
    if not flatpak:
        return None
    for app_id in (APP_ID, *LEGACY_APP_IDS):
        result = subprocess.run([flatpak, "info", app_id], stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, check=False)
        if result.returncode == 0:
            return app_id
    try:
        listed = subprocess.run([flatpak, "list", "--app", "--columns=application"],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, check=False, timeout=10).stdout
        if isinstance(listed, str):
            for line in listed.splitlines():
                app_id = line.strip()
                if "cordial" in app_id.lower():
                    return app_id
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def config_path():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "cordial", "shell.json")


def flatpak_config_path(home=None, app_id=APP_ID):
    home = home or os.path.expanduser("~")
    return os.path.join(home, ".var", "app", app_id, "config", "cordial", "shell.json")


def session_config_paths(home=None, xdg_config_home=None):
    home = home or os.path.expanduser("~")
    native_base = xdg_config_home or (os.environ.get("XDG_CONFIG_HOME") if home == os.path.expanduser("~") else None)
    native_base = native_base or os.path.join(home, ".config")
    paths = [os.path.join(native_base, "cordial", "shell.json"), flatpak_config_path(home)]
    app_root = Path(home) / ".var" / "app"
    try:
        extra_ids = sorted(p.name for p in app_root.iterdir()
                           if p.is_dir() and "cordial" in p.name.lower() and p.name != APP_ID)
    except OSError:
        extra_ids = []
    for app_id in (*LEGACY_APP_IDS, *extra_ids):
        path = flatpak_config_path(home, app_id)
        if path not in paths and os.path.isdir(os.path.join(home, ".var", "app", app_id)):
            paths.append(path)
    return paths


def configure_pointer_acceleration(path=None):
    """Set raw camera input and hide the titlebar, preserving unrelated settings."""
    path = os.path.abspath(path or config_path())
    directory = os.path.dirname(path)
    os.makedirs(directory, mode=0o700, exist_ok=True)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        data = {}
    if not isinstance(data, dict):
        raise ValueError("Cordial settings must contain a JSON object")
    data["pointer_acceleration"] = "unlockedcursor"
    data["title_bar"] = "hidden"
    fd, tmp = tempfile.mkstemp(prefix=".shell.json.", dir=directory, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def prepare_session_configs(home=None, xdg_config_home=None):
    """Prepare native and Flatpak Cordial settings for a managed account."""
    paths = session_config_paths(home, xdg_config_home)
    for path in paths:
        try:
            configure_pointer_acceleration(path)
        except (OSError, ValueError) as e:
            print(f"ReRDP could not set Cordial's session preferences in {path}: {e}", file=sys.stderr)
    return paths


def launch_target(native, flatpak, system_flatpak_installed, app_id=APP_ID):
    if native:
        return [native]
    if flatpak and system_flatpak_installed:
        return [flatpak, "run", "--system", "--socket=x11", "--nosocket=wayland",
                "--env=CORDIAL_X11=1", "--env=CORDIAL_TITLE_BAR=hidden",
                "--env=CORDIAL_POINTER_ACCEL=unlockedcursor", app_id]
    return None


def system_app_id(flatpak):
    for app_id in (APP_ID, *LEGACY_APP_IDS):
        if subprocess.run([flatpak, "info", "--system", "--show-ref", app_id],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          check=False).returncode == 0:
            return app_id
    return None


def log(message):
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    path = os.path.join(base, "rerdp", "cordial-launch.log")
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")
    except OSError:
        pass


def checked_uri(uri):
    if uri is None:
        return None
    if (not isinstance(uri, str) or len(uri) > 2048 or not uri.startswith(("roblox:", "roblox-player:"))
            or any(ord(c) < 32 or ord(c) > 126 for c in uri)):
        raise ValueError("refusing an invalid Roblox link")
    return uri


def normalized_link(uri):
    uri = checked_uri(uri)
    if uri and uri.startswith("roblox://placeId="):
        return "roblox://experiences/start?" + uri[len("roblox://"):]
    return uri


def build_roots(home):
    """Where a Cordial build store can live, newest layout first."""
    base = Path(home)
    roots = [base / ".cordial/builds"]
    app_root = base / ".var" / "app"
    try:
        app_dirs = sorted((p for p in app_root.iterdir()
                           if p.is_dir() and "cordial" in p.name.lower()), key=lambda p: p.name)
    except OSError:
        app_dirs = []
    seen = set()
    for app in app_dirs:
        for root in (app / ".cordial/builds", app / "data/cordial/builds",
                     app / ".local/share/cordial/builds"):
            if root not in seen:
                seen.add(root)
                roots.append(root)
    for app_id in (APP_ID, *LEGACY_APP_IDS):
        app = app_root / app_id
        for root in (app / ".cordial/builds", app / "data/cordial/builds",
                     app / ".local/share/cordial/builds"):
            if root not in seen:
                seen.add(root)
                roots.append(root)
    roots.extend((base / ".local/share/cordial/builds",))
    return tuple(roots)


def has_build(home):
    """True when any Cordial build store already holds a build."""
    for root in build_roots(home):
        try:
            if any(entry.is_dir() and any(entry.iterdir()) for entry in root.iterdir()):
                return True
        except OSError:
            continue
    return False


def sober_apk(home):
    """Newest Roblox APK Sober has downloaded, visible read-only to Cordial."""
    root = Path(home) / ".var/app/org.vinegarhq.Sober/data/sober/packages"
    try:
        found = [p for p in root.glob("*/com.roblox.client/base.apk") if p.is_file()]
    except OSError:
        return None
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


def write_frame_limit_flags(profile, app_id, fps, home=None):
    """Write a per-session FastFlags file with Cordial's engine FPS cap, merging the profile's own flags."""
    if fps in (None, "default"):
        return None
    try:
        target_fps = int(fps)
    except (TypeError, ValueError):
        return None
    if target_fps < 1 or target_fps > 1000:
        return None
    home = Path(home or os.path.expanduser("~"))
    flags = {}
    for candidate in (app_id, APP_ID, *LEGACY_APP_IDS):
        source = (home / ".var" / "app" / candidate / "data" / "cordial" / "profiles"
                  / profile / "flags.json")
        try:
            with open(source, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            break
        if isinstance(data, dict):
            flags.update(data)
        break
    flags["DFIntTaskSchedulerTargetFps"] = target_fps
    target_dir = home / ".var" / "app" / app_id / "data" / "cordial"
    try:
        target_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".rerdp-flags.", dir=str(target_dir), text=True)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(flags, f, indent=2, sort_keys=True)
                f.write("\n")
            os.chmod(tmp, 0o600)
            target = target_dir / "rerdp-flags.json"
            os.replace(tmp, target)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except OSError as e:
        print(f"ReRDP could not write Cordial's FPS limit: {e}", file=sys.stderr)
        return None
    return str(target)


def nvidia_fast_present(app_id, home=None):
    """Path of the experimental NVIDIA library inside Cordial's sandbox, or None when it is off or not usable."""
    try:
        user = pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return None
    if (not os.path.exists(f"/run/rerdp/{user}/nvidia-fast-present") or not os.path.exists("/dev/nvidiactl")
            or os.uname().machine != "x86_64"):
        return None
    source = Path(__file__).with_name("data") / "nvidia" / "fast-present.so"
    # The sandbox cannot see /usr/lib/rerdp, but it always sees its own data folder.
    target = Path(home or os.path.expanduser("~")) / ".var" / "app" / app_id / "data" / "cordial" / "rerdp-fast-present.so"
    try:
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        staged = target.with_suffix(".new")
        shutil.copyfile(source, staged)
        os.replace(staged, target)
    except OSError as e:
        log(f"could not prepare the experimental NVIDIA option: {e}")
        return None
    log("experimental Cordial NVIDIA FPS boost: on")
    return str(target)


def _cordial_log_handle():
    """Open the session's Cordial log when the helper created it for this account."""
    try:
        user = pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return None
    directory = os.path.join("/var/log/rerdp", user)
    if not os.path.isdir(directory):
        return None
    try:
        return open(os.path.join(directory, "cordial.log"), "ab", buffering=0)
    except OSError:
        return None


def launch_profile(name, uri=None, download=False):
    """Claim the shared profile, run Cordial alone, then release it."""
    if not name or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in name):
        raise ValueError("invalid profile name")
    uri = normalized_link(uri)
    flatpak = "/usr/bin/flatpak" if os.path.exists("/usr/bin/flatpak") else shutil.which("flatpak")
    if not flatpak:
        raise RuntimeError("Flatpak is not installed")
    app_id = installed_app_id(flatpak)
    if not app_id:
        raise RuntimeError("Cordial is not installed as a Flatpak on this computer")
    from . import client, cordial_compat, cordial_profiles
    home = os.path.expanduser("~")
    render = cordial_profiles.render_mode(home)
    fps = cordial_profiles.fps_mode(home)
    cordial_compat.select_profile(name)
    cordial_compat.ensure_user_shim()
    try:
        row = next((p for p in client.profile_catalog()["profiles"] if p["name"] == name), None)
    except Exception as e:
        log(f"could not read the profile catalog: {e}")
        row = None
    if row and row.get("busy"):
        if row.get("busy_session") != cordial_compat.current_session_name():
            raise RuntimeError("that Cordial profile is in use by another session")
        if not uri:
            log(f"Cordial is already running for {name}")
            return 0
        log(f"restarting Cordial for {name} to join the new link")
        cordial_compat.stop_cordial_for_restart(name)
    elif uri:
        running = subprocess.run([flatpak, "ps", "--columns=application"],
                                 stdout=subprocess.PIPE, text=True, check=False).stdout
        if app_id in running.splitlines():
            log(f"restarting an untracked Cordial for {name}")
            cordial_compat.stop_cordial_for_restart(name)
    log(f"claiming profile {name} for pid {os.getpid()}")
    try:
        claim = client.profile_claim(name, os.getpid())
    except Exception as e:
        log(f"claim failed: {e}")
        raise
    token = claim["token"]
    log(f"profile {name} mounted at {claim.get('target')}")
    try:
        path = flatpak_config_path(app_id=app_id)
        try:
            configure_pointer_acceleration(path)
        except (OSError, ValueError) as e:
            print(f"ReRDP could not set Cordial's session preferences: {e}", file=sys.stderr)
        command = [flatpak, "run", "--socket=x11", "--nosocket=wayland", "--env=CORDIAL_X11=1",
                   "--env=CORDIAL_TITLE_BAR=hidden", "--env=CORDIAL_POINTER_ACCEL=unlockedcursor"]
        flags_file = write_frame_limit_flags(name, app_id, fps, home)
        if flags_file:
            command.append(f"--env=CORDIAL_FLAGS={flags_file}")
        fast_present = nvidia_fast_present(app_id, home)
        if fast_present:
            command.append(f"--env=LD_PRELOAD={fast_present}")
        need_build = bool(download)
        if not download and not os.environ.get("CORDIAL_APK") and not has_build(os.path.expanduser("~")):
            apk = sober_apk(os.path.expanduser("~"))
            if apk:
                # Sober's downloaded Roblox build is granted read-only to Cordial,
                # so this works without a separate Cordial download.
                command.append(f"--env=CORDIAL_APK={apk}")
                log(f"using Sober's Roblox APK for Cordial: {apk}")
            else:
                need_build = True
        if need_build:
            # Open Cordial itself so the user can press Download instead of
            # failing with "no Roblox build to run".
            if download:
                log("download requested: opening Cordial without --play")
            else:
                log("no Roblox build yet: opening Cordial without --play so it can download one")
                print("ReRDP: this session has no Roblox build yet. Cordial is opening; press Download there. "
                      "Next time it starts the game directly.", file=sys.stderr)
            command += [app_id, "--profile", name]
        else:
            command += [app_id, "--profile", name, "--play"]
        if uri and not download:
            command.append(uri)
        env = os.environ.copy()
        env["CORDIAL_TITLE_BAR"] = "hidden"
        if flags_file:
            env["CORDIAL_FLAGS"] = flags_file
        if render == "software":
            env["VK_LOADER_DRIVERS_SELECT"] = "lvp_icd.x86_64.json"
        log_handle = _cordial_log_handle()
        try:
            for attempt in (1, 2):
                started = time.monotonic()
                child = subprocess.Popen(command, env=env, **(
                    {} if log_handle is None else {"stdout": log_handle, "stderr": log_handle}))
                if uri and attempt == 1 and shutil.which("xdotool"):
                    def arrive():
                        # Bee Swarm can stay on Loading unless the pointer moves while it joins.
                        for _ in range(16):
                            subprocess.run(["xdotool", "mousemove_relative", "--", "1", "0"],
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
                            time.sleep(0.25)
                            subprocess.run(["xdotool", "mousemove_relative", "--", "-1", "0"],
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
                            time.sleep(0.25)
                    threading.Thread(target=arrive, daemon=True).start()
                changed, stop_masking = {}, threading.Event()

                def mask(child=child, changed=changed, stop_masking=stop_masking):
                    while not stop_masking.is_set() and child.poll() is None:
                        try:
                            cordial_compat.retag_windows(name, changed)
                        except Exception:
                            pass
                        stop_masking.wait(0.25)

                threading.Thread(target=mask, daemon=True).start()
                stopped = threading.Event()

                def stop(_signum, _frame, child=child, stopped=stopped):
                    stopped.set()
                    child.terminate()

                old = {s: signal.signal(s, stop) for s in (signal.SIGINT, signal.SIGTERM)}
                try:
                    code = child.wait()
                finally:
                    stop_masking.set()
                    cordial_compat.restore_windows(changed)
                    for s, handler in old.items():
                        signal.signal(s, handler)
                log(f"Cordial for {name} exited with {code}")
                if code == 0 or stopped.is_set() or attempt == 2 or render != "auto":
                    return code or 0
                if time.monotonic() - started > 15:
                    return code
                # AMD/RADV sessions without DRI3 can segfault in Vulkan presentation
                # at startup (upstream #172). Retry once on Mesa's software Vulkan.
                log("Cordial failed at startup; retrying once with software Vulkan")
                env = dict(env, VK_LOADER_DRIVERS_SELECT="lvp_icd.x86_64.json")
            return 1
        finally:
            if log_handle is not None:
                log_handle.close()
    finally:
        try:
            client.profile_release(name, token)
            log(f"released profile {name}")
        except Exception as e:
            log(f"release failed for {name}: {e}")
            print(f"ReRDP could not release the Cordial profile: {e}", file=sys.stderr)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv == ["--prepare-session"]:
        prepare_session_configs()
        return 0
    if argv[:1] == ["--profile"]:
        parser = argparse.ArgumentParser(prog="rerdp cordial-launch", allow_abbrev=False)
        parser.add_argument("--profile", required=True)
        parser.add_argument("--uri")
        parser.add_argument("--download", action="store_true")
        a = parser.parse_args(argv)
        try:
            return launch_profile(a.profile, a.uri, download=a.download)
        except Exception as e:
            print(f"ReRDP could not start Cordial: {e}", file=sys.stderr)
            return 1
    native = shutil.which("cordial")
    flatpak = "/usr/bin/flatpak" if os.path.exists("/usr/bin/flatpak") else shutil.which("flatpak")
    app_id = system_app_id(flatpak) if flatpak else None
    command = launch_target(native, flatpak, bool(app_id), app_id or APP_ID)
    if command is None:
        print("ReRDP could not find a native Cordial install or a system Flatpak install.", file=sys.stderr)
        return 127
    path = config_path() if native else flatpak_config_path(app_id=app_id or APP_ID)
    try:
        configure_pointer_acceleration(path)
    except (OSError, ValueError) as e:
        print(f"ReRDP could not set Cordial's session preferences: {e}", file=sys.stderr)
    env = os.environ.copy()
    env["CORDIAL_TITLE_BAR"] = "hidden"
    env["CORDIAL_POINTER_ACCEL"] = "unlockedcursor"
    os.execvpe(command[0], command, env)
    return 0


if __name__ == "__main__":
    main()
