"""SQLite Skill Memory Cache and Friction Tracker (stdlib-only, machine-facing).

Tracks lightweight friction signals per (task_signature, skill_id) inside context_vault.db:
- +1 minor_edit
- +2 rework (increments consecutive_reworks)
- +3 verify_fail_after_read (ONLY when full SKILL.md was already read in session)
- -1 clean_pass (resets consecutive_reworks = 0)
-  0 new_requirement / swap / extend (strict exemption: never adds friction)

Marks status='suspect' ONLY from live signals when consecutive_reworks >= 2 OR
30-day live_friction_score >= 5.0. Historical baseline seeds never mark suspect.
"""

from __future__ import annotations

import contextlib
import pathlib
import re
import sqlite3
import time
from typing import Any

THIRTY_DAYS_SEC = 30.0 * 86400.0

SIGNAL_DELTAS: dict[str, int] = {
    "minor_edit": 1,
    "rework": 2,
    "verify_fail_after_read": 3,
    "clean_pass": -1,
    "new_requirement": 0,
    "swap": 0,
    "extend": 0,
}

_EXEMPT_SIGNALS = {"new_requirement", "swap", "extend"}
_SECRET_RE = re.compile(
    r"(?:\bsk-[A-Za-z0-9]{16,}\b|\bghp_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b|"
    r"\bAIza[0-9A-Za-z_-]{20,}\b|\bBearer\s+[A-Za-z0-9._-]{16,}\b|\bxox[baprs]-[A-Za-z0-9-]{16,}\b)",
    re.IGNORECASE,
)


def _scrub(text: str) -> str:
    return _SECRET_RE.sub("[REDACTED]", str(text or ""))[:240]


def _ensure_tables(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS skill_memory_cache (
            task_signature TEXT NOT NULL,
            skill_id TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'primary',
            version TEXT NOT NULL DEFAULT '1.0.0',
            sha256 TEXT NOT NULL DEFAULT '',
            rolling_score REAL NOT NULL DEFAULT 0.0,
            uses_count INTEGER NOT NULL DEFAULT 0,
            consecutive_reworks INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'healthy',
            cooldown_until REAL NOT NULL DEFAULT 0.0,
            last_used_at REAL NOT NULL DEFAULT 0.0,
            PRIMARY KEY (task_signature, skill_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS friction_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at REAL NOT NULL,
            session_id TEXT NOT NULL,
            task_signature TEXT NOT NULL,
            skill_id TEXT NOT NULL,
            signal TEXT NOT NULL,
            delta INTEGER NOT NULL,
            weight REAL NOT NULL DEFAULT 1.0,
            source TEXT NOT NULL DEFAULT 'live',
            note TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS session_skill_reads (
            session_id TEXT NOT NULL,
            skill_id TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            read_at REAL NOT NULL,
            PRIMARY KEY (session_id, skill_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS machine_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at REAL NOT NULL,
            code TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT ''
        )
        """
    )


def _skill_was_read(conn: sqlite3.Connection, session_id: str, skill_id: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM session_skill_reads WHERE session_id = ? AND skill_id = ?",
        (session_id, skill_id),
    ).fetchone()
    return row is not None


def record_friction_signal(
    db_path: pathlib.Path,
    *,
    session_id: str,
    task_signature: str,
    skill_id: str,
    signal: str,
    mode: str = "KEEP",
    role: str = "primary",
    version: str = "1.0.0",
    sha256: str = "",
    source: str = "live",
    weight: float = 1.0,
    note: str = "",
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Record one friction signal and update skill_memory_cache atomically."""
    if signal not in SIGNAL_DELTAS:
        return {
            "ok": False,
            "error_code": "UNKNOWN_FRICTION_SIGNAL",
            "signal": signal,
        }

    ts = time.time() if now_ts is None else float(now_ts)
    norm_mode = str(mode or "KEEP").upper()
    norm_source = "history_seed" if source == "history_seed" else "live"
    eff_weight = float(weight)

    # SWAP / EXTEND / new_requirement must NEVER add friction points.
    if signal in _EXEMPT_SIGNALS or (
        norm_mode in ("SWAP", "EXTEND") and signal in ("minor_edit", "rework")
    ):
        return {
            "ok": True,
            "applied_delta": 0,
            "exempt_reason": norm_mode.lower()
            if norm_mode in ("SWAP", "EXTEND")
            else signal,
            "task_signature": task_signature,
            "skill_id": skill_id,
        }

    db_path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(str(db_path), timeout=5.0)) as conn:
        conn.row_factory = sqlite3.Row
        _ensure_tables(conn)

        delta = SIGNAL_DELTAS[signal]
        # Only charge +3 verify failure if the agent had already read the full SKILL.md.
        if (
            signal == "verify_fail_after_read"
            and norm_source == "live"
            and not _skill_was_read(conn, session_id, skill_id)
        ):
            conn.execute(
                "INSERT INTO machine_events (created_at, code, detail) VALUES (?, ?, ?)",
                (
                    ts,
                    "VERIFY_FAIL_BEFORE_FULL_READ",
                    f"session={session_id} task={task_signature} skill={skill_id}",
                ),
            )
            conn.commit()
            return {
                "ok": True,
                "applied_delta": 0,
                "exempt_reason": "unread_skill",
                "task_signature": task_signature,
                "skill_id": skill_id,
            }

        conn.execute(
            """
            INSERT INTO friction_events
                (created_at, session_id, task_signature, skill_id, signal, delta, weight, source, note)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ts,
                session_id,
                task_signature,
                skill_id,
                signal,
                delta,
                eff_weight,
                norm_source,
                _scrub(note),
            ),
        )

        cutoff = ts - THIRTY_DAYS_SEC
        live_row = conn.execute(
            """
            SELECT COALESCE(SUM(delta * weight), 0.0) AS s
            FROM friction_events
            WHERE task_signature = ? AND skill_id = ? AND source = 'live' AND created_at >= ?
            """,
            (task_signature, skill_id, cutoff),
        ).fetchone()
        all_row = conn.execute(
            """
            SELECT COALESCE(SUM(delta * weight), 0.0) AS s
            FROM friction_events
            WHERE task_signature = ? AND skill_id = ? AND created_at >= ?
            """,
            (task_signature, skill_id, cutoff),
        ).fetchone()
        live_score = max(0.0, round(float(live_row["s"]), 3))
        rolling_score = max(0.0, round(float(all_row["s"]), 3))

        existing = conn.execute(
            "SELECT uses_count, consecutive_reworks, status, cooldown_until FROM skill_memory_cache WHERE task_signature = ? AND skill_id = ?",
            (task_signature, skill_id),
        ).fetchone()
        prev_uses = int(existing["uses_count"]) if existing else 0
        prev_reworks = int(existing["consecutive_reworks"]) if existing else 0
        prev_status = str(existing["status"]) if existing else "healthy"
        prev_cooldown = float(existing["cooldown_until"]) if existing else 0.0

        consec_reworks = prev_reworks
        if norm_source == "live":
            if signal == "rework":
                consec_reworks += 1
            elif signal == "clean_pass":
                consec_reworks = 0

        new_status = prev_status
        if prev_status != "quarantined" and norm_source == "live":
            if consec_reworks >= 2 or live_score >= 5.0:
                new_status = "suspect"
            elif signal == "clean_pass" and live_score < 5.0 and consec_reworks < 2:
                new_status = "healthy"

        conn.execute(
            """
            INSERT INTO skill_memory_cache
                (task_signature, skill_id, role, version, sha256, rolling_score, uses_count,
                 consecutive_reworks, status, cooldown_until, last_used_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(task_signature, skill_id) DO UPDATE SET
                role = excluded.role,
                version = excluded.version,
                sha256 = CASE WHEN excluded.sha256 != '' THEN excluded.sha256 ELSE skill_memory_cache.sha256 END,
                rolling_score = excluded.rolling_score,
                uses_count = excluded.uses_count,
                consecutive_reworks = excluded.consecutive_reworks,
                status = excluded.status,
                last_used_at = excluded.last_used_at
            """,
            (
                task_signature,
                skill_id,
                role,
                version,
                sha256,
                rolling_score,
                prev_uses + 1,
                consec_reworks,
                new_status,
                prev_cooldown,
                ts,
            ),
        )
        conn.commit()

    return {
        "ok": True,
        "task_signature": task_signature,
        "skill_id": skill_id,
        "signal": signal,
        "applied_delta": delta,
        "live_friction_score": live_score,
        "rolling_score": rolling_score,
        "consecutive_reworks": consec_reworks,
        "status": new_status,
        "source": norm_source,
    }


def quarantine_or_cooldown_skill(
    db_path: pathlib.Path,
    *,
    task_signature: str,
    skill_id: str,
    cooldown_days: float = 7.0,
    quarantine: bool = False,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Place a skill on cooldown or quarantine for a task_signature to stop ping-pong loops."""
    ts = time.time() if now_ts is None else float(now_ts)
    until = ts + max(0.0, float(cooldown_days)) * 86400.0
    status = "quarantined" if quarantine else "cooldown"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(str(db_path), timeout=5.0)) as conn:
        _ensure_tables(conn)
        conn.execute(
            """
            INSERT INTO skill_memory_cache
                (task_signature, skill_id, status, cooldown_until, last_used_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(task_signature, skill_id) DO UPDATE SET
                status = excluded.status,
                cooldown_until = excluded.cooldown_until,
                last_used_at = excluded.last_used_at
            """,
            (task_signature, skill_id, status, until, ts),
        )
        conn.commit()
    return {
        "ok": True,
        "task_signature": task_signature,
        "skill_id": skill_id,
        "status": status,
        "cooldown_until": until,
    }


def get_cached_skill_status(
    db_path: pathlib.Path, *, task_signature: str
) -> list[dict[str, Any]]:
    """Return cached skill rows for a task_signature ordered by health and score."""
    if not db_path.is_file():
        return []
    try:
        with contextlib.closing(sqlite3.connect(str(db_path), timeout=5.0)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT task_signature, skill_id, role, version, sha256, rolling_score,
                       uses_count, consecutive_reworks, status, cooldown_until, last_used_at
                FROM skill_memory_cache
                WHERE task_signature = ?
                ORDER BY
                    CASE status WHEN 'healthy' THEN 0 WHEN 'cooldown' THEN 1 WHEN 'suspect' THEN 2 ELSE 3 END,
                    rolling_score ASC,
                    uses_count DESC
                """,
                (task_signature,),
            ).fetchall()
            return [dict(r) for r in rows]
    except sqlite3.Error:
        return []


def _tokenize_simple(text: str) -> set[str]:
    return {
        tok
        for tok in re.findall(r"[a-z0-9]{2,}", str(text or "").lower())
        if len(tok) >= 2
    }


def propose_replacement_candidate(
    db_path: pathlib.Path,
    *,
    task_signature: str,
    suspect_skill_id: str,
    query_text: str,
    registry_dir: pathlib.Path,
    tried_in_this_task: list[str] | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Find best internal registry candidate excluding suspect, tried, and cooled-down skills."""
    import json

    ts = time.time() if now_ts is None else float(now_ts)
    blocked = {suspect_skill_id} | set(tried_in_this_task or [])
    if db_path.is_file():
        try:
            with contextlib.closing(sqlite3.connect(str(db_path), timeout=5.0)) as conn:
                rows = conn.execute(
                    "SELECT skill_id, status, cooldown_until FROM skill_memory_cache WHERE task_signature = ?",
                    (task_signature,),
                ).fetchall()
                for sid, status, cd_until in rows:
                    if status == "quarantined" or float(cd_until or 0.0) > ts:
                        blocked.add(str(sid))
        except sqlite3.Error:
            pass

    q_tokens = _tokenize_simple(query_text)
    best_id: str | None = None
    best_score = 0
    manifest_path = registry_dir / "registry_manifest.json"
    if manifest_path.is_file():
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            catalog = data.get("skills") if isinstance(data, dict) else {}
            if isinstance(catalog, dict):
                for sid, meta in catalog.items():
                    if sid in blocked or not isinstance(meta, dict):
                        continue
                    blob = f"{sid} {meta.get('name', '')} {meta.get('description', '')}"
                    overlap = len(q_tokens & _tokenize_simple(blob))
                    if overlap > best_score:
                        best_score = overlap
                        best_id = sid
        except (OSError, json.JSONDecodeError, ValueError):
            pass

    if best_id:
        boss_line = (
            f"Skill Alert: {suspect_skill_id} có dấu hiệu ma sát cao ở mảng {task_signature}, "
            f"đề xuất đổi sang {best_id} (kho nội bộ). Duyệt đổi không?"
        )
        scope = "internal_registry"
    else:
        boss_line = (
            f"Skill Alert: {suspect_skill_id} có dấu hiệu ma sát cao ở mảng {task_signature}, "
            "chưa có ứng viên nội bộ phù hợp. Cho phép tìm skill ngoài?"
        )
        scope = "external_needed"

    return {
        "suspect": True,
        "task_signature": task_signature,
        "suspect_skill": suspect_skill_id,
        "candidate": best_id,
        "search_scope": scope,
        "blocked": sorted(blocked),
        "boss_card_line": boss_line,
    }
