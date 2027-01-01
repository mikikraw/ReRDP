#!/usr/bin/env bash
# Build the patched TigerVNC pair for one target distro inside podman.
# Usage: tools/build-camera-payload.sh [fedora] [debian] [arch]
# Writes src/rerdp/data/camera/<distro>/{Xvnc,vncviewer}. Needs podman, no root.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CACHE="${RERDP_CAMERA_CACHE:-$HOME/.cache/rerdp-camera}"
mkdir -p "$CACHE"
TARGETS=("$@")
[ ${#TARGETS[@]} -gt 0 ] || TARGETS=(fedora debian arch)

for target in "${TARGETS[@]}"; do
  case "$target" in
    fedora)     image=fedora:45;        folder=fedora-45; dep=fedora ;;
    debian)     image=debian:trixie;    folder=debian-13; dep=debian ;;
    # Unversioned family build on the oldest base we support, so Debian
    # derivatives (Ubuntu, Mint, Pop, Kali) match through ID_LIKE.
    debian-old) image=debian:bookworm;  folder=debian;    dep=debian ;;
    # Ubuntu ships a different libjpeg soname than Debian, so it needs its own build;
    # Mint and Pop!_OS match it through ID_LIKE=ubuntu.
    ubuntu)     image=ubuntu:24.04;     folder=ubuntu;    dep=debian ;;
    arch)       image=archlinux:latest; folder=arch;      dep=arch ;;
    *) echo "unknown target: $target" >&2; exit 2 ;;
  esac
  out="$(mktemp -d "$CACHE/out-XXXXXX")"
  echo "== $target ($image)"
  podman run --rm --security-opt label=disable \
    --volume "$ROOT:/work:ro" --volume "$CACHE:/cache" --volume "$out:/out" \
    "$image" /bin/bash /work/tools/build-camera-in-container.sh "$dep" /cache /out
  install -Dm0755 "$out/Xvnc" "$ROOT/src/rerdp/data/camera/$folder/Xvnc"
  install -Dm0755 "$out/vncviewer" "$ROOT/src/rerdp/data/camera/$folder/vncviewer"
  rm -rf "$out"
  echo "== $folder: $(du -h "$ROOT/src/rerdp/data/camera/$folder" | cut -f1)"
done
