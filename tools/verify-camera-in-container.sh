#!/usr/bin/env bash
# End-to-end smoke test of a camera payload inside its own distro:
# Xvfb (viewer) + payload Xvnc + payload vncviewer, then a right-drag.
set -euo pipefail
DISTRO="${1:?distro}"
PAYLOAD="/work/src/rerdp/data/camera/${2:?payload folder}"

case "$DISTRO" in
  debian)
    apt-get update -qq
    # Only what a real ReRDP user has: the distro VNC server package plus test tools.
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq tigervnc-standalone-server \
      xvfb xauth xdotool fontconfig fonts-dejavu-core openssl libxcvt0 \
      libxft2 libxinerama1 libxrandr2 libfontconfig1 >/dev/null
    ;;
  arch)
    pacman -Syu --noconfirm --noprogressbar >/dev/null
    pacman -S --noconfirm --noprogressbar tigervnc xorg-server-xvfb xorg-xauth \
      xdotool fontconfig ttf-dejavu libxft libxinerama libxrandr openssl >/dev/null
    ;;
  *) echo "unsupported: $DISTRO" >&2; exit 2 ;;
esac


H=$(mktemp -d /tmp/camera-verify-XXXXXX)
trap 'kill $(jobs -p) 2>/dev/null || true' EXIT
mk() { touch "$H/$1"; chmod 600 "$H/$1"; xauth -f "$H/$1" add ":$2" . "$(mcookie)"; }

mk outer 91
mk inner 92
Xvfb :91 -screen 0 1024x768x24 -auth "$H/outer" -nolisten tcp >"$H/outer.log" 2>&1 &
for _ in $(seq 100); do
  DISPLAY=:91 XAUTHORITY=$H/outer xdotool getdisplaygeometry >/dev/null 2>&1 && break
  sleep 0.2
done
XAUTHORITY=$H/inner DISPLAY=:92 "$PAYLOAD/Xvnc" :92 -geometry 900x600 -depth 24 \
  -desktop ReRDPverify -auth "$H/inner" -SecurityTypes None -rfbport -1 -rfbunixpath "$H/sock" \
  -rfbunixmode 0600 -nolisten tcp -UseBlacklist=0 -RelativePointer=1 \
  -rendernode "" >"$H/server.log" 2>&1 &
for _ in $(seq 100); do [ -S "$H/sock" ] && break; sleep 0.2; done
[ -S "$H/sock" ] || { echo "FAIL: server socket missing" >&2; cat "$H/server.log" >&2; exit 1; }

DISPLAY=:91 XAUTHORITY=$H/outer "$PAYLOAD/vncviewer" -RelativePointer=1 -Shared \
  -SecurityTypes=None -RemoteResize=0 -ReconnectOnError=0 -AlertOnFatalError=0 \
  -PointerEventInterval=8 -FullScreen=0 -geometry 900x600+40+40 "$H/sock" \
  >"$H/viewer.log" 2>&1 &
VIEWER_PID=$!
WIN=""
for _ in $(seq 100); do
  WIN=$(DISPLAY=:91 XAUTHORITY=$H/outer xdotool search --onlyvisible --name ReRDPverify \
        2>/dev/null | tail -1 || true)
  [ -n "$WIN" ] && break
  sleep 0.2
done
if [ -z "$WIN" ]; then
  echo "FAIL: viewer window missing" >&2
  for w in $(DISPLAY=:91 XAUTHORITY=$H/outer xdotool search --onlyvisible --name '.*' 2>/dev/null); do
    echo "window $w: $(DISPLAY=:91 XAUTHORITY=$H/outer xdotool getwindowname "$w" 2>/dev/null)" >&2
  done
  cat "$H/viewer.log" >&2
  exit 1
fi
sleep 1
export DISPLAY=:91 XAUTHORITY=$H/outer
xdotool windowfocus "$WIN"
eval "$(xdotool getwindowgeometry --shell "$WIN")"
xdotool mousemove "$((X + WIDTH / 2))" "$((Y + HEIGHT / 2))"
sleep 0.3

# A right-drag must confine the local pointer inside the viewer.
xdotool mousedown 3
xdotool mousemove_relative -- 400 300
sleep 0.4
read -r PX PY < <(xdotool getmouselocation --shell | sed -n 's/^X=//p; s/^Y=//p' | paste -sd' ')
inside=0
[ "$PX" -ge "$X" ] && [ "$PX" -lt "$((X + WIDTH))" ] && \
  [ "$PY" -ge "$Y" ] && [ "$PY" -lt "$((Y + HEIGHT))" ] && inside=1
xdotool mouseup 3
sleep 0.4
xdotool mousemove 1000 740
sleep 0.3
read -r FX FY < <(xdotool getmouselocation --shell | sed -n 's/^X=//p; s/^Y=//p' | paste -sd' ')
freed=0
[ "$FX" = "1000" ] && [ "$FY" = "740" ] && freed=1

grep -q "Relative motion support: on" "$H/viewer.log" && support=1 || support=0
echo "$DISTRO support=$support confined_during_drag=$inside freed_after_release=$freed"
[ "$support$inside$freed" = "111" ] || { echo "FAIL $DISTRO" >&2; tail -20 "$H/viewer.log" >&2; exit 1; }
