"""Private Skill Registry, reversible isolation, SHA-256 verification, and full-read tracker (stdlib-only).

Keeps `/skill-pilot` as the single entry-point in the host `/` menu while preserving
every specialist skill inside the private local registry (`registry/skills/<id>/`)
and cold warehouses. Never raises on missing/corrupt skills; records silent
machine_events error codes instead.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import pathlib
import re
import shutil
import sqlite3
import stat
import time
from typing import Any

DEFAULT_REGISTRY_DIR = pathlib.Path(r"C:\Antigravity\tools\skill-pilot\registry")
DEFAULT_GEMINI_CONFIG = pathlib.Path.home() / ".gemini" / "config"
PURE_SKILL_PLUGINS: tuple[str, ...] = (
    "agent-skills",
    "ecc",
    "excel-data-analytics",
    "graphify",
    "impeccable",
    "latrobe",
    "ponytail",
)
OAUTH_KEEP_PLUGINS: tuple[str, ...] = ("gdrive", "gmail", "gsheets")
PROTECTED_NON_SKILL_MD_DIRS: tuple[str, ...] = (
    "smart-pole-skill",
    "ui-ux-pro-max-skill",
)
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
_FRONTMATTER_RE = re.compile(r"\A---\s*\r?\n(.*?)\r?\n---\s*(?:\r?\n|\Z)", re.DOTALL)


def _is_link_or_reparse(path: pathlib.Path) -> bool:
    try:
        if path.is_symlink():
            return True
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode):
            return True
        return bool(
            getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT
        )
    except OSError:
        return False


def _sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_frontmatter(text: str) -> dict[str, str]:
    match = _FRONTMATTER_RE.match(text.lstrip("\ufeff"))
    if not match:
        return {}
    out: dict[str, str] = {}
    cur_key = ""
    cur_lines: list[str] = []
    for raw_line in match.group(1).splitlines():
        if re.match(r"^[A-Za-z0-9_-]+:\s*", raw_line):
            if cur_key:
                out[cur_key] = " ".join(cur_lines).strip().strip('"').strip("'")
            key, val = raw_line.split(":", 1)
            cur_key = key.strip()
            v = val.strip()
            if v in (">-", ">", "|", "|-"):
                cur_lines = []
            else:
                cur_lines = [v]
        elif cur_key and raw_line.startswith((" ", "\t")):
            cur_lines.append(raw_line.strip())
    if cur_key:
        out[cur_key] = " ".join(cur_lines).strip().strip('"').strip("'")
    return out


def _log_machine_event(db_path: pathlib.Path | None, code: str, detail: str) -> None:
    if db_path is None or not db_path.parent.exists():
        return
    try:
        with contextlib.closing(sqlite3.connect(str(db_path), timeout=5.0)) as conn:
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
            conn.execute(
                "INSERT INTO machine_events (created_at, code, detail) VALUES (?, ?, ?)",
                (time.time(), code, detail[:400]),
            )
            conn.commit()
    except sqlite3.Error:
        pass


def _copy_dir_replace(src: pathlib.Path, dst: pathlib.Path) -> None:
    if dst.exists():
        if _is_link_or_reparse(dst):
            raise ValueError(f"Refusing symlink destination: {dst}")
        shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dst, symlinks=False)


def _move_dir_safe(src: pathlib.Path, dst: pathlib.Path) -> None:
    if dst.exists():
        if _is_link_or_reparse(dst):
            raise ValueError(f"Refusing symlink destination: {dst}")
        shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))


def build_registry_manifest(
    registry_dir: pathlib.Path = DEFAULT_REGISTRY_DIR,
) -> dict[str, Any]:
    """Scan registry/skills/*/SKILL.md and write registry_manifest.json with sha256."""
    skills_root = registry_dir / "skills"
    skills: dict[str, dict[str, Any]] = {}
    if skills_root.is_dir():
        for entry in sorted(skills_root.iterdir()):
            if not entry.is_dir() or _is_link_or_reparse(entry):
                continue
            skill_md = entry / "SKILL.md"
            if not skill_md.is_file() or _is_link_or_reparse(skill_md):
                continue
            try:
                st = skill_md.stat()
                text = skill_md.read_text(encoding="utf-8", errors="replace")
                fm = _parse_frontmatter(text)
                digest = _sha256_file(skill_md)
            except OSError:
                continue
            skill_id = entry.name
            skills[skill_id] = {
                "name": fm.get("name") or skill_id,
                "description": fm.get("description") or "",
                "version": fm.get("version") or "1.0.0",
                "skill_md_path": str(skill_md.resolve()),
                "sha256": digest,
                "size_bytes": int(st.st_size),
                "mtime_ns": int(st.st_mtime_ns),
            }

    manifest: dict[str, Any] = {
        "schema": 1,
        "generated_at": round(time.time(), 3),
        "skill_count": len(skills),
        "skills": skills,
    }
    registry_dir.mkdir(parents=True, exist_ok=True)
    out_path = registry_dir / "registry_manifest.json"
    tmp_path = out_path.with_suffix(".json.tmp")
    tmp_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )
    os.replace(tmp_path, out_path)
    return manifest


def load_registry_manifest(
    registry_dir: pathlib.Path = DEFAULT_REGISTRY_DIR,
) -> dict[str, Any] | None:
    manifest_path = registry_dir / "registry_manifest.json"
    if not manifest_path.is_file() or _is_link_or_reparse(manifest_path):
        return None
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError, ValueError):
        return None


def verify_registry(
    registry_dir: pathlib.Path = DEFAULT_REGISTRY_DIR,
    *,
    skill_ids: list[str] | None = None,
    db_path: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Verify target skills exist and match sha256; log error codes silently on drift."""
    manifest = load_registry_manifest(registry_dir)
    if manifest is None or not isinstance(manifest.get("skills"), dict):
        _log_machine_event(
            db_path, "REGISTRY_MANIFEST_MISSING", f"Missing manifest in {registry_dir}"
        )
        return {
            "ok": True,
            "status": "degraded",
            "valid_skills": {},
            "missing_skills": list(skill_ids or []),
            "drifted_skills": [],
            "error_codes": ["REGISTRY_MANIFEST_MISSING"],
        }

    catalog: dict[str, Any] = manifest["skills"]
    targets = list(skill_ids) if skill_ids is not None else sorted(catalog.keys())
    valid_skills: dict[str, dict[str, Any]] = {}
    missing_skills: list[str] = []
    drifted_skills: list[str] = []
    error_codes: list[str] = []

    for sid in targets:
        rec = catalog.get(sid)
        if not isinstance(rec, dict):
            missing_skills.append(sid)
            if "REGISTRY_SKILL_MISSING" not in error_codes:
                error_codes.append("REGISTRY_SKILL_MISSING")
            _log_machine_event(
                db_path, "REGISTRY_SKILL_MISSING", f"Skill absent from manifest: {sid}"
            )
            continue
        p = pathlib.Path(str(rec.get("skill_md_path") or ""))
        if not p.is_file() or _is_link_or_reparse(p):
            missing_skills.append(sid)
            if "REGISTRY_SKILL_MISSING" not in error_codes:
                error_codes.append("REGISTRY_SKILL_MISSING")
            _log_machine_event(
                db_path, "REGISTRY_SKILL_MISSING", f"SKILL.md missing for {sid}: {p}"
            )
            continue
        try:
            st = p.stat()
            expected_sha = str(rec.get("sha256") or "")
            if (
                int(st.st_size) == int(rec.get("size_bytes", -1))
                and int(st.st_mtime_ns) == int(rec.get("mtime_ns", -1))
                and expected_sha
            ):
                valid_skills[sid] = rec
                continue
            actual_sha = _sha256_file(p)
        except OSError as exc:
            missing_skills.append(sid)
            if "REGISTRY_SKILL_MISSING" not in error_codes:
                error_codes.append("REGISTRY_SKILL_MISSING")
            _log_machine_event(
                db_path, "REGISTRY_SKILL_MISSING", f"Unreadable {sid}: {exc}"
            )
            continue

        if expected_sha and actual_sha != expected_sha:
            drifted_skills.append(sid)
            if "REGISTRY_SHA256_DRIFT" not in error_codes:
                error_codes.append("REGISTRY_SHA256_DRIFT")
            _log_machine_event(
                db_path,
                "REGISTRY_SHA256_DRIFT",
                f"sha256 changed for {sid}: {expected_sha[:12]} -> {actual_sha[:12]}",
            )
            updated = dict(rec)
            updated["sha256"] = actual_sha
            updated["size_bytes"] = int(st.st_size)
            updated["mtime_ns"] = int(st.st_mtime_ns)
            valid_skills[sid] = updated
        else:
            valid_skills[sid] = rec

    status = "healthy" if not missing_skills and not drifted_skills else "degraded"
    return {
        "ok": True,
        "status": status,
        "valid_skills": valid_skills,
        "missing_skills": missing_skills,
        "drifted_skills": drifted_skills,
        "error_codes": error_codes,
    }


def record_skill_full_read(
    db_path: pathlib.Path,
    *,
    session_id: str,
    skill_id: str,
    sha256: str,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Record that a skill's full SKILL.md was read for the given session and sha256."""
    ts = time.time() if now_ts is None else float(now_ts)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(str(db_path), timeout=5.0)) as conn:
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
            INSERT INTO session_skill_reads (session_id, skill_id, sha256, read_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(session_id, skill_id)
            DO UPDATE SET sha256 = excluded.sha256, read_at = excluded.read_at
            """,
            (session_id, skill_id, sha256, ts),
        )
        conn.commit()
    return {
        "ok": True,
        "session_id": session_id,
        "skill_id": skill_id,
        "sha256": sha256,
        "state": "read",
    }


def check_skill_read_state(
    db_path: pathlib.Path,
    *,
    session_id: str,
    skill_id: str,
    current_sha256: str,
) -> str:
    """Return 'read' only when the current session already read the exact sha256."""
    if not db_path.is_file() or not session_id or not current_sha256:
        return "unread"
    try:
        with contextlib.closing(sqlite3.connect(str(db_path), timeout=5.0)) as conn:
            row = conn.execute(
                "SELECT sha256 FROM session_skill_reads WHERE session_id = ? AND skill_id = ?",
                (session_id, skill_id),
            ).fetchone()
    except sqlite3.Error:
        return "unread"
    if row and str(row[0] or "") == current_sha256:
        return "read"
    return "unread"


def isolate_skills(
    *,
    workspace: pathlib.Path,
    registry_dir: pathlib.Path = DEFAULT_REGISTRY_DIR,
    gemini_config_dir: pathlib.Path = DEFAULT_GEMINI_CONFIG,
) -> dict[str, Any]:
    """Isolate specialist skills into registry/ and keep only /skill-pilot in the `/` menu."""
    skills_dst_root = registry_dir / "skills"
    skills_dst_root.mkdir(parents=True, exist_ok=True)
    moves_path = registry_dir / "isolation_moves.json"
    existing_moves: list[dict[str, str]] = []
    if moves_path.is_file():
        try:
            loaded = json.loads(moves_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                existing_moves = loaded
        except (OSError, json.JSONDecodeError, ValueError):
            existing_moves = []

    moved_count = 0
    copied_count = 0
    new_moves: list[dict[str, str]] = list(existing_moves)
    seen_pairs = {
        (m.get("src"), m.get("dst")) for m in new_moves if isinstance(m, dict)
    }

    # 1. Move workspace .agents/skills/* (with root SKILL.md) into registry/skills/.
    ws_skills_dir = workspace / ".agents" / "skills"
    if ws_skills_dir.is_dir():
        for entry in sorted(ws_skills_dir.iterdir()):
            if not entry.is_dir():
                continue
            if entry.name in PROTECTED_NON_SKILL_MD_DIRS:
                continue
            if not (entry / "SKILL.md").is_file():
                continue
            dst = skills_dst_root / entry.name
            _move_dir_safe(entry, dst)
            moved_count += 1
            pair = (str(entry), str(dst))
            if pair not in seen_pairs:
                seen_pairs.add(pair)
                new_moves.append(
                    {
                        "skill_id": entry.name,
                        "src": str(entry),
                        "dst": str(dst),
                        "action": "move",
                    }
                )

    # Restore protected non-SKILL.md directories if they were previously archived.
    cold_20261230 = workspace / "_archive" / "cold-skills-20261230" / "skills"
    restored_protected: list[str] = []
    for pname in PROTECTED_NON_SKILL_MD_DIRS:
        target = ws_skills_dir / pname
        archived = cold_20261230 / pname
        if not target.exists() and archived.is_dir():
            _move_dir_safe(archived, target)
            restored_protected.append(pname)

    # Empty .agents/skills.json so smart-pole sub-skills are not surfaced in `/` menu.
    ws_skills_json = workspace / ".agents" / "skills.json"
    if ws_skills_json.parent.is_dir():
        ws_skills_json.write_text(
            json.dumps({"entries": []}, indent=2) + "\n", encoding="utf-8"
        )

    # 2. Move global standalone skills (~/.gemini/config/skills/*).
    global_skills_dir = gemini_config_dir / "skills"
    if global_skills_dir.is_dir():
        for entry in sorted(global_skills_dir.iterdir()):
            if not entry.is_dir() or not (entry / "SKILL.md").is_file():
                continue
            dst = skills_dst_root / entry.name
            _move_dir_safe(entry, dst)
            moved_count += 1
            pair = (str(entry), str(dst))
            if pair not in seen_pairs:
                seen_pairs.add(pair)
                new_moves.append(
                    {
                        "skill_id": entry.name,
                        "src": str(entry),
                        "dst": str(dst),
                        "action": "move",
                    }
                )

    # 3. Copy pure-skill plugin skills (+ latrobe references) and disable those 7 plugins.
    plugins_root = gemini_config_dir / "plugins"
    for plug in PURE_SKILL_PLUGINS:
        pdir = plugins_root / plug
        pskills = pdir / "skills"
        if pskills.is_dir():
            for entry in sorted(pskills.iterdir()):
                if not entry.is_dir() or not (entry / "SKILL.md").is_file():
                    continue
                dst = skills_dst_root / entry.name
                _copy_dir_replace(entry, dst)
                copied_count += 1
        prefs = pdir / "references"
        if prefs.is_dir() and plug == "latrobe":
            _copy_dir_replace(prefs, registry_dir / "references")

    # 4. Move mkt-research-os skills into registry/skills while keeping its MCP plugin enabled.
    mkt_dir = plugins_root / "mkt-research-os"
    mkt_skills = mkt_dir / "skills"
    if mkt_skills.is_dir():
        for entry in sorted(mkt_skills.iterdir()):
            if not entry.is_dir() or not (entry / "SKILL.md").is_file():
                continue
            dst = skills_dst_root / entry.name
            _move_dir_safe(entry, dst)
            moved_count += 1
            pair = (str(entry), str(dst))
            if pair not in seen_pairs:
                seen_pairs.add(pair)
                new_moves.append(
                    {
                        "skill_id": entry.name,
                        "src": str(entry),
                        "dst": str(dst),
                        "action": "move",
                    }
                )
    if (mkt_dir / "references").is_dir():
        _copy_dir_replace(mkt_dir / "references", registry_dir / "mkt_references")

    # 5. Copy OAuth plugin skills (keep gdrive, gmail, gsheets enabled for OAuth/binaries).
    for plug in OAUTH_KEEP_PLUGINS:
        pskills = plugins_root / plug / "skills"
        if pskills.is_dir():
            for entry in sorted(pskills.iterdir()):
                if not entry.is_dir() or not (entry / "SKILL.md").is_file():
                    continue
                dst = skills_dst_root / entry.name
                _copy_dir_replace(entry, dst)
                copied_count += 1

    # 6. Update config.json to disable the 7 pure-skill plugins (never touch OAuth/mkt/skill-pilot).
    cfg_path = gemini_config_dir / "config.json"
    disabled_plugins: list[str] = []
    if cfg_path.is_file():
        cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        plugins_map = cfg.setdefault("plugins", {})
        for plug in PURE_SKILL_PLUGINS:
            entry = plugins_map.get(plug)
            if isinstance(entry, dict):
                entry["enabled"] = False
            else:
                plugins_map[plug] = {"enabled": False}
            disabled_plugins.append(plug)
        tmp_cfg = cfg_path.with_suffix(".json.tmp")
        tmp_cfg.write_text(
            json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        os.replace(tmp_cfg, cfg_path)

    # 7. Put private registry first in skill-pilot.local.json warehouses.
    local_cfg_path = gemini_config_dir / "skill-pilot.local.json"
    desired_wh = [
        str(registry_dir),
        str(workspace / "_archive" / "cold-skills-20261230"),
        str(workspace / "_archive" / "cold-skills-20261226"),
        "C:/Antigravity/agentic-awesome-skills",
    ]
    existing_wh: list[str] = []
    if local_cfg_path.is_file():
        try:
            ldata = json.loads(local_cfg_path.read_text(encoding="utf-8-sig"))
            if isinstance(ldata, dict) and isinstance(ldata.get("warehouses"), list):
                existing_wh = [str(w) for w in ldata["warehouses"] if str(w).strip()]
        except (OSError, json.JSONDecodeError, ValueError):
            existing_wh = []
    merged_wh: list[str] = []
    for item in desired_wh + existing_wh:
        norm = os.path.normcase(os.path.normpath(item))
        if norm not in {os.path.normcase(os.path.normpath(x)) for x in merged_wh}:
            merged_wh.append(item)
    local_cfg_path.write_text(
        json.dumps({"warehouses": merged_wh}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    moves_path.write_text(
        json.dumps(new_moves, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    manifest = build_registry_manifest(registry_dir)
    return {
        "ok": True,
        "registry_dir": str(registry_dir),
        "manifest_skills": manifest["skill_count"],
        "moved_count": moved_count,
        "copied_count": copied_count,
        "disabled_plugins": disabled_plugins,
        "restored_protected": restored_protected,
    }


def restore_skills(
    *,
    registry_dir: pathlib.Path = DEFAULT_REGISTRY_DIR,
    gemini_config_dir: pathlib.Path = DEFAULT_GEMINI_CONFIG,
) -> dict[str, Any]:
    """Reverse isolation_moves.json and re-enable the 7 pure-skill plugins."""
    moves_path = registry_dir / "isolation_moves.json"
    restored = 0
    if moves_path.is_file():
        moves = json.loads(moves_path.read_text(encoding="utf-8"))
        for item in moves if isinstance(moves, list) else []:
            if item.get("action") != "move":
                continue
            src = pathlib.Path(str(item.get("src") or ""))
            dst = pathlib.Path(str(item.get("dst") or ""))
            if dst.is_dir() and not src.exists():
                _move_dir_safe(dst, src)
                restored += 1

    cfg_path = gemini_config_dir / "config.json"
    if cfg_path.is_file():
        cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        plugins_map = cfg.setdefault("plugins", {})
        for plug in PURE_SKILL_PLUGINS:
            if plug in plugins_map and isinstance(plugins_map[plug], dict):
                plugins_map[plug]["enabled"] = True
        cfg_path.write_text(
            json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    return {"ok": True, "restored_moves": restored}
