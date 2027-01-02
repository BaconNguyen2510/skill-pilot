"""Kiro-inspired spec-driven engine for Skill Pilot v5 (stdlib-only).

Provides structured EARS requirement parsing and validation, Python 3.12-safe
POSIX file-glob scoping, layered dependency wave computation, deterministic
Markdown spec rendering with SHA-256 tamper detection, and git diff drift gates.
"""

from __future__ import annotations

import functools
import hashlib
import importlib.util
import os
import pathlib
import re
import stat
import subprocess
import sys
import tempfile
import unicodedata
from typing import Any, cast


def _load_session_planner() -> Any:
    mod = sys.modules.get("session_planner")
    if mod is not None:
        return mod
    sp_path = pathlib.Path(__file__).resolve().with_name("session_planner.py")
    spec = importlib.util.spec_from_file_location("session_planner", sp_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load session_planner from {sp_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["session_planner"] = mod
    spec.loader.exec_module(mod)
    return mod


EARS_PATTERNS: tuple[str, ...] = (
    "ubiquitous",
    "event_driven",
    "state_driven",
    "unwanted",
    "optional",
)

_FEATURE_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_HEDGE_WORDS_RE = re.compile(
    r"(?:\b(?:maybe|hopefully|try\s+to|if\s+possible|as\s+appropriate)\b"
    r"|(?<!\w)(?:có\s+lẽ|cố\s+gắng|tùy\s+ý)(?!\w))",
    re.IGNORECASE,
)

_TRIVIAL_OBSERVED_VALUES = frozenset(
    {
        "ok",
        "pass",
        "passed",
        "done",
        "todo",
        "assumed",
        "true",
        "yes",
        "verified",
        "works",
    }
)

MAX_GLOBS_PER_LIST = 64
MAX_GLOB_LENGTH = 256
MAX_WORKSPACE_MATCHES = 200
MAX_SPEC_FILE_BYTES = 1024 * 1024

_EN_EARS_REGEXES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "event_driven",
        re.compile(
            r"^\s*WHEN\s+(?P<condition>.+?),\s*THE\s+(?P<system>[^,]+?)\s+SHALL\s+(?P<response>.+?)\.?\s*$",
            re.IGNORECASE,
        ),
    ),
    (
        "state_driven",
        re.compile(
            r"^\s*WHILE\s+(?P<condition>.+?),\s*THE\s+(?P<system>[^,]+?)\s+SHALL\s+(?P<response>.+?)\.?\s*$",
            re.IGNORECASE,
        ),
    ),
    (
        "unwanted",
        re.compile(
            r"^\s*IF\s+(?P<condition>.+?),\s*THEN\s+THE\s+(?P<system>[^,]+?)\s+SHALL\s+(?P<response>.+?)\.?\s*$",
            re.IGNORECASE,
        ),
    ),
    (
        "optional",
        re.compile(
            r"^\s*WHERE\s+(?P<condition>.+?),\s*THE\s+(?P<system>[^,]+?)\s+SHALL\s+(?P<response>.+?)\.?\s*$",
            re.IGNORECASE,
        ),
    ),
    (
        "event_driven",
        re.compile(
            r"^\s*WHEN\s+(?P<condition>.+?)\s+THE\s+(?P<system>SYSTEM)\s+SHALL\s+(?P<response>.+?)\.?\s*$",
            re.IGNORECASE,
        ),
    ),
    (
        "ubiquitous",
        re.compile(
            r"^\s*(?!WHEN\b|WHILE\b|IF\b|WHERE\b)THE\s+(?P<system>.+?)\s+SHALL\s+(?P<response>.+?)\.?\s*$",
            re.IGNORECASE,
        ),
    ),
)

_VI_EARS_REGEXES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "state_driven",
        re.compile(
            r"^\s*TRONG\s+KHI\s+(?P<condition>.+?),\s*(?P<system>[^,]+?)\s+PHẢI\s+(?P<response>.+?)\.?\s*$",
            re.IGNORECASE,
        ),
    ),
    (
        "event_driven",
        re.compile(
            r"^\s*KHI\s+(?P<condition>.+?),\s*(?P<system>[^,]+?)\s+PHẢI\s+(?P<response>.+?)\.?\s*$",
            re.IGNORECASE,
        ),
    ),
    (
        "unwanted",
        re.compile(
            r"^\s*NẾU\s+(?P<condition>.+?),\s*THÌ\s+(?P<system>[^,]+?)\s+PHẢI\s+(?P<response>.+?)\.?\s*$",
            re.IGNORECASE,
        ),
    ),
    (
        "optional",
        re.compile(
            r"^\s*Ở\s+NƠI\s+(?P<condition>.+?),\s*(?P<system>[^,]+?)\s+PHẢI\s+(?P<response>.+?)\.?\s*$",
            re.IGNORECASE,
        ),
    ),
    (
        "ubiquitous",
        re.compile(
            r"^\s*(?!KHI\b|TRONG\s+KHI\b|NẾU\b|Ở\s+NƠI\b)(?P<system>.+?)\s+PHẢI\s+(?P<response>.+?)\.?\s*$",
            re.IGNORECASE,
        ),
    ),
)


def _is_link_or_reparse(path: pathlib.Path) -> bool:
    """Return True if path is a symlink or Windows directory junction."""
    if path.is_symlink():
        return True
    junction = getattr(os.path, "isjunction", None)
    if callable(junction):
        try:
            if junction(path):
                return True
        except OSError:
            return True
    return False


def sanitize_feature_slug(raw: str, fallback: str = "feature-spec") -> str:
    """Create a normalized ASCII feature slug suitable for directory names."""
    replaced = str(raw or "").replace("đ", "d").replace("Đ", "d")
    normalized = unicodedata.normalize("NFKD", replaced)
    ascii_only = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_only.lower()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)[:64].strip("-")
    if not slug or not _FEATURE_SLUG_RE.fullmatch(slug):
        return fallback
    return slug


def validate_feature_slug(slug: str) -> str:
    """Validate an explicit feature slug and fail closed on traversal characters."""
    cleaned = str(slug or "").strip()
    if not _FEATURE_SLUG_RE.fullmatch(cleaned):
        raise ValueError("Invalid feature_slug: must match ^[a-z0-9][a-z0-9-]{0,63}$.")
    return cleaned


def ensure_safe_regular_dir(
    target_dir: pathlib.Path,
    anchor_root: pathlib.Path | None = None,
    *,
    create: bool = False,
) -> pathlib.Path:
    """Ensure target_dir is free of symlinks/junctions and stays inside anchor_root."""
    if anchor_root is not None:
        if _is_link_or_reparse(anchor_root):
            raise ValueError(f"Anchor root cannot be a symlink/junction: {anchor_root}")
        anchor_resolved = anchor_root.resolve()
        if not anchor_resolved.is_dir():
            raise ValueError(f"Anchor root is not a directory: {anchor_root}")
        probe_base = anchor_root
        if target_dir.is_absolute():
            candidate = target_dir
        else:
            candidate = anchor_root / target_dir
        rel_parts: tuple[str, ...]
        try:
            rel_parts = (
                candidate.resolve(strict=False).relative_to(anchor_resolved).parts
            )
        except ValueError as exc:
            raise ValueError(
                f"Target directory escapes anchor root ({anchor_root}): {target_dir}"
            ) from exc
        cur = probe_base
        for part in rel_parts:
            cur = cur / part
            if cur.exists() or _is_link_or_reparse(cur):
                if _is_link_or_reparse(cur):
                    raise ValueError(f"Refusing symlink/junction segment: {cur}")
                if not cur.is_dir():
                    raise ValueError(f"Path segment is not a directory: {cur}")
            elif create:
                cur.mkdir()
        return cur

    # Without anchor_root, still check every existing ancestor and target segment.
    abs_target = (
        target_dir if target_dir.is_absolute() else pathlib.Path.cwd() / target_dir
    )
    for ancestor in reversed((abs_target, *abs_target.parents)):
        if ancestor.exists() or _is_link_or_reparse(ancestor):
            if _is_link_or_reparse(ancestor):
                raise ValueError(f"Refusing symlink/junction directory: {ancestor}")
            if ancestor == abs_target and not ancestor.is_dir():
                raise ValueError(f"Target path is not a directory: {ancestor}")
    if create:
        abs_target.mkdir(parents=True, exist_ok=True)
        if _is_link_or_reparse(abs_target) or not abs_target.is_dir():
            raise ValueError(f"Target path is unsafe: {abs_target}")
    return abs_target


def _strip_leading_keyword(text: str, prefixes: tuple[str, ...]) -> str:
    cleaned = text.strip()
    for prefix in prefixes:
        pattern = re.compile(rf"^{re.escape(prefix)}\s+", re.IGNORECASE)
        if pattern.match(cleaned):
            return pattern.sub("", cleaned, count=1).strip()
    return cleaned


def synthesize_ears_text(ears: dict[str, Any], language: str = "en") -> str:
    """Render canonical EARS prose from a structured EARS dictionary."""
    pattern = str(ears.get("pattern", "")).strip().lower()
    condition = str(ears.get("condition", "") or "").strip()
    system = str(ears.get("system", "") or "SYSTEM").strip()
    response = str(ears.get("response", "") or "").strip().rstrip(".")
    vi_mode = language.strip().lower() == "vi"

    if vi_mode:
        sys_label = system if system.upper() != "SYSTEM" else "HỆ THỐNG"
        response = _strip_leading_keyword(response, ("PHẢI", "SHALL"))
        if pattern == "ubiquitous":
            return f"{sys_label} PHẢI {response}."
        if pattern == "event_driven":
            cond = _strip_leading_keyword(condition, ("KHI", "WHEN"))
            return f"KHI {cond}, {sys_label} PHẢI {response}."
        if pattern == "state_driven":
            cond = _strip_leading_keyword(condition, ("TRONG KHI", "WHILE"))
            return f"TRONG KHI {cond}, {sys_label} PHẢI {response}."
        if pattern == "unwanted":
            cond = _strip_leading_keyword(condition, ("NẾU", "IF"))
            return f"NẾU {cond}, THÌ {sys_label} PHẢI {response}."
        if pattern == "optional":
            cond = _strip_leading_keyword(condition, ("Ở NƠI", "WHERE"))
            return f"Ở NƠI {cond}, {sys_label} PHẢI {response}."
    else:
        sys_label = (
            re.sub(r"^THE\s+", "", system, flags=re.IGNORECASE).strip() or "SYSTEM"
        )
        response = _strip_leading_keyword(response, ("THE SYSTEM SHALL", "SHALL"))
        if pattern == "ubiquitous":
            return f"THE {sys_label} SHALL {response}."
        if pattern == "event_driven":
            cond = _strip_leading_keyword(condition, ("WHEN",))
            return f"WHEN {cond}, THE {sys_label} SHALL {response}."
        if pattern == "state_driven":
            cond = _strip_leading_keyword(condition, ("WHILE",))
            return f"WHILE {cond}, THE {sys_label} SHALL {response}."
        if pattern == "unwanted":
            cond = _strip_leading_keyword(condition, ("IF",))
            return f"IF {cond}, THEN THE {sys_label} SHALL {response}."
        if pattern == "optional":
            cond = _strip_leading_keyword(condition, ("WHERE",))
            return f"WHERE {cond}, THE {sys_label} SHALL {response}."
    raise ValueError(f"Unsupported EARS pattern: {pattern!r}")


def parse_ears_text(text: str) -> dict[str, Any] | None:
    """Parse canonical EN or VI EARS prose into structured components."""
    raw = str(text or "").strip()
    if not raw:
        return None
    for pattern_name, regex in (*_EN_EARS_REGEXES, *_VI_EARS_REGEXES):
        match = regex.match(raw)
        if not match:
            continue
        groups = match.groupdict()
        system = str(groups.get("system") or "SYSTEM").strip()
        response = str(groups.get("response") or "").strip().rstrip(".")
        condition = str(groups.get("condition") or "").strip()
        if len(response) < 5:
            return None
        if pattern_name != "ubiquitous" and len(condition) < 3:
            return None
        return {
            "pattern": pattern_name,
            "condition": condition,
            "system": system,
            "response": response,
        }
    return None


def validate_ears_requirement(
    req: dict[str, Any], *, language: str = "en"
) -> dict[str, Any]:
    """Validate a requirement entry for EARS structure and anti-hedge rules.

    Requirements with an explicit ``ears`` dict fail closed if malformed.
    Legacy plain-text requirements remain valid (``structured=False``) so
    existing v3/v4 workflows do not break.
    """
    req_id = str(req.get("id", "")).strip()
    errors: list[str] = []
    warnings: list[str] = []
    raw_text = str(req.get("text", "") or "").strip()

    if "ears" in req and req["ears"] is not None:
        ears = req["ears"]
        if not isinstance(ears, dict):
            return {
                "id": req_id,
                "valid": False,
                "structured": False,
                "pattern": None,
                "errors": ["ears field must be an object"],
                "warnings": [],
                "canonical_text": raw_text,
            }
        pattern = str(ears.get("pattern", "")).strip().lower()
        condition = str(ears.get("condition", "") or "").strip()
        system = str(ears.get("system", "") or "SYSTEM").strip()
        response = str(ears.get("response", "") or "").strip()

        if pattern not in EARS_PATTERNS:
            errors.append(
                f"Invalid EARS pattern {pattern!r}; expected one of {', '.join(EARS_PATTERNS)}"
            )
        if len(response) < 5:
            errors.append("EARS response must be at least 5 characters")
        if _HEDGE_WORDS_RE.search(response):
            errors.append("EARS response contains vague modal hedge wording")
        if pattern in EARS_PATTERNS:
            if pattern == "ubiquitous" and condition:
                errors.append("Ubiquitous EARS pattern must not specify a condition")
            elif pattern != "ubiquitous" and len(condition) < 3:
                errors.append(
                    f"EARS pattern {pattern!r} requires a condition of at least 3 characters"
                )
        canonical = raw_text
        if not errors:
            canonical = synthesize_ears_text(
                {
                    "pattern": pattern,
                    "condition": condition,
                    "system": system,
                    "response": response,
                },
                language=language,
            )
        return {
            "id": req_id,
            "valid": len(errors) == 0,
            "structured": len(errors) == 0,
            "pattern": pattern if pattern in EARS_PATTERNS else None,
            "errors": errors,
            "warnings": warnings,
            "canonical_text": canonical,
        }

    parsed = parse_ears_text(raw_text)
    if parsed is not None:
        if _HEDGE_WORDS_RE.search(parsed["response"]):
            return {
                "id": req_id,
                "valid": False,
                "structured": False,
                "pattern": parsed["pattern"],
                "errors": ["EARS response contains vague modal hedge wording"],
                "warnings": [],
                "canonical_text": raw_text,
            }
        return {
            "id": req_id,
            "valid": True,
            "structured": True,
            "pattern": parsed["pattern"],
            "errors": [],
            "warnings": [],
            "canonical_text": raw_text,
        }

    if not raw_text:
        errors.append("Requirement text cannot be empty")
    else:
        warnings.append("Unstructured requirement text; prefer EARS syntax")
    return {
        "id": req_id,
        "valid": len(errors) == 0,
        "structured": False,
        "pattern": None,
        "errors": errors,
        "warnings": warnings,
        "canonical_text": raw_text,
    }


def _compile_glob_segment(segment: str) -> str:
    """Translate one POSIX glob path segment (no '/') into regex."""
    out: list[str] = []
    i = 0
    n = len(segment)
    while i < n:
        ch = segment[i]
        if ch == "*":
            out.append(r"[^/]*")
            i += 1
        elif ch == "?":
            out.append(r"[^/]")
            i += 1
        elif ch == "[":
            end = segment.find("]", i + 1)
            if end == -1:
                raise ValueError(
                    f"Unclosed character class in glob segment: {segment!r}"
                )
            body = segment[i + 1 : end]
            if not body:
                raise ValueError(f"Empty character class in glob segment: {segment!r}")
            negated = False
            if body[0] in ("!", "^"):
                negated = True
                body = body[1:]
                if not body:
                    raise ValueError(
                        f"Negated empty character class in glob segment: {segment!r}"
                    )
            if "/" in body:
                raise ValueError("Character class cannot include '/'")
            escaped = re.sub(r"([\\\]])", r"\\\1", body)
            if negated:
                out.append(f"[^{escaped}/]")
            else:
                out.append(f"[{escaped}]")
            i = end + 1
        else:
            out.append(re.escape(ch))
            i += 1
    return "".join(out)


@functools.lru_cache(maxsize=512)
def compile_safe_glob(pattern: str) -> re.Pattern[str]:
    """Validate and compile a relative POSIX glob for Python 3.12+ matching."""
    if not isinstance(pattern, str):
        raise TypeError("Glob pattern must be a string")
    if not pattern or len(pattern) > MAX_GLOB_LENGTH:
        raise ValueError(f"Glob length out of bounds (1..{MAX_GLOB_LENGTH})")
    if any(ord(ch) < 32 for ch in pattern):
        raise ValueError("Glob pattern contains control characters")
    if "\\" in pattern:
        raise ValueError("Glob pattern must use forward slashes '/' only")
    if pattern.startswith("/"):
        raise ValueError("Glob pattern must be relative, not absolute")
    if re.match(r"^[A-Za-z]:", pattern):
        raise ValueError("Glob pattern cannot contain a Windows drive prefix")

    raw_parts = pattern.split("/")
    if any(part == "" for part in raw_parts):
        raise ValueError(f"Glob pattern has empty path segment: {pattern!r}")
    for part in raw_parts:
        if part in (".", ".."):
            raise ValueError(f"Glob pattern cannot contain traversal segment {part!r}")
        if "**" in part and part != "**":
            raise ValueError(
                f"Double-star '**' must occupy its own segment: {pattern!r}"
            )

    # Collapse consecutive '**' segments cleanly.
    parts: list[str] = []
    for part in raw_parts:
        if part == "**" and parts and parts[-1] == "**":
            continue
        parts.append(part)

    if parts == ["**"]:
        return re.compile(r"^[^/]+(?:/[^/]+)*$")

    regex_parts: list[str] = ["^"]
    idx = 0
    while idx < len(parts):
        part = parts[idx]
        is_last = idx == len(parts) - 1
        if part == "**":
            if is_last:
                if idx > 0:
                    regex_parts.append(r"/.+")
                else:
                    regex_parts.append(r".+")
            else:
                # Zero or more directory segments before the next segment.
                if idx > 0:
                    regex_parts.append(r"(?:/.+)?")
                else:
                    regex_parts.append(r"(?:.+/)?")
        else:
            seg_re = _compile_glob_segment(part)
            if idx == 0 or (idx == 1 and parts[0] == "**"):
                regex_parts.append(seg_re)
            else:
                regex_parts.append("/" + seg_re)
        idx += 1
    regex_parts.append("$")
    return re.compile("".join(regex_parts))


def validate_file_globs(
    globs: Any, *, allow_missing: bool = False, allow_empty: bool = False
) -> dict[str, Any]:
    """Validate a list of relative POSIX file globs without executing matching."""
    if globs is None:
        if allow_missing:
            return {"valid": True, "globs": [], "errors": []}
        return {"valid": False, "globs": [], "errors": ["files globs are required"]}
    if not isinstance(globs, list):
        return {
            "valid": False,
            "globs": [],
            "errors": ["files must be a list of globs"],
        }
    if not globs and not allow_empty:
        return {
            "valid": False,
            "globs": [],
            "errors": ["files glob list cannot be empty"],
        }
    if len(globs) > MAX_GLOBS_PER_LIST:
        return {
            "valid": False,
            "globs": [],
            "errors": [f"files list exceeds {MAX_GLOBS_PER_LIST} patterns"],
        }

    errors: list[str] = []
    cleaned: list[str] = []
    for item in globs:
        try:
            compile_safe_glob(item)
            cleaned.append(item)
        except (TypeError, ValueError) as exc:
            errors.append(str(exc))
    return {"valid": len(errors) == 0, "globs": cleaned, "errors": errors}


def normalize_rel_posix_path(path: str) -> str:
    """Normalize a workspace-relative path to POSIX separators."""
    rel = path.replace("\\", "/").strip()
    while rel.startswith("./"):
        rel = rel[2:]
    return rel


def match_any_glob(rel_posix_path: str, globs: list[str]) -> bool:
    """Return True if a relative POSIX path matches any validated glob."""
    normalized = normalize_rel_posix_path(rel_posix_path)
    if not normalized or normalized.startswith("/") or ".." in normalized.split("/"):
        return False
    for pattern in globs:
        try:
            compiled = compile_safe_glob(pattern)
        except (TypeError, ValueError):
            continue
        if compiled.fullmatch(normalized):
            return True
    return False


def compute_dependency_waves(
    steps: list[dict[str, Any]], dep_check: dict[str, Any]
) -> dict[str, Any]:
    """Group a validated step DAG into parallel execution waves."""
    if not dep_check.get("valid") or not steps:
        return {"waves": [], "step_wave": {}, "wave_count": 0}

    by_id = {str(step["id"]).strip(): step for step in steps}
    ordered_ids = [str(step["id"]).strip() for step in steps]
    step_wave: dict[str, int] = {}

    for sid in dep_check.get("execution_order", []):
        deps = [str(d).strip() for d in by_id[sid].get("depends_on", [])]
        if not deps:
            step_wave[sid] = 1
        else:
            step_wave[sid] = max(step_wave[d] for d in deps) + 1

    max_wave = max(step_wave.values(), default=0)
    waves: list[list[str]] = []
    for wave_num in range(1, max_wave + 1):
        wave_steps = [sid for sid in ordered_ids if step_wave.get(sid) == wave_num]
        if wave_steps:
            waves.append(wave_steps)

    return {
        "waves": waves,
        "step_wave": step_wave,
        "wave_count": len(waves),
    }


def validate_design_spec(design: Any) -> dict[str, Any]:
    """Validate optional/deep technical design metadata."""
    if design is None or design == {}:
        return {
            "present": False,
            "valid": True,
            "has_architecture": False,
            "errors": [],
        }
    if not isinstance(design, dict):
        return {
            "present": True,
            "valid": False,
            "has_architecture": False,
            "errors": ["design must be an object"],
        }

    errors: list[str] = []
    summary = str(design.get("architecture_summary", "") or "").strip()
    components = design.get("components", [])
    contracts = design.get("contracts", [])
    boundaries = design.get("security_boundaries", [])

    if not isinstance(components, list):
        errors.append("design.components must be a list")
        components = []
    else:
        for idx, comp in enumerate(components):
            if not isinstance(comp, dict):
                errors.append(f"design.components[{idx}] must be an object")
                continue
            comp_dict = cast("dict[str, Any]", comp)
            if not str(comp_dict.get("name", "")).strip():
                errors.append(f"design.components[{idx}] missing name")
            if "files" in comp_dict and comp_dict["files"] is not None:
                gcheck = validate_file_globs(comp_dict["files"], allow_empty=True)
                if not gcheck["valid"]:
                    errors.extend(
                        f"design.components[{idx}].files: {e}" for e in gcheck["errors"]
                    )

    if not isinstance(contracts, list):
        errors.append("design.contracts must be a list")
        contracts = []
    if not isinstance(boundaries, list):
        errors.append("design.security_boundaries must be a list")
        boundaries = []

    has_architecture = bool(summary) and (len(components) > 0 or len(contracts) > 0)
    return {
        "present": True,
        "valid": len(errors) == 0,
        "has_architecture": has_architecture and len(errors) == 0,
        "errors": errors,
    }


def validate_spec_traceability(session: dict[str, Any]) -> dict[str, Any]:
    """Verify EARS requirements, file globs, and requirement-to-step references."""
    language = str(session.get("language", "en") or "en")
    reqs = session.get("confirmed_requirements", [])
    steps = session.get("plan_steps", [])

    req_ids: list[str] = []
    req_validations: list[dict[str, Any]] = []
    for req in reqs:
        if not isinstance(req, dict):
            continue
        rid = str(req.get("id", "")).strip()
        if rid:
            req_ids.append(rid)
        req_validations.append(validate_ears_requirement(req, language=language))

    req_id_set = set(req_ids)
    ears_syntax_valid = all(item["valid"] for item in req_validations)
    has_structured_ears = bool(req_validations) and all(
        item["valid"] and item["structured"] for item in req_validations
    )

    dangling_ears_refs: list[dict[str, str]] = []
    invalid_step_globs: list[dict[str, Any]] = []
    covered_ids: set[str] = set()
    invalid_ears_ref_steps: list[str] = []

    for step in steps:
        if not isinstance(step, dict):
            continue
        sid = str(step.get("id", "")).strip() or "(unnamed)"
        if "files" in step and step["files"] is not None:
            gcheck = validate_file_globs(step["files"], allow_empty=False)
            if not gcheck["valid"]:
                invalid_step_globs.append({"step_id": sid, "errors": gcheck["errors"]})
        if "ears_refs" in step and step["ears_refs"] is not None:
            refs = step["ears_refs"]
            if not isinstance(refs, list):
                invalid_ears_ref_steps.append(sid)
            else:
                for ref in refs:
                    ref_id = str(ref).strip()
                    if not ref_id or ref_id not in req_id_set:
                        dangling_ears_refs.append({"step_id": sid, "ears_ref": ref_id})
                    else:
                        covered_ids.add(ref_id)

    uncovered_ids = [rid for rid in req_ids if rid not in covered_ids]
    design_check = validate_design_spec(session.get("design"))

    return {
        "ears_syntax_valid": ears_syntax_valid,
        "has_structured_ears": has_structured_ears,
        "requirement_validations": req_validations,
        "file_globs_valid": len(invalid_step_globs) == 0,
        "invalid_step_globs": invalid_step_globs,
        "ears_refs_valid": len(dangling_ears_refs) == 0
        and len(invalid_ears_ref_steps) == 0,
        "dangling_ears_refs": dangling_ears_refs,
        "invalid_ears_ref_steps": invalid_ears_ref_steps,
        "covered_requirement_ids": sorted(covered_ids),
        "uncovered_requirement_ids": uncovered_ids,
        "design_check": design_check,
    }


def _mermaid_label(text: str) -> str:
    cleaned = re.sub(r'["`\r\n]+', " ", str(text or "")).strip()
    return cleaned[:48]


def _render_requirements_md(session: dict[str, Any]) -> str:
    slug = session.get("feature_slug") or sanitize_feature_slug(
        str(session.get("initial_request", "feature-spec"))
    )
    reqs = session.get("confirmed_requirements", [])
    steps = session.get("plan_steps", [])
    language = str(session.get("language", "en") or "en")

    lines = [
        f"# Requirements Specification: {slug}",
        "",
        f"- **Request:** {session.get('initial_request', 'Untitled')}",
        f"- **Session ID:** `{session.get('session_id', 'unknown')}` (Revision {session.get('revision', 1)})",
        f"- **Track:** `{session.get('track', 'guided')}`",
        f"- **Language:** `{language}`",
        "",
        "## 1. EARS Requirements",
    ]

    if not reqs:
        lines.append("- *(None confirmed yet)*")
    else:
        for req in reqs:
            rid = req.get("id", "")
            ev = validate_ears_requirement(req, language=language)
            pattern = ev.get("pattern") or "unstructured"
            text = ev.get("canonical_text") or req.get("text", "")
            lines.append(f"### {rid} [{pattern}]")
            lines.append(f"- {text}")
            lines.append("")

    lines.extend(["## 2. Constraints and Assumptions"])
    constraints = session.get("constraints", [])
    assumptions = session.get("assumptions", [])
    if not constraints and not assumptions:
        lines.append("- *(None)*")
    for c in constraints:
        lines.append(f"- **Constraint** `{c.get('id', '')}`: {c.get('text', '')}")
    for a in assumptions:
        ack = "acknowledged" if a.get("acknowledged") else "UNACKNOWLEDGED"
        lines.append(
            f"- **Assumption** `{a.get('id', '')}` ({ack}): {a.get('text', '')}"
        )

    lines.extend(["", "## 3. Acceptance Criteria"])
    success = session.get("success_criteria", [])
    if not success:
        lines.append("- *(None)*")
    for s in success:
        lines.append(f"- `{s.get('id', '')}`: {s.get('text', '')}")

    lines.extend(["", "## 4. EARS Traceability Matrix"])
    lines.extend(["| Requirement | Linked Tasks | Status |", "| --- | --- | --- |"])
    for req in reqs:
        rid = str(req.get("id", ""))
        linked = [
            str(st.get("id", ""))
            for st in steps
            if rid in [str(x) for x in (st.get("ears_refs") or [])]
        ]
        linked_str = ", ".join(f"`{sid}`" for sid in linked) if linked else "UNMAPPED"
        all_verified = bool(linked) and all(
            st.get("status") == "verified"
            for st in steps
            if str(st.get("id", "")) in linked
        )
        status = "verified" if all_verified else ("mapped" if linked else "uncovered")
        lines.append(f"| `{rid}` | {linked_str} | {status} |")

    return "\n".join(lines).rstrip() + "\n"


def _render_design_md(session: dict[str, Any], waves: list[list[str]]) -> str:
    slug = session.get("feature_slug") or sanitize_feature_slug(
        str(session.get("initial_request", "feature-spec"))
    )
    design = session.get("design") or {}
    steps = session.get("plan_steps", [])
    by_id = {str(st.get("id", "")): st for st in steps}

    lines = [
        f"# Technical Design: {slug}",
        "",
        f"- **Session ID:** `{session.get('session_id', 'unknown')}` (Revision {session.get('revision', 1)})",
        "",
        "## 1. Architecture Summary",
        str(design.get("architecture_summary") or "*(Not specified yet)*"),
        "",
        "## 2. Components and Scoped Paths",
    ]

    components = design.get("components") or []
    if not components:
        lines.append("- *(None specified)*")
    for comp in components:
        cid = comp.get("id", "")
        name = comp.get("name", "")
        resp = comp.get("responsibility", "")
        files = ", ".join(f"`{f}`" for f in (comp.get("files") or [])) or "*(none)*"
        lines.append(f"### {cid}: {name}" if cid else f"### {name}")
        if resp:
            lines.append(f"- **Responsibility:** {resp}")
        lines.append(f"- **Files:** {files}")
        lines.append("")

    lines.extend(["## 3. Interface Contracts"])
    contracts = design.get("contracts") or []
    if not contracts:
        lines.append("- *(None specified)*")
    for ct in contracts:
        cid = ct.get("id", "")
        iface = ct.get("interface", "")
        lines.append(f"### {cid}: {iface}" if cid else f"### {iface}")
        if ct.get("input"):
            lines.append(f"- **Input:** {ct.get('input')}")
        if ct.get("output"):
            lines.append(f"- **Output:** {ct.get('output')}")
        if ct.get("errors"):
            errs = ", ".join(f"`{e}`" for e in ct.get("errors", []))
            lines.append(f"- **Error Codes:** {errs}")
        lines.append("")

    lines.extend(["## 4. Security Boundaries"])
    boundaries = design.get("security_boundaries") or []
    if not boundaries:
        lines.append("- *(None specified)*")
    for b in boundaries:
        lines.append(f"- {b}")

    lines.extend(["", "## 5. Wave Execution Graph"])
    if waves and steps:
        lines.extend(["```mermaid", "flowchart LR"])
        for sid, st_item in by_id.items():
            label = _mermaid_label(st_item.get("title") or sid)
            safe_id = re.sub(r"[^A-Za-z0-9_]", "_", sid)
            lines.append(f'    {safe_id}["{sid}: {label}"]')
        for st in steps:
            sid = str(st.get("id", ""))
            safe_sid = re.sub(r"[^A-Za-z0-9_]", "_", sid)
            for dep in st.get("depends_on", []):
                safe_dep = re.sub(r"[^A-Za-z0-9_]", "_", str(dep))
                lines.append(f"    {safe_dep} --> {safe_sid}")
        lines.append("```")
    else:
        lines.append("- *(No valid DAG steps yet)*")

    return "\n".join(lines).rstrip() + "\n"


def _render_tasks_md(
    session: dict[str, Any],
    waves: list[list[str]],
    step_wave: dict[str, int],
) -> str:
    slug = session.get("feature_slug") or sanitize_feature_slug(
        str(session.get("initial_request", "feature-spec"))
    )
    track = str(session.get("track", "guided"))
    revision = int(session.get("revision", 1))
    language = str(session.get("language", "en") or "en")
    reqs = session.get("confirmed_requirements", [])
    steps = session.get("plan_steps", [])
    by_id = {str(st.get("id", "")): st for st in steps}
    wave_state = session.get("wave_state") or {}
    active_wave = int(wave_state.get("active_wave", 1))
    mounted = wave_state.get("mounted_skills") or []
    discovery = session.get("last_discovery") or {}
    disc_steps = {
        str(d.get("step_id", "")): d
        for d in discovery.get("steps", [])
        if isinstance(d, dict)
    }

    lines = [
        f"# Implementation Tasks: {slug}",
        "",
        f"- **Session ID:** `{session.get('session_id', 'unknown')}` (Revision {revision})",
        f"- **Track:** `{track}`",
        f"- **Active Wave:** {active_wave}",
        f"- **Mounted Skills (Wave {active_wave}):** "
        + (", ".join(f"`{s}`" for s in mounted) if mounted else "*(none)*"),
    ]

    if track == "guided":
        lines.extend(["", "## Confirmed EARS Requirements"])
        if not reqs:
            lines.append("- *(None)*")
        for req in reqs:
            ev = validate_ears_requirement(req, language=language)
            lines.append(f"- `{req.get('id', '')}`: {ev.get('canonical_text', '')}")

    lines.extend(["", "## Execution Waves"])
    if not waves:
        lines.append("- *(No valid wave topology yet)*")
    for wave_idx, wave_ids in enumerate(waves, start=1):
        completed_waves = wave_state.get("completed_waves") or []
        if wave_idx in completed_waves:
            state_tag = "COMPLETED"
        elif wave_idx == active_wave:
            state_tag = "ACTIVE"
        else:
            state_tag = "LOCKED"
        lines.extend(["", f"### Wave {wave_idx} [{state_tag}]"])
        for sid in wave_ids:
            st = by_id[sid]
            ver = st.get("verification")
            is_verified = (
                st.get("status") == "verified"
                and isinstance(ver, dict)
                and int(ver.get("for_revision", -1)) == revision
            )
            box = "x" if is_verified else " "
            deps = ", ".join(st.get("depends_on", [])) or "none"
            refs = ", ".join(f"`{r}`" for r in (st.get("ears_refs") or [])) or "none"
            globs = ", ".join(f"`{g}`" for g in (st.get("files") or [])) or "none"
            bound = (
                ", ".join(f"`{b}`" for b in (st.get("bound_skills") or [])) or "none"
            )
            dinfo = disc_steps.get(sid, {})
            cov = str(
                dinfo.get("coverage_level") or st.get("coverage_level") or "unverified"
            )
            lines.append(f"- [{box}] `{sid}`: {st.get('title', '')}")
            lines.append(
                f"  - Wave: {step_wave.get(sid, wave_idx)} | depends_on: {deps} | coverage: `{cov}`"
            )
            lines.append(f"  - ears_refs: {refs}")
            lines.append(f"  - files: {globs}")
            lines.append(f"  - bound_skills: {bound}")
            if is_verified and isinstance(ver, dict):
                lines.append(
                    f"  - verified_at: {ver.get('verified_at', '')} | git_head: `{ver.get('git_head', '')}`"
                )

    return "\n".join(lines).rstrip() + "\n"


def render_spec_artifacts(
    session: dict[str, Any], waves_info: dict[str, Any] | None = None
) -> dict[str, str]:
    """Render deterministic Kiro-style spec files from canonical session state."""
    track = str(session.get("track", "guided")).strip().lower()
    steps = session.get("plan_steps", [])
    if waves_info is None:
        # Build lightweight DAG wave info directly if caller did not pass it.
        dep_check = _load_session_planner().validate_plan_dependencies(steps)
        waves_info = compute_dependency_waves(steps, dep_check)

    waves = waves_info.get("waves", [])
    step_wave = waves_info.get("step_wave", {})
    tasks_md = _render_tasks_md(session, waves, step_wave)

    if track == "deep":
        return {
            "requirements.md": _render_requirements_md(session),
            "design.md": _render_design_md(session, waves),
            "tasks.md": tasks_md,
        }
    return {"tasks.md": tasks_md}


def _atomic_write_text_no_follow(path: pathlib.Path, content: str) -> str:
    """Atomically write UTF-8 text without following symlinks; return SHA-256."""
    if _is_link_or_reparse(path):
        raise ValueError(f"Refusing to overwrite symlink/junction spec file: {path}")
    raw_bytes = content.encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw_bytes)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return hashlib.sha256(raw_bytes).hexdigest()


def write_spec_artifacts(
    session: dict[str, Any],
    out_dir: pathlib.Path,
    *,
    anchor_root: pathlib.Path | None = None,
    waves_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Render and atomically write spec files, returning integrity metadata."""
    safe_dir = ensure_safe_regular_dir(out_dir, anchor_root=anchor_root, create=True)
    rendered = render_spec_artifacts(session, waves_info=waves_info)
    file_hashes: dict[str, str] = {}
    for name in sorted(rendered):
        file_hashes[name] = _atomic_write_text_no_follow(
            safe_dir / name, rendered[name]
        )

    rel_dir = str(safe_dir)
    if anchor_root is not None:
        try:
            rel_dir = safe_dir.resolve().relative_to(anchor_root.resolve()).as_posix()
        except ValueError:
            rel_dir = str(safe_dir)

    return {
        "dir": rel_dir,
        "abs_dir": str(safe_dir),
        "rendered_for_revision": int(session.get("revision", 1)),
        "files": sorted(rendered.keys()),
        "file_hashes": file_hashes,
    }


def check_spec_integrity(
    session: dict[str, Any], *, workspace_root: pathlib.Path | None = None
) -> dict[str, Any]:
    """Verify rendered spec files match the current revision and recorded hashes."""
    artifacts = session.get("spec_artifacts")
    if not isinstance(artifacts, dict) or (
        not artifacts.get("file_hashes") and not artifacts.get("dir")
    ):
        return {
            "status": "not_written",
            "valid": False,
            "missing_files": [],
            "tampered_files": [],
        }

    current_rev = int(session.get("revision", 1))
    rendered_rev = artifacts.get("rendered_for_revision")
    if rendered_rev != current_rev:
        return {
            "status": "stale_revision",
            "valid": False,
            "rendered_for_revision": rendered_rev,
            "current_revision": current_rev,
            "missing_files": [],
            "tampered_files": [],
        }

    if not artifacts.get("file_hashes"):
        return {
            "status": "not_written",
            "valid": False,
            "missing_files": [],
            "tampered_files": [],
        }

    raw_dir = artifacts.get("abs_dir") or artifacts.get("dir")
    if not raw_dir:
        return {
            "status": "missing_dir",
            "valid": False,
            "missing_files": list(artifacts.get("file_hashes", {}).keys()),
            "tampered_files": [],
        }

    spec_dir = pathlib.Path(str(raw_dir))
    if not spec_dir.is_absolute() and workspace_root is not None:
        spec_dir = workspace_root / spec_dir

    if _is_link_or_reparse(spec_dir) or not spec_dir.is_dir():
        return {
            "status": "tampered",
            "valid": False,
            "missing_files": list(artifacts.get("file_hashes", {}).keys()),
            "tampered_files": [],
            "error": f"Spec directory missing or unsafe: {spec_dir}",
        }

    missing_files: list[str] = []
    tampered_files: list[str] = []
    for name, expected_hash in artifacts.get("file_hashes", {}).items():
        fpath = spec_dir / name
        if _is_link_or_reparse(fpath):
            tampered_files.append(name)
            continue
        try:
            entry = os.lstat(fpath)
            if not stat.S_ISREG(entry.st_mode) or entry.st_size > MAX_SPEC_FILE_BYTES:
                tampered_files.append(name)
                continue
            flags = (
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
            )
            fd = os.open(fpath, flags)
            try:
                content = os.read(fd, MAX_SPEC_FILE_BYTES + 1)
            finally:
                os.close(fd)
        except OSError:
            missing_files.append(name)
            continue
        actual_hash = hashlib.sha256(content).hexdigest()
        if actual_hash != expected_hash:
            tampered_files.append(name)

    if missing_files or tampered_files:
        return {
            "status": "tampered",
            "valid": False,
            "missing_files": missing_files,
            "tampered_files": tampered_files,
        }

    return {
        "status": "valid",
        "valid": True,
        "missing_files": [],
        "tampered_files": [],
    }


def _run_git(
    workspace: pathlib.Path, args: list[str]
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(workspace), *args],
        capture_output=True,
        check=False,
        timeout=30,
    )


def _decode_z_paths(raw: bytes) -> list[str]:
    paths: list[str] = []
    for item in raw.split(b"\x00"):
        if not item:
            continue
        decoded = item.decode("utf-8", errors="surrogateescape")
        paths.append(normalize_rel_posix_path(decoded))
    return paths


def collect_git_changed_files(
    workspace: pathlib.Path,
    *,
    base_ref: str | None = None,
    include_untracked: bool = True,
    ignore_prefixes: tuple[str, ...] = (".skill-pilot/",),
) -> dict[str, Any]:
    """Collect changed and untracked relative POSIX paths from a git workspace."""
    if _is_link_or_reparse(workspace) or not workspace.is_dir():
        return {
            "ok": False,
            "error_code": "WORKSPACE_NOT_FOUND",
            "message": f"Workspace directory is invalid or missing: {workspace}",
        }

    inside = _run_git(workspace, ["rev-parse", "--is-inside-work-tree"])
    if inside.returncode != 0 or inside.stdout.strip().lower() != b"true":
        return {
            "ok": False,
            "error_code": "NOT_A_GIT_REPO",
            "message": f"Workspace is not a git working tree: {workspace}",
        }

    head_proc = _run_git(workspace, ["rev-parse", "--verify", "--quiet", "HEAD"])
    has_head = head_proc.returncode == 0
    git_head = (
        head_proc.stdout.decode("utf-8", errors="replace").strip()
        if has_head
        else "UNBORN"
    )

    if base_ref is not None:
        cleaned_ref = str(base_ref).strip()
        if (
            not cleaned_ref
            or cleaned_ref.startswith("-")
            or len(cleaned_ref) > 128
            or any(ch.isspace() or ord(ch) < 32 for ch in cleaned_ref)
        ):
            return {
                "ok": False,
                "error_code": "INVALID_GIT_REF",
                "message": f"Unsafe git base ref: {base_ref!r}",
            }
        verify_ref = _run_git(
            workspace, ["rev-parse", "--verify", "--quiet", f"{cleaned_ref}^{{commit}}"]
        )
        if verify_ref.returncode != 0:
            return {
                "ok": False,
                "error_code": "INVALID_GIT_REF",
                "message": f"Git base ref not found: {cleaned_ref}",
            }
        diff_proc = _run_git(
            workspace, ["diff", "--name-only", "-z", cleaned_ref, "--"]
        )
        tracked_paths = (
            _decode_z_paths(diff_proc.stdout) if diff_proc.returncode == 0 else []
        )
    elif has_head:
        diff_proc = _run_git(workspace, ["diff", "--name-only", "-z", "HEAD", "--"])
        tracked_paths = (
            _decode_z_paths(diff_proc.stdout) if diff_proc.returncode == 0 else []
        )
    else:
        unstaged = _run_git(workspace, ["diff", "--name-only", "-z", "--"])
        staged = _run_git(workspace, ["diff", "--cached", "--name-only", "-z", "--"])
        tracked_paths = _decode_z_paths(unstaged.stdout) + _decode_z_paths(
            staged.stdout
        )

    untracked_paths: list[str] = []
    if include_untracked:
        ls_proc = _run_git(
            workspace, ["ls-files", "--others", "--exclude-standard", "-z"]
        )
        if ls_proc.returncode == 0:
            untracked_paths = _decode_z_paths(ls_proc.stdout)

    def _keep(rel_path: str) -> bool:
        return bool(rel_path) and not any(
            rel_path == prefix.rstrip("/") or rel_path.startswith(prefix)
            for prefix in ignore_prefixes
        )

    tracked_filtered = sorted({p for p in tracked_paths if _keep(p)})
    untracked_filtered = sorted({p for p in untracked_paths if _keep(p)})
    all_changed = sorted(set(tracked_filtered) | set(untracked_filtered))

    return {
        "ok": True,
        "git_head": git_head,
        "tracked_files": tracked_filtered,
        "untracked_files": untracked_filtered,
        "changed_files": all_changed,
    }


def validate_ears_evidence(
    ears_refs: list[str], evidence_payload: Any
) -> dict[str, Any]:
    """Check grounded execution evidence for every EARS requirement on a step."""
    if not ears_refs:
        return {
            "valid": False,
            "error_code": "MISSING_STEP_EARS_REFS",
            "message": "Step declares no ears_refs for verification.",
            "results": [],
        }
    if not isinstance(evidence_payload, dict):
        return {
            "valid": False,
            "error_code": "INVALID_EVIDENCE_FORMAT",
            "message": "Evidence JSON must map EARS IDs to check objects.",
            "results": [],
        }

    results: list[dict[str, Any]] = []
    first_error: str | None = None
    first_msg: str | None = None

    for req_id in ears_refs:
        entry = evidence_payload.get(req_id)
        if not isinstance(entry, dict):
            results.append(
                {
                    "ears_id": req_id,
                    "passed": False,
                    "error_code": "MISSING_EARS_EVIDENCE",
                    "reason": f"Missing evidence entry for {req_id}",
                }
            )
            if first_error is None:
                first_error = "MISSING_EARS_EVIDENCE"
                first_msg = f"Missing evidence entry for {req_id}"
            continue

        cmd = str(entry.get("command") or entry.get("check") or "").strip()
        exit_code = entry.get("exit_code")
        observed = str(entry.get("observed") or "").strip()

        if not cmd:
            results.append(
                {
                    "ears_id": req_id,
                    "passed": False,
                    "error_code": "MISSING_EARS_EVIDENCE",
                    "reason": f"Evidence for {req_id} missing command/check",
                }
            )
            if first_error is None:
                first_error = "MISSING_EARS_EVIDENCE"
                first_msg = f"Evidence for {req_id} missing command/check"
            continue

        if not isinstance(exit_code, int) or isinstance(exit_code, bool):
            results.append(
                {
                    "ears_id": req_id,
                    "passed": False,
                    "error_code": "MISSING_EARS_EVIDENCE",
                    "reason": f"Evidence for {req_id} missing integer exit_code",
                }
            )
            if first_error is None:
                first_error = "MISSING_EARS_EVIDENCE"
                first_msg = f"Evidence for {req_id} missing integer exit_code"
            continue

        if exit_code != 0:
            results.append(
                {
                    "ears_id": req_id,
                    "passed": False,
                    "error_code": "FAILED_EARS_CHECK",
                    "reason": f"Check for {req_id} exited with code {exit_code}",
                }
            )
            if first_error is None:
                first_error = "FAILED_EARS_CHECK"
                first_msg = f"Check for {req_id} exited with code {exit_code}"
            continue

        if len(observed) < 10 or observed.casefold() in _TRIVIAL_OBSERVED_VALUES:
            results.append(
                {
                    "ears_id": req_id,
                    "passed": False,
                    "error_code": "MISSING_EARS_EVIDENCE",
                    "reason": f"Observed output for {req_id} is missing or non-specific",
                }
            )
            if first_error is None:
                first_error = "MISSING_EARS_EVIDENCE"
                first_msg = f"Observed output for {req_id} is missing or non-specific"
            continue

        results.append(
            {
                "ears_id": req_id,
                "passed": True,
                "command": cmd,
                "exit_code": exit_code,
                "observed": observed,
            }
        )

    return {
        "valid": first_error is None,
        "error_code": first_error,
        "message": first_msg or "All EARS checks verified.",
        "results": results,
    }


def verify_step_diff(
    session: dict[str, Any],
    *,
    step_id: str,
    workspace: pathlib.Path,
    evidence_payload: Any,
    base_ref: str | None = None,
    scope: str = "step",
    include_untracked: bool = True,
    allow_empty_diff: bool = False,
    dep_check: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify git diff scope, spec integrity, wave locks, and EARS evidence."""
    if not session.get("intent_confirmed"):
        return {
            "passed": False,
            "error_code": "INTENT_NOT_CONFIRMED",
            "message": "Intent must be confirmed before diff verification.",
        }
    if session.get("plan_stale") or session.get("discovery_stale"):
        return {
            "passed": False,
            "error_code": "STALE_SESSION_STATE",
            "message": "Plan or discovery is stale; rerun plan-search before verify-diff.",
        }
    if not session.get("skill_selection_confirmed"):
        return {
            "passed": False,
            "error_code": "SELECTION_NOT_CONFIRMED",
            "message": "Skill selection must be explicitly confirmed before verification.",
        }

    steps = session.get("plan_steps", [])
    if dep_check is None:
        dep_check = _load_session_planner().validate_plan_dependencies(steps)
    if not dep_check.get("valid"):
        return {
            "passed": False,
            "error_code": "INVALID_PLAN_DAG",
            "message": "Plan dependency graph is invalid.",
        }

    waves_info = compute_dependency_waves(steps, dep_check)
    step_wave = waves_info["step_wave"]
    by_id = {str(st.get("id", "")).strip(): st for st in steps}
    if step_id not in by_id:
        return {
            "passed": False,
            "error_code": "STEP_NOT_FOUND",
            "message": f"Step not found in plan: {step_id}",
        }

    wave_state = session.get("wave_state") or {}
    active_wave = int(wave_state.get("active_wave", 1))
    target_wave = int(step_wave.get(step_id, 0))
    if target_wave != active_wave:
        return {
            "passed": False,
            "error_code": "WAVE_LOCKED",
            "message": f"Step {step_id!r} belongs to wave {target_wave}, but active wave is {active_wave}.",
            "step_id": step_id,
            "step_wave": target_wave,
            "active_wave": active_wave,
        }

    # If specs were written to disk, verify they are neither stale nor tampered.
    artifacts = session.get("spec_artifacts") or {}
    if artifacts.get("file_hashes"):
        integrity = check_spec_integrity(session, workspace_root=workspace)
        if not integrity["valid"]:
            code = (
                "SPEC_ARTIFACT_STALE"
                if integrity["status"] == "stale_revision"
                else "SPEC_ARTIFACT_TAMPERED"
            )
            return {
                "passed": False,
                "error_code": code,
                "message": f"Spec artifact integrity check failed ({integrity['status']}).",
                "integrity": integrity,
            }

    step = by_id[step_id]
    glob_check = validate_file_globs(step.get("files"), allow_empty=False)
    if not glob_check["valid"]:
        return {
            "passed": False,
            "error_code": "MISSING_STEP_FILE_GLOBS",
            "message": "; ".join(glob_check["errors"]),
        }
    step_globs = glob_check["globs"]

    if scope == "wave":
        allowed_globs: list[str] = []
        wave_step_ids = waves_info["waves"][active_wave - 1]
        for wsid in wave_step_ids:
            wg = validate_file_globs(by_id[wsid].get("files"), allow_empty=False)
            if wg["valid"]:
                for pat in wg["globs"]:
                    if pat not in allowed_globs:
                        allowed_globs.append(pat)
    else:
        allowed_globs = step_globs

    git_info = collect_git_changed_files(
        workspace, base_ref=base_ref, include_untracked=include_untracked
    )
    if not git_info["ok"]:
        return {
            "passed": False,
            "error_code": git_info["error_code"],
            "message": git_info["message"],
        }

    changed_files = git_info["changed_files"]
    out_of_scope = [f for f in changed_files if not match_any_glob(f, allowed_globs)]
    if out_of_scope:
        return {
            "passed": False,
            "error_code": "DRIFT_OUT_OF_SCOPE_FILES",
            "message": "Modified or untracked files fall outside declared scope globs.",
            "step_id": step_id,
            "wave": active_wave,
            "scope": scope,
            "allowed_globs": allowed_globs,
            "changed_files": changed_files,
            "out_of_scope_files": out_of_scope,
            "git_head": git_info["git_head"],
        }

    step_matched = [f for f in changed_files if match_any_glob(f, step_globs)]
    if not step_matched and not allow_empty_diff:
        return {
            "passed": False,
            "error_code": "EMPTY_STEP_DIFF",
            "message": "No changed files matched the step's declared files globs.",
            "step_id": step_id,
            "wave": active_wave,
            "step_globs": step_globs,
            "changed_files": changed_files,
            "git_head": git_info["git_head"],
        }

    ears_refs = [
        str(r).strip() for r in (step.get("ears_refs") or []) if str(r).strip()
    ]
    ears_check = validate_ears_evidence(ears_refs, evidence_payload)
    if not ears_check["valid"]:
        return {
            "passed": False,
            "error_code": ears_check["error_code"],
            "message": ears_check["message"],
            "step_id": step_id,
            "wave": active_wave,
            "step_matched_files": step_matched,
            "out_of_scope_files": [],
            "ears_results": ears_check["results"],
            "git_head": git_info["git_head"],
        }

    return {
        "passed": True,
        "error_code": None,
        "message": f"Step {step_id!r} passed diff scope and EARS evidence gates.",
        "step_id": step_id,
        "wave": active_wave,
        "scope": scope,
        "git_head": git_info["git_head"],
        "changed_files": changed_files,
        "step_matched_files": step_matched,
        "out_of_scope_files": [],
        "ears_results": ears_check["results"],
    }


def _static_glob_prefix(pattern: str) -> str | None:
    """Return static leading directory path before first wildcard segment."""
    parts = pattern.split("/")[:-1]
    static: list[str] = []
    for part in parts:
        if any(ch in part for ch in ("*", "?", "[", "**")):
            break
        static.append(part)
    return "/".join(static) if static else None


def collect_scoped_workspace_files(
    workspace: pathlib.Path,
    globs: list[str],
    *,
    max_files: int = MAX_WORKSPACE_MATCHES,
) -> tuple[list[str], bool]:
    """Walk workspace safely (no symlinks/junctions) and return matching files."""
    if _is_link_or_reparse(workspace) or not workspace.is_dir() or not globs:
        return [], False

    skip_dirs = frozenset(
        {
            ".git",
            ".hg",
            ".svn",
            "node_modules",
            "__pycache__",
            ".venv",
            "venv",
            ".skill-pilot",
            ".ruff_cache",
            ".pytest_cache",
            ".mypy_cache",
            "dist",
            "build",
            "target",
            ".scratch",
            "_archive",
            "graphify-out",
            "_tools",
        }
    )

    compiled: list[re.Pattern[str]] = []
    walk_roots: list[pathlib.Path] = []
    need_full_root = False
    for pattern in globs:
        compiled.append(compile_safe_glob(pattern))
        prefix = _static_glob_prefix(pattern)
        if prefix is None:
            need_full_root = True
        else:
            cand = workspace / prefix
            if cand.is_dir() and not _is_link_or_reparse(cand):
                walk_roots.append(cand)

    roots = [workspace] if need_full_root else list(dict.fromkeys(walk_roots))
    if not roots:
        return [], False

    matched: list[str] = []
    seen: set[str] = set()
    truncated = False

    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            cur_dir = pathlib.Path(dirpath)
            kept_dirs: list[str] = []
            for d in sorted(dirnames):
                if d in skip_dirs:
                    continue
                cand = cur_dir / d
                if not _is_link_or_reparse(cand):
                    kept_dirs.append(d)
            dirnames[:] = kept_dirs

            for fname in sorted(filenames):
                fpath = cur_dir / fname
                if _is_link_or_reparse(fpath):
                    continue
                rel = normalize_rel_posix_path(fpath.relative_to(workspace).as_posix())
                if rel in seen:
                    continue
                if any(rx.fullmatch(rel) for rx in compiled):
                    if len(matched) >= max_files:
                        truncated = True
                        return matched, truncated
                    seen.add(rel)
                    matched.append(rel)
    return matched, truncated
