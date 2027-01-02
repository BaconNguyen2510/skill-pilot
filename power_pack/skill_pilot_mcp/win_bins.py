"""Windows-aware binary resolver checking PATH and WinGet install locations."""

from __future__ import annotations

import os
import pathlib
import shutil

_BIN_CACHE: dict[str, str | None] = {}


def clear_cache() -> None:
    """Clear cached binary resolution results (primarily for tests)."""
    _BIN_CACHE.clear()


def _candidate_dirs() -> list[pathlib.Path]:
    dirs: list[pathlib.Path] = []
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            dirs.append(pathlib.Path(local_app) / "Microsoft" / "WinGet" / "Links")
        home = pathlib.Path.home()
        dirs.append(home / ".local" / "bin")
        dirs.append(home / ".cargo" / "bin")
    return dirs


def _scan_winget_packages(name: str) -> str | None:
    if os.name != "nt":
        return None
    local_app = os.environ.get("LOCALAPPDATA")
    if not local_app:
        return None
    pkgs_dir = pathlib.Path(local_app) / "Microsoft" / "WinGet" / "Packages"
    if not pkgs_dir.is_dir():
        return None
    target_names = (f"{name}.exe", f"{name}.cmd", f"{name}.bat")
    try:
        for pkg in pkgs_dir.iterdir():
            if not pkg.is_dir():
                continue
            for target in target_names:
                for match in pkg.rglob(target):
                    if "__pycache__" in match.parts:
                        continue
                    if match.is_file():
                        return str(match)
    except OSError:
        return None
    return None


def resolve_binary(name: str) -> str | None:
    """Resolve a CLI binary across PATH, WinGet Links, user bins, and WinGet Packages."""
    key = str(name or "").strip()
    if not key:
        return None
    if key in _BIN_CACHE:
        return _BIN_CACHE[key]

    found = shutil.which(key)
    if found:
        _BIN_CACHE[key] = found
        return found

    if os.name == "nt":
        exts = (".exe", ".cmd", ".bat")
        for base in _candidate_dirs():
            for ext in exts:
                cand = base / f"{key}{ext}"
                if cand.is_file():
                    resolved = str(cand)
                    _BIN_CACHE[key] = resolved
                    return resolved
        pkg_hit = _scan_winget_packages(key)
        if pkg_hit:
            _BIN_CACHE[key] = pkg_hit
            return pkg_hit

    _BIN_CACHE[key] = None
    return None
