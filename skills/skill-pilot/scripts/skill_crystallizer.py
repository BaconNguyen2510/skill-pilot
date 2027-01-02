"""Session-to-Skill crystallizer with mandatory guardrails and 1-line script generation (stdlib-only).

Implements Lauren Tan's (@poteto / GrokBot / pstack) workflow crystallization rules:
- Turn one verified run into a versioned ``SKILL.md`` stored in the repo.
- Enforce explicit ``Forbidden`` and ``Evidence`` sections on every generated skill.
- Scrub common credential patterns before writing to disk.
- Optionally emit ``scripts/run_task.py`` returning a single-line execution receipt.
"""

from __future__ import annotations

import contextlib
import json
import os
import pathlib
import re
import sqlite3
import stat
from typing import Any

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,48}$")
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk-[A-Za-z0-9]{16,}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgho_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._-]{16,}\b", re.IGNORECASE),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{16,}\b"),
)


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


def _scrub_secrets(text: str) -> tuple[str, int]:
    """Replace common secret token patterns with [REDACTED_SECRET]."""
    total = 0
    cleaned = text
    for pattern in _SECRET_PATTERNS:
        cleaned, count = pattern.subn("[REDACTED_SECRET]", cleaned)
        total += count
    return cleaned, total


def _clean_text_list(items: list[str] | None) -> tuple[list[str], int]:
    """Strip, drop empties, deduplicate preserving order, and scrub secrets."""
    out: list[str] = []
    seen: set[str] = set()
    redacted = 0
    for raw in items or []:
        text = str(raw).strip()
        if not text:
            continue
        text, count = _scrub_secrets(text)
        redacted += count
        # Avoid em-dashes in generated skill prose.
        text = text.replace("\u2014", ", ").replace("--", "-")
        if text not in seen:
            seen.add(text)
            out.append(text)
    return out, redacted


def _sanitize_prose(text: str) -> tuple[str, int]:
    """Scrub secrets and replace em-dashes in a single prose field."""
    cleaned, count = _scrub_secrets(str(text or "").strip())
    cleaned = cleaned.replace("\u2014", ", ").replace("--", "-")
    return cleaned, count


def _yaml_quote(value: str) -> str:
    """Render a safe single-line YAML double-quoted scalar."""
    single_line = " ".join(value.splitlines()).strip()
    escaped = single_line.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _load_ledger_backfill(
    workspace: pathlib.Path, session_id: str
) -> dict[str, list[str]]:
    """Read session_ledger rows from context_vault.db if present."""
    result: dict[str, list[str]] = {
        "goal": [],
        "steps": [],
        "evidence": [],
    }
    db_path = workspace / ".skill-pilot" / "context_vault.db"
    if not db_path.is_file() or _is_link_or_reparse(db_path):
        return result
    try:
        with contextlib.closing(sqlite3.connect(str(db_path), timeout=5.0)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT kind, summary
                FROM session_ledger
                WHERE session_id = ?
                ORDER BY seq ASC
                """,
                (session_id,),
            ).fetchall()
    except sqlite3.Error:
        return result

    for row in rows:
        kind = str(row["kind"] or "").strip()
        summary = str(row["summary"] or "").strip()
        if not summary:
            continue
        if kind == "goal":
            result["goal"].append(summary)
        elif kind in ("decision", "ruling", "task_done"):
            result["steps"].append(summary)
        elif kind == "changed_file":
            result["evidence"].append(f"Verified file on disk: {summary}")
    return result


def _render_run_task_script(commands: list[list[str]], skill_name: str) -> str:
    """Render a standalone stdlib Python runner that emits one receipt line."""
    encoded_cmds = json.dumps(commands, indent=4, ensure_ascii=False)
    safe_title = skill_name.replace('"', "")
    return f'''"""Deterministic runner for skill {safe_title} (stdlib-only, 1-line receipt)."""

from __future__ import annotations

import subprocess
import sys
import time

COMMANDS: list[list[str]] = {encoded_cmds}


def main() -> int:
    t0 = time.monotonic()
    for idx, cmd in enumerate(COMMANDS, start=1):
        try:
            proc = subprocess.run(
                cmd,
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        except OSError as exc:
            ms = int((time.monotonic() - t0) * 1000)
            print(f"status=fail failed_step={{idx}} exit=127 errors=1 duration_ms={{ms}} err={{exc}}")
            return 127
        if proc.returncode != 0:
            ms = int((time.monotonic() - t0) * 1000)
            print(f"status=fail failed_step={{idx}} exit={{proc.returncode}} errors=1 duration_ms={{ms}}")
            return proc.returncode
    ms = int((time.monotonic() - t0) * 1000)
    print(f"status=ok steps={{len(COMMANDS)}} errors=0 duration_ms={{ms}}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _normalize_commands(
    script_commands: list[list[str]] | None,
) -> tuple[list[list[str]], int]:
    """Validate command lists and scrub secrets from arguments."""
    cleaned_cmds: list[list[str]] = []
    redacted = 0
    for cmd in script_commands or []:
        if not isinstance(cmd, (list, tuple)):
            continue
        parts: list[str] = []
        for token in cmd:
            tok_str = str(token)
            tok_clean, count = _scrub_secrets(tok_str)
            redacted += count
            if tok_clean:
                parts.append(tok_clean)
        if parts:
            cleaned_cmds.append(parts)
    return cleaned_cmds, redacted


def crystallize_skill(
    *,
    name: str,
    workspace: str = ".",
    description: str = "",
    when_to_use: str = "",
    steps: list[str] | None = None,
    forbidden: list[str] | None = None,
    evidence: list[str] | None = None,
    script_commands: list[list[str]] | None = None,
    session_id: str | None = None,
    output_dir: str | None = None,
    disable_model_invocation: bool = False,
    version: str = "1.0.0",
    overwrite: bool = False,
) -> dict[str, Any]:
    """Crystallize a verified workflow into a versioned SKILL.md and optional runner script."""
    clean_name = str(name or "").strip()
    if not _SLUG_RE.match(clean_name):
        return {
            "ok": False,
            "error_code": "INVALID_SKILL_NAME",
            "message": f"Skill name {clean_name!r} must match ^[a-z0-9][a-z0-9-]{{1,48}}$.",
        }

    ws = pathlib.Path(workspace).expanduser().resolve()
    if output_dir is None:
        base_dir = ws / ".agents" / "skills"
    else:
        cand = pathlib.Path(output_dir).expanduser()
        base_dir = cand if cand.is_absolute() else (ws / cand)

    if base_dir.exists() and _is_link_or_reparse(base_dir):
        return {
            "ok": False,
            "error_code": "UNSAFE_OUTPUT_DIR",
            "message": f"Refusing symlink or reparse output_dir: {base_dir}",
        }

    resolved_base = base_dir.resolve()
    target_dir = (resolved_base / clean_name).resolve()
    try:
        target_dir.relative_to(resolved_base)
    except ValueError:
        return {
            "ok": False,
            "error_code": "PATH_TRAVERSAL_BLOCKED",
            "message": f"Target skill path escapes output_dir: {target_dir}",
        }

    if target_dir.exists() and _is_link_or_reparse(target_dir):
        return {
            "ok": False,
            "error_code": "UNSAFE_TARGET_DIR",
            "message": f"Refusing symlink or reparse target directory: {target_dir}",
        }

    skill_md = target_dir / "SKILL.md"
    if skill_md.exists() and not overwrite:
        return {
            "ok": False,
            "error_code": "SKILL_ALREADY_EXISTS",
            "message": f"Skill already exists at {skill_md}. Pass overwrite=True to replace.",
        }

    secrets_redacted = 0
    ledger_data = (
        _load_ledger_backfill(ws, session_id.strip())
        if isinstance(session_id, str) and session_id.strip()
        else {"goal": [], "steps": [], "evidence": []}
    )

    clean_steps, c_steps = _clean_text_list(steps if steps else ledger_data["steps"])
    secrets_redacted += c_steps
    clean_forbidden, c_forb = _clean_text_list(forbidden)
    secrets_redacted += c_forb
    clean_evidence, c_ev = _clean_text_list(
        evidence if evidence else ledger_data["evidence"]
    )
    secrets_redacted += c_ev

    if not clean_forbidden or not clean_evidence:
        return {
            "ok": False,
            "error_code": "MISSING_REQUIRED_GUARDRAILS",
            "message": "Both 'forbidden' and 'evidence' must contain at least one non-empty entry.",
        }

    raw_when = str(when_to_use or "").strip()
    if not raw_when and ledger_data["goal"]:
        raw_when = ledger_data["goal"][0]
    clean_when, c_when = _sanitize_prose(
        raw_when or f"Activate when running the {clean_name} workflow."
    )
    secrets_redacted += c_when

    raw_desc = str(description or "").strip() or clean_when
    clean_desc, c_desc = _sanitize_prose(raw_desc)
    secrets_redacted += c_desc

    clean_ver, c_ver = _sanitize_prose(str(version or "1.0.0").strip() or "1.0.0")
    secrets_redacted += c_ver

    norm_cmds, c_cmds = _normalize_commands(script_commands)
    secrets_redacted += c_cmds

    frontmatter_lines = [
        "---",
        f"name: {clean_name}",
        f"description: {_yaml_quote(clean_desc)}",
        f"version: {_yaml_quote(clean_ver)}",
    ]
    if disable_model_invocation:
        frontmatter_lines.append("disable-model-invocation: true")
    frontmatter_lines.append("---")

    body_lines: list[str] = [
        "",
        f"# {clean_name}",
        "",
        "## When to use",
        clean_when,
        "",
        "## Steps",
    ]
    if norm_cmds:
        body_lines.append(
            "1. Run `scripts/run_task.py` first and read its single-line receipt before calling extra tools."
        )
        for idx, step in enumerate(clean_steps, start=2):
            body_lines.append(f"{idx}. {step}")
    elif clean_steps:
        for idx, step in enumerate(clean_steps, start=1):
            body_lines.append(f"{idx}. {step}")
    else:
        body_lines.append("1. Follow the verified workflow captured for this skill.")

    body_lines.extend(["", "## Forbidden (Không)"])
    for item in clean_forbidden:
        body_lines.append(f"- {item}")

    body_lines.extend(["", "## Evidence (Bằng chứng)"])
    for item in clean_evidence:
        body_lines.append(f"- {item}")
    body_lines.append("")

    target_dir.mkdir(parents=True, exist_ok=True)
    skill_md.write_text(
        "\n".join(frontmatter_lines + body_lines),
        encoding="utf-8",
    )

    script_path: pathlib.Path | None = None
    if norm_cmds:
        scripts_dir = target_dir / "scripts"
        scripts_dir.mkdir(parents=True, exist_ok=True)
        script_path = scripts_dir / "run_task.py"
        script_path.write_text(
            _render_run_task_script(norm_cmds, clean_name),
            encoding="utf-8",
        )

    return {
        "ok": True,
        "skill_name": clean_name,
        "skill_dir": str(target_dir),
        "skill_md_path": str(skill_md),
        "script_path": str(script_path) if script_path is not None else None,
        "version": clean_ver,
        "disable_model_invocation": bool(disable_model_invocation),
        "secrets_redacted": secrets_redacted,
    }
