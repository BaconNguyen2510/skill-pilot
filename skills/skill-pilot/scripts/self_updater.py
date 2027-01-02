"""Safe self-update helper for Skill Pilot (stdlib-only).

Checks GitHub Releases/tags for BaconNguyen2510/skill-pilot using a 24h TTL cache
and a short timeout (fail-open on network errors). Supports three modes:
  - notify (default): report newer version in one line without modifying files.
  - auto (opt-in via SKILL_PILOT_AUTO_UPDATE=1 or ~/.skill-pilot/config.json):
    apply git fast-forward updates on clean canonical clones.
  - off (SKILL_PILOT_AUTO_UPDATE=0 or --offline): skip network calls completely.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import time
import urllib.error
import urllib.request
from typing import Any

CANONICAL_REPO = "BaconNguyen2510/skill-pilot"
DEFAULT_BRANCH = "main"
DEFAULT_COMMIT_URL = (
    f"https://api.github.com/repos/{CANONICAL_REPO}/commits/{DEFAULT_BRANCH}"
)
DEFAULT_API_URL = f"https://api.github.com/repos/{CANONICAL_REPO}/releases/latest"
DEFAULT_TAGS_URL = f"https://api.github.com/repos/{CANONICAL_REPO}/tags?per_page=10"
DEFAULT_TTL_SECONDS = 24 * 60 * 60
DEFAULT_TIMEOUT_SECONDS = 2.0

_SEMVER_RE = re.compile(r"^\s*v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?\s*$")


def _parse_version(raw: str) -> tuple[int, int, int] | None:
    m = _SEMVER_RE.match(str(raw or ""))
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def is_newer_version(latest: str, current: str) -> bool:
    """Return True if latest strictly exceeds current semver (major.minor.patch)."""
    lv = _parse_version(latest)
    cv = _parse_version(current)
    if lv is None or cv is None:
        return False
    return lv > cv


def resolve_repo_root(start_dir: pathlib.Path | None = None) -> pathlib.Path:
    """Locate the Skill Pilot repository/plugin root containing plugin.json."""
    here = (start_dir or pathlib.Path(__file__).resolve()).resolve()
    for candidate in (here, *here.parents):
        if (candidate / "plugin.json").is_file():
            return candidate
    return here.parents[2] if len(here.parents) > 2 else here


def read_local_version(repo_root: pathlib.Path) -> str:
    """Read local version from plugin.json, returning '0.0.0' if unavailable."""
    manifest = repo_root / "plugin.json"
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        return str(data.get("version", "0.0.0")).strip() or "0.0.0"
    except (OSError, json.JSONDecodeError, ValueError):
        return "0.0.0"


def _default_state_dir(repo_root: pathlib.Path | None = None) -> pathlib.Path:
    override = os.environ.get("SKILL_PILOT_HOME")
    if override:
        return pathlib.Path(override)
    base = pathlib.Path.home() / ".skill-pilot"
    try:
        base.mkdir(parents=True, exist_ok=True)
        return base
    except OSError:
        if repo_root is not None:
            return repo_root / ".skill-pilot"
        return pathlib.Path(".skill-pilot")


def resolve_update_mode(state_dir: pathlib.Path | None = None) -> str:
    """Resolve effective policy: 'off', 'notify' (default), or 'auto'."""
    env = os.environ.get("SKILL_PILOT_AUTO_UPDATE", "").strip().lower()
    if env in {"0", "off", "false", "no", "disabled"}:
        return "off"
    if env in {"1", "auto", "true", "yes", "on"}:
        return "auto"
    if env == "notify":
        return "notify"

    cfg_path = (state_dir or _default_state_dir()) / "config.json"
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        mode = str(cfg.get("auto_update", "notify")).strip().lower()
        if mode in {"off", "notify", "auto"}:
            return mode
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return "notify"


def _cache_path(state_dir: pathlib.Path) -> pathlib.Path:
    return state_dir / "update_cache.json"


def _backup_ref_path(state_dir: pathlib.Path) -> pathlib.Path:
    return state_dir / "update_rollback_ref.json"


def _read_cache(path: pathlib.Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError, ValueError):
        return None


def _write_json(path: pathlib.Path, payload: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass


def _fetch_json(url: str, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> Any:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "skill-pilot-self-updater",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(256 * 1024)
    return json.loads(raw.decode("utf-8"))


def read_local_sha(repo_root: pathlib.Path) -> str:
    """Read local HEAD commit SHA, returning '' if unavailable."""
    if not (repo_root / ".git").exists():
        return ""
    res = _run_git(repo_root, ["rev-parse", "HEAD"], timeout=10.0)
    return res.stdout.strip() if res.returncode == 0 else ""


def fetch_latest_main_sha(
    *,
    commit_url: str = DEFAULT_COMMIT_URL,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Fetch latest commit SHA from rolling main branch via GitHub API."""
    try:
        data = _fetch_json(commit_url, timeout=timeout)
        if isinstance(data, dict) and data.get("sha"):
            sha = str(data["sha"]).strip()
            return {
                "ok": True,
                "latest_sha": sha,
                "short_sha": sha[:7],
                "url": str(
                    data.get("html_url")
                    or f"https://github.com/{CANONICAL_REPO}/commit/{sha}"
                ),
                "source": "main",
            }
    except (
        urllib.error.URLError,
        TimeoutError,
        json.JSONDecodeError,
        ValueError,
        OSError,
    ) as exc:
        return {
            "ok": False,
            "error_code": "NETWORK_UNAVAILABLE",
            "message": str(exc),
        }
    return {
        "ok": False,
        "error_code": "NO_COMMIT_FOUND",
        "message": f"No main commit SHA returned for {CANONICAL_REPO}.",
    }


def fetch_latest_version(
    *,
    api_url: str = DEFAULT_API_URL,
    tags_url: str = DEFAULT_TAGS_URL,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Rolling-main compatibility wrapper returning latest main commit SHA."""
    _ = (api_url, tags_url)
    return fetch_latest_main_sha(timeout=timeout)


def check_for_update(
    *,
    repo_root: pathlib.Path | None = None,
    state_dir: pathlib.Path | None = None,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    force: bool = False,
    offline: bool = False,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    fetch_fn: Any = None,
) -> dict[str, Any]:
    """Check whether rolling origin/main has a newer commit SHA (cached, fail-open)."""
    root = resolve_repo_root(repo_root)
    current = read_local_version(root)
    current_sha = read_local_sha(root)
    sdir = state_dir or _default_state_dir(root)
    mode = "off" if offline else resolve_update_mode(sdir)
    cpath = _cache_path(sdir)

    result: dict[str, Any] = {
        "ok": True,
        "repo": CANONICAL_REPO,
        "branch": DEFAULT_BRANCH,
        "repo_root": str(root),
        "current_version": current,
        "latest_version": current,
        "current_sha": current_sha,
        "latest_sha": current_sha,
        "update_available": False,
        "mode": mode,
        "cached": False,
        "status": "up_to_date",
        "is_git_repo": (root / ".git").exists(),
    }

    if mode == "off":
        result["status"] = "disabled"
        return result

    now = time.time()
    cached = None if force else _read_cache(cpath)
    if (
        cached is not None
        and isinstance(cached.get("checked_at"), (int, float))
        and (now - float(cached["checked_at"])) < ttl_seconds
        and (cached.get("latest_sha") or cached.get("latest_version"))
    ):
        if cached.get("latest_sha"):
            lsha = str(cached["latest_sha"])
            upd = bool(lsha and current_sha and lsha != current_sha)
            result.update(
                {
                    "latest_sha": lsha,
                    "short_sha": lsha[:7],
                    "url": cached.get("url", ""),
                    "cached": True,
                    "update_available": upd,
                }
            )
        else:
            latest = str(cached["latest_version"])
            result.update(
                {
                    "latest_version": latest,
                    "tag": cached.get("tag", f"v{latest}"),
                    "url": cached.get("url", ""),
                    "cached": True,
                    "update_available": is_newer_version(latest, current),
                }
            )
        result["status"] = (
            "update_available" if result["update_available"] else "up_to_date"
        )
        return result

    fetcher = fetch_fn or (lambda: fetch_latest_main_sha(timeout=timeout))
    remote = fetcher()
    if not remote.get("ok"):
        result["status"] = "check_unavailable"
        result["error_code"] = remote.get("error_code", "CHECK_FAILED")
        result["message"] = remote.get("message", "")
        return result

    if remote.get("latest_sha"):
        lsha = str(remote["latest_sha"])
        _write_json(
            cpath,
            {
                "checked_at": now,
                "latest_sha": lsha,
                "url": remote.get("url", ""),
                "source": "main",
            },
        )
        upd = bool(lsha and current_sha and lsha != current_sha)
        result.update(
            {
                "latest_sha": lsha,
                "short_sha": lsha[:7],
                "url": remote.get("url", ""),
                "cached": False,
                "update_available": upd,
            }
        )
    else:
        latest = str(remote["latest_version"])
        _write_json(
            cpath,
            {
                "checked_at": now,
                "latest_version": latest,
                "tag": remote.get("tag", f"v{latest}"),
                "url": remote.get("url", ""),
                "source": remote.get("source", "release"),
            },
        )
        result.update(
            {
                "latest_version": latest,
                "tag": remote.get("tag", f"v{latest}"),
                "url": remote.get("url", ""),
                "cached": False,
                "update_available": is_newer_version(latest, current),
            }
        )
    result["status"] = (
        "update_available" if result["update_available"] else "up_to_date"
    )
    return result


def _run_git(
    repo_root: pathlib.Path, args: list[str], timeout: float = 30.0
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
        shell=False,
    )


def _is_canonical_remote(url: str) -> bool:
    norm = url.strip().lower().removesuffix(".git")
    return norm.endswith(CANONICAL_REPO.lower())


def apply_update(
    *,
    repo_root: pathlib.Path | None = None,
    state_dir: pathlib.Path | None = None,
    remote_name: str = "origin",
) -> dict[str, Any]:
    """Safely fast-forward a clean canonical git clone, recording rollback SHA."""
    root = resolve_repo_root(repo_root)
    sdir = state_dir or _default_state_dir(root)
    before_ver = read_local_version(root)

    if not (root / ".git").exists():
        return {
            "ok": False,
            "error_code": "NOT_GIT_INSTALL",
            "current_version": before_ver,
            "message": (
                "Skill Pilot is installed as a static snapshot (no .git folder). "
                "Reinstall or update via your host plugin manager or clone "
                f"https://github.com/{CANONICAL_REPO}."
            ),
        }

    remote_res = _run_git(root, ["remote", "get-url", remote_name])
    if remote_res.returncode != 0 or not _is_canonical_remote(remote_res.stdout):
        return {
            "ok": False,
            "error_code": "NON_CANONICAL_REMOTE",
            "current_version": before_ver,
            "message": (
                f"Remote '{remote_name}' does not point to {CANONICAL_REPO}. "
                "Refusing automatic update."
            ),
        }

    status_res = _run_git(root, ["status", "--porcelain"])
    if status_res.returncode != 0:
        return {
            "ok": False,
            "error_code": "GIT_STATUS_FAILED",
            "message": status_res.stderr.strip(),
        }
    if status_res.stdout.strip():
        return {
            "ok": False,
            "error_code": "DIRTY_WORKING_TREE",
            "current_version": before_ver,
            "message": (
                "Working tree has local modifications. Commit or stash changes "
                "before running self-update --apply."
            ),
        }

    head_res = _run_git(root, ["rev-parse", "HEAD"])
    prev_sha = head_res.stdout.strip() if head_res.returncode == 0 else ""

    pull_res = _run_git(root, ["pull", "--ff-only", remote_name, DEFAULT_BRANCH])
    if pull_res.returncode != 0:
        return {
            "ok": False,
            "error_code": "FF_PULL_FAILED",
            "current_version": before_ver,
            "message": pull_res.stderr.strip() or pull_res.stdout.strip(),
        }

    after_ver = read_local_version(root)
    new_head = _run_git(root, ["rev-parse", "HEAD"]).stdout.strip()
    if prev_sha and new_head and prev_sha != new_head:
        _write_json(
            _backup_ref_path(sdir),
            {
                "repo_root": str(root),
                "previous_sha": prev_sha,
                "previous_version": before_ver,
                "updated_sha": new_head,
                "updated_version": after_ver,
                "updated_at": time.time(),
            },
        )

    return {
        "ok": True,
        "status": "updated" if prev_sha != new_head else "already_latest",
        "previous_version": before_ver,
        "current_version": after_ver,
        "previous_sha": prev_sha,
        "current_sha": new_head,
    }


def rollback_update(
    *,
    repo_root: pathlib.Path | None = None,
    state_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Restore the previous git commit recorded by apply_update()."""
    root = resolve_repo_root(repo_root)
    sdir = state_dir or _default_state_dir(root)
    ref_path = _backup_ref_path(sdir)
    info = _read_cache(ref_path)
    if not info or not info.get("previous_sha"):
        return {
            "ok": False,
            "error_code": "NO_ROLLBACK_REF",
            "message": "No previous update rollback point recorded.",
        }

    prev_sha = str(info["previous_sha"]).strip()
    status_res = _run_git(root, ["status", "--porcelain"])
    if status_res.returncode != 0 or status_res.stdout.strip():
        return {
            "ok": False,
            "error_code": "DIRTY_WORKING_TREE",
            "message": "Working tree is dirty; refusing rollback reset.",
        }

    reset_res = _run_git(root, ["reset", "--hard", prev_sha])
    if reset_res.returncode != 0:
        return {
            "ok": False,
            "error_code": "ROLLBACK_FAILED",
            "message": reset_res.stderr.strip(),
        }

    return {
        "ok": True,
        "status": "rolled_back",
        "current_version": read_local_version(root),
        "current_sha": prev_sha,
    }


def format_update_banner(result: dict[str, Any]) -> str:
    """Return a single-line update notification string or empty string."""
    if not result.get("update_available"):
        return ""
    if result.get("latest_sha"):
        cur = str(result.get("current_sha") or "?")[:7]
        latest = str(result.get("latest_sha"))[:7]
        url = result.get("url") or f"https://github.com/{CANONICAL_REPO}/commits/main"
        return (
            f"Skill Pilot update available on main: {cur} -> {latest} ({url}). "
            "Run `skill_scout.py self-update --apply` to fast-forward."
        )
    cur = result.get("current_version", "?")
    latest = result.get("latest_version", "?")
    url = result.get("url") or f"https://github.com/{CANONICAL_REPO}/commits/main"
    return (
        f"Skill Pilot update available: v{cur} -> v{latest} ({url}). "
        "Run `skill_scout.py self-update --apply` to update."
    )
