"""Single bounded Git-aware inventory; does not execute project code."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

EXCLUDED_DIRS = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache", "dist", "build", "web_static"}
SECRET_NAMES = {".env", "credentials.json", "secrets.json", "id_rsa", "id_ed25519", ".netrc", ".npmrc", ".pypirc"}
SECRET_SUFFIXES = {".pem", ".key", ".pfx", ".p12", ".kdbx"}

def git(root: Path, *args: str) -> bytes:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                          check=True, timeout=120).stdout

def git_members(root: Path):
    if not (root / ".git").exists():
        return None
    def decode(raw):
        return set(raw.decode("utf-8").split("\0")) - {""}
    return (decode(git(root, "ls-files", "-z", "--cached")),
            decode(git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")))

def protected(path: Path) -> bool:
    return (path.name.casefold() in SECRET_NAMES or
            path.name.casefold().startswith(".env.") or
            path.suffix.casefold() in SECRET_SUFFIXES)

def kind(path: Path) -> str:
    ext = path.suffix.casefold()
    if ext in {".py", ".pyi", ".ts", ".tsx", ".js", ".jsx", ".cs", ".php", ".ps1", ".rs", ".go", ".java", ".c", ".cpp", ".h", ".sh"}:
        return "source"
    if ext in {".json", ".yaml", ".yml", ".toml", ".ini", ".xml", ".lock"}:
        return "configuration"
    if ext in {".md", ".txt", ".pdf", ".docx"}:
        return "document"
    if ext in {".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif", ".ico"}:
        return "image"
    if ext in {".exe", ".dll", ".bin", ".zip", ".so", ".whl"}:
        return "binary"
    return "unknown"

def scan(root: Path):
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Root must be a directory")
    members = git_members(root)
    rows = []
    def visit(folder: Path):
        # Directory read failure aborts reconciliation.
        with os.scandir(folder) as entries:
            children = sorted(entries, key=lambda e: e.name.casefold())
        for entry in children:
            target = Path(entry.path)
            rel = target.relative_to(root).as_posix()
            origin = ("filesystem" if members is None else
                      "tracked" if rel in members[0] else
                      "untracked" if rel in members[1] else "ignored_or_unlisted")
            row = dict(path=rel, kind=kind(target), sha256=None, size=None,
                       file_key=None, status="present", origin=origin)
            try:
                info = target.lstat()
                if stat.S_ISLNK(info.st_mode) or (getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 1024)):
                    row.update(status="link_or_junction", kind="link")
                elif protected(target):
                    row.update(status="protected")
                elif target.name.casefold() in EXCLUDED_DIRS:
                    row.update(status="excluded_aggregate", kind="aggregate")
                elif stat.S_ISDIR(info.st_mode):
                    visit(target)
                    continue
                elif not stat.S_ISREG(info.st_mode):
                    row.update(status="not_regular_file")
                else:
                    row["size"] = info.st_size
                    row["file_key"] = f"{info.st_dev}:{info.st_ino}" if info.st_ino else None
                    with target.open("rb") as handle:
                        before = os.fstat(handle.fileno())
                        digest = hashlib.file_digest(handle, "sha256").hexdigest()
                        after = os.fstat(handle.fileno())
                    current = target.lstat()
                    sig = lambda s: (s.st_ino,s.st_size,s.st_mtime_ns)
                    if sig(before)!=sig(after) or sig(current)!=sig(after):
                        row.update(status="changed_during_read")
                    else:
                        row.update(sha256=digest, size=after.st_size)
            except OSError:
                if entry.is_dir(follow_symlinks=False):
                    raise
                row.update(status="unreadable")
            rows.append(row)
    visit(root)
    return rows

def main():
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd()
    print(json.dumps({"root": str(root.resolve()), "assets": scan(root)}, ensure_ascii=True, indent=2))

if __name__ == "__main__":
    main()
