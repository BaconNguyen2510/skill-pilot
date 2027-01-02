"""Transcript token-sink forensics using tiktoken o200k_base (with byte fallback)."""

from __future__ import annotations

import json
import pathlib
from typing import Any


def _make_token_counter() -> tuple[Any, str]:
    try:
        import tiktoken  # type: ignore[import-not-found]

        enc = tiktoken.get_encoding("o200k_base")
        return (lambda text: len(enc.encode(text))), "tiktoken:o200k_base"
    except (ImportError, KeyError, ValueError):
        return (
            lambda text: max(0, len(text.encode("utf-8")) // 4)
        ), "heuristic:bytes_div_4"


def _find_latest_transcript() -> pathlib.Path | None:
    brain_dir = pathlib.Path.home() / ".gemini" / "antigravity" / "brain"
    if not brain_dir.is_dir():
        return None
    candidates: list[tuple[float, pathlib.Path]] = []
    for log_path in brain_dir.glob("*/.system_generated/logs/transcript.jsonl"):
        try:
            st = log_path.stat()
            candidates.append((st.st_mtime, log_path))
        except OSError:
            continue
    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    return candidates[0][1]


def _extract_target(entry: dict[str, Any]) -> tuple[str, str]:
    tool = str(
        entry.get("tool")
        or entry.get("tool_name")
        or entry.get("name")
        or entry.get("type")
        or "unknown"
    )
    args = entry.get("args") or entry.get("arguments") or {}
    if isinstance(args, str):
        try:
            parsed = json.loads(args)
            args = parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            args = {}
    target = ""
    if isinstance(args, dict):
        for key in (
            "Path",
            "path",
            "CommandLine",
            "commandLine",
            "Role",
            "ToolName",
            "query",
        ):
            val = args.get(key)
            if val:
                if isinstance(val, str):
                    stripped = val.strip()
                    if stripped.startswith('"') and stripped.endswith('"'):
                        try:
                            unwrapped = json.loads(stripped)
                            if isinstance(unwrapped, str):
                                val = unwrapped
                        except json.JSONDecodeError:
                            val = stripped.strip('"')
                target = str(val)
                break
    return tool, target[:140]


def _inspect_tool_calls(obj: dict[str, Any]) -> list[tuple[str, str, str]]:
    """Return list of (tool_name, target, serialized_payload) from common transcript shapes."""
    found: list[tuple[str, str, str]] = []
    # Shape 1: direct tool record
    if any(k in obj for k in ("tool", "tool_name", "name")) and (
        "args" in obj or "arguments" in obj or "output" in obj or "result" in obj
    ):
        tool, target = _extract_target(obj)
        payload = json.dumps(obj, ensure_ascii=False)
        found.append((tool, target, payload))
        return found

    # Shape 2: Antigravity step with toolCalls / toolResponses / content
    tool_calls = obj.get("toolCalls") or obj.get("tool_calls") or []
    if isinstance(tool_calls, list) and tool_calls:
        for tc in tool_calls:
            if not isinstance(tc, dict):
                continue
            tool, target = _extract_target(tc)
            found.append((tool, target, json.dumps(tc, ensure_ascii=False)))

    tool_resp = (
        obj.get("toolResponse") or obj.get("tool_response") or obj.get("response")
    )
    if isinstance(tool_resp, dict):
        tool = str(tool_resp.get("name") or tool_resp.get("tool") or "tool_response")
        found.append((tool, "", json.dumps(tool_resp, ensure_ascii=False)))

    if not found:
        role = str(obj.get("role") or obj.get("source") or obj.get("type") or "message")
        found.append((role, "", json.dumps(obj, ensure_ascii=False)))
    return found


def audit_session_tokens(
    transcript_path: str | None = None,
    workspace: str = ".",
    top_n: int = 8,
) -> dict[str, Any]:
    """Audit a transcript.jsonl file for top token sinks and quota-saving recommendations."""
    _ = workspace
    path = (
        pathlib.Path(transcript_path).expanduser().resolve()
        if transcript_path
        else _find_latest_transcript()
    )
    if path is None or not path.is_file():
        return {
            "ok": False,
            "error_code": "TRANSCRIPT_NOT_FOUND",
            "message": "No transcript.jsonl found. Pass transcript_path explicitly.",
        }

    count_tokens, method = _make_token_counter()
    total_tokens = 0
    total_lines = 0
    parse_errors = 0
    by_tool: dict[str, int] = {}
    skill_md_reads = 0
    skill_md_tokens = 0
    run_cmd_tokens = 0
    subagent_calls = 0
    subagent_models: dict[str, int] = {}
    total_input_tokens = 0
    total_cache_read_tokens = 0
    total_output_tokens = 0
    models_seen: dict[str, int] = {}
    sinks: list[dict[str, Any]] = []

    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for line_no, raw_line in enumerate(fh, start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            total_lines += 1
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError:
                parse_errors += 1
                tok = count_tokens(stripped)
                total_tokens += tok
                by_tool["raw_unparsed"] = by_tool.get("raw_unparsed", 0) + tok
                continue

            if not isinstance(obj, dict):
                continue

            # Aggregate real Antigravity top-level model telemetry when present.
            if isinstance(obj.get("input_tokens"), int):
                total_input_tokens += int(obj["input_tokens"])
            if isinstance(obj.get("cache_read_tokens"), int):
                total_cache_read_tokens += int(obj["cache_read_tokens"])
            if isinstance(obj.get("output_tokens"), int):
                total_output_tokens += int(obj["output_tokens"])
            model_name = obj.get("model")
            if isinstance(model_name, str) and model_name.strip():
                mk = model_name.strip()
                models_seen[mk] = models_seen.get(mk, 0) + 1

            # Detect subagent model usage
            if (
                obj.get("tool") == "invoke_subagent"
                or obj.get("name") == "invoke_subagent"
            ):
                subagent_calls += 1
                args = obj.get("args") or obj.get("arguments") or {}
                if isinstance(args, dict):
                    model = str(args.get("Model") or "inherit")
                    subagent_models[model] = subagent_models.get(model, 0) + 1
            elif isinstance(obj.get("toolCalls") or obj.get("tool_calls"), list):
                for tc in obj.get("toolCalls") or obj.get("tool_calls") or []:
                    if isinstance(tc, dict) and tc.get("name") == "invoke_subagent":
                        subagent_calls += 1
                        args = tc.get("args") or tc.get("arguments") or {}
                        if isinstance(args, dict):
                            model = str(args.get("Model") or "inherit")
                            subagent_models[model] = subagent_models.get(model, 0) + 1

            entries = _inspect_tool_calls(obj)
            for tool, target, payload in entries:
                tok = count_tokens(payload)
                total_tokens += tok
                by_tool[tool] = by_tool.get(tool, 0) + tok
                if tool == "read_file" and target.lower().endswith("skill.md"):
                    skill_md_reads += 1
                    skill_md_tokens += tok
                if tool == "run_command":
                    run_cmd_tokens += tok
                sinks.append(
                    {
                        "line": line_no,
                        "tool": tool,
                        "target": target,
                        "tokens": tok,
                    }
                )

    sinks.sort(key=lambda item: item["tokens"], reverse=True)
    top_sinks = sinks[: max(1, min(30, int(top_n)))]
    by_tool_sorted = dict(sorted(by_tool.items(), key=lambda kv: kv[1], reverse=True))

    recommendations: list[str] = []
    if skill_md_tokens > 600 or skill_md_reads >= 2:
        recommendations.append(
            "Use pilot_scout(include_cards=True) compiled cards and targeted line slices instead of reading full SKILL.md files."
        )
    if run_cmd_tokens > 1500:
        recommendations.append(
            "Route verbose test/lint/build commands through pilot_run to keep raw stdout out of conversation history."
        )
    if subagent_calls >= 2:
        recommendations.append(
            "Prefer Model='flash' or research subagents for lookups and return <=280-token briefs with vault source_ids."
        )
    if not recommendations:
        recommendations.append(
            "Session token footprint is clean with no dominant bloat pattern detected."
        )

    total_prompt_tokens = total_input_tokens + total_cache_read_tokens
    cache_hit_pct = (
        round((total_cache_read_tokens / total_prompt_tokens) * 100.0, 1)
        if total_prompt_tokens > 0
        else 0.0
    )

    return {
        "ok": True,
        "transcript_path": str(path),
        "token_method": method,
        "total_lines": total_lines,
        "parse_errors": parse_errors,
        "total_tokens": total_tokens,
        "total_input_tokens": total_input_tokens,
        "total_cache_read_tokens": total_cache_read_tokens,
        "total_output_tokens": total_output_tokens,
        "cache_hit_pct": cache_hit_pct,
        "models": models_seen,
        "by_tool": by_tool_sorted,
        "skill_md_reads": skill_md_reads,
        "skill_md_tokens": skill_md_tokens,
        "subagent_calls": subagent_calls,
        "subagent_models": subagent_models,
        "top_sinks": top_sinks,
        "recommendations": recommendations,
    }


def _normalize_command_signature(cmd: str) -> str:
    """Normalize whitespace and keep a compact command prefix for repeat detection."""
    collapsed = " ".join(str(cmd or "").strip().split())
    return collapsed[:120]


def _count_skill_md_files(
    dirs: list[pathlib.Path], max_skill_lines: int, count_tokens: Any
) -> tuple[int, list[dict[str, Any]]]:
    total = 0
    bloated: list[dict[str, Any]] = []
    seen_real: set[pathlib.Path] = set()
    for base in dirs:
        if not base.is_dir():
            continue
        for entry in sorted(base.iterdir()):
            if not entry.is_dir():
                continue
            skill_md = entry / "SKILL.md"
            if not skill_md.is_file():
                continue
            try:
                resolved = skill_md.resolve()
            except OSError:
                continue
            if resolved in seen_real:
                continue
            seen_real.add(resolved)
            total += 1
            try:
                content = skill_md.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            line_count = len(content.splitlines())
            if line_count > max_skill_lines:
                bloated.append(
                    {
                        "name": entry.name,
                        "path": str(skill_md),
                        "lines": line_count,
                        "approx_tokens": int(count_tokens(content)),
                    }
                )
    bloated.sort(key=lambda item: item["lines"], reverse=True)
    return total, bloated


def meta_audit_workspace(
    workspace: str = ".",
    max_transcripts: int = 10,
    brain_dir: str | None = None,
    min_repeat_count: int = 3,
    max_skill_lines: int = 300,
) -> dict[str, Any]:
    """Cross-session meta-auditor scanning transcripts, vault ledger, and active skills."""
    import contextlib
    import sqlite3

    ws = pathlib.Path(workspace).expanduser().resolve()
    count_tokens, _method = _make_token_counter()

    # 1. Scan newest transcripts for repeated run_command / pilot_run invocations.
    bdir = (
        pathlib.Path(brain_dir).expanduser().resolve()
        if brain_dir
        else (pathlib.Path.home() / ".gemini" / "antigravity" / "brain")
    )
    transcript_files: list[tuple[float, pathlib.Path]] = []
    if bdir.is_dir():
        for log_path in bdir.glob("*/.system_generated/logs/transcript.jsonl"):
            try:
                transcript_files.append((log_path.stat().st_mtime, log_path))
            except OSError:
                continue
    transcript_files.sort(key=lambda pair: pair[0], reverse=True)
    selected_logs = [p for _mt, p in transcript_files[: max(1, int(max_transcripts))]]

    cmd_counts: dict[str, int] = {}
    for log_path in selected_logs:
        try:
            with log_path.open("r", encoding="utf-8", errors="replace") as fh:
                for raw_line in fh:
                    stripped = raw_line.strip()
                    if not stripped:
                        continue
                    try:
                        obj = json.loads(stripped)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    for tool, target, _payload in _inspect_tool_calls(obj):
                        if tool in ("run_command", "pilot_run") and target.strip():
                            sig = _normalize_command_signature(target)
                            cmd_counts[sig] = cmd_counts.get(sig, 0) + 1
        except OSError:
            continue

    # 2. Scan context_vault.db for repeated command_gain entries and recurring open_error rows.
    error_counts: dict[str, int] = {}
    vault_db = ws / ".skill-pilot" / "context_vault.db"
    if vault_db.is_file():
        try:
            with contextlib.closing(
                sqlite3.connect(str(vault_db), timeout=5.0)
            ) as conn:
                conn.row_factory = sqlite3.Row
                tables = {
                    str(r["name"])
                    for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                if "command_gain" in tables:
                    for row in conn.execute(
                        "SELECT command FROM command_gain"
                    ).fetchall():
                        sig = _normalize_command_signature(str(row["command"] or ""))
                        if sig:
                            cmd_counts[sig] = cmd_counts.get(sig, 0) + 1
                if "session_ledger" in tables:
                    for row in conn.execute(
                        "SELECT summary FROM session_ledger WHERE kind = 'open_error'"
                    ).fetchall():
                        err_sig = _normalize_command_signature(
                            str(row["summary"] or "")
                        )[:100]
                        if err_sig:
                            error_counts[err_sig] = error_counts.get(err_sig, 0) + 1
        except sqlite3.Error:
            pass

    threshold = max(2, int(min_repeat_count))
    script_candidates = [
        {"command": cmd, "count": cnt}
        for cmd, cnt in sorted(cmd_counts.items(), key=lambda kv: kv[1], reverse=True)
        if cnt >= threshold
    ][:15]

    recurring_errors = [
        {"error": err, "count": cnt}
        for err, cnt in sorted(error_counts.items(), key=lambda kv: kv[1], reverse=True)
        if cnt >= 2
    ][:15]

    # 3. Inspect workspace + global active SKILL.md budgets and file length bloat.
    skill_roots = [
        ws / ".agents" / "skills",
        pathlib.Path.home() / ".gemini" / "config" / "skills",
    ]
    local_active_count, bloated_skills = _count_skill_md_files(
        skill_roots, max(50, int(max_skill_lines)), count_tokens
    )
    healthy_ceiling = 90
    matt_palmer_ceiling = 100

    recommendations: list[str] = []
    if script_candidates:
        recommendations.append(
            f"Wrap top {len(script_candidates)} repeated command(s) into deterministic scripts via pilot_crystallize."
        )
    if recurring_errors:
        recommendations.append(
            f"Root-cause and pin checks for {len(recurring_errors)} recurring open_error pattern(s) in .skill-pilot/pins.json."
        )
    if bloated_skills:
        recommendations.append(
            f"Trim or split {len(bloated_skills)} SKILL.md file(s) exceeding {max_skill_lines} lines."
        )
    if local_active_count > healthy_ceiling:
        recommendations.append(
            f"Archive unused skills to bring active count ({local_active_count}) under {healthy_ceiling}."
        )
    if not recommendations:
        recommendations.append(
            "Workspace transcripts, error ledger, and local skill lengths are clean."
        )

    return {
        "ok": True,
        "transcripts_scanned": len(selected_logs),
        "script_candidates": script_candidates,
        "recurring_errors": recurring_errors,
        "bloated_skills": bloated_skills[:20],
        "active_skill_budget": {
            "local_and_global_count": local_active_count,
            "healthy_ceiling": healthy_ceiling,
            "matt_palmer_ceiling": matt_palmer_ceiling,
            "over_healthy_ceiling": local_active_count > healthy_ceiling,
        },
        "recommendations": recommendations,
    }
