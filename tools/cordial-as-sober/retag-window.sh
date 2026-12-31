#!/bin/sh
# Give the game window Sober's X11 identity, so a tool that only accepts the Sober
# game window accepts Cordial's. XWayland/Wine windows only; needs xdotool + xprop.
#
#   retag-window.sh            list windows that look like the game
#   retag-window.sh --apply    retag them as org.vinegarhq.Sober
#   retag-window.sh --apply org.vinegarhq.Sober
TARGET="${2:-org.vinegarhq.Sober}"
APPLY=0
[ "$1" = "--apply" ] && APPLY=1

command -v xdotool >/dev/null || { echo "install xdotool" >&2; exit 1; }
command -v xprop >/dev/null || { echo "install xprop" >&2; exit 1; }

found=0
for w in $(xdotool search --all --name '.*' 2>/dev/null); do
    cls=$(xprop -id "$w" WM_CLASS 2>/dev/null)
    name=$(xprop -id "$w" _NET_WM_NAME WM_NAME 2>/dev/null | head -1)
    case "$cls$name" in
        *[Rr]oblox*|*[Ss]ober*|*[Cc]ordial*) ;;
        *) continue ;;
    esac
    found=1
    echo "window $w | $cls | $name"
    if [ "$APPLY" = 1 ]; then
        # WM_CLASS is two NUL-terminated strings; keep instance and class identical.
        xprop -id "$w" -f WM_CLASS 8s -set WM_CLASS "$TARGET" 2>/dev/null &&
            echo "  -> WM_CLASS set to $TARGET"
    fi
done

[ "$found" = 0 ] && echo "no game window found (is the game running?)"
