"""Command output compressor, tee-on-failure vault recall, and gain tracker.

Clean-room, MIT-compatible Python 3.12+ standard-library implementation inspired
by RTK's three reliability promises:
1. Never blocks: filter errors fall back to raw output with exit code preserved.
2. Never worse: emitted bytes never exceed raw bytes on passthrough.
3. Nothing hidden: compressed or failing raw outputs are indexed into the local
   SQLite context vault with a one-line recall command.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
from typing import Any

_ANSI_CSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_ANSI_OSC_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_ERROR_LINE_RE = re.compile(
    r"(?:error|exception|traceback|assertionerror|failed|fail:|warning:|panic:|fatal:)",
    re.IGNORECASE,
)
_PASS_TEST_LINE_RE = re.compile(
    r"(?:\.\.\.\s+ok\s*$|\bPASSED\b|^\s*[✓✔]\s+|^\s*ok\s+\S+\s+\d|\btest\s+\S+\s+\.\.\.\s+ok\s*$)",
    re.IGNORECASE,
)
_FAIL_TEST_HEADER_RE = re.compile(
    r"(?:^\s*(?:FAIL|ERROR|FAILED)\b|^\s*===+\s*$|^\s*---+\s*$|Traceback \(most recent call last\)|AssertionError)",
    re.IGNORECASE,
)
_TEST_SUMMARY_RE = re.compile(
    r"(?:^Ran\s+\d+\s+test|\b\d+\s+passed\b|\b\d+\s+failed\b|^OK\b|^FAILED\s*\(|^test result:)",
    re.IGNORECASE,
)
_GIT_HINT_RE = re.compile(r'^\s*\(use "git\s+(?:add|restore|rm|reset)\b')
_LINT_LINE_RE = re.compile(r"^([^\s:]+):\d+(?::\d+)?:\s*([A-Za-z]+\d+)?")


def _load_context_vault() -> Any:
    mod = sys.modules.get("_skill_pilot_context_vault")
    if mod is not None:
        return mod
    cv_path = pathlib.Path(__file__).resolve().with_name("context_vault.py")
    spec = importlib.util.spec_from_file_location("_skill_pilot_context_vault", cv_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load context_vault from {cv_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_skill_pilot_context_vault"] = mod
    spec.loader.exec_module(mod)
    return mod


def _utf8_len(text: str) -> int:
    return len(text.encode("utf-8"))


def normalize_output(text: str) -> str:
    """Strip ANSI escapes, resolve CR progress overwrites, and dedup repeated lines."""
    cleaned = _ANSI_OSC_RE.sub("", text)
    cleaned = _ANSI_CSI_RE.sub("", cleaned)
    cleaned = cleaned.replace("\r\n", "\n")

    raw_lines = cleaned.split("\n")
    cr_resolved = [line.split("\r")[-1] if "\r" in line else line for line in raw_lines]

    out: list[str] = []
    i = 0
    total = len(cr_resolved)
    while i < total:
        line = cr_resolved[i]
        if line != "":
            j = i + 1
            while j < total and cr_resolved[j] == line:
                j += 1
            run_len = j - i
            if run_len >= 3:
                out.append(f"{line} (x{run_len})")
                i = j
                continue
        out.append(line)
        i += 1
    return "\n".join(out)


def _unwrap_launcher(command: list[str]) -> list[str]:
    """Strip transparent wrapper launchers (uv run, uvx, npx, pnpm exec/dlx, bun x)."""
    idx = 0
    while idx < len(command):
        exe = pathlib.PurePath(command[idx]).name.lower().removesuffix(".exe")
        if exe == "uv" and idx + 1 < len(command) and command[idx + 1].lower() == "run":
            idx += 2
            while idx < len(command) and command[idx].startswith("-"):
                idx += 1
            continue
        if exe in {"uvx", "npx"}:
            idx += 1
            while idx < len(command) and command[idx].startswith("-"):
                idx += 1
            continue
        if (
            exe == "pnpm"
            and idx + 1 < len(command)
            and command[idx + 1].lower() in {"exec", "dlx"}
        ):
            idx += 2
            while idx < len(command) and command[idx].startswith("-"):
                idx += 1
            continue
        if exe == "bun" and idx + 1 < len(command) and command[idx + 1].lower() == "x":
            idx += 2
            continue
        break
    return command[idx:] if idx < len(command) else command


def _resolve_windows_command(command: list[str]) -> list[str] | str:
    """Resolve executable via shutil.which and wrap Windows .cmd/.bat/.ps1 shims safely."""
    if not command:
        return command
    head = command[0]
    resolved = shutil.which(head)
    if resolved is None:
        cand = pathlib.Path(head)
        if cand.is_file():
            resolved = str(cand.resolve())
        else:
            return command
    if os.name != "nt":
        return [resolved, *command[1:]]
    low = resolved.lower()
    if low.endswith(".ps1"):
        sibling_cmd = pathlib.Path(resolved).with_suffix(".cmd")
        if sibling_cmd.is_file():
            return ["cmd.exe", "/c", str(sibling_cmd), *command[1:]]
        return [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            resolved,
            *command[1:],
        ]
    if low.endswith((".cmd", ".bat")):
        # Use cmd.exe /d /s /c with an exact quoted command line so spaces, &, and ()
        # inside the shim path or arguments survive cmd.exe's quote-stripping rules.
        cmdline = subprocess.list2cmdline([resolved, *command[1:]])
        return f'"{os.environ.get("COMSPEC", "cmd.exe")}" /d /s /c "{cmdline}"'
    return [resolved, *command[1:]]


def detect_filter_kind(command: list[str]) -> str:
    """Classify a command argv (unwrapping uv run / npx / etc.) into a filter kind."""
    effective = _unwrap_launcher(command)
    if not effective:
        return "generic"
    exe = pathlib.PurePath(effective[0]).name.lower()
    exe = exe.removesuffix(".exe").removesuffix(".cmd").removesuffix(".ps1")
    args_low = [a.lower() for a in effective[1:5]]

    if exe == "git":
        return "git"
    if exe in {"pytest", "vitest", "jest"}:
        return "test"
    if (
        exe in {"python", "python3", "py"}
        and len(args_low) >= 2
        and args_low[0] == "-m"
        and args_low[1] in {"unittest", "pytest"}
    ):
        return "test"
    if (
        exe in {"cargo", "go", "npm", "pnpm", "bun"}
        and args_low
        and (
            args_low[0] == "test"
            or (args_low[0] == "run" and len(args_low) >= 2 and args_low[1] == "test")
        )
    ):
        return "test"
    if exe in {"ruff", "eslint", "mypy", "tsc", "flake8", "ty"}:
        return "lint"
    if exe == "cargo" and args_low and args_low[0] == "clippy":
        return "lint"
    return "generic"


def filter_test_output(text: str, exit_code: int) -> str:
    """Collapse passing test lines while preserving failures, tracebacks, and summary."""
    lines = text.split("\n")
    passed_count = 0
    kept: list[str] = []
    in_failure = False

    for line in lines:
        if _FAIL_TEST_HEADER_RE.search(line):
            in_failure = True
            kept.append(line)
            continue
        if _TEST_SUMMARY_RE.search(line):
            in_failure = False
            kept.append(line)
            continue
        if in_failure:
            kept.append(line)
            continue
        if _PASS_TEST_LINE_RE.search(line):
            passed_count += 1
            continue
        if exit_code == 0 and (
            line.strip() == "" or line.startswith(("collecting ", "collected "))
        ):
            continue
        kept.append(line)

    if passed_count > 0:
        header = f"[tests: {passed_count} passed collapsed]"
        return "\n".join([header, *kept]) if kept else header
    return "\n".join(kept)


def filter_git_output(text: str, command: list[str]) -> str:
    """Remove boilerplate git hints and compact large diffs while keeping hunk context."""
    lines = [line for line in text.split("\n") if not _GIT_HINT_RE.match(line)]
    is_diff = any(a == "diff" for a in command[1:3]) or any(
        line.startswith("diff --git ") for line in lines[:20]
    )
    if is_diff and len(lines) > 80:
        header_prefixes = ("diff --git ", "--- ", "+++ ", "@@ ")
        keep_idx: set[int] = set()
        kept_changed_idx: list[int] = []
        changed_kept = 0
        # Track hunk membership so context lines do not bleed across hunks.
        hunk_of: list[int] = []
        hunk_id = 0
        for idx, line in enumerate(lines):
            if line.startswith(header_prefixes):
                keep_idx.add(idx)
                if line.startswith(("diff --git ", "@@ ")):
                    hunk_id += 1
            elif line.startswith(("+", "-")) and changed_kept < 60:
                keep_idx.add(idx)
                kept_changed_idx.append(idx)
                changed_kept += 1
            hunk_of.append(hunk_id)

        # Preserve up to 2 unchanged context lines adjacent to each kept +/- line.
        body_count = len(kept_changed_idx)
        for idx in kept_changed_idx:
            cur_hunk = hunk_of[idx]
            for delta in (-2, -1, 1, 2):
                if body_count >= 100:
                    break
                nidx = idx + delta
                if (
                    0 <= nidx < len(lines)
                    and nidx not in keep_idx
                    and hunk_of[nidx] == cur_hunk
                    and lines[nidx].startswith(" ")
                ):
                    keep_idx.add(nidx)
                    body_count += 1

        out: list[str] = []
        omitted = 0
        prev_kept = -1
        for idx in sorted(keep_idx):
            if prev_kept >= 0 and idx > prev_kept + 1:
                gap = idx - prev_kept - 1
                omitted += gap
                if not lines[idx].startswith(("diff --git ", "@@ ")):
                    out.append("...")
            out.append(lines[idx])
            prev_kept = idx
        if prev_kept < len(lines) - 1:
            omitted += len(lines) - 1 - prev_kept
        if omitted:
            out.append(f"[git diff: {omitted} lines omitted]")
        return "\n".join(out)
    return "\n".join(lines)


def filter_lint_output(text: str) -> str:
    """Keep the first 40 unique diagnostics verbatim and summarize the rest."""
    lines = [line for line in text.split("\n") if line.strip()]
    seen: set[str] = set()
    kept: list[str] = []
    overflow_by_file: dict[str, int] = {}
    overflow_total = 0

    for line in lines:
        if line in seen:
            continue
        seen.add(line)
        if len(kept) < 40:
            kept.append(line)
            continue
        overflow_total += 1
        m = _LINT_LINE_RE.match(line)
        bucket = m.group(1) if m else "other"
        overflow_by_file[bucket] = overflow_by_file.get(bucket, 0) + 1

    if overflow_total > 0:
        top = sorted(overflow_by_file.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
        summary = ", ".join(f"{name}:{cnt}" for name, cnt in top)
        kept.append(f"[lint: +{overflow_total} more diagnostics ({summary})]")
    return "\n".join(kept)


def filter_generic_output(text: str, max_bytes: int) -> str:
    """Keep head, error-matching lines, and tail within max_bytes."""
    cap = max(128, int(max_bytes))
    if _utf8_len(text) <= cap:
        return text

    lines = text.split("\n")
    head_n = 20
    tail_n = 20
    total = len(lines)
    head_idx = set(range(min(head_n, total)))
    tail_idx = set(range(max(0, total - tail_n), total))
    err_idx = {idx for idx, line in enumerate(lines) if _ERROR_LINE_RE.search(line)}
    chosen = sorted(head_idx | err_idx | tail_idx)

    out_lines: list[str] = []
    used = 0
    prev = -1
    for idx in chosen:
        if prev >= 0 and idx > prev + 1:
            gap_line = f"... [{idx - prev - 1} lines omitted] ..."
            if used + _utf8_len(gap_line) + 1 <= cap:
                out_lines.append(gap_line)
                used += _utf8_len(gap_line) + 1
        line = lines[idx]
        lb = _utf8_len(line) + 1
        if used + lb > cap:
            remaining = cap - used - 24
            if remaining > 32:
                clipped = line.encode("utf-8")[:remaining].decode(
                    "utf-8", errors="ignore"
                )
                out_lines.append(clipped + " [truncated]")
            break
        out_lines.append(line)
        used += lb
        prev = idx

    return "\n".join(out_lines)


def apply_output_filter(
    raw_text: str,
    *,
    command: list[str],
    exit_code: int,
    filter_hint: str = "auto",
    max_emitted_bytes: int = 4096,
) -> tuple[str, str]:
    """Apply deterministic filter honoring never-blocks and never-worse promises."""
    if filter_hint == "bypass":
        return raw_text, "bypass"

    kind = detect_filter_kind(command) if filter_hint == "auto" else filter_hint
    try:
        normalized = normalize_output(raw_text)
        if kind == "test":
            filtered = filter_test_output(normalized, exit_code)
        elif kind == "git":
            filtered = filter_git_output(normalized, command)
        elif kind == "lint":
            filtered = filter_lint_output(normalized)
        else:
            filtered = filter_generic_output(normalized, max_emitted_bytes)

        if _utf8_len(filtered) > max_emitted_bytes:
            filtered = filter_generic_output(filtered, max_emitted_bytes)

        if _utf8_len(filtered) >= _utf8_len(raw_text):
            return raw_text, f"{kind}:passthrough"
        return filtered, kind
    except (TypeError, ValueError, re.error, UnicodeError):
        return raw_text, "fallback"


def run_filtered_command(
    command: list[str],
    *,
    cwd: pathlib.Path,
    db_path: pathlib.Path,
    filter_hint: str = "auto",
    max_emitted_bytes: int = 4096,
    timeout: float = 120.0,
) -> dict[str, Any]:
    """Execute command safely (shell=False), filter output, tee raw to vault, log gain."""
    if not command:
        return {
            "ok": False,
            "error_code": "EMPTY_COMMAND",
            "message": "Provide a command after `--`.",
        }

    exec_argv = _resolve_windows_command(command)
    if os.name == "nt":
        # exec_argv may be a pre-quoted string for cmd.exe /d /s /c shim execution.
        raw_cmd: list[str] | str = exec_argv
    else:
        raw_cmd = exec_argv
    try:
        proc = subprocess.run(
            raw_cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=False,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "error_code": "COMMAND_TIMEOUT",
            "exit_code": 124,
            "message": f"Command timed out after {timeout}s: {' '.join(command)[:120]}",
        }
    except FileNotFoundError as exc:
        return {
            "ok": False,
            "error_code": "COMMAND_NOT_FOUND",
            "exit_code": 127,
            "message": str(exc),
        }
    except OSError as exc:
        return {
            "ok": False,
            "error_code": "COMMAND_LAUNCH_ERROR",
            "exit_code": 126,
            "message": str(exc),
        }
    stdout = proc.stdout or ""
    stderr = proc.stderr or ""
    if stdout and stderr:
        raw_text = f"{stdout.rstrip()}\n[stderr]\n{stderr}"
    else:
        raw_text = stdout or stderr

    exit_code = int(proc.returncode)
    filtered, filter_used = apply_output_filter(
        raw_text,
        command=command,
        exit_code=exit_code,
        filter_hint=filter_hint,
        max_emitted_bytes=max_emitted_bytes,
    )

    raw_bytes = _utf8_len(raw_text)
    filtered_bytes = _utf8_len(filtered)
    compressed = filtered_bytes < raw_bytes
    should_store = bool(raw_text) and (exit_code != 0 or compressed)

    cv = _load_context_vault()
    raw_source_id: str | None = None
    output_text = filtered

    if should_store:
        digest = hashlib.sha256(
            f"{time.time_ns()}:{command}".encode("utf-8", errors="replace")
        ).hexdigest()[:10]
        raw_source_id = f"cmd-{digest}"
        cmd_label = " ".join(command)[:120]
        cv.index_content(
            db_path,
            source_id=raw_source_id,
            text=raw_text,
            label=cmd_label,
            kind="text",
        )
        pct_preview = (
            round(((raw_bytes - filtered_bytes) / raw_bytes) * 100.0, 1)
            if raw_bytes > 0
            else 0.0
        )
        footer = (
            f"\n[skill-pilot: compressed {raw_bytes}B -> {filtered_bytes}B "
            f"({pct_preview}%); full output stored as {raw_source_id} -> "
            f"skill_scout.py vault read --id {raw_source_id}]"
        )
        candidate = filtered + footer
        if exit_code != 0 or _utf8_len(candidate) < raw_bytes:
            output_text = candidate
        elif compressed:
            short_footer = f"\n[full output: {raw_source_id}]"
            if _utf8_len(filtered + short_footer) < raw_bytes:
                output_text = filtered + short_footer

    emitted_bytes = _utf8_len(output_text)
    if exit_code == 0 and filter_hint != "bypass" and emitted_bytes > raw_bytes:
        output_text = raw_text
        emitted_bytes = raw_bytes
        filter_used = (
            filter_used
            if filter_used.endswith(":passthrough")
            else f"{filter_used}:passthrough"
        )

    saved_bytes = max(0, raw_bytes - emitted_bytes)
    savings_pct = round((saved_bytes / raw_bytes) * 100.0, 2) if raw_bytes > 0 else 0.0

    with contextlib.closing(cv.open_vault(db_path)[0]) as conn:
        conn.execute(
            """
            INSERT INTO command_gain
                (created_at, command, filter_used, exit_code, raw_bytes,
                 emitted_bytes, saved_bytes, savings_pct, raw_source_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                time.time(),
                " ".join(command)[:240],
                filter_used,
                exit_code,
                raw_bytes,
                emitted_bytes,
                saved_bytes,
                savings_pct,
                raw_source_id,
            ),
        )
        conn.commit()

    return {
        "ok": True,
        "exit_code": exit_code,
        "filter_used": filter_used,
        "raw_bytes": raw_bytes,
        "emitted_bytes": emitted_bytes,
        "saved_bytes": saved_bytes,
        "savings_pct": savings_pct,
        "estimated_tokens_saved": saved_bytes // 4,
        "raw_source_id": raw_source_id,
        "output": output_text,
    }


def summarize_gain(db_path: pathlib.Path, *, limit: int = 20) -> dict[str, Any]:
    """Summarize local command-output byte savings stored in the vault DB."""
    cv = _load_context_vault()
    lim = max(1, min(200, int(limit)))
    with contextlib.closing(cv.open_vault(db_path)[0]) as conn:
        totals = conn.execute(
            """
            SELECT COUNT(*) AS commands,
                   COALESCE(SUM(raw_bytes), 0) AS raw_bytes,
                   COALESCE(SUM(emitted_bytes), 0) AS emitted_bytes,
                   COALESCE(SUM(saved_bytes), 0) AS saved_bytes
            FROM command_gain
            """
        ).fetchone()
        by_filter_rows = conn.execute(
            """
            SELECT filter_used,
                   COUNT(*) AS commands,
                   COALESCE(SUM(raw_bytes), 0) AS raw_bytes,
                   COALESCE(SUM(emitted_bytes), 0) AS emitted_bytes,
                   COALESCE(SUM(saved_bytes), 0) AS saved_bytes
            FROM command_gain
            GROUP BY filter_used
            ORDER BY saved_bytes DESC
            """
        ).fetchall()
        recent_rows = conn.execute(
            """
            SELECT created_at, command, filter_used, exit_code,
                   raw_bytes, emitted_bytes, saved_bytes, savings_pct, raw_source_id
            FROM command_gain
            ORDER BY id DESC
            LIMIT ?
            """,
            (lim,),
        ).fetchall()

    raw_bytes = int(totals["raw_bytes"])
    emitted_bytes = int(totals["emitted_bytes"])
    saved_bytes = int(totals["saved_bytes"])
    savings_pct = round((saved_bytes / raw_bytes) * 100.0, 2) if raw_bytes > 0 else 0.0

    by_filter = []
    for row in by_filter_rows:
        rb = int(row["raw_bytes"])
        sb = int(row["saved_bytes"])
        by_filter.append(
            {
                "filter_used": str(row["filter_used"]),
                "commands": int(row["commands"]),
                "raw_bytes": rb,
                "emitted_bytes": int(row["emitted_bytes"]),
                "saved_bytes": sb,
                "savings_pct": round((sb / rb) * 100.0, 2) if rb > 0 else 0.0,
            }
        )

    return {
        "ok": True,
        "commands": int(totals["commands"]),
        "raw_bytes": raw_bytes,
        "emitted_bytes": emitted_bytes,
        "saved_bytes": saved_bytes,
        "savings_pct": savings_pct,
        "estimated_tokens_saved": saved_bytes // 4,
        "measurement_note": (
            "Command-output byte reduction only (estimated tokens = bytes // 4). "
            "Not a total LLM billing percentage."
        ),
        "by_filter": by_filter,
        "recent": [dict(r) for r in recent_rows],
    }


def format_gain_text(summary: dict[str, Any]) -> str:
    """Format summarize_gain() output as compact readable text."""
    lines = [
        (
            f"Commands: {summary['commands']} | "
            f"Raw: {summary['raw_bytes']} B | "
            f"Emitted: {summary['emitted_bytes']} B | "
            f"Saved: {summary['saved_bytes']} B ({summary['savings_pct']}%, "
            f"~{summary['estimated_tokens_saved']} tokens)"
        ),
    ]
    if summary.get("by_filter"):
        lines.append("By filter:")
        for item in summary["by_filter"]:
            lines.append(
                f"  - {item['filter_used']}: {item['commands']} runs, "
                f"saved {item['saved_bytes']} B ({item['savings_pct']}%)"
            )
    lines.append(f"Note: {summary['measurement_note']}")
    return "\n".join(lines)
