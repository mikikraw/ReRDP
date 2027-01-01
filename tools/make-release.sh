#!/usr/bin/env bash
# Build dist/ReRDP-<release>-<version>.tar.gz (e.g. ReRDP-Beta-2-0.5.0.tar.gz): the file you install from and the
# in-app updater takes. The name comes from VERSION and __release_name__ in src/rerdp/__init__.py.
set -eu
cd "$(dirname "$0")/.."
V="$(cat VERSION)"
RN="$(sed -n 's/^__release_name__ = "\(.*\)"$/\1/p' src/rerdp/__init__.py | tr ' ' '-')"
[ -n "$RN" ] || { echo "no __release_name__ in src/rerdp/__init__.py" >&2; exit 1; }
NAME="ReRDP-$RN-$V"
OUT="${1:-dist}"; mkdir -p "$OUT"
tar --sort=name --mtime="@${SOURCE_DATE_EPOCH:-0}" --owner=0 --group=0 --numeric-owner \
    --exclude='./.git' --exclude='./.git/*' --exclude='./.agents' --exclude='./.agents/*' \
    --exclude='./.codex' --exclude='./.codex/*' --exclude='./.venv' --exclude='./.venv/*' \
    --exclude='./experiments' --exclude='./experiments/*' \
    --exclude='./docs' --exclude='./docs/*' \
    --exclude='./graphify-out' --exclude='./graphify-out/*' --exclude='./demo' --exclude='./demo/*' \
    --exclude='__pycache__' --exclude='*.pyc' --exclude='*.pyo' --exclude='*.md' \
    --exclude='./.tmp-adw-verification' --exclude='./.tmp-adw-verification/*' \
    --exclude='./dist' --exclude='settings.json' --exclude='*.tar.gz' --exclude='*.tar.xz' \
    --transform "s,^\.,$NAME," -czf "$OUT/$NAME.tar.gz" .
echo "$OUT/$NAME.tar.gz"
