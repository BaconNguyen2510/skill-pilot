"""Auto-sync engine for Skill Pilot Power Edition with smoke gate and rollback.

Supports:
  --check-only        : Check remote canonical repo safely and write last_sync.json.
  --auto              : Clean ff-only pull + venv update + smoke test + auto-rollback.
  --rollback          : Restore previous SHA recorded in sync_rollback.json.
  --rebuild-index     : Rebuild ~/.skill-pilot/skill_index.db against --workspace.
  --power-pack-status : Report installed status of companion native CLIs.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import shutil
import subprocess
import sys
import time
from typing import Any

CANONICAL_REPO = "BaconNguyen2510/skill-pilot"
DEFAULT_REPO_ROOT = pathlib.Path(r"C:\Antigravity\tools\skill-pilot")
STATE_DIR = pathlib.Path.home() / ".skill-pilot"
LAST_SYNC_PATH = STATE_DIR / "last_sync.json"
ROLLBACK_PATH = STATE_DIR / "sync_rollback.json"
POWER_PACK_JSON = STATE_DIR / "power-pack.json"
POWER_PYTHON = STATE_DIR / "venv" / "Scripts" / "python.exe"


def _write_json(path: pathlib.Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def _read_json(path: pathlib.Path) -> dict[str, Any] | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else None
    except (OSError, json.JSONDecodeError, ValueError):
        return None


def _run_git(
    repo_root: pathlib.Path, args: list[str], timeout: float = 45.0
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        shell=False,
        check=False,
    )


def _is_canonical_remote(url: str) -> bool:
    norm = url.strip().replace("\\", "/").lower().removesuffix(".git")
    return norm.endswith(CANONICAL_REPO.lower())


def _resolve_tool_bin(name: str) -> str | None:
    """Resolve CLI binary across PATH and WinGet install locations."""
    repo_power = pathlib.Path(__file__).resolve().parent
    if str(repo_power) not in sys.path:
        sys.path.insert(0, str(repo_power))
    try:
        from skill_pilot_mcp.win_bins import resolve_binary

        return resolve_binary(name)
    except ImportError:
        return shutil.which(name)


def _rebuild_index_safe(
    repo_root: pathlib.Path, workspace: pathlib.Path | None
) -> bool:
    """Rebuild skill_index.db after an auto-sync pull or rollback."""
    power_dir = repo_root / "power_pack"
    if str(power_dir) not in sys.path:
        sys.path.insert(0, str(power_dir))
    try:
        from skill_pilot_mcp import hybrid_index

        res = hybrid_index.rebuild_skill_index(workspace=workspace)
        return bool(res.get("ok"))
    except (ImportError, OSError, RuntimeError, ValueError):
        return False


def run_smoke_gate(repo_root: pathlib.Path) -> dict[str, Any]:
    """Run MCP self-test + Node 24 hook self-test."""
    checks: dict[str, Any] = {}
    py = str(POWER_PYTHON) if POWER_PYTHON.is_file() else sys.executable
    mcp_res = subprocess.run(
        [py, "-m", "skill_pilot_mcp", "--self-test"],
        cwd=str(repo_root / "power_pack"),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        shell=False,
        check=False,
    )
    checks["mcp_self_test"] = mcp_res.returncode == 0

    node = _resolve_tool_bin("node")
    hook_script = repo_root / "hooks" / "agy_hook.mjs"
    if node and hook_script.is_file():
        hook_res = subprocess.run(
            [node, "--no-warnings", str(hook_script), "--self-test"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            shell=False,
            check=False,
        )
        checks["hook_self_test"] = hook_res.returncode == 0
    else:
        checks["hook_self_test"] = False

    return {"ok": all(checks.values()), "checks": checks}


def auto_sync(
    repo_root: pathlib.Path,
    *,
    remote_name: str = "origin",
    check_only: bool = False,
    smoke_fn: Any = None,
    workspace: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Pull ff-only updates from canonical remote; auto-rollback if smoke gate fails."""
    now = time.time()
    if not (repo_root / ".git").exists():
        payload = {
            "ok": False,
            "status": "not_git_repo",
            "checked_at": now,
            "repo_root": str(repo_root),
        }
        _write_json(LAST_SYNC_PATH, payload)
        return payload

    remote_url = _run_git(repo_root, ["remote", "get-url", remote_name])
    if remote_url.returncode != 0 or not _is_canonical_remote(remote_url.stdout):
        payload = {
            "ok": False,
            "status": "non_canonical_remote",
            "checked_at": now,
            "repo_root": str(repo_root),
        }
        _write_json(LAST_SYNC_PATH, payload)
        return payload

    branch_res = _run_git(repo_root, ["rev-parse", "--abbrev-ref", "HEAD"])
    branch = branch_res.stdout.strip() or "main"
    head_before = _run_git(repo_root, ["rev-parse", "HEAD"]).stdout.strip()
    if branch == "HEAD":
        payload = {
            "ok": False,
            "status": "detached_head",
            "checked_at": now,
            "current_sha": head_before,
            "reason": "HEAD is detached; refusing automatic ff-only pull.",
        }
        _write_json(LAST_SYNC_PATH, payload)
        return payload

    fetch_res = _run_git(repo_root, ["fetch", remote_name, branch], timeout=30.0)
    if fetch_res.returncode != 0:
        payload = {
            "ok": True,
            "status": "offline_or_fetch_skipped",
            "checked_at": now,
            "current_sha": head_before,
            "reason": (fetch_res.stderr or "").strip()[:200],
        }
        _write_json(LAST_SYNC_PATH, payload)
        return payload

    remote_head = _run_git(
        repo_root, ["rev-parse", f"{remote_name}/{branch}"]
    ).stdout.strip()
    if not remote_head or remote_head == head_before:
        payload = {
            "ok": True,
            "status": "up_to_date",
            "checked_at": now,
            "current_sha": head_before,
            "branch": branch,
        }
        _write_json(LAST_SYNC_PATH, payload)
        return payload

    anc_res = _run_git(
        repo_root, ["merge-base", "--is-ancestor", remote_head, head_before]
    )
    if anc_res.returncode == 0:
        payload = {
            "ok": True,
            "status": "ahead_of_remote",
            "checked_at": now,
            "current_sha": head_before,
            "remote_sha": remote_head,
            "branch": branch,
        }
        _write_json(LAST_SYNC_PATH, payload)
        return payload

    if check_only:
        payload = {
            "ok": True,
            "status": "update_available",
            "checked_at": now,
            "current_sha": head_before,
            "remote_sha": remote_head,
            "branch": branch,
        }
        _write_json(LAST_SYNC_PATH, payload)
        return payload

    status_res = _run_git(repo_root, ["status", "--porcelain"])
    if status_res.returncode != 0 or status_res.stdout.strip():
        payload = {
            "ok": False,
            "status": "dirty_working_tree",
            "checked_at": now,
            "current_sha": head_before,
            "reason": "Local edits present; refusing automatic ff-only pull.",
        }
        _write_json(LAST_SYNC_PATH, payload)
        return payload

    _write_json(
        ROLLBACK_PATH,
        {
            "repo_root": str(repo_root),
            "previous_sha": head_before,
            "target_sha": remote_head,
            "branch": branch,
            "recorded_at": now,
        },
    )

    pull_res = _run_git(repo_root, ["pull", "--ff-only", remote_name, branch])
    if pull_res.returncode != 0:
        payload = {
            "ok": False,
            "status": "ff_pull_failed",
            "checked_at": now,
            "current_sha": head_before,
            "reason": (pull_res.stderr or pull_res.stdout).strip()[:240],
        }
        _write_json(LAST_SYNC_PATH, payload)
        return payload

    head_after = _run_git(repo_root, ["rev-parse", "HEAD"]).stdout.strip()
    diff_res = _run_git(repo_root, ["diff", "--name-only", head_before, head_after])
    changed_files = [
        line.strip().replace("\\", "/")
        for line in (diff_res.stdout or "").splitlines()
        if line.strip()
    ]
    deps_synced = False
    if "power_pack/pyproject.toml" in changed_files and POWER_PYTHON.is_file():
        uv_bin = _resolve_tool_bin("uv")
        if uv_bin:
            pip_res = subprocess.run(
                [
                    uv_bin,
                    "pip",
                    "install",
                    "--python",
                    str(POWER_PYTHON),
                    "-e",
                    str(repo_root / "power_pack"),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
                shell=False,
                check=False,
            )
            deps_synced = pip_res.returncode == 0

    gate = (smoke_fn or run_smoke_gate)(repo_root)
    if not gate.get("ok"):
        _run_git(repo_root, ["reset", "--hard", head_before])
        if smoke_fn is None:
            _rebuild_index_safe(repo_root, workspace)
        payload = {
            "ok": False,
            "status": "rolled_back",
            "checked_at": now,
            "previous_sha": head_before,
            "current_sha": head_before,
            "failed_sha": remote_head,
            "reason": "smoke gate failed",
            "checks": gate.get("checks", {}),
        }
        _write_json(LAST_SYNC_PATH, payload)
        return payload

    index_rebuilt = (
        _rebuild_index_safe(repo_root, workspace) if smoke_fn is None else False
    )
    payload = {
        "ok": True,
        "status": "updated",
        "checked_at": now,
        "previous_sha": head_before,
        "current_sha": head_after,
        "branch": branch,
        "deps_synced": deps_synced,
        "index_rebuilt": index_rebuilt,
        "checks": gate.get("checks", {}),
    }
    _write_json(LAST_SYNC_PATH, payload)
    return payload


def rollback_last_sync(repo_root: pathlib.Path) -> dict[str, Any]:
    ref = _read_json(ROLLBACK_PATH)
    if not ref or not ref.get("previous_sha"):
        return {"ok": False, "status": "no_rollback_ref"}
    if str(pathlib.Path(str(ref.get("repo_root", ""))).resolve()) != str(
        repo_root.resolve()
    ):
        return {"ok": False, "status": "repo_root_mismatch"}
    prev_sha = str(ref["previous_sha"]).strip()
    res = _run_git(repo_root, ["reset", "--hard", prev_sha])
    return {
        "ok": res.returncode == 0,
        "status": "rolled_back" if res.returncode == 0 else "rollback_failed",
        "current_sha": _run_git(repo_root, ["rev-parse", "HEAD"]).stdout.strip(),
    }


def power_pack_status() -> dict[str, Any]:
    cfg = _read_json(POWER_PACK_JSON) or {
        "tools": ["rg", "fd", "jq", "duckdb", "yt-dlp", "node", "uv"]
    }
    tools = cfg.get("tools") or []
    report: dict[str, dict[str, Any]] = {}
    for tool in tools:
        name = tool["bin"] if isinstance(tool, dict) else str(tool)
        found = _resolve_tool_bin(name)
        report[name] = {"installed": bool(found), "path": found}
    return {
        "ok": True,
        "power_python_exists": POWER_PYTHON.is_file(),
        "tools": report,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=str(DEFAULT_REPO_ROOT))
    parser.add_argument("--workspace", default=r"C:\Antigravity")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-only", action="store_true")
    mode.add_argument("--auto", action="store_true")
    mode.add_argument("--rollback", action="store_true")
    mode.add_argument("--rebuild-index", action="store_true")
    mode.add_argument("--power-pack-status", action="store_true")
    args = parser.parse_args()

    repo = pathlib.Path(args.repo).expanduser().resolve()
    ws = pathlib.Path(args.workspace).expanduser().resolve()
    if args.power_pack_status:
        out = power_pack_status()
    elif args.rollback:
        out = rollback_last_sync(repo)
    elif args.rebuild_index:
        sys.path.insert(0, str(repo / "power_pack"))
        from skill_pilot_mcp import hybrid_index

        out = hybrid_index.rebuild_skill_index(workspace=ws)
    elif args.check_only:
        out = auto_sync(repo, check_only=True, workspace=ws)
    else:
        out = auto_sync(repo, check_only=False, workspace=ws)

    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
