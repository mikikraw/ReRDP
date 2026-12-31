#!/usr/bin/env bash
# Exercise real package-manager installs and system tests inside disposable containers.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

command -v podman >/dev/null 2>&1 || { echo "podman is required" >&2; exit 1; }

run_distro() {
  local distro="$1" image="$2"
  echo "== $distro ($image)"
  podman run --rm -i --security-opt label=disable \
    --volume "$ROOT:/work:ro" --workdir /work "$image" /bin/bash -s -- "$distro" <<'CONTAINER'
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
distro="$1"
case "$distro" in
  fedora)
    if command -v dnf5 >/dev/null 2>&1; then pm=dnf5; else pm=dnf; fi
    "$pm" install -y python3 xdotool xorg-x11-server-Xvfb xinput xclip libxml2 ImageMagick
    ;;
  arch)
    pacman -Syu --noconfirm
    pacman -S --noconfirm python xdotool xorg-server-xvfb xorg-xinput xclip libxml2 imagemagick
    ;;
  debian)
    apt-get update
    apt-get install -y python3 xdotool xvfb xinput xclip libxml2-utils imagemagick
    ;;
  ubuntu)
    apt-get update
    apt-get install -y python3 xdotool xvfb xinput xclip libxml2-utils imagemagick
    ;;
  *) echo "unknown distro: $distro" >&2; exit 2 ;;
esac

echo "== install ReRdp and both supported desktops"
./install.sh --yes --desktop both
test "$(/usr/bin/rerdp version)" = "$(cat VERSION)"

echo "== safe unit, distribution, package, and release tests"
python3 -m unittest discover -s tests

echo "== real session and input isolation integration"
RERDP_ALLOW_DESTRUCTIVE_TESTS=1 python3 tests/integration.py

echo "== GUI lifecycle smoke test"
RERDP_ALLOW_DESTRUCTIVE_TESTS=1 python3 tests/gui_smoke.py

echo "== remove test installation, then test install/update/rollback/uninstall"
./install.sh --uninstall --yes
RERDP_ALLOW_DESTRUCTIVE_TESTS=1 python3 tests/installer_test.py
echo "PASS $distro package install and system test matrix"
CONTAINER
}

run_distro fedora fedora:45
run_distro arch archlinux:latest
run_distro debian debian:trixie
run_distro ubuntu ubuntu:24.04
