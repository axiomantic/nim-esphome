#!/usr/bin/env python3
"""Build and cache content-addressed static C archives across workspaces."""

from __future__ import annotations

import argparse
import glob
import hashlib
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def _hash_field(h: hashlib._Hash, tag: str, data: bytes) -> None:
    """Append a length-delimited tagged field to a SHA-256 hasher."""
    h.update(tag.encode("utf-8"))
    h.update(b":")
    h.update(str(len(data)).encode("utf-8"))
    h.update(b":")
    h.update(data)
    h.update(b"\n")


def _rel_or_abs(path: Path, repo_root: Path) -> str:
    """Return path relative to repo_root when contained, else POSIX absolute."""
    resolved = path.resolve()
    try:
        return resolved.relative_to(repo_root).as_posix()
    except ValueError:
        return resolved.as_posix()


def _resolve_sources(patterns: list[str], repo_root: Path) -> list[Path]:
    """Expand source file paths/globs deterministically."""
    found: dict[str, Path] = {}
    for pattern in patterns:
        matches = glob.glob(pattern, recursive=True)
        for match in matches:
            candidate = Path(match)
            if candidate.is_file():
                resolved = candidate.resolve()
                key = _rel_or_abs(resolved, repo_root)
                found[key] = resolved
    return [found[k] for k in sorted(found)]


def _resolve_include_dirs(
    dirs: list[str], repo_root: Path
) -> tuple[list[Path], list[Path]]:
    """Resolve include directories and discover all *.h / *.hpp headers."""
    resolved_dirs: dict[str, Path] = {}
    for raw_dir in dirs:
        inc_path = Path(raw_dir).resolve()
        if not inc_path.is_dir():
            raise FileNotFoundError(f"Include directory not found: {raw_dir}")
        resolved_dirs[_rel_or_abs(inc_path, repo_root)] = inc_path

    sorted_dirs = [resolved_dirs[k] for k in sorted(resolved_dirs)]
    headers: dict[str, Path] = {}
    for inc_dir in sorted_dirs:
        for entry in inc_dir.rglob("*"):
            if entry.is_file() and entry.suffix.lower() in {".h", ".hpp"}:
                resolved = entry.resolve()
                headers[_rel_or_abs(resolved, repo_root)] = resolved
    return sorted_dirs, [headers[k] for k in sorted(headers)]


def _probe_compiler(cc: str) -> tuple[str, str]:
    """Capture compiler --version and -dumpmachine for cache key stability."""
    version_res = subprocess.run(
        [cc, "--version"],
        check=False,
        capture_output=True,
        text=True,
    )
    machine_res = subprocess.run(
        [cc, "-dumpmachine"],
        check=False,
        capture_output=True,
        text=True,
    )
    version_info = (version_res.stdout or version_res.stderr).strip()
    machine_info = (machine_res.stdout or machine_res.stderr).strip()
    return version_info, machine_info


def _compute_digest(
    name: str,
    cc_version: str,
    cc_machine: str,
    cflags: list[str],
    include_dirs: list[Path],
    sources: list[Path],
    headers: list[Path],
    repo_root: Path,
) -> str:
    """Compute a deterministic SHA-256 key over compiler, flags, headers, and sources."""
    h = hashlib.sha256()
    _hash_field(h, "name", name.encode("utf-8"))
    _hash_field(h, "cc_version", cc_version.encode("utf-8"))
    _hash_field(h, "cc_machine", cc_machine.encode("utf-8"))
    for flag in cflags:
        _hash_field(h, "cflag", flag.encode("utf-8"))
    for inc_dir in include_dirs:
        _hash_field(h, "include_dir", _rel_or_abs(inc_dir, repo_root).encode("utf-8"))
    for src in sources:
        _hash_field(h, "source_path", _rel_or_abs(src, repo_root).encode("utf-8"))
        _hash_field(h, "source_bytes", src.read_bytes())
    for hdr in headers:
        _hash_field(h, "header_path", _rel_or_abs(hdr, repo_root).encode("utf-8"))
        _hash_field(h, "header_bytes", hdr.read_bytes())
    return h.hexdigest()


def _default_cache_dir() -> Path:
    """Resolve default cache directory for static C archives."""
    override = os.environ.get("POLYFORM_C_ARCHIVE_CACHE")
    if override:
        return Path(override)
    xdg_cache = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return Path(xdg_cache) / "polyform-c-archives" / "nim-esphome"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build and cache content-addressed static C archives.",
    )
    parser.add_argument("--name", required=True, help="Archive library base name")
    parser.add_argument(
        "--sources",
        nargs="+",
        required=True,
        help="One or more C source file paths or glob patterns",
    )
    parser.add_argument(
        "--include-dir",
        action="append",
        default=[],
        help="Include directory (repeatable)",
    )
    parser.add_argument(
        "--cflags",
        default="",
        help="Optional compiler flags string parsed with shlex.split",
    )
    parser.add_argument(
        "--cc",
        default=None,
        help="C compiler executable (default: $CC or 'cc')",
    )
    parser.add_argument(
        "--cache-dir",
        default=None,
        help="Archive cache directory (default: $POLYFORM_C_ARCHIVE_CACHE or XDG cache)",
    )
    parser.add_argument(
        "--print-path",
        action="store_true",
        help="Print only the final archive path to stdout",
    )
    args = parser.parse_args(argv)

    repo_root = Path.cwd().resolve()
    sources = _resolve_sources(args.sources, repo_root)
    if not sources:
        print(
            f"ERROR: no source files matched --sources: {args.sources}",
            file=sys.stderr,
        )
        return 1

    try:
        include_dirs, headers = _resolve_include_dirs(args.include_dir, repo_root)
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    cc = args.cc or os.environ.get("CC") or "cc"
    ar = os.environ.get("AR") or "ar"
    cflags = shlex.split(args.cflags) if args.cflags else []

    try:
        cc_version, cc_machine = _probe_compiler(cc)
    except FileNotFoundError:
        print(f"ERROR: C compiler executable not found: {cc}", file=sys.stderr)
        return 1

    digest = _compute_digest(
        name=args.name,
        cc_version=cc_version,
        cc_machine=cc_machine,
        cflags=cflags,
        include_dirs=include_dirs,
        sources=sources,
        headers=headers,
        repo_root=repo_root,
    )

    cache_dir_path = (
        Path(args.cache_dir) if args.cache_dir else _default_cache_dir()
    ).resolve()
    final_archive = cache_dir_path / f"{args.name}-{digest[:16]}.a"

    if final_archive.is_file() and final_archive.stat().st_size > 0:
        if args.print_path:
            print(str(final_archive))
        else:
            print(f"Cache hit: {final_archive}")
        return 0

    cache_dir_path.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(
        tempfile.mkdtemp(
            prefix=f".tmp-{args.name}-{os.getpid()}-",
            dir=str(cache_dir_path),
        )
    )
    try:
        include_flags = [f"-I{inc}" for inc in include_dirs]
        cc_base = Path(cc).name.lower()
        prefix_flags = (
            []
            if cc_base in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}
            else [f"-ffile-prefix-map={repo_root}=/nim_esphome"]
        )
        objs: list[Path] = []
        for idx, src in enumerate(sources):
            obj = tmp_dir / f"obj_{idx}.o"
            cmd = [
                cc,
                "-c",
                str(src),
                "-o",
                str(obj),
                *include_flags,
                *prefix_flags,
                *cflags,
            ]
            res = subprocess.run(cmd, check=False, capture_output=True, text=True)
            if res.returncode != 0:
                if res.stdout:
                    print(res.stdout, file=sys.stderr, end="")
                if res.stderr:
                    print(res.stderr, file=sys.stderr, end="")
                print(
                    f"ERROR: compilation failed for {src} (exit {res.returncode})",
                    file=sys.stderr,
                )
                return res.returncode or 1
            objs.append(obj)

        tmp_archive = tmp_dir / f"{args.name}.a"
        ar_cmd = [ar, "rcs", str(tmp_archive), *[str(o) for o in objs]]
        try:
            ar_res = subprocess.run(
                ar_cmd, check=False, capture_output=True, text=True
            )
        except FileNotFoundError:
            print(f"ERROR: archiver executable not found: {ar}", file=sys.stderr)
            return 1
        if ar_res.returncode != 0:
            if ar_res.stdout:
                print(ar_res.stdout, file=sys.stderr, end="")
            if ar_res.stderr:
                print(ar_res.stderr, file=sys.stderr, end="")
            print(
                f"ERROR: archive creation failed (exit {ar_res.returncode})",
                file=sys.stderr,
            )
            return ar_res.returncode or 1

        if not tmp_archive.is_file() or tmp_archive.stat().st_size == 0:
            print("ERROR: produced empty or missing archive", file=sys.stderr)
            return 1

        os.replace(tmp_archive, final_archive)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    if args.print_path:
        print(str(final_archive))
    else:
        print(f"Built archive: {final_archive}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
