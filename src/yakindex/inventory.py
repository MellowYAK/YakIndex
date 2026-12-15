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
# Known dependency/toolchain caches only when ignored and without tracked descendants.
IGNORED_CACHE_DIRS={".cache",".tools",".gradle",".m2",".cargo",".nuget",".next",".turbo",".pnpm-store",".ruff_cache",".mypy_cache",".tox",".nox",".dart_tool",".pub-cache","vendor","packages"}
LANGUAGES={
 "Python":"py pyi pyw", "JavaScript":"js jsx mjs cjs", "TypeScript":"ts tsx mts cts", "Go":"go", "Rust":"rs", "C":"c h", "C++":"cpp cc cxx hpp hh hxx", "C#":"cs", "Java":"java", "Kotlin":"kt kts", "Swift":"swift", "Objective-C":"m mm", "PHP":"php phtml", "Ruby":"rb", "Perl":"pl pm", "Lua":"lua", "Shell":"sh bash zsh fish", "PowerShell":"ps1 psm1 psd1", "Batch":"bat cmd", "SQL":"sql", "HTML":"html htm", "CSS":"css scss sass less", "Vue":"vue", "Svelte":"svelte", "Dart":"dart", "R":"r", "Julia":"jl", "Scala":"scala sc", "Elixir":"ex exs", "Erlang":"erl hrl", "Haskell":"hs lhs", "OCaml":"ml mli", "F#":"fs fsx fsi", "Clojure":"clj cljs cljc edn", "Assembly":"asm s", "Fortran":"f f90 f95 f03", "Zig":"zig", "Nim":"nim", "Solidity":"sol", "Visual Basic":"vb vbs", "COBOL":"cob cbl", "Pascal":"pas pp", "Groovy":"groovy gradle", "Racket":"rkt", "Lisp":"lisp lsp el", "Prolog":"pro", "Tcl":"tcl", "Matlab":"mlx", "Verilog":"v sv svh", "VHDL":"vhd vhdl", "HCL":"tf tfvars hcl", "GraphQL":"graphql gql", "Protocol Buffers":"proto", "CUDA":"cu cuh", "WGSL":"wgsl", "GLSL":"glsl vert frag", "Make":"mk", "CMake":"cmake", "Nix":"nix", "D":"d", "Crystal":"cr", "Vala":"vala", "ActionScript":"as", "Elm":"elm", "CoffeeScript":"coffee", "Razor":"razor cshtml", "JSP":"jsp", "Dockerfile":"dockerfile"
}
# Additional language identities from the bundled grammar catalog. Avoid
# ambiguous extensions already assigned to another language.
LANGUAGES.update({"Ada":"ada adb ads","Agda":"agda","Apex":"apex cls trigger","Astro":"astro","Bicep":"bicep","Cairo":"cairo","Capn Proto":"capnp","Clarity":"clar","Fennel":"fnl","GDScript":"gd","Gleam":"gleam","Haxe":"hx","HLSL":"hlsl fx","Janet":"janet","JSONnet":"jsonnet libsonnet","LLVM IR":"ll","Luau":"luau","Meson":"meson","Odin":"odin","Pony":"pony","PureScript":"purs","Rego":"rego","Smithy":"smithy","Starlark":"star bzl","Thrift":"thrift","Typst":"typ","WebAssembly Text":"wat wast","Yuck":"yuck"})
EXT_LANG={"."+ext:lang for lang,extensions in LANGUAGES.items() for ext in extensions.split()}
SPECIAL_LANG={"dockerfile":"Dockerfile","containerfile":"Dockerfile","makefile":"Make","gnumakefile":"Make","cmakelists.txt":"CMake","jenkinsfile":"Groovy","gemfile":"Ruby","rakefile":"Ruby","vagrantfile":"Ruby"}
SPECIAL_LANG.update({"meson.build":"Meson","meson_options.txt":"Meson","build.bazel":"Starlark","workspace.bazel":"Starlark"})
def language(path):
    p=Path(path)
    return SPECIAL_LANG.get(p.name.casefold(),EXT_LANG.get(p.suffix.casefold()))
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
    if path.name.casefold() in {".gitignore",".gitattributes",".editorconfig",".dockerignore"}:return "configuration"
    if language(path):return "source"
    if ext in {".json", ".yaml", ".yml", ".toml", ".ini", ".xml", ".lock", ".mod", ".sum", ".cfg", ".conf", ".properties", ".env", ".service"}:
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
                elif target.name.casefold() in EXCLUDED_DIRS or (stat.S_ISDIR(info.st_mode) and target.name.casefold() in IGNORED_CACHE_DIRS and members is not None and not any(p.startswith(rel+"/") for p in members[0]|members[1])):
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
