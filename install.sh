#!/usr/bin/env bash
# ReRdp installer.   ./install.sh              install or update (GUI when available)
#                    ./install.sh --tui        force the terminal installer
#                    ./install.sh --gui        force the graphical installer
#                    ./install.sh --uninstall  remove the app (sessions and accounts are kept)
#                    ./install.sh --check      only report what is missing
#                    ./install.sh --help
set -u
SHLVL=1
export SHLVL
HERE="$(cd "$(dirname "$0")" && pwd)"

MODE=""
ARGS=()
for arg in "$@"; do
  case "$arg" in
    --gui) MODE="gui" ;;
    --tui) MODE="tui" ;;
    *) ARGS+=("$arg") ;;
  esac
done

gui_available() {
  [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] || return 1
  python3 -c 'import gi; gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1"); from gi.repository import Gtk, Adw' >/dev/null 2>&1
}

if [ -z "$MODE" ]; then
  if [ ${#ARGS[@]} -eq 0 ] && gui_available; then
    MODE="gui"
  else
    MODE="tui"
  fi
fi
if [ "$MODE" = "gui" ] && [ ${#ARGS[@]} -gt 0 ]; then
  for arg in "${ARGS[@]}"; do
    if [ "$arg" != "--dry-run" ]; then
      MODE="tui"
      break
    fi
  done
fi

if [ "${EUID:-$(id -u)}" -ne 0 ]; then
  if [ "${RERDP_INSTALLER_ACTIVE:-0}" = 1 ]; then
    echo "The installer is not running as root (sudo did not elevate privileges)." >&2
    exit 1
  fi
  if command -v sudo >/dev/null 2>&1; then
    echo "The installer needs administrator rights, asking sudo..."
    if [ "$MODE" = "gui" ]; then
      sudo -v || { echo "Sudo authentication failed." >&2; exit 1; }
      export RERDP_INSTALLER_SUDO=1
      GUI_ENV=(DISPLAY="${DISPLAY:-}" XAUTHORITY="${XAUTHORITY:-$HOME/.Xauthority}"
               XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-}")
      [ -z "${DBUS_SESSION_BUS_ADDRESS:-}" ] || GUI_ENV+=(DBUS_SESSION_BUS_ADDRESS="$DBUS_SESSION_BUS_ADDRESS")
      [ -z "${WAYLAND_DISPLAY:-}" ] || GUI_ENV+=(WAYLAND_DISPLAY="$WAYLAND_DISPLAY")
      [ -z "${DISPLAY:-}" ] || GUI_ENV+=(GDK_BACKEND=x11)
      exec env "${GUI_ENV[@]}" python3 -u "$HERE/installer/gui.py" "${ARGS[@]}"
    fi
    # Straight into python: no second bash, so it can never re-execute itself.
    exec env RERDP_INSTALLER_ACTIVE=1 sudo -- python3 -u "$HERE/installer/tui.py" "${ARGS[@]}"
  fi
  echo "Run this as root (or install sudo)."; exit 1
fi
if [ -x "$HERE/demo/rerdp-demo" ]; then
  export RERDP_DEMO_INSTALL=1
  echo "ReRDP Demo installer starting (${HERE##*/})..."
else
  echo "ReRDP installer starting (${HERE##*/})..."
fi
if [ "$MODE" = "gui" ]; then
  GUI_ENV=(DISPLAY="${DISPLAY:-}" XAUTHORITY="${XAUTHORITY:-$HOME/.Xauthority}"
           XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-}")
  [ -z "${DBUS_SESSION_BUS_ADDRESS:-}" ] || GUI_ENV+=(DBUS_SESSION_BUS_ADDRESS="$DBUS_SESSION_BUS_ADDRESS")
  [ -z "${WAYLAND_DISPLAY:-}" ] || GUI_ENV+=(WAYLAND_DISPLAY="$WAYLAND_DISPLAY")
  [ -z "${DISPLAY:-}" ] || GUI_ENV+=(GDK_BACKEND=x11)
  env "${GUI_ENV[@]}" python3 -u "$HERE/installer/gui.py" "${ARGS[@]}"
else
  python3 -u "$HERE/installer/tui.py" "${ARGS[@]}"
fi
rc=$?
[ "$rc" -eq 0 ] || exit "$rc"
if [ -x "$HERE/demo/rerdp-demo" ] && [ -f "$HERE/demo/org.rerdp.ReRdpDemo.desktop" ]; then
  install -Dm 755 "$HERE/demo/rerdp-demo" /usr/local/bin/rerdp-demo
  install -Dm 644 "$HERE/demo/org.rerdp.ReRdpDemo.svg" /usr/share/icons/hicolor/scalable/apps/org.rerdp.ReRdpDemo.svg
  install -Dm 644 "$HERE/demo/org.rerdp.ReRdpDemo.desktop" /usr/share/applications/org.rerdp.ReRdpDemo.desktop
  update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
  gtk-update-icon-cache -f /usr/share/icons/hicolor >/dev/null 2>&1 || true
  echo "ReRDP Demo installed. Open 'ReRDP Demo' from the app menu."
fi
