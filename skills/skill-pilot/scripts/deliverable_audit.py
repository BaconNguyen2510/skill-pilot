"""Stdlib-only deliverable quality, OOXML invariant, and anti-regression auditor.

Checks prose hygiene (em-dashes, banned AI vocabulary, bare currency signs),
OOXML structural invariants (.docx, .xlsx, .pptx), premature PDF exports,
workspace anti-regression pins (.skill-pilot/pins.json), and git diff
type-ignore suppressions.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import re
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

BANNED_AI_WORDS: tuple[str, ...] = (
    "delve",
    "tapestry",
    "testament",
    "crucial",
    "moreover",
    "furthermore",
    "landscape",
    "beacon",
    "intertwined",
    "pivotal",
    "foster",
    "harness",
    "vital",
    "nuanced",
    "multifaceted",
    "ever-evolving",
    "paramount",
    "revolutionize",
)
BANNED_AI_PHRASES: tuple[str, ...] = ("dynamic realm",)

EXCEL_ERROR_TOKENS = frozenset(
    {"#REF!", "#NAME?", "#VALUE!", "#DIV/0!", "#N/A", "#NUM!", "#NULL!"}
)

_FENCED_CODE_RE = re.compile(r"```[\s\S]*?```", re.MULTILINE)
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_DISPLAY_MATH_RE = re.compile(r"\$\$[\s\S]*?\$\$", re.MULTILINE)
_HTML_SCRIPT_STYLE_RE = re.compile(
    r"<(script|style)\b[^>]*>[\s\S]*?</\1>", re.IGNORECASE
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_PROSE_DOUBLE_HYPHEN_RE = re.compile(r"(?:^|\s)--(?:\s|$)")
_TABLE_SEP_RE = re.compile(r"^\s*\|?[\s:\-]+\|[\s:\-|]+\s*$")
_UNESCAPED_CURRENCY_RE = re.compile(r"(?<!\\)\$\d[\d,.]*")
_TOTAL_ROW_RE = re.compile(
    r"^\s*(?:total|sub-?total|grand\s+total|tổng|tổng\s+cộng|net\s+cash\s*flow)\b",
    re.IGNORECASE,
)
_TYPE_IGNORE_ADDED_RE = re.compile(r"#\s*(?:type|ty):\s*ignore\b")
_TEST_TAMPER_ADDED_RE = re.compile(
    r"(?:@unittest\.skip|@pytest\.mark\.skip|\bself\.skipTest\s*\()"
)
_NUMERIC_TEXT_RE = re.compile(r"^-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$")
_DOI_OR_HTTPS_RE = re.compile(r"(?:doi\.org/|https://)", re.IGNORECASE)
_PROSE_EXTS = frozenset({".md", ".txt", ".html", ".htm", ".js"})


def _strip_code_spans(text: str, *, is_markdown: bool, is_html: bool) -> str:
    cleaned = text
    if is_html:
        cleaned = _HTML_SCRIPT_STYLE_RE.sub(" ", cleaned)
        cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    if is_markdown:
        # Preserve line count where possible by replacing fenced blocks with newlines.
        cleaned = _FENCED_CODE_RE.sub(lambda m: "\n" * m.group(0).count("\n"), cleaned)
        cleaned = _DISPLAY_MATH_RE.sub(lambda m: "\n" * m.group(0).count("\n"), cleaned)
        cleaned = _INLINE_CODE_RE.sub(" ", cleaned)
        lines = cleaned.splitlines()
        if lines and lines[0].strip() == "---":
            for idx in range(1, min(len(lines), 40)):
                if lines[idx].strip() == "---":
                    for j in range(idx + 1):
                        lines[j] = ""
                    break
            cleaned = "\n".join(lines)
    return cleaned


def _make_violation(
    code: str,
    message: str,
    *,
    path: str = "",
    severity: str = "error",
    detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "code": code,
        "severity": severity,
        "message": message,
    }
    if path:
        item["path"] = path
    if detail:
        item["detail"] = detail
    return item


def audit_prose_text(text: str, *, ext: str, path: str = "") -> list[dict[str, Any]]:
    """Audit prose content for em-dashes, double-hyphens, banned words, and bare currency."""
    low_ext = ext.lower()
    is_md = low_ext in {".md", ".markdown"}
    is_html = low_ext in {".html", ".htm"}
    is_js = low_ext == ".js"
    cleaned = _strip_code_spans(text, is_markdown=is_md, is_html=is_html)
    violations: list[dict[str, Any]] = []

    if is_js:
        # For JS files, restrict prose checks to em-dash only to avoid operator false positives.
        if "\u2014" in text:
            violations.append(
                _make_violation(
                    "EM_DASH_FORBIDDEN",
                    "Unicode em-dash found in file.",
                    path=path,
                )
            )
        return violations

    em_count = cleaned.count("\u2014")
    if em_count > 0:
        violations.append(
            _make_violation(
                "EM_DASH_FORBIDDEN",
                f"Found {em_count} forbidden Unicode em-dash character(s).",
                path=path,
                detail={"count": em_count},
            )
        )

    dh_lines: list[int] = []
    for line_no, line in enumerate(cleaned.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped == "---" or _TABLE_SEP_RE.match(line):
            continue
        if _PROSE_DOUBLE_HYPHEN_RE.search(line):
            dh_lines.append(line_no)
    if dh_lines:
        violations.append(
            _make_violation(
                "DOUBLE_HYPHEN_PROSE",
                f"Found prose double-hyphen separator on line(s): {dh_lines[:5]}.",
                path=path,
                detail={"lines": dh_lines[:10]},
            )
        )

    banned_hits: list[str] = []
    for word in BANNED_AI_WORDS:
        if re.search(rf"\b{re.escape(word)}\b", cleaned, re.IGNORECASE):
            banned_hits.append(word)
    for phrase in BANNED_AI_PHRASES:
        if re.search(rf"\b{re.escape(phrase)}\b", cleaned, re.IGNORECASE):
            banned_hits.append(phrase)
    if banned_hits:
        violations.append(
            _make_violation(
                "BANNED_AI_VOCAB",
                f"Banned AI vocabulary detected: {', '.join(banned_hits)}.",
                path=path,
                detail={"terms": banned_hits},
            )
        )

    if is_md:
        currency_hits = _UNESCAPED_CURRENCY_RE.findall(cleaned)
        if currency_hits:
            violations.append(
                _make_violation(
                    "UNESCAPED_DOLLAR_CURRENCY",
                    f"Unescaped bare dollar currency sign(s): {', '.join(currency_hits[:5])}. Escape as \\$ or wrap in backticks.",
                    path=path,
                    detail={"samples": currency_hits[:10]},
                )
            )

    return violations


_XML_UNSAFE_DECL_RE = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)


def _safe_xml_fromstring(data: bytes) -> ET.Element:
    """Parse OOXML bytes while rejecting DOCTYPE/ENTITY declarations (entity-bomb guard)."""
    if _XML_UNSAFE_DECL_RE.search(data):
        raise ET.ParseError("Unsafe DOCTYPE/ENTITY declaration rejected")
    return ET.fromstring(data)


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def audit_docx_file(path: pathlib.Path) -> list[dict[str, Any]]:
    """Audit a .docx OOXML archive for prose hygiene, tcPr/shd ordering, and DOI links."""
    violations: list[dict[str, Any]] = []
    p_str = str(path)
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = set(zf.namelist())
            if "word/document.xml" not in names:
                return [
                    _make_violation(
                        "DOCX_INVALID_ARCHIVE",
                        "Missing word/document.xml inside .docx archive.",
                        path=p_str,
                    )
                ]
            doc_bytes = zf.read("word/document.xml")
            rels_text = (
                zf.read("word/_rels/document.xml.rels").decode(
                    "utf-8", errors="replace"
                )
                if "word/_rels/document.xml.rels" in names
                else ""
            )
    except (OSError, zipfile.BadZipFile) as exc:
        return [
            _make_violation(
                "DOCX_INVALID_ARCHIVE",
                f"Cannot read .docx archive: {exc}",
                path=p_str,
            )
        ]

    try:
        root = _safe_xml_fromstring(doc_bytes)
    except ET.ParseError as exc:
        return [
            _make_violation(
                "DOCX_INVALID_XML",
                f"Malformed word/document.xml: {exc}",
                path=p_str,
            )
        ]

    para_texts: list[str] = []
    for elem in root.iter():
        if _local_tag(elem.tag) == "p":
            runs = [t.text or "" for t in elem.iter() if _local_tag(t.tag) == "t"]
            joined = "".join(runs).strip()
            if joined:
                para_texts.append(joined)

    if para_texts:
        violations.extend(
            audit_prose_text("\n".join(para_texts), ext=".docx", path=p_str)
        )

    shd_bad = 0
    order_bad = 0
    for tc in root.iter():
        if _local_tag(tc.tag) != "tc":
            continue
        children = list(tc)
        seen_p = False
        tcpr_nodes: set[int] = set()
        for child in children:
            ctag = _local_tag(child.tag)
            if ctag == "p":
                seen_p = True
            elif ctag == "tcPr":
                tcpr_nodes.add(id(child))
                if seen_p:
                    order_bad += 1
        allowed_shd_ids: set[int] = set()
        for child in children:
            if id(child) in tcpr_nodes:
                for desc in child.iter():
                    if _local_tag(desc.tag) == "shd":
                        allowed_shd_ids.add(id(desc))
        for desc in tc.iter():
            if _local_tag(desc.tag) == "shd" and id(desc) not in allowed_shd_ids:
                # Permit run/paragraph shading only when nested inside pPr/rPr; flag direct tc child shd.
                parent_map = {c: p for p in tc.iter() for c in p}
                parent = parent_map.get(desc)
                ptag = _local_tag(parent.tag) if parent is not None else ""
                if ptag not in {"tcPr", "pPr", "rPr"}:
                    shd_bad += 1

    if shd_bad > 0:
        violations.append(
            _make_violation(
                "DOCX_SHD_WITHOUT_TCPR",
                f"Found {shd_bad} w:shd element(s) outside w:tcPr.",
                path=p_str,
                detail={"count": shd_bad},
            )
        )
    if order_bad > 0:
        violations.append(
            _make_violation(
                "DOCX_TCPR_AFTER_PARAGRAPH",
                f"Found {order_bad} w:tcPr element(s) appearing after w:p in table cell.",
                path=p_str,
                detail={"count": order_bad},
            )
        )

    has_refs_heading = any(
        pt.strip().lower() in {"references", "reference list"} for pt in para_texts
    )
    if has_refs_heading:
        doc_text = doc_bytes.decode("utf-8", errors="replace")
        if not (
            _DOI_OR_HTTPS_RE.search(doc_text) or _DOI_OR_HTTPS_RE.search(rels_text)
        ):
            violations.append(
                _make_violation(
                    "DOCX_REFERENCES_MISSING_DOI",
                    "References section detected without any active HTTPS or DOI link.",
                    path=p_str,
                )
            )

    return violations


def _load_shared_strings(zf: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in zf.namelist():
        return []
    try:
        root = _safe_xml_fromstring(zf.read("xl/sharedStrings.xml"))
    except ET.ParseError:
        return []
    strings: list[str] = []
    for si in root:
        if _local_tag(si.tag) != "si":
            continue
        texts = [t.text or "" for t in si.iter() if _local_tag(t.tag) == "t"]
        strings.append("".join(texts))
    return strings


def _extract_xlsx_cell_value(
    cell: ET.Element, shared_strings: list[str]
) -> tuple[str, bool]:
    """Return (resolved_text, has_formula)."""
    cell_type = cell.attrib.get("t", "")
    has_formula = False
    val_text = ""
    inline_parts: list[str] = []
    for child in cell:
        ctag = _local_tag(child.tag)
        if ctag == "f":
            has_formula = True
        elif ctag == "v" and child.text is not None:
            val_text = child.text
        elif ctag == "is":
            for tnode in child.iter():
                if _local_tag(tnode.tag) == "t" and tnode.text:
                    inline_parts.append(tnode.text)
    if cell_type == "inlineStr":
        return "".join(inline_parts), has_formula
    if cell_type == "s":
        try:
            idx = int(val_text)
            return (
                shared_strings[idx] if 0 <= idx < len(shared_strings) else ""
            ), has_formula
        except ValueError:
            return "", has_formula
    return val_text, has_formula


def audit_xlsx_file(path: pathlib.Path) -> list[dict[str, Any]]:
    """Audit an .xlsx OOXML archive for 6-char hex fills, error cells, and hardcoded totals."""
    violations: list[dict[str, Any]] = []
    p_str = str(path)
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = sorted(zf.namelist())
            shared_strings = _load_shared_strings(zf)

            if "xl/styles.xml" in names:
                try:
                    styles_root = _safe_xml_fromstring(zf.read("xl/styles.xml"))
                    bad_hex: list[str] = []
                    for elem in styles_root.iter():
                        if _local_tag(elem.tag) in {"fgColor", "bgColor"}:
                            rgb = elem.attrib.get("rgb", "")
                            if rgb and len(rgb) == 6:
                                bad_hex.append(rgb)
                    if bad_hex:
                        violations.append(
                            _make_violation(
                                "XLSX_SIX_CHAR_HEX_COLOR",
                                f"Found {len(bad_hex)} 6-char RGB fill color(s); use 8-char ARGB (e.g. 00EBF1F5).",
                                path=p_str,
                                detail={"samples": bad_hex[:8]},
                            )
                        )
                except ET.ParseError:
                    pass

            sheet_names = [
                n
                for n in names
                if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
            ]
            error_cells: list[str] = []
            hardcoded_totals: list[str] = []
            for sname in sheet_names:
                try:
                    sroot = _safe_xml_fromstring(zf.read(sname))
                except ET.ParseError:
                    continue
                for row in sroot.iter():
                    if _local_tag(row.tag) != "row":
                        continue
                    row_cells: list[tuple[str, str, bool]] = []
                    for cell in row:
                        if _local_tag(cell.tag) != "c":
                            continue
                        ref = cell.attrib.get("r", "")
                        val, has_f = _extract_xlsx_cell_value(cell, shared_strings)
                        if val.strip() in EXCEL_ERROR_TOKENS:
                            error_cells.append(f"{sname}:{ref}={val.strip()}")
                        row_cells.append((ref, val, has_f))
                    first_label = ""
                    for _ref, val, _has_f in row_cells:
                        if val.strip():
                            first_label = val.strip()
                            break
                    if first_label and _TOTAL_ROW_RE.match(first_label):
                        for ref, val, has_f in row_cells:
                            stripped = val.strip()
                            if (
                                stripped
                                and stripped != first_label
                                and not has_f
                                and _NUMERIC_TEXT_RE.match(stripped)
                            ):
                                try:
                                    if abs(float(stripped)) > 0.0:
                                        hardcoded_totals.append(
                                            f"{sname}:{ref}={stripped}"
                                        )
                                except ValueError:
                                    pass

            if error_cells:
                violations.append(
                    _make_violation(
                        "XLSX_FORMULA_ERROR",
                        f"Formula error cell(s) detected: {', '.join(error_cells[:6])}.",
                        path=p_str,
                        detail={"cells": error_cells[:15]},
                    )
                )
            if hardcoded_totals:
                violations.append(
                    _make_violation(
                        "XLSX_HARDCODED_TOTAL_FORMULA",
                        f"Hardcoded numeric value(s) on total row(s) without formula: {', '.join(hardcoded_totals[:6])}.",
                        path=p_str,
                        detail={"cells": hardcoded_totals[:15]},
                    )
                )
    except (OSError, zipfile.BadZipFile) as exc:
        return [
            _make_violation(
                "XLSX_INVALID_ARCHIVE",
                f"Cannot read .xlsx archive: {exc}",
                path=p_str,
            )
        ]

    return violations


def audit_pptx_file(path: pathlib.Path) -> list[dict[str, Any]]:
    """Audit a .pptx OOXML archive for 45-word ceiling and visual anchors per slide."""
    violations: list[dict[str, Any]] = []
    p_str = str(path)
    try:
        with zipfile.ZipFile(path, "r") as zf:
            slide_names = sorted(
                (
                    n
                    for n in zf.namelist()
                    if re.match(r"^ppt/slides/slide\d+\.xml$", n)
                ),
                key=lambda s: int(re.findall(r"\d+", s)[-1]),
            )
            for sname in slide_names:
                slide_num = int(re.findall(r"\d+", sname)[-1])
                try:
                    root = _safe_xml_fromstring(zf.read(sname))
                except ET.ParseError:
                    continue
                words: list[str] = []
                pic_count = 0
                graphic_count = 0
                group_count = 0
                shape_count = 0
                for elem in root.iter():
                    tag = _local_tag(elem.tag)
                    if tag == "t" and elem.text:
                        words.extend(elem.text.split())
                    elif tag == "pic":
                        pic_count += 1
                    elif tag == "graphicFrame":
                        graphic_count += 1
                    elif tag == "grpSp":
                        group_count += 1
                    elif tag == "sp":
                        shape_count += 1

                if len(words) > 45:
                    violations.append(
                        _make_violation(
                            "PPTX_SLIDE_WORD_CEILING",
                            f"Slide {slide_num} has {len(words)} words (ceiling is 45).",
                            path=p_str,
                            detail={"slide": slide_num, "word_count": len(words)},
                        )
                    )
                has_visual = pic_count > 0 or graphic_count > 0 or group_count > 0
                if slide_num >= 2 and not has_visual and shape_count < 3:
                    violations.append(
                        _make_violation(
                            "PPTX_MISSING_VISUAL_ANCHOR",
                            f"Slide {slide_num} lacks a visual anchor (image, chart/table, or >=3 diagram shapes).",
                            path=p_str,
                            detail={
                                "slide": slide_num,
                                "shapes": shape_count,
                                "pics": pic_count,
                                "graphics": graphic_count,
                            },
                        )
                    )
    except (OSError, zipfile.BadZipFile) as exc:
        return [
            _make_violation(
                "PPTX_INVALID_ARCHIVE",
                f"Cannot read .pptx archive: {exc}",
                path=p_str,
            )
        ]

    return violations


def _sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def audit_repo_pins_and_diff(
    workspace: pathlib.Path, paths: list[pathlib.Path]
) -> list[dict[str, Any]]:
    """Enforce .skill-pilot/pins.json invariants and block added # type: ignore lines."""
    violations: list[dict[str, Any]] = []
    pins_file = workspace / ".skill-pilot" / "pins.json"
    if pins_file.is_file():
        try:
            pins = json.loads(pins_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValueError):
            pins = {}
        if isinstance(pins, dict):
            for pair in pins.get("byte_identical") or []:
                if not isinstance(pair, list) or len(pair) < 2:
                    continue
                pa = workspace / str(pair[0])
                pb = workspace / str(pair[1])
                if (
                    pa.is_file()
                    and pb.is_file()
                    and _sha256_file(pa) != _sha256_file(pb)
                ):
                    violations.append(
                        _make_violation(
                            "PIN_BYTE_PARITY_BROKEN",
                            f"Byte-identical pin broken between {pair[0]} and {pair[1]}.",
                            path=str(pb),
                            detail={"pair": pair[:2]},
                        )
                    )
            for rule in pins.get("must_contain") or []:
                if not isinstance(rule, dict) or not rule.get("path"):
                    continue
                target = workspace / str(rule["path"])
                if not target.is_file():
                    continue
                content = target.read_text(encoding="utf-8", errors="replace")
                reason = str(rule.get("reason") or "pinned invariant")
                for pat in rule.get("patterns") or []:
                    if not re.search(str(pat), content):
                        violations.append(
                            _make_violation(
                                "PIN_INVARIANT_MISSING",
                                f"Pinned pattern /{pat}/ missing in {rule['path']} ({reason}).",
                                path=str(target),
                                detail={"pattern": str(pat), "reason": reason},
                            )
                        )

    if (workspace / ".git").exists():
        rel_targets: list[str] = []
        for p in paths:
            try:
                rel_targets.append(
                    p.resolve().relative_to(workspace.resolve()).as_posix()
                )
            except ValueError:
                continue
        cmd = ["git", "-C", str(workspace), "diff", "-U0"]
        if rel_targets:
            cmd.extend(["--", *rel_targets])
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                shell=False,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout:
                cur_file = ""
                for line in proc.stdout.splitlines():
                    if line.startswith("+++ b/"):
                        cur_file = line[6:].strip()
                    elif (
                        cur_file.endswith(".py")
                        and line.startswith("+")
                        and not line.startswith("+++")
                    ):
                        if _TYPE_IGNORE_ADDED_RE.search(line):
                            violations.append(
                                _make_violation(
                                    "DIFF_TYPE_IGNORE_ADDED",
                                    f"Added type suppression in {cur_file}: {line[1:].strip()[:80]}",
                                    path=str(workspace / cur_file),
                                )
                            )
                        base_name = pathlib.PurePosixPath(cur_file).name.lower()
                        is_test_file = base_name.startswith(
                            "test_"
                        ) or base_name.endswith("_test.py")
                        if is_test_file and _TEST_TAMPER_ADDED_RE.search(line):
                            violations.append(
                                _make_violation(
                                    "DIFF_TEST_TAMPERING_ADDED",
                                    f"Added test skip suppression in {cur_file}: {line[1:].strip()[:80]}",
                                    path=str(workspace / cur_file),
                                )
                            )
        except (OSError, subprocess.SubprocessError):
            pass

    return violations


def _read_text_smart(path: pathlib.Path) -> str:
    """Decode text honoring UTF-8 BOM, UTF-16 BOM, UTF-8, and Windows-1252 fallback."""
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def audit_deliverables(
    *,
    paths: list[str] | None = None,
    workspace: str = ".",
    domain: str = "auto",
    final_signoff: bool = False,
    check_pins: bool = True,
) -> dict[str, Any]:
    """Audit deliverable files and workspace anti-regression pins."""
    ws = pathlib.Path(workspace).expanduser().resolve()
    raw_paths = list(paths or [])
    resolved_paths: list[pathlib.Path] = []
    for item in raw_paths:
        cand = pathlib.Path(item).expanduser()
        if not cand.is_absolute():
            cand = ws / cand
        resolved_paths.append(cand.resolve())

    resolved_domain = str(domain or "auto").strip().lower()
    if resolved_domain == "auto":
        blob = " ".join([str(ws), *[str(p) for p in resolved_paths]]).lower()
        if "latrobe" in blob:
            resolved_domain = "latrobe"
        else:
            resolved_domain = "general"

    violations: list[dict[str, Any]] = []
    checked_files: list[str] = []

    for fpath in resolved_paths:
        ext = fpath.suffix.lower()
        if not fpath.is_file():
            violations.append(
                _make_violation(
                    "FILE_NOT_FOUND",
                    f"Target deliverable does not exist: {fpath}",
                    path=str(fpath),
                )
            )
            continue
        checked_files.append(str(fpath))

        if ext == ".pdf" and not final_signoff:
            has_draft_sibling = (
                fpath.with_suffix(".md").is_file()
                or fpath.with_suffix(".docx").is_file()
            )
            if resolved_domain == "latrobe" or has_draft_sibling:
                violations.append(
                    _make_violation(
                        "PDF_EXPORT_BEFORE_FINAL_SIGNOFF",
                        "PDF export detected before explicit final sign-off ('chốt file'). Work in .md/.docx until finalized.",
                        path=str(fpath),
                    )
                )
        elif ext in _PROSE_EXTS:
            text = _read_text_smart(fpath)
            violations.extend(audit_prose_text(text, ext=ext, path=str(fpath)))
        elif ext == ".docx":
            violations.extend(audit_docx_file(fpath))
        elif ext == ".xlsx":
            violations.extend(audit_xlsx_file(fpath))
        elif ext == ".pptx":
            violations.extend(audit_pptx_file(fpath))

    if check_pins:
        violations.extend(audit_repo_pins_and_diff(ws, resolved_paths))

    passed = len(violations) == 0
    return {
        "ok": passed,
        "passed": passed,
        "domain": resolved_domain,
        "checked_files": checked_files,
        "violation_count": len(violations),
        "violations": violations,
    }


def run_pinned_verifications(
    workspace: str = ".",
    project: str | None = None,
    timeout_sec: int = 120,
) -> dict[str, Any]:
    """Run pinned project verification commands from .skill-pilot/pins.json with 1-line receipts."""
    import time

    ws = pathlib.Path(workspace).expanduser().resolve()
    pins_file = ws / ".skill-pilot" / "pins.json"
    if not pins_file.is_file():
        return {
            "ok": False,
            "passed": False,
            "error_code": "PINS_FILE_MISSING",
            "message": f"No pins.json found at {pins_file}",
            "results": [],
            "receipts": [],
        }

    try:
        pins = json.loads(pins_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return {
            "ok": False,
            "passed": False,
            "error_code": "PINS_PARSE_ERROR",
            "message": str(exc),
            "results": [],
            "receipts": [],
        }

    verify_map = pins.get("verify_commands") if isinstance(pins, dict) else None
    if not isinstance(verify_map, dict) or not verify_map:
        return {
            "ok": False,
            "passed": False,
            "error_code": "NO_VERIFY_COMMANDS",
            "message": "pins.json has no verify_commands entries.",
            "results": [],
            "receipts": [],
        }

    if project is not None:
        target_name = str(project).strip()
        if target_name not in verify_map:
            return {
                "ok": False,
                "passed": False,
                "error_code": "UNKNOWN_VERIFY_PROJECT",
                "available_projects": sorted(str(k) for k in verify_map),
                "results": [],
                "receipts": [],
            }
        selected = [(target_name, verify_map[target_name])]
    else:
        selected = sorted((str(k), v) for k, v in verify_map.items())

    results: list[dict[str, Any]] = []
    receipts: list[str] = []
    all_passed = True

    for name, spec in selected:
        if not isinstance(spec, dict) or not isinstance(spec.get("cmd"), list):
            all_passed = False
            receipt = (
                f"project={name} status=fail exit=2 duration_ms=0 "
                "summary=invalid verify_commands entry"
            )
            results.append(
                {
                    "project": name,
                    "ok": False,
                    "exit_code": 2,
                    "duration_ms": 0,
                    "summary": "invalid verify_commands entry",
                    "receipt": receipt,
                }
            )
            receipts.append(receipt)
            continue

        cmd = [str(part) for part in spec["cmd"] if str(part)]
        if not cmd:
            all_passed = False
            receipt = (
                f"project={name} status=fail exit=2 duration_ms=0 summary=empty cmd"
            )
            results.append(
                {
                    "project": name,
                    "ok": False,
                    "exit_code": 2,
                    "duration_ms": 0,
                    "summary": "empty cmd",
                    "receipt": receipt,
                }
            )
            receipts.append(receipt)
            continue

        raw_cwd = str(spec.get("cwd") or ".").strip() or "."
        cwd_cand = pathlib.Path(raw_cwd).expanduser()
        resolved_cwd = (
            cwd_cand if cwd_cand.is_absolute() else (ws / cwd_cand)
        ).resolve()
        if not resolved_cwd.is_dir():
            all_passed = False
            receipt = (
                f"project={name} status=fail exit=2 duration_ms=0 "
                f"summary=cwd not found: {resolved_cwd}"
            )
            results.append(
                {
                    "project": name,
                    "ok": False,
                    "exit_code": 2,
                    "duration_ms": 0,
                    "summary": f"cwd not found: {resolved_cwd}",
                    "receipt": receipt,
                }
            )
            receipts.append(receipt)
            continue

        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                cmd,
                cwd=resolved_cwd,
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max(1, int(timeout_sec)),
                check=False,
            )
            duration_ms = int((time.monotonic() - t0) * 1000)
            combined = f"{proc.stdout or ''}\n{proc.stderr or ''}"
            lines = [ln.strip() for ln in combined.splitlines() if ln.strip()]
            summary = (lines[-1] if lines else "no output")[:120]
            exit_code = int(proc.returncode)
            ok = exit_code == 0
        except subprocess.TimeoutExpired:
            duration_ms = int((time.monotonic() - t0) * 1000)
            exit_code = 124
            summary = f"timed out after {timeout_sec}s"
            ok = False
        except OSError as exc:
            duration_ms = int((time.monotonic() - t0) * 1000)
            exit_code = 127
            summary = str(exc)[:120]
            ok = False

        if not ok:
            all_passed = False
        status = "pass" if ok else "fail"
        receipt = (
            f"project={name} status={status} exit={exit_code} "
            f"duration_ms={duration_ms} summary={summary}"
        )
        results.append(
            {
                "project": name,
                "ok": ok,
                "exit_code": exit_code,
                "duration_ms": duration_ms,
                "summary": summary,
                "receipt": receipt,
            }
        )
        receipts.append(receipt)

    return {
        "ok": all_passed,
        "passed": all_passed,
        "results": results,
        "receipts": receipts,
    }
