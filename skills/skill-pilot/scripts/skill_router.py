"""Deterministic 3-layer compositional Skill Router and KEEP/EXTEND/SWAP state machine (stdlib-only).

Replaces the noisy v5 FTS5 single-word Vietnamese Radar and removes Track hint: Fast.
Routes on (domain + deliverable_type + constraints) with explicit primary_skill vs
secondary_skills (checklist-only, max 2). Enforces cwd isolation so code/tech requests
inside a prose project folder never load essay/marketing skills.
"""

from __future__ import annotations

import pathlib
import re
import unicodedata
from typing import Any

import friction_tracker
import registry_manager

_SLASH_PREFIX_RE = re.compile(
    r"^\s*(?:/(?:skill-pilot|goal|plan|boost|teamwork|compact)\b\s*)+", re.IGNORECASE
)

_META_AUDIT_RE = re.compile(
    r"\b(?:buoc goi skill|goi skill|danh gia skill|thao ca cai skill|xem lai moi tinh nang|"
    r"ket qua dau ra|skill-pilot.*(?:refactor|audit|loc lai|tinh nang)|cam giac dao gan day)\b",
    re.IGNORECASE,
)

_ADDITIVE_CUE_RE = re.compile(
    r"\b(?:them|kem theo|kem|bo sung|cong them|cung voi|them phan|also add|plus|in addition)\b",
    re.IGNORECASE,
)

_REWORK_CUE_RE = re.compile(
    r"\b(?:lam lai|sai yeu cau|khong dung y|chua dung y|dap di lam lai|do it again|wrong output|redo)\b",
    re.IGNORECASE,
)

_MINOR_EDIT_CUE_RE = re.compile(
    r"\b(?:sua nhe|chinh lai cho|chinh nhe|doi chut|tweak|minor fix|small tweak)\b",
    re.IGNORECASE,
)

DOMAIN_CAPSULES: dict[str, str] = {
    "latrobe_bong": "Domain: LaTrobe_Bong (student: Bong, NOT Hoang Anh ID). Path: C:\\Antigravity\\LaTrobe_Bong. Rules: .md/.docx ONLY (NO PDF before 'chot file'), 7-gate rubric & formula-only Excel, zero em-dashes.",
    "latrobe_hoang_anh": "Domain: LaTrobe (Hoang Anh Nguyen, ID 22854760). Path: C:\\Antigravity\\LaTrobe. Rules: .md/.docx ONLY (NO PDF before 'chot file'), APA 7th active HTTPS DOIs, TEEL, tcPr before w:shd, zero em-dashes.",
    "personal_finance": "Domain: Personal Finance. Anchors: Personal_Finance_Dept & GSheet 1F5_11BRPPPBL62o5ZWRuBkx_3wNHUCoJHIbeZuqGPEA. Rules: NEVER shift 'GHI CHU & DU LIEU'!B5:B76, 100% live Excel formulas, 8-char ARGB 00XXXXXX.",
    "marketing_client": "Domain: Marketing/Client. Anchors: projects/Khaiminh + tools/mkt-research-os (.venv free local CLI only, zero paid APIs) & Runam. Slides <=45 words + visual anchor, zero em-dashes.",
    "health_mindset": "Domain: Health & Mindset. Anchors: projects/bacon-health-coach (RP hypertrophy/diet) & Personal_Therapist (CBT 00_..04_ flow, Stanford HAI/APA safety).",
    "vibe_coding": "Domain: Vibe-Coding. Pins: AGENTS.md == CLAUDE.md byte-identical, study_portal/app.js keep shuffleArray & renderMathInElement, zero # type: ignore, uv/ruff/pytest verify.",
}


def fold_vi_ascii(text: str) -> str:
    """Fold Vietnamese diacritics and stroke-d to lowercase ASCII for deterministic cues."""
    decomposed = unicodedata.normalize("NFD", str(text or ""))
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return stripped.replace("đ", "d").replace("Đ", "D").lower()


def _has_any(hay: str, phrases: tuple[str, ...]) -> bool:
    for p in phrases:
        if " " in p or "_" in p or "-" in p or "\\" in p or "/" in p or "." in p:
            if p in hay:
                return True
        else:
            if re.search(rf"\b{re.escape(p)}\b", hay):
                return True
    return False


def classify_request(prompt: str, cwd: str = "") -> dict[str, Any]:
    """Classify prompt into (domain, deliverable_type, constraints) using 3-layer precedence."""
    cleaned_raw = _SLASH_PREFIX_RE.sub("", str(prompt or "")).strip() or str(
        prompt or ""
    )
    hay = fold_vi_ascii(cleaned_raw)
    hay_cwd = fold_vi_ascii(cwd).replace("/", "\\")

    # Meta / conversational check about Skill Pilot itself: never fire random domain skills.
    if _META_AUDIT_RE.search(hay) and not _has_any(
        hay,
        (
            "latrobe",
            "fin2003",
            "acc1001",
            "bus1003",
            "pptx",
            "xlsx",
            "excel",
            "seeding",
            "tiktok",
            "rp-diet",
        ),
    ):
        return {
            "domain": "vibe_coding"
            if "skill-pilot" in hay or "skill" in hay
            else "general",
            "deliverable_type": "meta_or_audit",
            "matched_deliverables": [],
            "extra_deliverable_skills": [],
            "constraints": [],
            "task_signature": "skill_pilot:meta_or_audit",
            "primary_skill": None,
            "secondary_skills": [],
            "unmapped": False,
            "domain_capsule": "",
        }

    # Layer 2: Collect ALL matching deliverable types (avoids first-match KEEP bug on EXTEND).
    matched_deliverables: list[str] = []
    if _has_any(
        hay,
        (
            "assignment",
            "essay",
            "rubric",
            "apa 7",
            "apa7",
            "teel",
            "literature review",
            "bai luan",
            "bai tap lon",
            "de cuong",
            "bao cao hoc thuat",
        ),
    ):
        matched_deliverables.append("academic_prose")
    if _has_any(
        hay,
        (
            "xlsx",
            "excel",
            "spreadsheet",
            "gsheet",
            "google sheet",
            "sheets.google.com",
            "dong tien",
            "cashflow",
            "wacc",
            "dcf",
            "safe to spend",
            "bang tinh",
            "cong thuc excel",
            "spaylater",
            "masterplan tai chinh",
        ),
    ):
        matched_deliverables.append("spreadsheet_finance")
    if _has_any(
        hay, ("pptx", "powerpoint", "slide", "pitch deck", "deck", "thuyet trinh")
    ):
        matched_deliverables.append("presentation_slides")
    if _has_any(
        hay,
        (
            "giao dien",
            "ui/ux",
            "landing page",
            "css",
            "tailwind",
            "responsive",
            "component",
            "dashboard ui",
            "thiet ke web",
            "frontend",
        ),
    ):
        matched_deliverables.append("frontend_ui")
    if _has_any(
        hay,
        (
            "imc",
            "seeding",
            "tiktok script",
            "kich ban tiktok",
            "bai dang facebook",
            "threads post",
            "press release",
            "mkt-os",
            "google news",
            "chien dich marketing",
            "social research",
        ),
    ):
        matched_deliverables.append("marketing_content")
    if _has_any(
        hay,
        (
            "rp-diet",
            "rp-training",
            "lich tap",
            "hypertrophy",
            "cutting",
            "bulking",
            "macro",
            "calo",
            "burnout",
            "cbt",
            "overwhelmed",
            "tam ly",
            "stress",
            "meal plan",
            "workout routine",
        ),
    ):
        matched_deliverables.append("coaching_program")
    if _has_any(
        hay,
        (
            "viet prompt",
            "toi uu prompt",
            "sua prompt",
            "midjourney prompt",
            "system prompt",
            "prompt engineering",
        ),
    ):
        matched_deliverables.append("prompt_engineering")
    if _has_any(
        hay,
        (
            "bug",
            "refactor",
            "pytest",
            "unittest",
            "ruff",
            "api",
            "cli",
            "git",
            "branch",
            "sql",
            "postgres",
            "database",
            "script python",
            "python",
            "typescript",
            "node",
            "hook",
            "mcp",
            "fix loi",
            "sua code",
            "code",
        ),
    ):
        matched_deliverables.append("code_or_tech")

    deliv = matched_deliverables[0] if matched_deliverables else "unmapped"

    # Layer 1: Domain (prompt signals first; cwd fallback ONLY if NOT code_or_tech).
    domain = "general"
    if _has_any(
        hay,
        (
            "latrobe_bong",
            "bai cua bong",
            "cua bong",
            "acc1001",
            "bus1003",
            "fin1002",
            "fin1fsa",
        ),
    ):
        domain = "latrobe_bong"
    elif _has_any(hay, ("fin2003", "mkt2001", "mkt3imk", "mkt3sem", "latrobe")):
        domain = "latrobe_hoang_anh"
    elif _has_any(
        hay,
        (
            "dong tien",
            "safe to spend",
            "tk con",
            "spaylater",
            "cake",
            "momo",
            "personal_finance_dept",
            "masterplan tai chinh",
        ),
    ):
        domain = "personal_finance"
    elif _has_any(hay, ("khai minh", "khaiminh", "dong fest", "mkt-os", "runam")):
        domain = "marketing_client"
    elif _has_any(
        hay,
        (
            "bacon-health-coach",
            "personal_therapist",
            "rp-diet",
            "rp-training",
            "cbt",
            "burnout",
            "lich tap",
        ),
    ):
        domain = "health_mindset"
    elif _has_any(
        hay,
        (
            "study_portal",
            "baconx",
            "skill-pilot",
            "ielts-tutor-hub",
            "agents.md",
            "claude.md",
        ),
    ):
        domain = "vibe_coding"
    elif deliv != "code_or_tech":
        # cwd may imply domain ONLY for non-code requests.
        if "latrobe_bong" in hay_cwd:
            domain = "latrobe_bong"
        elif "latrobe" in hay_cwd:
            domain = "latrobe_hoang_anh"
        elif "personal_finance_dept" in hay_cwd or "financing" in hay_cwd:
            domain = "personal_finance"
        elif (
            "khaiminh" in hay_cwd or "mkt-research-os" in hay_cwd or "runam" in hay_cwd
        ):
            domain = "marketing_client"
        elif "bacon-health-coach" in hay_cwd or "personal_therapist" in hay_cwd:
            domain = "health_mindset"

    # Layer 3: Constraints (never override primary; capped at 2 secondary skills).
    constraints: list[str] = []
    if _has_any(hay, ("mermaid", "flowchart", "so do")):
        constraints.append("mermaid-guardian")
    if _has_any(hay, ("omml", "word equation", "cong thuc toan")):
        constraints.append("word-equation")

    primary: str | None = None
    secondary: list[str] = []
    unmapped = False

    if deliv == "academic_prose" and domain in ("latrobe_bong", "latrobe_hoang_anh"):
        primary = "latrobe-assignment-copilot"
        secondary.append("academic-writer")
        if _has_any(hay, ("fin", "wacc", "dcf", "valuation", "accounting", "acc1001")):
            secondary.append("latrobe-finance-modeler")
        elif _has_any(hay, ("mkt", "marketing")):
            secondary.append("latrobe-marketing-strategist")
        elif _has_any(hay, ("literature review", "prisma")):
            secondary.append("literature-review-synthesizer")
    elif deliv == "academic_prose":
        primary = "academic-writer"
        if _has_any(hay, ("literature review", "prisma")):
            secondary.append("literature-review-synthesizer")
    elif deliv == "spreadsheet_finance" and domain in (
        "latrobe_bong",
        "latrobe_hoang_anh",
    ):
        primary = "latrobe-finance-modeler"
        secondary.append("xlsx")
    elif deliv == "spreadsheet_finance" and domain == "personal_finance":
        primary = "personal-finance-coach"
        secondary.append("xlsx")
        if _has_any(hay, ("gsheet", "google sheet", "sheets.google.com")):
            secondary.append("gsheets")
    elif deliv == "spreadsheet_finance":
        primary = "xlsx"
        if _has_any(hay, ("wacc", "dcf", "valuation", "regression", "econometric")):
            secondary.append("financial-data-analyst")
    elif deliv == "presentation_slides":
        if _has_any(hay, ("pptx", "powerpoint")):
            primary = "ppt-master"
        else:
            primary = "slide-maestro"
    elif deliv == "frontend_ui":
        primary = "impeccable"
        secondary.append("frontend-ui-engineering")
    elif deliv == "marketing_content":
        if _has_any(
            hay, ("google news", "social research", "mkt-os", "insight", "research")
        ):
            primary = "social-research-orchestrator"
            secondary.append("social-insight-analyst")
        else:
            primary = "content-strategist-vn"
            if _has_any(hay, ("seeding", "binh luan", "comment")):
                secondary.append("comment-seeding")
    elif deliv == "coaching_program":
        if _has_any(hay, ("cbt", "burnout", "overwhelmed", "tam ly", "stress")):
            primary = "mindset-counselor"
        elif _has_any(
            hay, ("rp-diet", "macro", "calo", "cutting", "bulking", "meal plan")
        ):
            primary = "rp-diet"
        elif _has_any(hay, ("rp-training", "hypertrophy", "lich tap")):
            primary = "rp-training"
        else:
            primary = "program-creation"
    elif deliv == "prompt_engineering":
        primary = "prompt-master"
    elif deliv == "code_or_tech":
        if _has_any(hay, ("bug", "loi", "fix", "error", "fail", "debug")):
            primary = "debugging-and-error-recovery"
        else:
            primary = "ponytail"
        if _has_any(hay, ("postgres", "sql")):
            secondary.append("postgres-best-practices")
        elif _has_any(hay, ("pytest", "unittest", "tdd", "unit test")):
            secondary.append("test-driven-development")
    else:
        unmapped = True

    for cskill in constraints:
        if cskill != primary and cskill not in secondary:
            secondary.append(cskill)
    secondary = secondary[:2]

    # Never attach a prose domain capsule to a pure code_or_tech request in a non-code folder.
    capsule = ""
    if domain in DOMAIN_CAPSULES and not (
        deliv == "code_or_tech"
        and domain in ("latrobe_bong", "latrobe_hoang_anh", "marketing_client")
    ):
        capsule = DOMAIN_CAPSULES[domain]

    extra_deliverable_skills: list[str] = []
    for extra_d in matched_deliverables[1:]:
        eskill = _primary_for_deliverable(extra_d, domain, hay)
        if eskill and eskill != primary and eskill not in extra_deliverable_skills:
            extra_deliverable_skills.append(eskill)

    return {
        "domain": domain,
        "deliverable_type": deliv,
        "matched_deliverables": matched_deliverables,
        "extra_deliverable_skills": extra_deliverable_skills,
        "constraints": constraints,
        "task_signature": f"{domain}:{deliv}",
        "primary_skill": primary,
        "secondary_skills": secondary,
        "unmapped": unmapped,
        "domain_capsule": capsule,
    }


def _primary_for_deliverable(deliv: str, domain: str, hay: str) -> str | None:
    if deliv == "academic_prose":
        return (
            "latrobe-assignment-copilot"
            if domain in ("latrobe_bong", "latrobe_hoang_anh")
            else "academic-writer"
        )
    if deliv == "spreadsheet_finance":
        if domain in ("latrobe_bong", "latrobe_hoang_anh"):
            return "latrobe-finance-modeler"
        if domain == "personal_finance":
            return "personal-finance-coach"
        return "xlsx"
    if deliv == "presentation_slides":
        return (
            "ppt-master" if _has_any(hay, ("pptx", "powerpoint")) else "slide-maestro"
        )
    if deliv == "frontend_ui":
        return "impeccable"
    if deliv == "marketing_content":
        if _has_any(
            hay, ("google news", "social research", "mkt-os", "insight", "research")
        ):
            return "social-research-orchestrator"
        return "content-strategist-vn"
    if deliv == "coaching_program":
        if _has_any(hay, ("cbt", "burnout", "overwhelmed", "tam ly", "stress")):
            return "mindset-counselor"
        if _has_any(
            hay, ("rp-diet", "macro", "calo", "cutting", "bulking", "meal plan")
        ):
            return "rp-diet"
        if _has_any(hay, ("rp-training", "hypertrophy", "lich tap")):
            return "rp-training"
        return "program-creation"
    if deliv == "prompt_engineering":
        return "prompt-master"
    if deliv == "code_or_tech":
        return (
            "debugging-and-error-recovery"
            if _has_any(hay, ("bug", "loi", "fix", "error", "fail", "debug"))
            else "ponytail"
        )
    return None


def detect_passive_friction_cue(prompt: str) -> str | None:
    """Detect user rework or minor tweak cues for Friction Tracker (never on SWAP/EXTEND)."""
    hay = fold_vi_ascii(prompt)
    if _REWORK_CUE_RE.search(hay):
        return "rework"
    if _MINOR_EDIT_CUE_RE.search(hay):
        return "minor_edit"
    return None


def compute_session_transition(
    prev_state: dict[str, Any] | None,
    new_route: dict[str, Any],
    prompt: str,
) -> dict[str, Any]:
    """Compute INIT / KEEP / EXTEND / SWAP transition while preserving sha256 read cache."""
    prev = dict(prev_state or {})
    prev_sig = str(prev.get("task_signature") or "")
    prev_primary = prev.get("active_primary")
    prev_secondary = list(prev.get("active_secondary") or [])
    prev_active = [s for s in ([prev_primary] + prev_secondary) if s]

    new_sig = str(new_route.get("task_signature") or "")
    new_primary = new_route.get("primary_skill")
    new_secondary = list(new_route.get("secondary_skills") or [])
    new_active = [s for s in ([new_primary] + new_secondary) if s]

    read_skills = dict(prev.get("read_skills") or {})
    hay = fold_vi_ascii(prompt)
    is_additive = bool(_ADDITIVE_CUE_RE.search(hay))

    if not prev_sig or (not prev_active and new_active):
        mode = "INIT"
        active_primary = new_primary
        active_secondary = new_secondary
        deactivated: list[str] = []
        checkpoint_needed = False
    elif new_route.get("deliverable_type") == "meta_or_audit" or new_route.get(
        "unmapped"
    ):
        mode = "KEEP"
        active_primary = prev_primary
        active_secondary = prev_secondary
        deactivated = []
        checkpoint_needed = False
    elif new_sig == prev_sig:
        prev_deliv = prev_sig.split(":", 1)[1] if ":" in prev_sig else ""
        extra_deliv_skills = [
            s
            for s in (new_route.get("extra_deliverable_skills") or [])
            if s != prev_primary and s not in prev_secondary
        ]
        matched_delivs = list(new_route.get("matched_deliverables") or [])
        has_new_deliv = any(d != prev_deliv for d in matched_delivs)
        added = [
            s
            for s in (new_secondary + (extra_deliv_skills if has_new_deliv else []))
            if s != prev_primary and s not in prev_secondary
        ]
        dedup_added = list(dict.fromkeys(added))
        if dedup_added:
            mode = "EXTEND"
            active_primary = prev_primary
            active_secondary = (prev_secondary + dedup_added)[:3]
        else:
            mode = "KEEP"
            active_primary = prev_primary
            active_secondary = prev_secondary
        deactivated = []
        checkpoint_needed = False
    elif is_additive and prev_primary:
        mode = "EXTEND"
        active_primary = prev_primary
        merged = list(prev_secondary)
        for s in new_active:
            if s != prev_primary and s not in merged:
                merged.append(s)
        active_secondary = merged[:3]
        deactivated = []
        checkpoint_needed = False
    else:
        mode = "SWAP"
        active_primary = new_primary
        active_secondary = new_secondary
        final_set = {s for s in ([active_primary] + active_secondary) if s}
        deactivated = [s for s in prev_active if s not in final_set]
        checkpoint_needed = bool(prev_active)

    return {
        "mode": mode,
        "task_signature": new_sig
        if mode in ("INIT", "SWAP")
        else (prev_sig or new_sig),
        "active_primary": active_primary,
        "active_secondary": active_secondary,
        "deactivated_skills": deactivated,
        "read_skills": read_skills,
        "checkpoint_needed": checkpoint_needed,
    }


def route_with_registry_and_memory(
    prompt: str,
    *,
    cwd: str = "",
    session_id: str = "default",
    registry_dir: pathlib.Path = registry_manager.DEFAULT_REGISTRY_DIR,
    db_path: pathlib.Path | None = None,
    prev_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Full v6 routing pass: classify -> check memory cache -> verify sha256 -> transition."""
    base_route = classify_request(prompt, cwd=cwd)
    task_sig = str(base_route["task_signature"])

    friction_alert: dict[str, Any] | None = None
    if db_path is not None and base_route.get("primary_skill"):
        cached = friction_tracker.get_cached_skill_status(
            db_path, task_signature=task_sig
        )
        primary_id = str(base_route["primary_skill"])
        cur_row = next((r for r in cached if r["skill_id"] == primary_id), None)
        if cur_row and cur_row.get("status") == "suspect":
            friction_alert = friction_tracker.propose_replacement_candidate(
                db_path,
                task_signature=task_sig,
                suspect_skill_id=primary_id,
                query_text=f"{base_route['domain']} {base_route['deliverable_type']} {prompt}",
                registry_dir=registry_dir,
            )

    transition = compute_session_transition(prev_state, base_route, prompt)
    target_ids = [
        s
        for s in ([transition["active_primary"]] + list(transition["active_secondary"]))
        if s
    ]
    ver = registry_manager.verify_registry(
        registry_dir, skill_ids=target_ids, db_path=db_path
    )

    resolved_skills: dict[str, dict[str, Any]] = {}
    for sid in target_ids:
        meta = ver["valid_skills"].get(sid)
        if not meta:
            continue
        read_state = "unread"
        cur_sha = str(meta.get("sha256") or "")
        cached_sha = str((transition["read_skills"] or {}).get(sid) or "")
        if cached_sha and cached_sha == cur_sha:
            read_state = "read"
        elif db_path is not None:
            read_state = registry_manager.check_skill_read_state(
                db_path, session_id=session_id, skill_id=sid, current_sha256=cur_sha
            )
        resolved_skills[sid] = {
            "skill_md_path": meta.get("skill_md_path"),
            "sha256": cur_sha,
            "read_state": read_state,
        }

    return {
        "route": base_route,
        "transition": transition,
        "resolved_skills": resolved_skills,
        "registry_status": ver["status"],
        "registry_error_codes": ver["error_codes"],
        "friction_alert": friction_alert,
    }
