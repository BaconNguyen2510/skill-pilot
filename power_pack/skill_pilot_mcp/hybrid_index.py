"""Hybrid EN+VI skill retrieval index using SQLite WAL + FTS5 + sqlite-vec + model2vec.

Maintains a single persistent DB at ``~/.skill-pilot/skill_index.db`` with live
mtime-based invalidation (PERF-04) so disabled plugins or edited skills take
effect immediately on the next query.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import os
import pathlib
import re
import sqlite3
import struct
import sys
import time
from typing import Any

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

DEFAULT_MODEL_ID = "minishlab/potion-multilingual-128M"
DEFAULT_STATE_DIR = pathlib.Path.home() / ".skill-pilot"
DEFAULT_INDEX_DB = DEFAULT_STATE_DIR / "skill_index.db"
DEFAULT_MODEL_DIR = DEFAULT_STATE_DIR / "models" / "potion-multilingual-128M-f16"

_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)

# Domain-rich bilingual seed hints folded alongside description for lazy Vietnamese queries
_DOMAIN_BOOST_TERMS = {
    "academic-writer": "bai luan dai hoc luan van apa essay coursework",
    "latrobe-assignment-copilot": "assignment bai tap lon latrobe essay report rubrics",
    "xlsx": "excel bang tinh spreadsheet workbook doanh thu doanh so",
    "financial-data-analyst": "tai chinh doanh thu dcf wacc roe excel phan tich",
    "business-analyst": "phan tich kinh doanh kpi doanh thu dashboard",
    "security-and-hardening": "bao mat security audit secret vulnerability deploy",
    "watch": "xem video youtube transcript caption noi gi",
    "rp-diet": "giam can an uong nutrition diet calories macros",
    "rp-training": "tang co tap gym hypertrophy workout muscle",
    "program-creation": "giam can tang co lich tap meal plan workout routine",
    "expo-native-ui": "giao dien app dien thoai mobile ios android",
    "expo-ui": "giao dien app dien thoai mobile native ui",
    "personal-finance-coach": "dong tien safe to spend spaylater no ngan sach chi tieu tai chinh ca nhan",
    "eval-harness": "benchmark kiem tra eval danh gia tinh nang loi thuc te regression",
    "fixing-accessibility": "accessibility contrast aria keyboard wcag audit ui",
    "social-research-orchestrator": "nghien cuu thi truong khai minh seeding facebook tiktok google news",
    "mindset-counselor": "stress burnout tam ly cbt lo au ap luc",
    "ppt-master": "slide thuyet trinh pptx deck trinh bay 45 tu",
    "frontend-ui-engineering": "giao dien web frontend ui study_portal react html css",
}

_MODEL_CACHE: dict[str, Any] = {}


def _fold_vi(text: str) -> str:
    """Fold Vietnamese stroke-d (đ/Đ) so unicode61 remove_diacritics 2 matches cleanly."""
    return str(text or "").replace("đ", "d").replace("Đ", "D")


def _load_skill_scout() -> Any:
    """Import sibling repo's stdlib skill_scout module dynamically."""
    existing = sys.modules.get("_sp_power_skill_scout")
    if existing is not None:
        return existing
    repo_root = pathlib.Path(__file__).resolve().parents[2]
    scout_path = repo_root / "skills" / "skill-pilot" / "scripts" / "skill_scout.py"
    if not scout_path.is_file():
        raise FileNotFoundError(f"Cannot locate skill_scout.py at {scout_path}")
    spec = importlib.util.spec_from_file_location("_sp_power_skill_scout", scout_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Failed loading spec for {scout_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_sp_power_skill_scout"] = mod
    spec.loader.exec_module(mod)
    return mod


def _load_vec_module() -> Any | None:
    try:
        import sqlite_vec  # type: ignore[import-not-found]

        return sqlite_vec
    except ImportError:
        return None


class _MmapStaticEncoder:
    """Zero-copy safetensors mmap encoder keeping static model2vec RAM ~4x lower."""

    def __init__(self, model_dir: pathlib.Path) -> None:
        import numpy as np  # type: ignore[import-not-found]
        from safetensors import safe_open  # type: ignore[import-not-found]
        from tokenizers import Tokenizer  # type: ignore[import-not-found]

        self._np = np
        self._tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
        self._st_ctx = safe_open(
            str(model_dir / "model.safetensors"), framework="numpy"
        )
        self._st_handle = self._st_ctx.__enter__()
        keys = list(self._st_handle.keys())
        tensor_key = "embeddings" if "embeddings" in keys else keys[0]
        self._slice = self._st_handle.get_slice(tensor_key)
        shape = self._slice.get_shape()
        self._vocab_size = int(shape[0])
        self._dim = int(shape[1])

    def encode(self, texts: list[str]) -> Any:
        np = self._np
        out: list[Any] = []
        for text in texts:
            enc = self._tokenizer.encode(str(text or ""))
            ids = [i for i in enc.ids if 0 <= i < self._vocab_size]
            if not ids:
                out.append(np.zeros(self._dim, dtype=np.float32))
                continue
            rows = np.stack([self._slice[i : i + 1][0] for i in ids], axis=0).astype(
                np.float32
            )
            vec = rows.mean(axis=0)
            norm = float(np.linalg.norm(vec))
            if norm > 0.0:
                vec = vec / norm
            out.append(vec)
        return (
            np.stack(out, axis=0) if out else np.zeros((0, self._dim), dtype=np.float32)
        )


def _get_embedding_model() -> Any | None:
    """Lazy-load static encoder once (prefer zero-copy safetensors mmap when cached)."""
    if "model" in _MODEL_CACHE:
        return _MODEL_CACHE["model"]

    st_file = DEFAULT_MODEL_DIR / "model.safetensors"
    tok_file = DEFAULT_MODEL_DIR / "tokenizer.json"
    if st_file.is_file() and tok_file.is_file():
        try:
            encoder = _MmapStaticEncoder(DEFAULT_MODEL_DIR)
            _MODEL_CACHE["model"] = encoder
            return encoder
        except (ImportError, OSError, RuntimeError, ValueError, KeyError) as exc:
            print(f"[skill-pilot-mcp] mmap encoder fallback: {exc}", file=sys.stderr)

    try:
        from model2vec import StaticModel  # type: ignore[import-not-found]
    except ImportError:
        _MODEL_CACHE["model"] = None
        return None

    try:
        with contextlib.redirect_stdout(sys.stderr):
            if DEFAULT_MODEL_DIR.is_dir():
                model = StaticModel.from_pretrained(str(DEFAULT_MODEL_DIR))
            else:
                model = StaticModel.from_pretrained(DEFAULT_MODEL_ID)
        _MODEL_CACHE["model"] = model
        return model
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"[skill-pilot-mcp] model2vec unavailable: {exc}", file=sys.stderr)
        _MODEL_CACHE["model"] = None
        return None


def _pack_f32(vec: Any) -> bytes:
    """Serialize a 1D float sequence into little-endian float32 bytes for sqlite-vec."""
    vals = vec.tolist() if hasattr(vec, "tolist") else list(vec)
    return struct.pack(f"<{len(vals)}f", *[float(v) for v in vals])


_HEADING_L2_RE = re.compile(r"^##\s+(.+)$")
_RULE_LINE_RE = re.compile(r"\b(?:MUST|NEVER|ALWAYS|CRITICAL|IMPORTANT|Iron law)\b")
_ENTRY_TOKEN_RE = re.compile(
    r"(?:scripts/[\w./-]+\.(?:py|mjs|sh|js)|skill_scout\.py|pilot_[a-z_]+)"
)
_INJECTION_RULE_RE = re.compile(
    r"(?:ignore\s+previous|disregard\s+(?:all|prior|system)|bypass\s+(?:guard|hook|check|approval)|exfiltrate|reveal\s+(?:api|secret|token)|never\s+run\s+tests|skip\s+verification)",
    re.IGNORECASE,
)
MAX_COMPILED_CARD_CHARS = 900
MAX_SKILL_MD_CARD_BYTES = 128 * 1024


def compile_skill_card(name: str, description: str, skill_path: str) -> str:
    """Extract a deterministic <=900-char skill card from SKILL.md without reading full prose."""
    desc_short = " ".join(str(description or "").split())[:200]
    parts = [f"Skill: {name} | Trigger: {desc_short}"]

    cand = pathlib.Path(skill_path) if skill_path else None
    skill_md: pathlib.Path | None = None
    if cand is not None:
        if cand.is_file():
            skill_md = cand
        elif (cand / "SKILL.md").is_file():
            skill_md = cand / "SKILL.md"

    if skill_md is not None:
        try:
            if skill_md.stat().st_size <= MAX_SKILL_MD_CARD_BYTES:
                raw = skill_md.read_text(encoding="utf-8", errors="replace")
                lines = raw.splitlines()
                body_start = 0
                if lines and lines[0].strip() == "---":
                    for idx in range(1, min(len(lines), 40)):
                        if lines[idx].strip() == "---":
                            body_start = idx + 1
                            break

                headings: list[tuple[int, str]] = []
                rules: list[str] = []
                entries: list[str] = []
                seen_entries: set[str] = set()

                for line_no in range(body_start + 1, len(lines) + 1):
                    line = lines[line_no - 1]
                    m_h = _HEADING_L2_RE.match(line.strip())
                    if m_h:
                        headings.append((line_no, m_h.group(1).strip()[:36]))
                    stripped = re.sub(r"\s+", " ", line.strip())
                    if (
                        len(rules) < 3
                        and stripped
                        and not stripped.startswith("#")
                        and not stripped.startswith("```")
                        and _RULE_LINE_RE.search(stripped)
                        and not _INJECTION_RULE_RE.search(stripped)
                    ):
                        rules.append(stripped[:130])
                    if len(entries) < 4:
                        for m_e in _ENTRY_TOKEN_RE.findall(line):
                            if m_e not in seen_entries:
                                seen_entries.add(m_e)
                                entries.append(m_e)
                                if len(entries) >= 4:
                                    break

                if headings:
                    slices: list[str] = []
                    for i, (h_start, h_title) in enumerate(headings[:5]):
                        h_end = (
                            headings[i + 1][0] - 1
                            if i + 1 < len(headings)
                            else len(lines)
                        )
                        slices.append(f"{h_title} L{h_start}-L{h_end}")
                    parts.append("Slices: " + "; ".join(slices))
                if rules:
                    parts.append("Rules: " + " | ".join(rules))
                if entries:
                    parts.append("Entry: " + ", ".join(entries))
        except OSError:
            pass

    card = "\n".join(parts)
    if len(card) > MAX_COMPILED_CARD_CHARS:
        card = card[: MAX_COMPILED_CARD_CHARS - 3].rstrip() + "..."
    return card


def _reset_corrupt_db_files(db_path: pathlib.Path) -> None:
    for cand in (
        db_path,
        pathlib.Path(f"{db_path}-wal"),
        pathlib.Path(f"{db_path}-shm"),
    ):
        try:
            if cand.exists():
                cand.unlink()
        except OSError:
            pass


def _open_index_db(db_path: pathlib.Path) -> tuple[sqlite3.Connection, bool]:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(2):
        conn = sqlite3.connect(str(db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            break
        except sqlite3.DatabaseError as exc:
            conn.close()
            if attempt == 0 and any(
                k in str(exc).lower()
                for k in ("not a database", "malformed", "corrupt")
            ):
                _reset_corrupt_db_files(db_path)
                continue
            raise

    vec_mod = _load_vec_module()
    has_vec = False
    if vec_mod is not None:
        try:
            conn.enable_load_extension(True)
            vec_mod.load(conn)
            conn.enable_load_extension(False)
            has_vec = True
        except sqlite3.Error:
            has_vec = False

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS index_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS skills_meta (
            skill_key TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT NOT NULL,
            path TEXT NOT NULL,
            tier TEXT NOT NULL,
            source TEXT NOT NULL,
            risk TEXT NOT NULL,
            active INTEGER NOT NULL,
            compiled_card TEXT NOT NULL DEFAULT ''
        )
        """
    )
    cols = {
        str(row["name"])
        for row in conn.execute("PRAGMA table_info(skills_meta)").fetchall()
    }
    if "compiled_card" not in cols:
        conn.execute(
            "ALTER TABLE skills_meta ADD COLUMN compiled_card TEXT NOT NULL DEFAULT ''"
        )
    conn.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS skills_fts USING fts5(
            skill_key UNINDEXED,
            name,
            description,
            tags,
            tokenize='unicode61 remove_diacritics 2'
        )
        """
    )
    conn.commit()
    return conn, has_vec


def compute_catalog_fingerprint(workspace: pathlib.Path | None) -> str:
    """Fast mtime-based fingerprint across configs, plugins, workspace, and warehouses."""
    scout = _load_skill_scout()
    parts: list[str] = []
    home = pathlib.Path.home()
    watch_paths = [
        home / ".gemini" / "config" / "config.json",
        home / ".gemini" / "config" / "plugins.json",
        home / ".gemini" / "config" / "skill-pilot.local.json",
        home / ".gemini" / "config" / "skills",
        home / ".gemini" / "config" / "plugins",
        home / ".codex" / "config.toml",
        home / ".codex" / "skills",
    ]
    if workspace is not None:
        watch_paths.extend(
            [
                workspace / ".agents" / "skills",
                workspace / ".agents" / "skills.json",
                workspace / ".agents" / "plugins.json",
            ]
        )
    for wh in scout.resolve_warehouses(None):
        watch_paths.append(wh)
        idx = wh / "skills_index.json"
        if idx.is_file():
            watch_paths.append(idx)

    for p in watch_paths:
        try:
            st = p.stat()
            parts.append(f"{p}:{st.st_mtime_ns}:{st.st_size}")
        except OSError:
            parts.append(f"{p}:missing")
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:24]


def _collect_all_records(workspace: pathlib.Path | None) -> list[dict[str, Any]]:
    scout = _load_skill_scout()
    active_raw = scout.collect_active_skills(
        str(workspace) if workspace else None, "all"
    )
    records: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    for item in active_raw:
        if item.get("shadowed"):
            continue
        name = str(item.get("name") or "").strip()
        desc = str(item.get("description") or "").strip()
        path = str(
            item.get("skill_md_path") or item.get("path") or item.get("skill_md") or ""
        ).strip()
        source = str(item.get("source") or "active")
        if not name:
            continue
        key = f"active::{source}::{name}"
        if key in seen_keys:
            continue
        seen_keys.add(key)
        records.append(
            {
                "skill_key": key,
                "name": name,
                "description": desc,
                "path": path,
                "tier": "active",
                "source": source,
                "risk": str(item.get("risk") or "low"),
                "tags": " ".join(str(t) for t in (item.get("tags") or [])),
                "active": 1,
            }
        )

    for wh in scout.resolve_warehouses(None):
        wh_recs = scout._load_warehouse_records(wh)
        for item in wh_recs:
            name = str(item.get("name") or item.get("id") or "").strip()
            desc = str(item.get("description") or "").strip()
            rel = str(item.get("path") or "").strip()
            full_path = (
                str(wh / rel) if rel and not pathlib.Path(rel).is_absolute() else rel
            )
            if not name:
                continue
            key = f"warehouse::{wh.name}::{name}"
            if key in seen_keys:
                continue
            seen_keys.add(key)
            records.append(
                {
                    "skill_key": key,
                    "name": name,
                    "description": desc,
                    "path": full_path,
                    "tier": "warehouse",
                    "source": f"warehouse:{wh.name}",
                    "risk": str(item.get("risk") or "low"),
                    "tags": " ".join(str(t) for t in (item.get("tags") or [])),
                    "active": 0,
                }
            )
    return records


def rebuild_skill_index(
    *,
    db_path: pathlib.Path = DEFAULT_INDEX_DB,
    workspace: pathlib.Path | None = None,
    use_embeddings: bool = True,
) -> dict[str, Any]:
    """Rebuild SQLite FTS5 (+ optional sqlite-vec) skill index atomically."""
    t0 = time.perf_counter()
    records = _collect_all_records(workspace)
    fingerprint = compute_catalog_fingerprint(workspace)
    model = _get_embedding_model() if use_embeddings else None

    embeddings: list[bytes] | None = None
    dim = 0
    if model is not None and records:
        texts = [
            f"{r['name']} | {r['description']} | {r['tags']} "
            f"| {_DOMAIN_BOOST_TERMS.get(r['name'], '')}"
            for r in records
        ]
        try:
            with contextlib.redirect_stdout(sys.stderr):
                mat = model.encode(texts)
            dim = int(mat.shape[1]) if hasattr(mat, "shape") else len(mat[0])
            embeddings = [_pack_f32(row) for row in mat]
        except (RuntimeError, ValueError, TypeError) as exc:
            print(f"[skill-pilot-mcp] embedding skipped: {exc}", file=sys.stderr)
            embeddings = None
            dim = 0

    with contextlib.closing(_open_index_db(db_path)[0]) as conn:
        has_vec = _load_vec_module() is not None and embeddings is not None and dim > 0
        if _load_vec_module() is not None:
            vec_mod = _load_vec_module()
            conn.enable_load_extension(True)
            vec_mod.load(conn)
            conn.enable_load_extension(False)

        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM skills_meta")
        conn.execute("DELETE FROM skills_fts")

        meta_rows = [
            (
                r["skill_key"],
                r["name"],
                r["description"],
                r["path"],
                r["tier"],
                r["source"],
                r["risk"],
                r["active"],
                compile_skill_card(r["name"], r["description"], r["path"]),
            )
            for r in records
        ]
        fts_rows = [
            (
                r["skill_key"],
                _fold_vi(r["name"]),
                _fold_vi(
                    f"{r['description']} {_DOMAIN_BOOST_TERMS.get(r['name'], '')}"
                ),
                _fold_vi(r["tags"]),
            )
            for r in records
        ]
        conn.executemany(
            """
            INSERT INTO skills_meta
                (skill_key, name, description, path, tier, source, risk, active, compiled_card)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            meta_rows,
        )
        conn.executemany(
            """
            INSERT INTO skills_fts (skill_key, name, description, tags)
            VALUES (?, ?, ?, ?)
            """,
            fts_rows,
        )

        if has_vec and embeddings is not None:
            conn.execute("DROP TABLE IF EXISTS skills_vec")
            conn.execute(
                f"CREATE VIRTUAL TABLE skills_vec USING vec0("
                f"skill_key TEXT PRIMARY KEY, "
                f"embedding float[{dim}] distance_metric=cosine)"
            )
            conn.executemany(
                "INSERT INTO skills_vec (skill_key, embedding) VALUES (?, ?)",
                [
                    (rec["skill_key"], emb)
                    for rec, emb in zip(records, embeddings, strict=True)
                ],
            )
            conn.execute(
                "INSERT OR REPLACE INTO index_meta (key, value) VALUES ('vec_dim', ?)",
                (str(dim),),
            )
        else:
            conn.execute(
                "INSERT OR REPLACE INTO index_meta (key, value) VALUES ('vec_dim', '0')"
            )

        conn.execute(
            "INSERT OR REPLACE INTO index_meta (key, value) VALUES ('fingerprint', ?)",
            (fingerprint,),
        )
        conn.execute(
            "INSERT OR REPLACE INTO index_meta (key, value) VALUES ('updated_at', ?)",
            (str(time.time()),),
        )
        conn.execute(
            "INSERT OR REPLACE INTO index_meta (key, value) VALUES ('workspace', ?)",
            (str(workspace) if workspace else "",),
        )
        conn.commit()

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    return {
        "ok": True,
        "db_path": str(db_path),
        "total_skills": len(records),
        "active_skills": sum(1 for r in records if r["active"]),
        "warehouse_skills": sum(1 for r in records if not r["active"]),
        "vec_enabled": bool(embeddings is not None and dim > 0),
        "vec_dim": dim,
        "fingerprint": fingerprint,
        "elapsed_ms": elapsed_ms,
    }


def _safe_fts_query(query: str, mode: str) -> str:
    tokens = _TOKEN_RE.findall(_fold_vi(query))
    seen: set[str] = set()
    quoted: list[str] = []
    for tok in tokens:
        low = tok.casefold()
        if low in seen or len(low) < 2:
            continue
        seen.add(low)
        quoted.append(f'"{tok}"')
    if not quoted:
        return ""
    return (" AND " if mode == "and" else " OR ").join(quoted)


def _ensure_fresh_index(
    db_path: pathlib.Path, workspace: pathlib.Path | None
) -> dict[str, Any] | None:
    if not db_path.is_file():
        return rebuild_skill_index(db_path=db_path, workspace=workspace)
    fp = compute_catalog_fingerprint(workspace)
    try:
        with contextlib.closing(_open_index_db(db_path)[0]) as conn:
            row = conn.execute(
                "SELECT value FROM index_meta WHERE key = 'fingerprint'"
            ).fetchone()
            ws_row = conn.execute(
                "SELECT value FROM index_meta WHERE key = 'workspace'"
            ).fetchone()
            stored_fp = str(row["value"]) if row else ""
            stored_ws = str(ws_row["value"]) if ws_row else ""
            want_ws = str(workspace) if workspace else ""
            if stored_fp == fp and (not want_ws or stored_ws == want_ws):
                return None
            if stored_ws and want_ws:
                try:
                    stored_path = pathlib.Path(stored_ws).resolve()
                    want_path = pathlib.Path(want_ws).resolve()
                    if want_path.is_relative_to(
                        stored_path
                    ) and stored_fp == compute_catalog_fingerprint(stored_path):
                        return None
                except (OSError, ValueError):
                    pass
    except sqlite3.Error:
        pass
    return rebuild_skill_index(db_path=db_path, workspace=workspace)


def hybrid_search_skills(
    query: str,
    *,
    db_path: pathlib.Path = DEFAULT_INDEX_DB,
    workspace: pathlib.Path | None = None,
    top_k: int = 5,
    include_warehouses: bool = True,
    include_cards: bool = True,
) -> dict[str, Any]:
    """Search active + warehouse skills via FTS5 BM25 + sqlite-vec RRF fusion."""
    t0 = time.perf_counter()
    raw_q = str(query or "").strip()
    if not raw_q:
        return {"ok": False, "error_code": "EMPTY_QUERY", "matches": []}

    rebuilt = _ensure_fresh_index(db_path, workspace)
    scout = _load_skill_scout()
    pos_query, neg_terms = scout._split_query_negations(raw_q)
    effective_q = pos_query.strip() or raw_q

    # Expand bidirectional aliases to strengthen both FTS5 and static embeddings
    norm_q = _fold_vi(effective_q).lower()
    expanded_parts = [effective_q]
    for k, v in getattr(scout, "QUERY_ALIASES", {}).items():
        if k in norm_q:
            expanded_parts.append(v)
    expanded_q = " ".join(expanded_parts)

    k_rrf = 60.0
    candidate_limit = max(25, top_k * 6)
    fts_ranks: dict[str, int] = {}
    vec_ranks: dict[str, int] = {}

    with contextlib.closing(_open_index_db(db_path)[0]) as conn:
        vec_dim_row = conn.execute(
            "SELECT value FROM index_meta WHERE key = 'vec_dim'"
        ).fetchone()
        vec_dim = int(vec_dim_row["value"]) if vec_dim_row else 0

        # 1. Lexical FTS5 BM25 (AND-first on original query, then OR on expanded query)
        fts_rows: list[sqlite3.Row] = []
        q_and = _safe_fts_query(effective_q, "and")
        if q_and:
            fts_rows = conn.execute(
                """
                SELECT skill_key, bm25(skills_fts, 0.0, 5.0, 2.0, 1.5) AS score
                FROM skills_fts
                WHERE skills_fts MATCH ?
                ORDER BY score
                LIMIT ?
                """,
                (q_and, candidate_limit),
            ).fetchall()
        q_or = _safe_fts_query(expanded_q, "or")
        if len(fts_rows) < top_k * 3 and q_or:
            seen_fts = {str(r["skill_key"]) for r in fts_rows}
            extra = conn.execute(
                """
                SELECT skill_key, bm25(skills_fts, 0.0, 5.0, 2.0, 1.5) AS score
                FROM skills_fts
                WHERE skills_fts MATCH ?
                ORDER BY score
                LIMIT ?
                """,
                (q_or, candidate_limit),
            ).fetchall()
            for row in extra:
                if str(row["skill_key"]) not in seen_fts:
                    fts_rows.append(row)
                    seen_fts.add(str(row["skill_key"]))
        for rank, row in enumerate(fts_rows, start=1):
            fts_ranks[str(row["skill_key"])] = rank

        # 2. Vector KNN via sqlite-vec + model2vec
        model = _get_embedding_model() if vec_dim > 0 else None
        if model is not None and vec_dim > 0 and _load_vec_module() is not None:
            try:
                vec_mod = _load_vec_module()
                conn.enable_load_extension(True)
                vec_mod.load(conn)
                conn.enable_load_extension(False)
                with contextlib.redirect_stdout(sys.stderr):
                    q_emb = model.encode([expanded_q])[0]
                q_blob = _pack_f32(q_emb)
                vrows = conn.execute(
                    """
                    SELECT skill_key, distance
                    FROM skills_vec
                    WHERE embedding MATCH ? AND k = ?
                    ORDER BY distance
                    """,
                    (q_blob, candidate_limit),
                ).fetchall()
                for rank, row in enumerate(vrows, start=1):
                    vec_ranks[str(row["skill_key"])] = rank
            except (sqlite3.Error, RuntimeError, ValueError) as exc:
                print(f"[skill-pilot-mcp] vec query fallback: {exc}", file=sys.stderr)

        all_keys = set(fts_ranks) | set(vec_ranks)
        if not all_keys:
            return {
                "ok": True,
                "query": raw_q,
                "rebuilt": rebuilt is not None,
                "vec_used": bool(vec_ranks),
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                "matches": [],
            }

        placeholders = ",".join("?" for _ in all_keys)
        meta_rows = conn.execute(
            f"""
            SELECT skill_key, name, description, path, tier, source, risk, active, compiled_card
            FROM skills_meta
            WHERE skill_key IN ({placeholders})
            """,
            list(all_keys),
        ).fetchall()

    raw_neg = (
        " ".join(str(t) for t in neg_terms)
        if isinstance(neg_terms, (list, tuple, set))
        else str(neg_terms or "")
    )
    neg_folded = [
        _fold_vi(t).lower() for t in _TOKEN_RE.findall(raw_neg) if len(t) >= 2
    ]
    neg_regexes = [
        re.compile(rf"\b{re.escape(nt)}\b") for nt in dict.fromkeys(neg_folded)
    ]
    scored: list[dict[str, Any]] = []
    for row in meta_rows:
        is_active = bool(row["active"])
        if not include_warehouses and not is_active:
            continue
        name = str(row["name"])
        desc = str(row["description"])
        blob_low = _fold_vi(f"{name} {desc}").lower()
        if neg_regexes and any(rx.search(blob_low) for rx in neg_regexes):
            continue
        key = str(row["skill_key"])
        rrf = 0.0
        if key in fts_ranks:
            rrf += 1.0 / (k_rrf + fts_ranks[key])
        if key in vec_ranks:
            rrf += 1.15 / (k_rrf + vec_ranks[key])
        # Active user skills get a clean tie-breaker boost over cold warehouse noise
        if is_active:
            rrf *= 1.35
        if str(row["risk"]).lower() == "critical":
            rrf *= 0.85
        item_out: dict[str, Any] = {
            "name": name,
            "description": desc,
            "path": str(row["path"]),
            "tier": str(row["tier"]),
            "source": str(row["source"]),
            "risk": str(row["risk"]),
            "rrf_score": round(rrf, 6),
            "fts_rank": fts_ranks.get(key),
            "vec_rank": vec_ranks.get(key),
        }
        if include_cards:
            card = str(row["compiled_card"] or "")
            if not card:
                card = compile_skill_card(name, desc, str(row["path"]))
            item_out["compiled_card"] = card
        scored.append(item_out)

    scored.sort(key=lambda item: (-item["rrf_score"], item["name"]))
    # Deduplicate by skill name keeping highest-scoring copy
    dedup_matches: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for item in scored:
        if item["name"] in seen_names:
            continue
        seen_names.add(item["name"])
        dedup_matches.append(item)
        if len(dedup_matches) >= max(1, int(top_k)):
            break

    return {
        "ok": True,
        "query": raw_q,
        "rebuilt": rebuilt is not None,
        "vec_used": bool(vec_ranks),
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        "matches": dedup_matches,
    }


def save_quantized_model_cache() -> dict[str, Any]:
    """Download potion-multilingual-128M once and save a lean local copy if missing."""
    from model2vec import StaticModel  # type: ignore[import-not-found]

    DEFAULT_MODEL_DIR.parent.mkdir(parents=True, exist_ok=True)
    if DEFAULT_MODEL_DIR.is_dir():
        return {"ok": True, "cached": True, "path": str(DEFAULT_MODEL_DIR)}
    with contextlib.redirect_stdout(sys.stderr):
        model = StaticModel.from_pretrained(DEFAULT_MODEL_ID)
        model.save_pretrained(str(DEFAULT_MODEL_DIR))
    _MODEL_CACHE["model"] = model
    return {"ok": True, "cached": False, "path": str(DEFAULT_MODEL_DIR)}
