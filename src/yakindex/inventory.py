"""Bounded structural inventory; shared by bootstrap and later persistence."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

EXCLUDED_DIRS = {".git", ".venv", "node_modules", "__pycache__"}
SECRET_NAMES = {".env", "credentials.json", "id_rsa", "id_ed25519"}
SECRET_SUFFIXES = {".pem", ".key", ".pfx", ".p12"}

def linked(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()

def paths(root: Path):
    if (root / ".git").exists():
        result = subprocess.run(["git", "-C", str(root), "ls-files", "-z",
                                 "--cached", "--others", "--exclude-standard"],
                                capture_output=True, check=True, timeout=120)
        yield from sorted(set(result.stdout.decode("utf-8").split("\0")) - {""})
    else:
        def fail(error):
            raise error
        for folder, dirs, names in os.walk(root, onerror=fail, followlinks=False):
            dirs.sort()
            for directory in list(dirs):
                if directory.casefold() in EXCLUDED_DIRS or linked(Path(folder) / directory):
                    yield (Path(folder) / directory).relative_to(root).as_posix()
                    dirs.remove(directory)
            for name in sorted(names):
                yield (Path(folder) / name).relative_to(root).as_posix()

def scan(root: Path):
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Root must be a directory")
    rows = []
    for rel in paths(root):
        p = Path(rel)
        if p.is_absolute() or ".." in p.parts or ":" in rel:
            raise ValueError("Invalid inventory path")
        target = root
        reason = None
        for part in p.parts:
            target = target / part
            if linked(target):
                reason = "link_or_junction"
                break
            if part.casefold() in EXCLUDED_DIRS:
                reason = "excluded_tree"
                break
        if p.name.casefold() in SECRET_NAMES or p.name.casefold().startswith(".env.") or p.suffix.casefold() in SECRET_SUFFIXES:
            reason = "protected"
        row = {"path": p.as_posix(), "sha256": None, "size": None, "status": reason or "present"}
        if reason is None:
            try:
                stat = target.stat()
                if not target.is_file():
                    row["status"] = "not_regular_file"
                else:
                    with target.open("rb") as handle:
                        row["sha256"] = hashlib.file_digest(handle, "sha256").hexdigest()
                    row["size"] = stat.st_size
            except FileNotFoundError:
                row["status"] = "missing"
            except OSError:
                row["status"] = "unreadable"
        rows.append(row)
    return rows

def main():
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd()
    rows = scan(root)
    print(json.dumps({"root": str(root.resolve()), "assets": rows}, ensure_ascii=True, indent=2))

if __name__ == "__main__":
    main()
