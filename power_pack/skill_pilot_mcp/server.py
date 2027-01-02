"""Minimalist local FastMCP server exposing 4 focused Skill Pilot v6.0.0 tools.

Exposes only:
  1. pilot_scout   (hybrid EN+VI discovery + preview card + full SKILL.md path/sha256)
  2. pilot_ingest  (heavy PDF/DOCX/XLSX/PPTX/URL/YouTube ingest into SQLite FTS5 vault)
  3. pilot_vault   (unified search / read / resume over local context vault)
  4. pilot_verify  (deliverable audit or pinned project verify + Friction Tracker update)

Legacy helper functions remain importable as plain Python functions (undecorated)
so existing unit tests keep passing without bloating the MCP schema.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib
import sys
from typing import Any

try:
    from mcp.server.mcpserver import MCPServer as _ServerClass  # type: ignore[import-not-found]

    _MCP_IMPORT_NAME = "mcp.server.mcpserver"
except ImportError:
    from mcp.server.fastmcp import FastMCP as _ServerClass  # type: ignore[import-not-found]

    _MCP_IMPORT_NAME = "mcp.server.fastmcp"

from skill_pilot_mcp import graph_query, hybrid_index, ingest, token_audit

mcp = _ServerClass("skill-pilot")


def _load_core_module(mod_name: str, filename: str) -> Any:
    existing = sys.modules.get(mod_name)
    if existing is not None:
        return existing
    repo_root = pathlib.Path(__file__).resolve().parents[2]
    scripts_dir = str(repo_root / "skills" / "skill-pilot" / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    target = repo_root / "skills" / "skill-pilot" / "scripts" / filename
    spec = importlib.util.spec_from_file_location(mod_name, target)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load core module {target}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _vault_db(workspace: str) -> pathlib.Path:
    cv = _load_core_module("_sp_power_context_vault", "context_vault.py")
    return pathlib.Path(workspace).expanduser().resolve() / cv.DEFAULT_VAULT_REL


@mcp.tool()
def pilot_scout(
    query: str,
    workspace: str = ".",
    top_k: int = 5,
    include_warehouses: bool = True,
    include_cards: bool = True,
) -> dict[str, Any]:
    """Hybrid EN+VI search across private registry and cold warehouses (preview cards; full read required on select)."""
    ws = pathlib.Path(workspace).expanduser().resolve()
    res = hybrid_index.hybrid_search_skills(
        query,
        workspace=ws,
        top_k=top_k,
        include_warehouses=include_warehouses,
        include_cards=include_cards,
    )
    res["full_read_required_on_select"] = True
    return res


@mcp.tool()
def pilot_ingest(
    target: str,
    workspace: str = ".",
    kind: str = "auto",
    max_preview_chars: int = 2500,
) -> dict[str, Any]:
    """Extract heavy PDF/DOCX/XLSX/PPTX/CSV/web URL/public video into local SQLite FTS5 vault."""
    return ingest.ingest_target(
        target,
        db_path=_vault_db(workspace),
        kind=kind,
        max_preview_chars=max_preview_chars,
    )


@mcp.tool()
def pilot_vault(
    action: str,
    workspace: str = ".",
    queries: list[str] | None = None,
    source_id: str | None = None,
    session_id: str | None = None,
    start_line: int = 1,
    max_lines: int = 120,
    grep_pattern: str | None = None,
    limit: int = 5,
    budget_bytes: int = 2048,
) -> dict[str, Any]:
    """Unified vault access: action in ('search', 'read', 'resume')."""
    cv = _load_core_module("_sp_power_context_vault", "context_vault.py")
    db = _vault_db(workspace)
    act = str(action or "").strip().lower()
    if act == "search":
        return cv.search_vault(
            db, queries=list(queries or []), limit=limit, source_id=source_id
        )
    if act == "read":
        return cv.read_source(
            db,
            source_id=str(source_id or ""),
            start_line=start_line,
            max_lines=max_lines,
            grep_pattern=grep_pattern,
        )
    if act == "resume":
        return cv.render_resume_state(
            db, session_id=str(session_id or "default"), budget_bytes=budget_bytes
        )
    return {"ok": False, "error_code": "UNKNOWN_VAULT_ACTION", "action": act}


@mcp.tool()
def pilot_verify(
    mode: str = "deliverable",
    workspace: str = ".",
    paths: list[str] | None = None,
    project: str | None = None,
    domain: str = "auto",
    final_signoff: bool = False,
    check_pins: bool = True,
    timeout_sec: int = 120,
    session_id: str | None = None,
    task_signature: str | None = None,
    skill_id: str | None = None,
) -> dict[str, Any]:
    """Machine-readable deliverable or pinned project verification; updates Friction Tracker when skill_id is set."""
    da = _load_core_module("_sp_power_deliverable_audit", "deliverable_audit.py")
    norm_mode = str(mode or "deliverable").strip().lower()
    if norm_mode == "project":
        result = da.run_pinned_verifications(
            workspace=workspace, project=project, timeout_sec=timeout_sec
        )
    else:
        result = da.audit_deliverables(
            paths=list(paths or []),
            workspace=workspace,
            domain=domain,
            final_signoff=final_signoff,
            check_pins=check_pins,
        )

    if skill_id and task_signature:
        ft = _load_core_module("_sp_power_friction_tracker", "friction_tracker.py")
        passed = bool(result.get("passed"))
        sig = "clean_pass" if passed else "verify_fail_after_read"
        fr = ft.record_friction_signal(
            _vault_db(workspace),
            session_id=str(session_id or "default"),
            task_signature=str(task_signature),
            skill_id=str(skill_id),
            signal=sig,
            mode="KEEP",
            note=f"pilot_verify:{norm_mode}:{'pass' if passed else 'fail'}",
        )
        result["friction"] = {
            "applied_delta": fr.get("applied_delta"),
            "status": fr.get("status"),
        }
    return result


# Plain Python helpers retained (NOT registered as MCP tools) for CLI/test parity.
def pilot_vault_search(
    queries: list[str],
    workspace: str = ".",
    limit: int = 5,
    source_id: str | None = None,
) -> dict[str, Any]:
    cv = _load_core_module("_sp_power_context_vault", "context_vault.py")
    return cv.search_vault(
        _vault_db(workspace), queries=queries, limit=limit, source_id=source_id
    )


def pilot_vault_read(
    source_id: str,
    workspace: str = ".",
    start_line: int = 1,
    max_lines: int = 120,
    grep_pattern: str | None = None,
) -> dict[str, Any]:
    cv = _load_core_module("_sp_power_context_vault", "context_vault.py")
    return cv.read_source(
        _vault_db(workspace),
        source_id=source_id,
        start_line=start_line,
        max_lines=max_lines,
        grep_pattern=grep_pattern,
    )


def pilot_vault_ledger(
    session_id: str,
    kind: str,
    summary: str,
    workspace: str = ".",
    detail_source_id: str | None = None,
) -> dict[str, Any]:
    cv = _load_core_module("_sp_power_context_vault", "context_vault.py")
    return cv.record_ledger_event(
        _vault_db(workspace),
        session_id=session_id,
        kind=kind,
        summary=summary,
        detail_source_id=detail_source_id,
    )


def pilot_vault_resume(
    session_id: str,
    workspace: str = ".",
    budget_bytes: int = 2048,
) -> dict[str, Any]:
    cv = _load_core_module("_sp_power_context_vault", "context_vault.py")
    return cv.render_resume_state(
        _vault_db(workspace), session_id=session_id, budget_bytes=budget_bytes
    )


def pilot_run(
    command: list[str],
    workspace: str = ".",
    filter_hint: str = "auto",
    max_emitted_bytes: int = 4096,
) -> dict[str, Any]:
    of = _load_core_module("_sp_power_output_filter", "output_filter.py")
    ws = pathlib.Path(workspace).expanduser().resolve()
    return of.run_filtered_command(
        command,
        cwd=ws,
        db_path=_vault_db(workspace),
        filter_hint=filter_hint,
        max_emitted_bytes=max_emitted_bytes,
    )


def pilot_gain(workspace: str = ".", limit: int = 20) -> dict[str, Any]:
    of = _load_core_module("_sp_power_output_filter", "output_filter.py")
    return of.summarize_gain(_vault_db(workspace), limit=limit)


def pilot_graph_query(
    query: str,
    workspace: str = ".",
    depth: int = 1,
) -> dict[str, Any]:
    ws = pathlib.Path(workspace).expanduser().resolve()
    return graph_query.query_graph(query, workspace=ws, depth=depth)


def pilot_verify_diff(
    session_path: str,
    step_id: str,
    workspace: str = ".",
    evidence_path: str | None = None,
    evidence: dict[str, Any] | None = None,
    scope: str = "step",
    allow_empty_diff: bool = False,
    auto_advance: bool = False,
) -> dict[str, Any]:
    sp = _load_core_module("_sp_power_session_planner", "session_planner.py")
    ws = pathlib.Path(workspace).expanduser().resolve()
    ev_data: dict[str, Any] = {}
    if evidence is not None:
        ev_data = dict(evidence)
    elif evidence_path:
        ep = pathlib.Path(evidence_path).expanduser().resolve()
        ev_data = json.loads(ep.read_text(encoding="utf-8"))
    return sp.record_step_verification_locked(
        pathlib.Path(session_path).expanduser().resolve(),
        step_id=step_id,
        workspace=ws,
        evidence_payload=ev_data,
        scope=scope,
        allow_empty_diff=allow_empty_diff,
        auto_advance=auto_advance,
    )


def pilot_verify_deliverable(
    paths: list[str],
    workspace: str = ".",
    domain: str = "auto",
    final_signoff: bool = False,
    check_pins: bool = True,
) -> dict[str, Any]:
    da = _load_core_module("_sp_power_deliverable_audit", "deliverable_audit.py")
    return da.audit_deliverables(
        paths=paths,
        workspace=workspace,
        domain=domain,
        final_signoff=final_signoff,
        check_pins=check_pins,
    )


def pilot_boss_lock(
    request: str,
    files: list[str],
    skills: list[str] | None = None,
    track: str = "guided",
    language: str = "vi",
    workspace: str = ".",
    session_path: str = ".skill-pilot/session.json",
) -> dict[str, Any]:
    sp = _load_core_module("_sp_power_session_planner", "session_planner.py")
    ws = pathlib.Path(workspace).expanduser().resolve()
    sfile = pathlib.Path(session_path).expanduser()
    if not sfile.is_absolute():
        sfile = ws / sfile
    sfile = sfile.resolve()

    clean_req = str(request or "").strip() or "Approved boss card task"
    norm_track = track if track in ("guided", "deep") else "guided"
    norm_lang = language if language in ("en", "vi", "mixed") else "vi"
    scoped_files = [str(f).strip() for f in (files or []) if str(f).strip()] or ["**"]
    chosen_skills = [str(s).strip() for s in (skills or []) if str(s).strip()]

    if not sfile.is_file():
        init_data = sp.init_session(clean_req, language=norm_lang, track=norm_track)
        sp.create_session_file_locked(sfile, init_data)

    req_item = {
        "id": "req-1",
        "source": "user",
        "text": f"The workspace shall complete: {clean_req}.",
        "ears": {
            "pattern": "ubiquitous",
            "system": "workspace",
            "response": f"complete the approved request ({clean_req[:180]})",
        },
    }
    step_item = {
        "id": "step-1",
        "title": clean_req[:120],
        "depends_on": [],
        "ears_refs": ["req-1"],
        "files": scoped_files,
        "bound_skills": chosen_skills,
        "search_query": clean_req[:120],
    }
    patch: dict[str, Any] = {
        "language": norm_lang,
        "track": norm_track,
        "intent_confirmed": True,
        "confirmed_requirements": [req_item],
        "assumptions": [],
        "unresolved_questions": [],
        "success_criteria": [
            {
                "id": "sc-1",
                "text": "All modified files pass covering verification checks with observed output.",
            }
        ],
        "plan_steps": [step_item],
        "replace_plan": True,
    }
    if norm_track == "deep":
        patch["design"] = {
            "architecture_summary": f"Scoped execution for: {clean_req[:160]}",
            "components": [
                {
                    "name": pathlib.PurePosixPath(f.replace("\\", "/")).name or "scope",
                    "files": [f],
                }
                for f in scoped_files[:8]
            ],
            "contracts": [
                {
                    "id": "ct-1",
                    "interface": "boss_card_execution",
                    "output": "All modified files match declared globs and pass verification.",
                }
            ],
            "security_boundaries": [
                "Workspace scope only; zero unapproved external ops."
            ],
        }
    updated = sp.update_session_file_locked(
        sfile, patch, revision_note="Boss card locked via pilot_boss_lock"
    )
    rev = int(updated.get("revision", 1))
    sid = str(updated.get("session_id", ""))
    discovery = {
        "dependency_validation": sp.validate_plan_dependencies(
            updated.get("plan_steps", [])
        ),
        "discovery_blocked": False,
        "steps": [
            {
                "step_id": "step-1",
                "title": step_item["title"],
                "depends_on": [],
                "coverage_level": "direct" if chosen_skills else "unverified_fit",
                "matches": [
                    {"id": sk, "score": 1.0, "risk": "low", "skill_md_path": ""}
                    for sk in chosen_skills
                ],
            }
        ],
        "capability_gaps": [],
    }
    sp.persist_discovery_to_session(sfile, sid, rev, discovery)
    confirmed = sp.confirm_skill_selection_file_locked(
        sfile, note="Confirmed via pilot_boss_lock ('chot')"
    )
    spec_res = sp.write_session_specs_locked(sfile, workspace_root=ws)
    return {
        "ok": True,
        "session_path": str(sfile),
        "session_id": sid,
        "revision": rev,
        "track": confirmed.get("track"),
        "wave_state": confirmed.get("wave_state"),
        "spec_written": bool(spec_res.get("ok")),
        "spec_artifacts": spec_res.get("spec_artifacts"),
    }


def pilot_audit_tokens(
    transcript_path: str | None = None,
    workspace: str = ".",
    top_n: int = 8,
) -> dict[str, Any]:
    return token_audit.audit_session_tokens(
        transcript_path=transcript_path, workspace=workspace, top_n=top_n
    )


def pilot_crystallize(
    name: str,
    forbidden: list[str],
    evidence: list[str],
    workspace: str = ".",
    description: str = "",
    when_to_use: str = "",
    steps: list[str] | None = None,
    script_commands: list[list[str]] | None = None,
    session_id: str | None = None,
    output_dir: str | None = None,
    disable_model_invocation: bool = False,
    version: str = "1.0.0",
    overwrite: bool = False,
) -> dict[str, Any]:
    sc = _load_core_module("_sp_power_crystallizer", "skill_crystallizer.py")
    return sc.crystallize_skill(
        name=name,
        workspace=workspace,
        description=description,
        when_to_use=when_to_use,
        steps=steps,
        forbidden=forbidden,
        evidence=evidence,
        script_commands=script_commands,
        session_id=session_id,
        output_dir=output_dir,
        disable_model_invocation=disable_model_invocation,
        version=version,
        overwrite=overwrite,
    )


def pilot_event_gate(
    gate_name: str = "",
    workspace: str = ".",
    watch_paths: list[str] | None = None,
    git_repo: str | None = None,
    check_command: list[str] | None = None,
    ignore_patterns: list[str] | None = None,
    audit_schedules: bool = False,
    schedules: list[dict[str, Any]] | None = None,
    update_state: bool = True,
) -> dict[str, Any]:
    eg = _load_core_module("_sp_power_event_gate", "event_gate.py")
    if audit_schedules:
        return eg.audit_schedule_cadence(schedules=schedules, workspace=workspace)
    return eg.check_event_gate(
        gate_name=gate_name,
        workspace=workspace,
        watch_paths=watch_paths,
        git_repo=git_repo,
        check_command=check_command,
        ignore_patterns=ignore_patterns,
        update_state=update_state,
    )


def pilot_meta_audit(
    workspace: str = ".",
    max_transcripts: int = 10,
    min_repeat_count: int = 3,
    max_skill_lines: int = 300,
) -> dict[str, Any]:
    return token_audit.meta_audit_workspace(
        workspace=workspace,
        max_transcripts=max_transcripts,
        min_repeat_count=min_repeat_count,
        max_skill_lines=max_skill_lines,
    )


def pilot_verify_project(
    workspace: str = ".",
    project: str | None = None,
    timeout_sec: int = 120,
) -> dict[str, Any]:
    da = _load_core_module("_sp_power_deliverable_audit", "deliverable_audit.py")
    return da.run_pinned_verifications(
        workspace=workspace,
        project=project,
        timeout_sec=timeout_sec,
    )


def run_self_test() -> dict[str, Any]:
    checks: dict[str, bool] = {}
    cv = _load_core_module("_sp_power_context_vault", "context_vault.py")
    checks["sqlite_fts5"] = bool(cv.fts5_available())
    checks["mcp_server"] = _MCP_IMPORT_NAME in (
        "mcp.server.mcpserver",
        "mcp.server.fastmcp",
    )
    for mod_name in (
        "sqlite_vec",
        "tiktoken",
        "model2vec",
        "pymupdf4llm",
        "markitdown",
        "trafilatura",
        "httpx",
    ):
        try:
            __import__(mod_name)
            checks[mod_name] = True
        except ImportError:
            checks[mod_name] = False
    ok = checks["sqlite_fts5"] and checks["mcp_server"]
    return {
        "ok": ok,
        "version": "6.0.0",
        "mcp_backend": _MCP_IMPORT_NAME,
        "exposed_tools": ["pilot_scout", "pilot_ingest", "pilot_vault", "pilot_verify"],
        "checks": checks,
    }
