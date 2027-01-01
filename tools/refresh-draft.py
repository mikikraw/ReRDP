#!/usr/bin/env python3
"""Refresh the single local ReRDP 1.0 draft. Never publish or install."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
RELEASES = ROOT.parents[2] / "releases"


def main():
    draft = RELEASES / "ReRDP-1.0"
    marker = draft / ".draft-files.json"
    if draft.exists() and not marker.is_file():
        raise SystemExit(f"Refusing to overwrite an unmanaged folder: {draft}")
    files = sorted(p.relative_to(ROOT) for p in ROOT.rglob("*")
                   if p.is_file() and not p.is_symlink()
                   and not set(p.relative_to(ROOT).parts) & {"__pycache__", "dist", ".git", ".venv"}
                   and p.name != "settings.json" and p.suffix not in {".pyc", ".gz", ".xz", ".zip"})
    previous = json.loads(marker.read_text()) if marker.exists() else []
    current = {str(p) for p in files}
    for name in previous:
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts:
            raise SystemExit("Invalid draft manifest")
        if name not in current:
            (draft / relative).unlink(missing_ok=True)
    for relative in files:
        destination = draft / relative
        if destination.is_symlink() or any(p.is_symlink() for p in destination.parents):
            raise SystemExit(f"Refusing draft symlink: {destination}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, destination)
    marker.write_text(json.dumps(sorted(current), indent=2) + "\n")
    with tempfile.TemporaryDirectory(prefix="rerdp-draft-") as directory:
        subprocess.run(["bash", str(ROOT / "tools/make-release.sh"), directory], check=True)
        archive = next(Path(directory).glob("*.tar.gz"))
        output = RELEASES / "ReRDP-1.0.tar.gz"
        shutil.copy2(archive, output)
    checksum = hashlib.sha256(output.read_bytes()).hexdigest()
    (RELEASES / "ReRDP-1.0.sha256").write_text(f"{checksum}  {output.name}\n")
    print(f"Unpublished draft refreshed: {draft}\nArchive: {output}")


if __name__ == "__main__":
    main()
