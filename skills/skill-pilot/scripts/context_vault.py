"""Local SQLite FTS5 context vault and compaction-survival ledger (stdlib-only).

Provides clean-room, MIT-compatible implementations of:
- Heading-aware Markdown chunking that preserves fenced code blocks.
- BM25-ranked SQLite FTS5 indexing, sanitized querying, and bounded retrieval.
- Per-session state ledger with strict UTF-8 byte-budgeted resume rendering
  and automatic pointer collapse for oversized entries.
- Command output savings table shared with ``output_filter.py``.
"""

from __future__ import annotations

import contextlib
import os
import pathlib
import re
import sqlite3
import stat
import time
from typing import Any

DEFAULT_VAULT_REL = ".skill-pilot/context_vault.db"
MAX_CHUNK_BYTES = 2048
MAX_RAW_TEXT_BYTES = 4 * 1024 * 1024
DEFAULT_RESUME_BUDGET = 2048
POINTER_MIN_BYTES = 180

ALLOWED_LEDGER_KINDS: tuple[str, ...] = (
    "goal",
    "open_error",
    "changed_file",
    "decision",
    "ruling",
    "task_done",
    "deferred_minor",
    "indexed_source",
    "task_checkpoint",
)

LEDGER_PRIORITY_ORDER: tuple[str, ...] = (
    "open_error",
    "changed_file",
    "task_checkpoint",
    "decision",
    "ruling",
    "task_done",
    "deferred_minor",
    "indexed_source",
)

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_QUERY_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400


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


def _ensure_safe_parent(db_path: pathlib.Path) -> None:
    """Verify db_path and its existing parent chain refuse symlink/junction targets."""
    if db_path.exists() and _is_link_or_reparse(db_path):
        raise ValueError(f"Refusing symlink or reparse DB path: {db_path}")
    parent = db_path.parent
    if parent.exists() and _is_link_or_reparse(parent):
        raise ValueError(f"Refusing symlink or reparse DB directory: {parent}")
    parent.mkdir(parents=True, exist_ok=True)


def _fold_vietnamese_d(text: str) -> str:
    """Fold Vietnamese stroke-d (đ/Đ) to ASCII d/D for accent-insensitive search."""
    return text.replace("đ", "d").replace("Đ", "D")


def fts5_available() -> bool:
    """Check whether the local Python sqlite3 build includes FTS5."""
    try:
        with contextlib.closing(sqlite3.connect(":memory:")) as conn:
            conn.execute(
                "CREATE VIRTUAL TABLE _t USING fts5(x, tokenize='unicode61 remove_diacritics 2')"
            )
        return True
    except sqlite3.Error:
        return False


def open_vault(db_path: pathlib.Path) -> tuple[sqlite3.Connection, bool]:
    """Open (and initialize if needed) the SQLite context vault database."""
    _ensure_safe_parent(db_path)
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    has_fts5 = False
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sources (
                source_id TEXT PRIMARY KEY,
                label TEXT NOT NULL,
                kind TEXT NOT NULL,
                raw_bytes INTEGER NOT NULL,
                chunk_count INTEGER NOT NULL,
                created_at REAL NOT NULL,
                raw_text TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS session_ledger (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                summary TEXT NOT NULL,
                detail_source_id TEXT,
                created_at REAL NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_ledger_session_seq
            ON session_ledger (session_id, seq)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS command_gain (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at REAL NOT NULL,
                command TEXT NOT NULL,
                filter_used TEXT NOT NULL,
                exit_code INTEGER NOT NULL,
                raw_bytes INTEGER NOT NULL,
                emitted_bytes INTEGER NOT NULL,
                saved_bytes INTEGER NOT NULL,
                savings_pct REAL NOT NULL,
                raw_source_id TEXT
            )
            """
        )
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
            CREATE INDEX IF NOT EXISTS idx_friction_lookup
            ON friction_events (task_signature, skill_id, created_at)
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
        try:
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
                    source_id UNINDEXED,
                    ord UNINDEXED,
                    title,
                    body,
                    tokenize='unicode61 remove_diacritics 2'
                )
                """
            )
            has_fts5 = True
        except sqlite3.Error:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chunks_plain (
                    source_id TEXT NOT NULL,
                    ord INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL
                )
                """
            )
        conn.commit()
    except Exception:
        conn.close()
        raise
    return conn, has_fts5


def _utf8_len(text: str) -> int:
    return len(text.encode("utf-8"))


def _split_utf8_bytes(text: str, max_bytes: int) -> list[str]:
    """Split text into chunks strictly <= max_bytes on UTF-8 char boundaries."""
    cap = max(4, max_bytes)
    if _utf8_len(text) <= cap:
        return [text]
    parts: list[str] = []
    buf: list[str] = []
    size = 0
    for ch in text:
        cb = len(ch.encode("utf-8"))
        if buf and size + cb > cap:
            parts.append("".join(buf))
            buf = [ch]
            size = cb
        else:
            buf.append(ch)
            size += cb
    if buf:
        parts.append("".join(buf))
    return parts


def _pack_lines(lines: list[str], cap: int) -> list[str]:
    """Merge whole lines greedily up to cap bytes, splitting oversized lines safely."""
    out: list[str] = []
    buf: list[str] = []
    size = 0
    for line in lines:
        lb = _utf8_len(line)
        if lb > cap:
            if buf:
                out.append("\n".join(buf))
                buf = []
                size = 0
            out.extend(_split_utf8_bytes(line, cap))
            continue
        added = lb if not buf else lb + 1
        if buf and size + added > cap:
            out.append("\n".join(buf))
            buf = [line]
            size = lb
        else:
            buf.append(line)
            size += added
    if buf:
        out.append("\n".join(buf))
    return out


def _split_oversized_fence(
    opener: str, body_lines: list[str], closer: str, cap: int
) -> list[str]:
    """Split an oversized fenced block while repeating opener and closer lines."""
    inner_cap = cap - _utf8_len(opener) - _utf8_len(closer) - 2
    if inner_cap < 16 or not body_lines:
        return _pack_lines([opener, *body_lines, closer], cap)

    # Group body lines by blank-line paragraphs first for cleaner splits.
    groups: list[list[str]] = []
    current: list[str] = []
    for line in body_lines:
        if line == "" and current:
            groups.append(current)
            current = []
        else:
            current.append(line)
    if current:
        groups.append(current)

    chunks: list[str] = []
    acc: list[str] = []
    acc_bytes = 0
    for grp in groups:
        grp_text = "\n".join(grp)
        grp_bytes = _utf8_len(grp_text)
        if grp_bytes > inner_cap:
            if acc:
                chunks.append(f"{opener}\n" + "\n".join(acc) + f"\n{closer}")
                acc = []
                acc_bytes = 0
            for piece in _pack_lines(grp, inner_cap):
                chunks.append(f"{opener}\n{piece}\n{closer}")
            continue
        added = grp_bytes if not acc else grp_bytes + 2
        if acc and acc_bytes + added > inner_cap:
            chunks.append(f"{opener}\n" + "\n".join(acc) + f"\n{closer}")
            acc = list(grp)
            acc_bytes = grp_bytes
        else:
            if acc:
                acc.append("")
                acc_bytes += 2
            acc.extend(grp)
            acc_bytes += grp_bytes
    if acc:
        chunks.append(f"{opener}\n" + "\n".join(acc) + f"\n{closer}")
    return chunks


def chunk_text(
    text: str,
    *,
    kind: str = "md",
    max_chunk_bytes: int = MAX_CHUNK_BYTES,
) -> list[dict[str, Any]]:
    """Split text into bounded chunks; Markdown preserves headings and fences."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    normalized = normalized.removeprefix("\ufeff")
    if not normalized:
        return []

    cap = max(32, int(max_chunk_bytes))
    lines = normalized.split("\n")

    if kind != "md":
        return [
            {"ord": idx, "title": "", "body": piece, "bytes": _utf8_len(piece)}
            for idx, piece in enumerate(_pack_lines(lines, cap))
        ]

    chunks: list[dict[str, Any]] = []
    heading_stack: list[tuple[int, str]] = []
    current_title = ""
    pending_lines: list[str] = []

    def push(body: str, title: str) -> None:
        if not body:
            return
        chunks.append(
            {
                "ord": len(chunks),
                "title": title,
                "body": body,
                "bytes": _utf8_len(body),
            }
        )

    def flush() -> None:
        nonlocal pending_lines
        if not pending_lines:
            return
        for piece in _pack_lines(pending_lines, cap):
            push(piece, current_title)
        pending_lines = []

    i = 0
    total = len(lines)
    while i < total:
        line = lines[i]
        fm = _FENCE_OPEN_RE.match(line)
        if fm:
            marker = fm.group(1)
            fence_char = marker[0]
            fence_len = len(marker)
            opener = line
            body_lines: list[str] = []
            closer = marker
            i += 1
            while i < total:
                cand = lines[i]
                stripped = cand.lstrip(" ")
                if (
                    len(cand) - len(stripped) <= 3
                    and stripped.startswith(fence_char * fence_len)
                    and stripped.strip(fence_char).strip() == ""
                ):
                    closer = cand
                    i += 1
                    break
                body_lines.append(cand)
                i += 1
            block_text = "\n".join([opener, *body_lines, closer])
            block_bytes = _utf8_len(block_text)
            if block_bytes <= cap:
                pending_text_bytes = (
                    _utf8_len("\n".join(pending_lines)) + 1 if pending_lines else 0
                )
                if pending_lines and pending_text_bytes + block_bytes > cap:
                    flush()
                pending_lines.extend([opener, *body_lines, closer])
            else:
                flush()
                for piece in _split_oversized_fence(opener, body_lines, closer, cap):
                    push(piece, current_title)
            continue

        hm = _HEADING_RE.match(line)
        if hm:
            flush()
            level = len(hm.group(1))
            htext = hm.group(2).strip()
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            heading_stack.append((level, htext))
            current_title = " > ".join(item[1] for item in heading_stack)
            pending_lines.append(line)
            i += 1
            continue

        pending_lines.append(line)
        i += 1

    flush()
    return chunks


def _truncate_utf8(text: str, max_bytes: int) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    return raw[:max_bytes].decode("utf-8", errors="ignore")


def index_content(
    db_path: pathlib.Path,
    *,
    source_id: str,
    text: str,
    label: str = "",
    kind: str = "md",
    max_chunk_bytes: int = MAX_CHUNK_BYTES,
) -> dict[str, Any]:
    """Index text into the vault, replacing any prior entry with the same source_id."""
    sid = str(source_id).strip()
    if not sid:
        return {"ok": False, "error_code": "INVALID_SOURCE_ID", "message": "Empty id."}

    norm_kind = kind if kind in ("md", "text") else "text"
    chunks = chunk_text(text, kind=norm_kind, max_chunk_bytes=max_chunk_bytes)
    raw_bytes = _utf8_len(text)
    stored_raw = (
        _truncate_utf8(text, MAX_RAW_TEXT_BYTES)
        if raw_bytes > MAX_RAW_TEXT_BYTES
        else text
    )
    now = time.time()

    with contextlib.closing(open_vault(db_path)[0]) as conn:
        has_fts5 = _table_exists(conn, "chunks_fts")
        conn.execute("DELETE FROM sources WHERE source_id = ?", (sid,))
        if has_fts5:
            conn.execute("DELETE FROM chunks_fts WHERE source_id = ?", (sid,))
        else:
            conn.execute("DELETE FROM chunks_plain WHERE source_id = ?", (sid,))

        conn.execute(
            """
            INSERT INTO sources
                (source_id, label, kind, raw_bytes, chunk_count, created_at, raw_text)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (sid, label or sid, norm_kind, raw_bytes, len(chunks), now, stored_raw),
        )
        rows = [
            (
                sid,
                c["ord"],
                _fold_vietnamese_d(c["title"]),
                _fold_vietnamese_d(c["body"]),
            )
            for c in chunks
        ]
        if rows:
            if has_fts5:
                conn.executemany(
                    "INSERT INTO chunks_fts (source_id, ord, title, body) VALUES (?, ?, ?, ?)",
                    rows,
                )
            else:
                conn.executemany(
                    "INSERT INTO chunks_plain (source_id, ord, title, body) VALUES (?, ?, ?, ?)",
                    rows,
                )
        conn.commit()

    return {
        "ok": True,
        "source_id": sid,
        "label": label or sid,
        "kind": norm_kind,
        "raw_bytes": raw_bytes,
        "chunk_count": len(chunks),
        "fts5": has_fts5,
    }


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE name = ? LIMIT 1", (table_name,)
    ).fetchone()
    return row is not None


def sanitize_fts_query(query: str, *, mode: str = "and") -> str:
    """Convert arbitrary user text into a safe quoted SQLite FTS5 MATCH query."""
    folded = _fold_vietnamese_d(str(query or ""))
    tokens = _QUERY_TOKEN_RE.findall(folded)
    seen: set[str] = set()
    quoted: list[str] = []
    for tok in tokens:
        low = tok.casefold()
        if low in seen:
            continue
        seen.add(low)
        quoted.append(f'"{tok}"')
    joiner = " AND " if mode == "and" else " OR "
    return joiner.join(quoted)


def _run_fts_match(
    conn: sqlite3.Connection, safe_q: str, source_id: str | None, lim: int
) -> list[sqlite3.Row]:
    if source_id:
        return conn.execute(
            """
            SELECT source_id, ord, title,
                   snippet(chunks_fts, 3, '[', ']', '...', 18) AS snip,
                   bm25(chunks_fts) AS score
            FROM chunks_fts
            WHERE chunks_fts MATCH ? AND source_id = ?
            ORDER BY score
            LIMIT ?
            """,
            (safe_q, source_id, lim),
        ).fetchall()
    return conn.execute(
        """
        SELECT source_id, ord, title,
               snippet(chunks_fts, 3, '[', ']', '...', 18) AS snip,
               bm25(chunks_fts) AS score
        FROM chunks_fts
        WHERE chunks_fts MATCH ?
        ORDER BY score
        LIMIT ?
        """,
        (safe_q, lim),
    ).fetchall()


def search_vault(
    db_path: pathlib.Path,
    *,
    queries: list[str],
    limit: int = 5,
    source_id: str | None = None,
) -> dict[str, Any]:
    """Search indexed chunks using BM25 FTS5 (AND-first with OR fallback)."""
    lim = max(1, min(50, int(limit)))
    cleaned_queries = [q for q in (str(x).strip() for x in queries) if q]
    if not cleaned_queries:
        return {
            "ok": False,
            "error_code": "EMPTY_QUERY",
            "message": "Provide at least one search query.",
        }

    with contextlib.closing(open_vault(db_path)[0]) as conn:
        has_fts5 = _table_exists(conn, "chunks_fts")
        dedup: dict[tuple[str, int], dict[str, Any]] = {}

        for raw_q in cleaned_queries:
            if has_fts5:
                safe_and = sanitize_fts_query(raw_q, mode="and")
                if not safe_and:
                    continue
                rows = _run_fts_match(conn, safe_and, source_id, lim)
                if not rows and " AND " in safe_and:
                    safe_or = sanitize_fts_query(raw_q, mode="or")
                    rows = _run_fts_match(conn, safe_or, source_id, lim)
                for row in rows:
                    key = (str(row["source_id"]), int(row["ord"]))
                    score = float(row["score"])
                    if key not in dedup or score < float(dedup[key]["score"]):
                        dedup[key] = {
                            "source_id": key[0],
                            "ord": key[1],
                            "title": str(row["title"]),
                            "snippet": str(row["snip"]),
                            "score": score,
                            "query": raw_q,
                        }
            else:
                tokens = _QUERY_TOKEN_RE.findall(_fold_vietnamese_d(raw_q))
                if not tokens:
                    continue
                like_clauses = " OR ".join(
                    ["(body LIKE ? OR title LIKE ?)"] * len(tokens)
                )
                params: list[Any] = []
                for tok in tokens:
                    pat = f"%{tok}%"
                    params.extend([pat, pat])
                sql = f"SELECT source_id, ord, title, body FROM chunks_plain WHERE ({like_clauses})"
                if source_id:
                    sql += " AND source_id = ?"
                    params.append(source_id)
                sql += " LIMIT ?"
                params.append(lim)
                rows = conn.execute(sql, params).fetchall()
                for row in rows:
                    key = (str(row["source_id"]), int(row["ord"]))
                    if key not in dedup:
                        dedup[key] = {
                            "source_id": key[0],
                            "ord": key[1],
                            "title": str(row["title"]),
                            "snippet": _truncate_utf8(str(row["body"]), 240),
                            "score": 0.0,
                            "query": raw_q,
                        }

    matches = sorted(
        dedup.values(),
        key=lambda item: (float(item["score"]), item["source_id"], item["ord"]),
    )[:lim]
    return {"ok": True, "fts5": has_fts5, "matches": matches}


def read_source(
    db_path: pathlib.Path,
    *,
    source_id: str,
    start_line: int = 1,
    max_lines: int = 120,
    grep_pattern: str | None = None,
) -> dict[str, Any]:
    """Read a bounded 1-indexed line slice from an indexed source."""
    with contextlib.closing(open_vault(db_path)[0]) as conn:
        row = conn.execute(
            "SELECT source_id, label, raw_text FROM sources WHERE source_id = ?",
            (source_id,),
        ).fetchone()
    if row is None:
        return {
            "ok": False,
            "error_code": "SOURCE_NOT_FOUND",
            "message": f"Source not found: {source_id}",
        }

    all_lines = str(row["raw_text"]).replace("\r\n", "\n").split("\n")
    total_lines = len(all_lines)
    start = max(1, int(start_line))
    limit = max(1, min(1000, int(max_lines)))

    if grep_pattern:
        try:
            rx = re.compile(grep_pattern, re.IGNORECASE)
        except re.error as exc:
            return {
                "ok": False,
                "error_code": "INVALID_PATTERN",
                "message": str(exc),
            }
        matched = [
            f"{idx}: {line}"
            for idx, line in enumerate(all_lines, start=1)
            if rx.search(line)
        ]
        slice_lines = matched[start - 1 : start - 1 + limit]
        truncated = (start - 1 + limit) < len(matched)
        return {
            "ok": True,
            "source_id": str(row["source_id"]),
            "label": str(row["label"]),
            "total_lines": total_lines,
            "matched_lines": len(matched),
            "start_line": start,
            "returned_lines": len(slice_lines),
            "truncated": truncated,
            "content": "\n".join(slice_lines),
        }

    slice_lines = all_lines[start - 1 : start - 1 + limit]
    truncated = (start - 1 + limit) < total_lines
    return {
        "ok": True,
        "source_id": str(row["source_id"]),
        "label": str(row["label"]),
        "total_lines": total_lines,
        "start_line": start,
        "returned_lines": len(slice_lines),
        "truncated": truncated,
        "content": "\n".join(slice_lines),
    }


def record_ledger_event(
    db_path: pathlib.Path,
    *,
    session_id: str,
    kind: str,
    summary: str,
    detail_source_id: str | None = None,
) -> dict[str, Any]:
    """Append a structured event row to the compaction-survival session ledger."""
    sid = str(session_id).strip()
    norm_kind = str(kind).strip()
    text = str(summary).strip()
    if not sid:
        return {"ok": False, "error_code": "INVALID_SESSION_ID", "message": "Empty id."}
    if norm_kind not in ALLOWED_LEDGER_KINDS:
        return {
            "ok": False,
            "error_code": "INVALID_LEDGER_KIND",
            "message": f"Unsupported kind {norm_kind!r}; expected one of {ALLOWED_LEDGER_KINDS}.",
        }
    if not text:
        return {"ok": False, "error_code": "EMPTY_SUMMARY", "message": "Empty summary."}

    with contextlib.closing(open_vault(db_path)[0]) as conn:
        cur = conn.execute(
            """
            INSERT INTO session_ledger
                (session_id, kind, summary, detail_source_id, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (sid, norm_kind, text, detail_source_id or None, time.time()),
        )
        conn.commit()
        seq = int(cur.lastrowid or 0)

    return {
        "ok": True,
        "seq": seq,
        "session_id": sid,
        "kind": norm_kind,
        "detail_source_id": detail_source_id or None,
    }


def _format_ledger_line(row: dict[str, Any]) -> str:
    seq = int(row["seq"])
    kind = str(row["kind"])
    summary = " ".join(str(row["summary"]).split())
    src_id = row.get("detail_source_id")
    line = f"#{seq} [{kind}] {summary}"
    line_bytes = _utf8_len(line)
    if line_bytes > POINTER_MIN_BYTES:
        if src_id:
            return (
                f"#{seq} [{kind}] ({line_bytes} B) -> "
                f"skill_scout.py vault read --id {src_id}"
            )
        prefix = f"#{seq} [{kind}] "
        room = max(24, POINTER_MIN_BYTES - _utf8_len(prefix) - 3)
        return prefix + _truncate_utf8(summary, room) + "..."
    return line


def render_resume_state(
    db_path: pathlib.Path,
    *,
    session_id: str,
    budget_bytes: int = DEFAULT_RESUME_BUDGET,
) -> dict[str, Any]:
    """Render a deterministic, byte-budgeted resume block for one session only."""
    sid = str(session_id).strip()
    cap = max(128, int(budget_bytes))

    with contextlib.closing(open_vault(db_path)[0]) as conn:
        rows_raw = conn.execute(
            """
            SELECT seq, session_id, kind, summary, detail_source_id
            FROM session_ledger
            WHERE session_id = ?
            ORDER BY seq ASC
            """,
            (sid,),
        ).fetchall()

    rows = [dict(r) for r in rows_raw]
    upto = int(rows[-1]["seq"]) if rows else 0
    open_tag = f'<skill_pilot_state session="{sid}" upto="{upto}">'
    close_tag = "</skill_pilot_state>"
    more_template = (
        f"more: {0} older omitted (skill_scout.py vault resume --session-id {sid})"
    )

    overhead = (
        _utf8_len(open_tag) + 1 + _utf8_len(more_template) + 1 + _utf8_len(close_tag)
    )
    available = max(0, cap - overhead)

    goal_rows = [r for r in rows if r["kind"] == "goal"]
    pinned_goal = goal_rows[-1] if goal_rows else None
    pinned_seq = int(pinned_goal["seq"]) if pinned_goal else -1

    taken_by_kind: dict[str, list[dict[str, Any]]] = {}
    included_count = 0
    omitted_count = 0
    used = 0
    lines_out: list[str] = [open_tag]

    if pinned_goal is not None:
        gline = _format_ledger_line(pinned_goal)
        gbytes = _utf8_len(gline) + 1
        if gbytes <= available:
            lines_out.append(gline)
            used += gbytes
            included_count += 1
        else:
            # Ensure even tiny budgets respect cap cleanly.
            omitted_count += 1

    # Select newest rows first within priority order.
    for kind in LEDGER_PRIORITY_ORDER:
        kind_rows = [
            r for r in rows if r["kind"] == kind and int(r["seq"]) != pinned_seq
        ]
        selected: list[dict[str, Any]] = []
        for r in reversed(kind_rows):
            rline = _format_ledger_line(r)
            rbytes = _utf8_len(rline) + 1
            if used + rbytes <= available:
                selected.append(r)
                used += rbytes
                included_count += 1
            else:
                omitted_count += 1
        if selected:
            taken_by_kind[kind] = sorted(selected, key=lambda x: int(x["seq"]))

    for r in goal_rows[:-1]:
        omitted_count += 1

    for kind in LEDGER_PRIORITY_ORDER:
        for r in taken_by_kind.get(kind, []):
            lines_out.append(_format_ledger_line(r))

    if omitted_count > 0:
        more_line = f"more: {omitted_count} omitted (skill_scout.py vault resume --session-id {sid})"
        candidate_lines = [*lines_out, more_line, close_tag]
        if _utf8_len("\n".join(candidate_lines)) <= cap:
            lines_out.append(more_line)

    lines_out.append(close_tag)
    block = "\n".join(lines_out)
    block_bytes = _utf8_len(block)
    if block_bytes > cap:
        block = _truncate_utf8(block, cap)
        block_bytes = _utf8_len(block)

    return {
        "ok": True,
        "session_id": sid,
        "upto": upto,
        "bytes": block_bytes,
        "budget_bytes": cap,
        "included_count": included_count,
        "omitted_count": omitted_count,
        "state_block": block,
    }


def vault_stats(db_path: pathlib.Path) -> dict[str, Any]:
    """Return summary counts for indexed sources, chunks, ledger, and gain logs."""
    with contextlib.closing(open_vault(db_path)[0]) as conn:
        has_fts5 = _table_exists(conn, "chunks_fts")
        sources_count = int(conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0])
        raw_bytes = int(
            conn.execute("SELECT COALESCE(SUM(raw_bytes), 0) FROM sources").fetchone()[
                0
            ]
        )
        chunk_table = "chunks_fts" if has_fts5 else "chunks_plain"
        chunk_count = int(
            conn.execute(f"SELECT COUNT(*) FROM {chunk_table}").fetchone()[0]
        )
        ledger_count = int(
            conn.execute("SELECT COUNT(*) FROM session_ledger").fetchone()[0]
        )
        gain_count = int(
            conn.execute("SELECT COUNT(*) FROM command_gain").fetchone()[0]
        )
    db_size = db_path.stat().st_size if db_path.is_file() else 0
    return {
        "ok": True,
        "db_path": str(db_path),
        "db_bytes": db_size,
        "fts5": has_fts5,
        "sources": sources_count,
        "indexed_raw_bytes": raw_bytes,
        "chunks": chunk_count,
        "ledger_events": ledger_count,
        "gain_rows": gain_count,
    }


def vault_purge(
    db_path: pathlib.Path, *, session_id: str | None = None
) -> dict[str, Any]:
    """Purge one session's ledger rows, or clear all vault data when omitted."""
    with contextlib.closing(open_vault(db_path)[0]) as conn:
        has_fts5 = _table_exists(conn, "chunks_fts")
        if session_id:
            cur = conn.execute(
                "DELETE FROM session_ledger WHERE session_id = ?", (session_id,)
            )
            conn.commit()
            return {
                "ok": True,
                "scope": "session",
                "session_id": session_id,
                "deleted_ledger_events": int(cur.rowcount),
            }
        conn.execute("DELETE FROM sources")
        conn.execute(
            "DELETE FROM chunks_fts" if has_fts5 else "DELETE FROM chunks_plain"
        )
        conn.execute("DELETE FROM session_ledger")
        conn.execute("DELETE FROM command_gain")
        conn.commit()
    return {"ok": True, "scope": "all"}
