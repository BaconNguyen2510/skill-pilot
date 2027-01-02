"""One-time chat-history baseline ingestor with secret/PII redaction (stdlib-only).

Extracts only structured summary tuples (task_signature, domain, deliverable_type,
skill_id, had_rework, had_error) and seeds skill_memory_cache with low weight (0.25)
and source='history_seed'. Historical data NEVER triggers suspect flags.
"""

from __future__ import annotations

import contextlib
import json
import pathlib
import re
import sqlite3
import time
from typing import Any

import friction_tracker

SEED_MARKER_CODE = "HISTORY_BASELINE_SEEDED_V6"

_REDACT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk-[A-Za-z0-9]{16,}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgho_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._-]{16,}\b", re.IGNORECASE),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{16,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    re.compile(
        r"\b(?:API_KEY|SECRET|TOKEN|PASSWORD)\s*=\s*[^\s\"']{4,}",
        re.IGNORECASE,
    ),
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    re.compile(r"(?<!\d)(?:\+84|0)(?:\d[\s.-]?){8,10}\d(?!\d)"),
)

_SKILL_READ_RE = re.compile(r"([A-Za-z0-9_-]+)[\\/]+SKILL\.md", re.IGNORECASE)
_REWORK_CUE_RE = re.compile(
    r"\b(?:lam lai|làm lại|sai yeu cau|sai yêu cầu|khong dung y|không đúng ý|chua dung|chưa đúng|redo|wrong approach)\b",
    re.IGNORECASE,
)


def redact_sensitive_text(text: str) -> tuple[str, int]:
    """Scrub API keys, tokens, JWTs, .env secrets, emails, and phone numbers."""
    total = 0
    cleaned = str(text or "")
    for pat in _REDACT_PATTERNS:
        cleaned, count = pat.subn("[REDACTED]", cleaned)
        total += count
    return cleaned, total


def _already_seeded(db_path: pathlib.Path) -> bool:
    if not db_path.is_file():
        return False
    try:
        with contextlib.closing(sqlite3.connect(str(db_path), timeout=5.0)) as conn:
            row = conn.execute(
                "SELECT 1 FROM machine_events WHERE code = ? LIMIT 1",
                (SEED_MARKER_CODE,),
            ).fetchone()
            return row is not None
    except sqlite3.Error:
        return False


def _infer_task_signature(text: str) -> tuple[str, str]:
    low = text.lower()
    if any(k in low for k in ("latrobe_bong", "acc1001", "bus1003", "fin1002")):
        domain = "latrobe_bong"
    elif any(k in low for k in ("latrobe", "fin2003", "mkt2001", "mkt3imk")):
        domain = "latrobe_hoang_anh"
    elif any(k in low for k in ("personal_finance", "safe to spend", "spaylater")):
        domain = "personal_finance"
    elif any(k in low for k in ("khaiminh", "mkt-os", "seeding", "imc")):
        domain = "marketing_client"
    elif any(k in low for k in ("rp-diet", "rp-training", "cbt", "burnout")):
        domain = "health_mindset"
    else:
        domain = "vibe_coding"

    if any(k in low for k in ("assignment", "essay", "rubric", "apa 7")):
        deliv = "academic_prose"
    elif any(k in low for k in ("xlsx", "excel", "gsheet", "cashflow", "dong tien")):
        deliv = "spreadsheet_finance"
    elif any(k in low for k in ("pptx", "slide", "deck")):
        deliv = "presentation_slides"
    elif any(k in low for k in ("tailwind", "css", "landing page", "giao dien")):
        deliv = "frontend_ui"
    elif any(k in low for k in ("tiktok", "facebook", "seeding", "press release")):
        deliv = "marketing_content"
    else:
        deliv = "code_or_tech"
    return domain, deliv


def seed_baseline_from_history(
    db_path: pathlib.Path,
    *,
    brain_dir: pathlib.Path | None = None,
    fallback_paths: list[pathlib.Path] | None = None,
    max_sessions: int = 20,
    force: bool = False,
) -> dict[str, Any]:
    """One-time history baseline seeding into skill_memory_cache (never triggers suspect)."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(str(db_path), timeout=5.0)) as conn:
        friction_tracker._ensure_tables(conn)

    if not force and _already_seeded(db_path):
        return {
            "ok": True,
            "already_seeded": True,
            "sessions_scanned": 0,
            "seeded_events": 0,
        }

    bdir = (
        brain_dir
        if brain_dir is not None
        else (pathlib.Path.home() / ".gemini" / "antigravity" / "brain")
    )
    candidates: list[pathlib.Path] = []
    if bdir.is_dir():
        found = sorted(
            bdir.glob("*/.system_generated/logs/transcript.jsonl"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        candidates.extend(found[: max(1, int(max_sessions))])
    for fp in fallback_paths or []:
        if fp.is_file() and fp not in candidates:
            candidates.append(fp)

    sessions_scanned = 0
    seeded_events = 0
    total_redacted = 0

    for src_path in candidates:
        sessions_scanned += 1
        try:
            raw_text = src_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        cleaned_text, red_count = redact_sensitive_text(raw_text)
        total_redacted += red_count

        # Parse structured metadata only; never persist raw transcript prose.
        skills_seen: list[str] = []
        seen_set: set[str] = set()
        for match in _SKILL_READ_RE.findall(cleaned_text):
            sid = match.strip().lower()
            if sid and sid not in seen_set and sid != "skill-pilot":
                seen_set.add(sid)
                skills_seen.append(sid)

        if not skills_seen:
            continue
        domain, deliv = _infer_task_signature(cleaned_text[:8000])
        task_sig = f"{domain}:{deliv}"
        had_rework = bool(_REWORK_CUE_RE.search(cleaned_text))
        had_error = '"error"' in cleaned_text and "exit code 1" in cleaned_text.lower()
        session_tag = f"seed:{src_path.stem[:16]}"

        for sid in skills_seen[:4]:
            sig = (
                "rework"
                if had_rework
                else ("minor_edit" if had_error else "clean_pass")
            )
            friction_tracker.record_friction_signal(
                db_path,
                session_id=session_tag,
                task_signature=task_sig,
                skill_id=sid,
                signal=sig,
                mode="KEEP",
                source="history_seed",
                weight=0.25,
                note=f"domain={domain} deliv={deliv} rework={int(had_rework)} err={int(had_error)}",
            )
            seeded_events += 1

    with contextlib.closing(sqlite3.connect(str(db_path), timeout=5.0)) as conn:
        friction_tracker._ensure_tables(conn)
        conn.execute(
            "INSERT INTO machine_events (created_at, code, detail) VALUES (?, ?, ?)",
            (
                time.time(),
                SEED_MARKER_CODE,
                json.dumps(
                    {
                        "sessions_scanned": sessions_scanned,
                        "seeded_events": seeded_events,
                        "redacted_count": total_redacted,
                    }
                ),
            ),
        )
        conn.commit()

    return {
        "ok": True,
        "already_seeded": False,
        "sessions_scanned": sessions_scanned,
        "seeded_events": seeded_events,
        "redacted_count": total_redacted,
    }
