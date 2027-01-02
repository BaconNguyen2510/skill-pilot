"""Read-only cached query adapter for Graphify AST knowledge graphs."""

from __future__ import annotations

import json
import pathlib
import re
from collections import OrderedDict
from typing import Any

MAX_GRAPH_CACHE_ENTRIES = 8
_GRAPH_CACHE: OrderedDict[str, tuple[int, dict[str, Any]]] = OrderedDict()


def _load_graph(graph_path: pathlib.Path) -> dict[str, Any] | None:
    try:
        st = graph_path.stat()
    except OSError:
        return None
    key = str(graph_path)
    cached = _GRAPH_CACHE.get(key)
    if cached is not None and cached[0] == st.st_mtime_ns:
        _GRAPH_CACHE.move_to_end(key)
        return cached[1]
    try:
        data = json.loads(graph_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    _GRAPH_CACHE[key] = (st.st_mtime_ns, data)
    _GRAPH_CACHE.move_to_end(key)
    while len(_GRAPH_CACHE) > MAX_GRAPH_CACHE_ENTRIES:
        _GRAPH_CACHE.popitem(last=False)
    return data


def query_graph(
    query: str,
    *,
    workspace: pathlib.Path,
    depth: int = 1,
    limit: int = 12,
) -> dict[str, Any]:
    """Query workspace graphify-out/graph.json for matching nodes and neighbors."""
    graph_path = workspace / "graphify-out" / "graph.json"
    data = _load_graph(graph_path)
    if data is None:
        return {
            "ok": True,
            "available": False,
            "message": f"No Graphify graph found at {graph_path}.",
            "nodes": [],
            "edges": [],
        }

    nodes_raw = data.get("nodes") or []
    links_raw = data.get("links") or data.get("edges") or []
    raw_q = str(query or "").lower()
    terms = list(
        dict.fromkeys(
            [
                *[t for t in raw_q.split() if len(t) >= 2],
                *[t for t in re.findall(r"[^\W_]+", raw_q) if len(t) >= 2],
            ]
        )
    )
    if not terms:
        return {"ok": False, "error_code": "EMPTY_QUERY", "available": True}

    scored_nodes: list[tuple[int, dict[str, Any]]] = []
    node_by_id: dict[str, dict[str, Any]] = {}
    for n in nodes_raw:
        if not isinstance(n, dict):
            continue
        nid = str(n.get("id") or "")
        if not nid:
            continue
        node_by_id[nid] = n
        blob = " ".join(
            str(n.get(k) or "") for k in ("id", "label", "source_file", "file")
        ).lower()
        hits = sum(1 for t in terms if t in blob)
        if hits > 0:
            scored_nodes.append((hits, n))

    scored_nodes.sort(key=lambda pair: (-pair[0], str(pair[1].get("id", ""))))
    seeds = [n for _, n in scored_nodes[: max(1, min(20, limit))]]
    keep_ids = {str(n["id"]) for n in seeds}

    hops = max(0, min(2, int(depth)))
    collected_edges: list[dict[str, Any]] = []
    frontier = set(keep_ids)
    for _ in range(hops):
        next_frontier: set[str] = set()
        for e in links_raw:
            if not isinstance(e, dict):
                continue
            src = str(e.get("source") or "")
            dst = str(e.get("target") or "")
            if src in frontier or dst in frontier:
                collected_edges.append(
                    {
                        "source": src,
                        "target": dst,
                        "relation": str(e.get("relation") or e.get("type") or ""),
                    }
                )
                if src not in keep_ids:
                    next_frontier.add(src)
                if dst not in keep_ids:
                    next_frontier.add(dst)
                if len(collected_edges) >= 40:
                    break
        keep_ids.update(next_frontier)
        frontier = next_frontier
        if len(collected_edges) >= 40:
            break

    compact_nodes = [
        {
            "id": nid,
            "label": str(node_by_id[nid].get("label") or nid),
            "source_file": str(
                node_by_id[nid].get("source_file") or node_by_id[nid].get("file") or ""
            ),
        }
        for nid in list(keep_ids)[: max(limit * 2, 24)]
        if nid in node_by_id
    ]
    result: dict[str, Any] = {
        "ok": True,
        "available": True,
        "graph_path": str(graph_path),
        "matched_seeds": len(seeds),
        "nodes": compact_nodes,
        "edges": collected_edges[:40],
    }
    if len(seeds) == 0:
        result["hint"] = (
            "No matching nodes in graph.json; check if .graphifyignore excludes this folder "
            "or run `graphify update .`."
        )
    return result
