#!/usr/bin/env bash
# ReRdp PoC: runs AS the session account. Starts Xvnc (Unix socket only, no TCP) and an
# Xfce session on it. When Xfce ends (logout/crash) Xvnc is stopped too.
# Environment: RERDP_DISPLAY (e.g. :93)  RERDP_SOCK (socket path)  [RERDP_GEOMETRY] [RERDP_NAME]
#              [RERDP_DESKTOP = mate | xfce | cinnamon | lxqt  (default mate)]
set -u
# The session must use its own account's folders, whatever environment the helper was started from.
unset XDG_CONFIG_HOME XDG_DATA_HOME XDG_CACHE_HOME XDG_STATE_HOME
: "${RERDP_DISPLAY:?}" "${RERDP_SOCK:?}"
# Secret Service for apps that remember logins (Revo): start a user keyring on the
# session bus when the package is installed, unlocked with an empty password.
if command -v gnome-keyring-daemon >/dev/null 2>&1; then
  mkdir -p "$HOME/.local/share/keyrings"
  chmod 700 "$HOME/.local/share/keyrings" 2>/dev/null || true
  printf '\n' | XDG_RUNTIME_DIR="/run/user/$(id -u)" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$(id -u)/bus" \
    gnome-keyring-daemon --unlock --components=secrets --daemonize >/dev/null 2>&1 || true
fi
# Revo starts Sober with flatpak-spawn --clear-env, which drops the dummy audio
# driver this session runs with, and Sober then aborts (OpenSL ES) minutes into a
# game. The Flatpak override applies however Sober is started.
flatpak override --user --env=SDL_AUDIODRIVER=dummy --env=SDL_AUDIO_DRIVER=dummy \
  org.vinegarhq.Sober >/dev/null 2>&1 || true
XA="$HOME/.Xauthority"
rm -f "$XA"
xauth -f "$XA" add "$RERDP_DISPLAY" . "$(mcookie)" 2>/dev/null

# Socket mode 0666 is safe: its folder is 0700 + an ACL for the invoking user only, set by the helper.
# (The helper used to ACL the socket itself, which root did through a path this account controls.)
# Per-session resolution; default stays the macro-compatible 1366x768.
# RERDP_XVNC is the bundled patched server when the camera fix is available; otherwise PATH.
XVNC_BIN="${RERDP_XVNC:-Xvnc}"
GEOMETRY="${RERDP_GEOMETRY:-1366x768}"
XVNC_ARGS=("$RERDP_DISPLAY" -geometry "$GEOMETRY" -depth 24
           -desktop "${RERDP_NAME:-ReRdp}" -auth "$XA" -SecurityTypes None
           -rfbport -1 -rfbunixpath "$RERDP_SOCK" -rfbunixmode 0666 -nolisten tcp
           -AcceptPointerEvents)
if [ "${RERDP_VERBOSE:-0}" = 1 ]; then XVNC_ARGS+=(-Log '*:stderr:30'); fi
# GPU: RERDP_RENDERNODE = unset (let Xvnc choose) | none (software only) | /dev/dri/renderDnnn.
# TigerVNC 1.15+ has -rendernode; an empty value disables DRI3. Older versions do not know the option.
if [ -n "${RERDP_RENDERNODE:-}" ] && "$XVNC_BIN" -help 2>&1 | grep -q -- '-rendernode'; then
  if [ "$RERDP_RENDERNODE" = none ]; then XVNC_ARGS+=(-rendernode ""); else XVNC_ARGS+=(-rendernode "$RERDP_RENDERNODE"); fi
fi
# Camera fix: only set by the helper when the bundled patched Xvnc passed its own probe.
if [ "${RERDP_CAMERA:-0}" = 1 ]; then XVNC_ARGS+=(-RelativePointer=1); fi
# Xvnc blacklists a "host" after a few connections that never log in, and every client of a Unix socket is the same
# host. With no password there is nothing to protect, and a blacklisted socket makes the window impossible to
# reopen after hiding it (Show fails with "Too many security failures"). Older servers do not have the option.
if "$XVNC_BIN" -help 2>&1 | grep -q -- 'UseBlacklist'; then XVNC_ARGS+=(-UseBlacklist=0); fi
"$XVNC_BIN" "${XVNC_ARGS[@]}" &
XVNC=$!
for _ in $(seq 60); do
  DISPLAY=$RERDP_DISPLAY XAUTHORITY=$XA xdpyinfo >/dev/null 2>&1 && break
  kill -0 $XVNC 2>/dev/null || { echo "Xvnc died during startup" >&2; exit 1; }
  sleep 0.2
done

# With no client connected Xvnc runs at 1 frame per second; see keepalive.py.
python3 -I "$(dirname "${BASH_SOURCE[0]}")/keepalive.py" "$RERDP_SOCK" >/dev/null 2>&1 </dev/null &
KEEPALIVE=$!

# Remove WM decorations for Sober and Cordial. Cordial's client-side header
# is hidden separately by cordial_launch.py; Motif hints cannot remove it.
SOBER_WINDOW_PID=""
NOTIFY_BLOCK_PID=""
GRAPHICAL_SESSION_UNIT=""
if [ "${RERDP_BLOCK_NOTIFICATIONS:-0}" = 1 ] && [ -n "${RERDP_NOTIFY_BLOCK:-}" ] && [ -f "$RERDP_NOTIFY_BLOCK" ]; then
  NOTIFY_READY="$HOME/.config/rerdp/.notify-blocker-ready"
  mkdir -p "${NOTIFY_READY%/*}"
  rm -f "$NOTIFY_READY"
  DISPLAY=$RERDP_DISPLAY XAUTHORITY=$XA DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$(id -u)/bus" \
    RERDP_NOTIFY_READY="$NOTIFY_READY" python3 -I "$RERDP_NOTIFY_BLOCK" </dev/null >/dev/null 2>&1 &
  NOTIFY_BLOCK_PID=$!
  for _ in $(seq 20); do [ -e "$NOTIFY_READY" ] && break; sleep 0.1; done
fi
SOBER_WINDOW="${RERDP_SOBER_WINDOW:-$(dirname "${BASH_SOURCE[0]}")/sober-window.py}"
if [ -f "$SOBER_WINDOW" ]; then
  DISPLAY=$RERDP_DISPLAY XAUTHORITY=$XA python3 -I "$SOBER_WINDOW" </dev/null &
  SOBER_WINDOW_PID=$!
fi
cleanup_helpers() {
  if [ -n "$NOTIFY_BLOCK_PID" ]; then
    kill "$NOTIFY_BLOCK_PID" 2>/dev/null || true
    wait "$NOTIFY_BLOCK_PID" 2>/dev/null || true
  fi
  if [ -n "$SOBER_WINDOW_PID" ]; then
    kill "$SOBER_WINDOW_PID" 2>/dev/null || true
    wait "$SOBER_WINDOW_PID" 2>/dev/null || true
  fi
  if [ -n "$GRAPHICAL_SESSION_UNIT" ]; then
    timeout 10s systemctl --user stop "$GRAPHICAL_SESSION_UNIT" || true
  fi
}
trap cleanup_helpers EXIT

case "${RERDP_DESKTOP:-mate}" in
  mate) SESSION=(mate-session); DE=MATE ;;
  # startxfce4 is a wrapper that attempts to launch another X server. Xvnc
  # already owns this display, so start the desktop session manager directly.
  xfce) SESSION=(xfce4-session); DE=XFCE ;;
  cinnamon) SESSION=(cinnamon-session); DE=X-Cinnamon ;;
  lxqt) SESSION=(lxqt-session); DE=LXQt ;;
  *) echo "unknown desktop '${RERDP_DESKTOP}'" >&2; kill $KEEPALIVE $XVNC; exit 2 ;;
esac
export DISPLAY=$RERDP_DISPLAY XAUTHORITY=$XA XDG_SESSION_TYPE=x11 XDG_CURRENT_DESKTOP=$DE
# Never let a host Wayland display override this session's Xvnc display.
unset WAYLAND_DISPLAY
echo "ReRDP: Xvnc is ready on $DISPLAY; preparing $DE desktop" >&2
# Cordial's preferences are stored separately by native and Flatpak installs.
# Set the managed account's copies before the desktop's menu can launch Cordial.
CORDIAL_LAUNCH="${RERDP_CORDIAL_LAUNCH:-$(dirname "${BASH_SOURCE[0]}")/cordial_launch.py}"
if [ -f "$CORDIAL_LAUNCH" ]; then
  python3 "$CORDIAL_LAUNCH" --prepare-session || echo "ReRDP: could not prepare Cordial session preferences" >&2
fi
if [ -n "${RERDP_CORDIAL_SHORTCUT:-}" ] && [ -f "$RERDP_CORDIAL_SHORTCUT" ]; then
  python3 "$RERDP_CORDIAL_SHORTCUT" || echo "ReRDP: could not add the Cordial launcher shortcut" >&2
fi
# Undo the compositor setting written by the 0.3.3 performance tweak, once per desktop.
restore_compositor() {
  local kind="$1" marker="$HOME/.config/rerdp/.${1}-compositor-restored"
  [ -e "$marker" ] && return 0
  mkdir -p "${marker%/*}"
  case "$kind" in
    mate)
      if command -v gsettings >/dev/null 2>&1; then
        (timeout 10s dbus-run-session -- gsettings set org.mate.Marco.general compositing-manager true && : > "$marker") </dev/null >/dev/null 2>&1 &
      fi
      ;;
    xfce)
      if command -v xfconf-query >/dev/null 2>&1; then
        (timeout 10s dbus-run-session -- xfconf-query -c xfwm4 -p /general/use_compositing --create -t bool -s true && : > "$marker") </dev/null >/dev/null 2>&1 &
      fi
      ;;
  esac
}
# The stock photo is a large image the desktop decodes and composites every session;
# this shipped 42 KB solid black PNG keeps that cost down. Applied every session
# because a theme or desktop reset silently puts the stock photo back.
set_wallpaper() {
  local kind="$1"
  local img="$(dirname "${BASH_SOURCE[0]}")/rerdp-wallpaper.png"
  [ -f "$img" ] || return 0
  case "$kind" in
    mate)
      if command -v gsettings >/dev/null 2>&1; then
        (timeout 10s dbus-run-session -- bash -c '
           gsettings set org.mate.background picture-filename "$1" &&
           gsettings set org.mate.background picture-options scaled &&
           gsettings set org.mate.background color-shading-type solid &&
           gsettings set org.mate.background primary-color "#000000"
         ' _ "$img") </dev/null >/dev/null 2>&1 &
      fi
      ;;
    xfce)
      # xfdesktop keys the backdrop by the X screen's connector; Xvnc calls it VNC-0.
      if command -v xfconf-query >/dev/null 2>&1; then
        (timeout 10s dbus-run-session -- bash -c '
           for ws in 0 1 2 3; do
             p="/backdrop/screen0/monitorVNC-0/workspace$ws"
             xfconf-query -c xfce4-desktop -p "$p/last-image" --create -t string -s "$1" || exit 1
             xfconf-query -c xfce4-desktop -p "$p/image-style" --create -t int -s 4
           done
         ' _ "$img") </dev/null >/dev/null 2>&1 &
      fi
      ;;
  esac
}
case "$DE" in MATE) restore_compositor mate ;; XFCE) restore_compositor xfce ;; esac
disable_idle_lock() {
  local kind="$1"
  case "$kind" in
    mate)
      if command -v gsettings >/dev/null 2>&1; then
        timeout 10s dbus-run-session -- bash -c '
          gsettings set org.mate.screensaver lock-enabled false
          gsettings set org.mate.screensaver idle-activation-enabled false
        ' </dev/null >/dev/null 2>&1 || true
      fi
      ;;
    xfce)
      if command -v xfconf-query >/dev/null 2>&1; then
        timeout 10s dbus-run-session -- bash -c '
          xfconf-query -c xfce4-screensaver -p /lock/enabled -n -t bool -s false 2>/dev/null || true
          xfconf-query -c xfce4-screensaver -p /saver/enabled -n -t bool -s false 2>/dev/null || true
          xfconf-query -c xfce4-power-manager -p /xfce4-power-manager/lock-screen-suspend-hibernate -n -t bool -s false 2>/dev/null || true
        ' </dev/null >/dev/null 2>&1 || true
      fi
      ;;
    cinnamon)
      if command -v gsettings >/dev/null 2>&1; then
        timeout 10s dbus-run-session -- bash -c '
          gsettings set org.cinnamon.desktop.screensaver lock-enabled false 2>/dev/null || true
          gsettings set org.cinnamon.desktop.screensaver idle-activation-enabled false 2>/dev/null || true
          gsettings set org.cinnamon.desktop.session idle-delay 0 2>/dev/null || true
        ' </dev/null >/dev/null 2>&1 || true
      fi
      ;;
    lxqt)
      if command -v gsettings >/dev/null 2>&1; then
        timeout 10s dbus-run-session -- bash -c '
          gsettings set org.gnome.desktop.screensaver lock-enabled false 2>/dev/null || true
          gsettings set org.gnome.desktop.screensaver idle-activation-enabled false 2>/dev/null || true
          gsettings set org.gnome.desktop.session idle-delay 0 2>/dev/null || true
        ' </dev/null >/dev/null 2>&1 || true
      fi
      ;;
  esac
  if command -v xset >/dev/null 2>&1; then
    timeout 3s xset s off -dpms >/dev/null 2>&1 || true
  fi
}
case "$DE" in MATE) disable_idle_lock mate ;; XFCE) disable_idle_lock xfce ;; X-Cinnamon) disable_idle_lock cinnamon ;; LXQt) disable_idle_lock lxqt ;; esac
case "$DE" in MATE) set_wallpaper mate ;; XFCE) set_wallpaper xfce ;; esac
start_session_services() {
  # Portal/browser processes are D-Bus activated, not children of the desktop.
  # Give this account's activation environment the correct display first.
  if ! timeout 10s dbus-update-activation-environment --systemd \
       DISPLAY XAUTHORITY XDG_CURRENT_DESKTOP XDG_SESSION_TYPE WAYLAND_DISPLAY=; then
    echo "ReRDP: could not update the activation environment; browser login may be unavailable" >&2
    return
  fi
  if timeout 5s systemctl --user is-active --quiet graphical-session.target; then
    return
  fi
  # Fedora's portals require graphical-session.target, which refuses a direct
  # start. A session-scoped owner pulls it in and keeps it alive until logout.
  if timeout 10s systemd-run --user --quiet --collect \
       --unit=rerdp-graphical-session.service --property=Type=oneshot \
       --remain-after-exit --property=BindsTo=graphical-session.target \
       --property=Before=graphical-session.target /usr/bin/true; then
    GRAPHICAL_SESSION_UNIT=rerdp-graphical-session.service
  else
    echo "ReRDP: could not start graphical session services; browser login may be unavailable" >&2
  fi
}
echo "ReRDP: launching ${SESSION[0]} on $DISPLAY" >&2
if [ -n "${XDG_RUNTIME_DIR:-}" ] && [ -S "$XDG_RUNTIME_DIR/bus" ]; then
  export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"   # the account's systemd user bus
  start_session_services
  RERDP_BIN="${RERDP_BIN:-/usr/bin/rerdp}"
  if [ -n "${RERDP_CORDIAL_SHORTCUT:-}" ] && [ -x "$RERDP_BIN" ]; then
    "$RERDP_BIN" cordial-shims || echo "ReRDP: could not prepare Revo's Cordial shim" >&2
  fi
  timeout 10s systemctl --user start flatpak-session-helper.service \
    >/dev/null 2>&1 || true
  "${SESSION[@]}"; rc=$?
else
  dbus-run-session -- "${SESSION[@]}"; rc=$?                         # private bus fallback
fi
echo "ReRDP: $DE session manager exited with status $rc" >&2
kill $KEEPALIVE $XVNC 2>/dev/null; wait $XVNC 2>/dev/null
exit $rc
