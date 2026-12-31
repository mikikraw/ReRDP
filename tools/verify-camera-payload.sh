#!/usr/bin/env bash
# Run the camera payload end-to-end inside each target distro's container.
# Usage: tools/verify-camera-payload.sh [debian] [arch]
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TARGETS=("$@")
[ ${#TARGETS[@]} -gt 0 ] || TARGETS=(debian arch)
for target in "${TARGETS[@]}"; do
  case "$target" in
    debian)     image=debian:trixie;   folder=debian-13; dep=debian ;;
    debian-old) image=debian:bookworm; folder=debian;    dep=debian ;;
    ubuntu)     image=ubuntu:24.04;    folder=ubuntu;    dep=debian ;;
    trixie)     image=debian:trixie;   folder=debian;    dep=debian ;;
    arch)       image=archlinux:latest; folder=arch;      dep=arch ;;
    *) echo "unknown target: $target" >&2; exit 2 ;;
  esac
  echo "== $target ($image)"
  podman run --rm --security-opt label=disable --volume "$ROOT:/work:ro" \
    "$image" /bin/bash /work/tools/verify-camera-in-container.sh "$dep" "$folder"
done
