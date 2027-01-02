"""Zero-token event pre-filter gate and schedule cadence auditor (stdlib-only).

Implements Lauren Tan's (@poteto / GrokBot) Principles 06 and 07:
- Gate recurring agent invocations with a deterministic Python fingerprint check.
  Wake the LLM only when watched files, git state, or command output actually changed.
- Audit scheduled tasks/crons and flag polling intervals shorter than 60 minutes.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import pathlib
import stat
import subprocess
import time
from typing import Any

DEFAULT_STATE_REL = ".skill-pilot/event_gates.json"
DEFAULT_SCHEDULES_REL = ".skill-pilot/schedules.json"
MAX_HEALTHY_POLL_MINUTES = 60
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400


def _is_link_or_reparse(path: pathlib.Path) -> bool:
    """Return True if path is a symlink or Windows reparse point/junction."""
    try:
        if path.is_symlink():
            return True
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode):
            return True
        attrs = getattr(st, "st_file_attributes", 0)
        return bool(attrs & _FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return False


def _matches_ignore(rel_posix: str, name: str, ignore_patterns: list[str]) -> bool:
    for pat in ignore_patterns:
        if fnmatch.fnmatch(rel_posix, pat) or fnmatch.fnmatch(name, pat):
            return True
    return False


def _snapshot_watch_paths(
    workspace: pathlib.Path,
    watch_paths: list[str],
    ignore_patterns: list[str],
) -> dict[str, list[int]]:
    """Collect sorted {rel_posix: [size, mtime_ns]} for all watched files."""
    files: dict[str, list[int]] = {}
    for raw_item in watch_paths:
        item = str(raw_item or "").strip()
        if not item:
            continue
        cand = pathlib.Path(item).expanduser()
        target = (cand if cand.is_absolute() else (workspace / cand)).resolve()
        try:
            target.relative_to(workspace)
        except ValueError:
            # Allow explicit absolute paths outside workspace only when they exist and aren't symlinks.
            if _is_link_or_reparse(target):
                continue
        if not target.exists():
            key = item.replace("\\", "/")
            files[f"__missing__:{key}"] = [-1, -1]
            continue
        if target.is_file():
            try:
                rel = target.relative_to(workspace).as_posix()
            except ValueError:
                rel = str(target).replace("\\", "/")
            if not _matches_ignore(rel, target.name, ignore_patterns):
                st = target.stat()
                files[rel] = [int(st.st_size), int(st.st_mtime_ns)]
            continue
        for root, dirnames, filenames in os.walk(target):
            root_path = pathlib.Path(root)
            dirnames[:] = sorted(
                d
                for d in dirnames
                if d not in (".git", "__pycache__", ".venv", "node_modules")
                and not _matches_ignore((root_path / d).as_posix(), d, ignore_patterns)
            )
            for fname in sorted(filenames):
                fpath = root_path / fname
                if _is_link_or_reparse(fpath):
                    continue
                try:
                    rel = fpath.relative_to(workspace).as_posix()
                except ValueError:
                    rel = str(fpath).replace("\\", "/")
                if _matches_ignore(rel, fname, ignore_patterns):
                    continue
                try:
                    st = fpath.stat()
                except OSError:
                    continue
                files[rel] = [int(st.st_size), int(st.st_mtime_ns)]
    return dict(sorted(files.items()))


def _snapshot_git_repo(repo_path: pathlib.Path) -> dict[str, str]:
    """Capture git HEAD SHA and porcelain status."""
    if not (repo_path / ".git").exists():
        return {"head": "not_a_git_repo", "status": ""}
    head = ""
    status = ""
    try:
        p_head = subprocess.run(
            ["git", "-C", str(repo_path), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            shell=False,
            check=False,
        )
        if p_head.returncode == 0:
            head = p_head.stdout.strip()
        p_stat = subprocess.run(
            ["git", "-C", str(repo_path), "status", "--porcelain"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            shell=False,
            check=False,
        )
        if p_stat.returncode == 0:
            status = p_stat.stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return {"head": "error", "status": str(exc)[:120]}
    return {"head": head, "status": status}


def _snapshot_command(cmd: list[str]) -> dict[str, Any]:
    """Execute a pre-filter check command and hash its exit code and stdout."""
    try:
        proc = subprocess.run(
            cmd,
            shell=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
        out_hash = hashlib.sha256(
            proc.stdout.encode("utf-8", errors="replace")
        ).hexdigest()
        return {"returncode": int(proc.returncode), "stdout_sha256": out_hash}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"returncode": -1, "error": str(exc)[:120]}


def _load_gate_state(path: pathlib.Path) -> dict[str, Any]:
    if not path.is_file() or _is_link_or_reparse(path):
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, ValueError):
        return {}


def _save_gate_state(path: pathlib.Path, state: dict[str, Any]) -> None:
    if path.exists() and _is_link_or_reparse(path):
        raise ValueError(f"Refusing symlink or reparse state file: {path}")
    parent = path.parent
    if parent.exists() and _is_link_or_reparse(parent):
        raise ValueError(f"Refusing symlink or reparse state directory: {parent}")
    parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(f"{path.suffix}.tmp")
    tmp_path.write_text(
        json.dumps(state, indent=2, ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )
    os.replace(tmp_path, path)


def _diff_snapshots(prev: dict[str, Any], curr: dict[str, Any]) -> list[str]:
    changes: list[str] = []
    prev_files = prev.get("files") or {}
    curr_files = curr.get("files") or {}
    if isinstance(prev_files, dict) and isinstance(curr_files, dict):
        for path in sorted(set(curr_files) - set(prev_files)):
            changes.append(f"added:{path}")
        for path in sorted(set(prev_files) - set(curr_files)):
            changes.append(f"removed:{path}")
        for path in sorted(set(curr_files) & set(prev_files)):
            if curr_files[path] != prev_files[path]:
                changes.append(f"modified:{path}")

    prev_git = prev.get("git")
    curr_git = curr.get("git")
    if prev_git != curr_git and isinstance(curr_git, dict):
        prev_head = prev_git.get("head") if isinstance(prev_git, dict) else ""
        if prev_head != curr_git.get("head"):
            changes.append(f"git_head:{curr_git.get('head', '')[:12]}")
        else:
            changes.append("git_status_changed")

    prev_cmd = prev.get("command")
    curr_cmd = curr.get("command")
    if prev_cmd != curr_cmd and curr_cmd is not None:
        changes.append("command_output_changed")
    return changes


def check_event_gate(
    *,
    gate_name: str,
    workspace: str = ".",
    watch_paths: list[str] | None = None,
    git_repo: str | None = None,
    check_command: list[str] | None = None,
    ignore_patterns: list[str] | None = None,
    state_file: str | None = None,
    update_state: bool = True,
) -> dict[str, Any]:
    """Check whether watched inputs changed since the last run before waking an LLM."""
    clean_name = str(gate_name or "").strip()
    if not clean_name:
        return {
            "ok": False,
            "error_code": "INVALID_GATE_NAME",
            "message": "gate_name must be a non-empty string.",
        }

    ws = pathlib.Path(workspace).expanduser().resolve()
    if state_file is None:
        st_path = ws / DEFAULT_STATE_REL
    else:
        cand = pathlib.Path(state_file).expanduser()
        st_path = (cand if cand.is_absolute() else (ws / cand)).resolve()

    if st_path.exists() and _is_link_or_reparse(st_path):
        return {
            "ok": False,
            "error_code": "UNSAFE_STATE_FILE",
            "message": f"Refusing symlink or reparse state file: {st_path}",
        }

    ignores = [str(p) for p in (ignore_patterns or []) if str(p).strip()]
    snapshot: dict[str, Any] = {}
    if watch_paths:
        snapshot["files"] = _snapshot_watch_paths(ws, list(watch_paths), ignores)
    if git_repo:
        gp = pathlib.Path(git_repo).expanduser()
        repo_path = (gp if gp.is_absolute() else (ws / gp)).resolve()
        snapshot["git"] = _snapshot_git_repo(repo_path)
    if check_command:
        snapshot["command"] = _snapshot_command([str(c) for c in check_command])

    canonical = json.dumps(snapshot, sort_keys=True, ensure_ascii=False)
    fingerprint = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    all_state = _load_gate_state(st_path)
    prev_entry = all_state.get(clean_name)
    prev_fp = prev_entry.get("fingerprint") if isinstance(prev_entry, dict) else None
    prev_snap = prev_entry.get("snapshot") if isinstance(prev_entry, dict) else None

    changes: list[str] = []
    if prev_fp is None:
        wake_agent = True
        reason = "initial_run"
        if isinstance(snapshot.get("files"), dict):
            changes = [f"initial:{p}" for p in sorted(snapshot["files"].keys())[:25]]
    elif prev_fp != fingerprint:
        wake_agent = True
        reason = "changes_detected"
        changes = _diff_snapshots(
            prev_snap if isinstance(prev_snap, dict) else {}, snapshot
        )
    else:
        wake_agent = False
        reason = "no_changes_detected"

    if update_state and wake_agent:
        all_state[clean_name] = {
            "fingerprint": fingerprint,
            "snapshot": snapshot,
            "updated_at": round(time.time(), 3),
        }
        _save_gate_state(st_path, all_state)

    return {
        "ok": True,
        "gate": clean_name,
        "wake_agent": wake_agent,
        "reason": reason,
        "fingerprint": fingerprint,
        "changed_count": len(changes),
        "changes": changes[:25],
    }


def audit_schedule_cadence(
    schedules: list[dict[str, Any]] | None = None,
    workspace: str = ".",
) -> dict[str, Any]:
    """Flag recurring schedules that poll more frequently than once per hour."""
    ws = pathlib.Path(workspace).expanduser().resolve()
    items: list[dict[str, Any]] = []
    if schedules is not None:
        items = [s for s in schedules if isinstance(s, dict)]
    else:
        sched_path = ws / DEFAULT_SCHEDULES_REL
        if sched_path.is_file() and not _is_link_or_reparse(sched_path):
            try:
                loaded = json.loads(sched_path.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    items = [s for s in loaded if isinstance(s, dict)]
            except (OSError, json.JSONDecodeError, ValueError):
                items = []

    violations: list[dict[str, Any]] = []
    for entry in items:
        name = str(entry.get("name") or "unnamed_schedule")
        raw_interval = entry.get("interval_minutes")
        if raw_interval is None:
            continue
        try:
            interval = float(raw_interval)
        except (TypeError, ValueError):
            continue
        if interval <= 0:
            violations.append(
                {
                    "code": "INVALID_SCHEDULE_INTERVAL",
                    "name": name,
                    "interval_minutes": interval,
                    "daily_runs": None,
                    "recommendation": "Set interval_minutes >= 60 or switch to event-driven trigger.",
                }
            )
            continue
        if interval < MAX_HEALTHY_POLL_MINUTES:
            violations.append(
                {
                    "code": "POLLING_TOO_FREQUENT",
                    "name": name,
                    "interval_minutes": interval,
                    "daily_runs": round(1440.0 / interval, 1),
                    "event_capable": bool(entry.get("event_capable", False)),
                    "recommendation": "Convert to event-gate pre-filter or increase interval to >= 60 minutes.",
                }
            )

    return {
        "ok": len(violations) == 0,
        "checked_count": len(items),
        "violation_count": len(violations),
        "max_healthy_poll_minutes": MAX_HEALTHY_POLL_MINUTES,
        "violations": violations,
    }
