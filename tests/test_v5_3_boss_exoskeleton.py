"""Tests for Skill Pilot v5.3.0 / v5.4.0 1-of-1 Boss Exoskeleton features and bug fixes."""

from __future__ import annotations

import importlib.util
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "skill-pilot" / "scripts"
POWER_DIR = REPO_ROOT / "power_pack"
HOOK_SCRIPT = REPO_ROOT / "hooks" / "agy_hook.mjs"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
if str(POWER_DIR) not in sys.path:
    sys.path.insert(0, str(POWER_DIR))

import deliverable_audit
import output_filter

HAS_MCP = importlib.util.find_spec("mcp") is not None
HAS_MODEL2VEC = importlib.util.find_spec("model2vec") is not None


def _has_node_sqlite() -> bool:
    if not shutil.which("node"):
        return False
    try:
        proc = subprocess.run(
            [
                "node",
                "--no-warnings",
                "-e",
                "import('node:sqlite').then(()=>process.exit(0)).catch(()=>process.exit(1))",
            ],
            capture_output=True,
            timeout=10,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


HAS_NODE_SQLITE = _has_node_sqlite()


def _run_hook(event_name: str, payload: dict[str, object]) -> dict[str, object]:
    proc = subprocess.run(
        ["node", "--no-warnings", str(HOOK_SCRIPT), event_name],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"Hook failed: {proc.stderr}"
    return json.loads(proc.stdout.strip() or "{}")


def _write_synthetic_docx(path: pathlib.Path, *, bad_shd: bool) -> None:
    if bad_shd:
        shd_xml = '<w:tc><w:p><w:r><w:t>Hello</w:t></w:r></w:p><w:shd w:fill="EBF1F5"/></w:tc>'
        ref_xml = "<w:p><w:r><w:t>References</w:t></w:r></w:p><w:p><w:r><w:t>Smith 2024 no link</w:t></w:r></w:p>"
    else:
        shd_xml = '<w:tc><w:tcPr><w:shd w:fill="EBF1F5"/></w:tcPr><w:p><w:r><w:t>Hello</w:t></w:r></w:p></w:tc>'
        ref_xml = "<w:p><w:r><w:t>References</w:t></w:r></w:p><w:p><w:r><w:t>Smith (2024) https://doi.org/10.1000/xyz</w:t></w:r></w:p>"
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body><w:tbl><w:tr>{shd_xml}</w:tr></w:tbl>{ref_xml}</w:body>"
        "</w:document>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", doc_xml)


def _write_synthetic_xlsx(path: pathlib.Path, *, bad: bool) -> None:
    rgb = "EBF1F5" if bad else "00EBF1F5"
    total_cell = (
        '<c r="B2"><v>250</v></c>'
        if bad
        else '<c r="B2"><f>SUM(B1:B1)</f><v>250</v></c>'
    )
    err_cell = (
        '<c r="C2" t="e"><v>#REF!</v></c>'
        if bad
        else '<c r="C2"><f>B1+0</f><v>250</v></c>'
    )
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<fills><fill><patternFill patternType="solid"><fgColor rgb="{rgb}"/></patternFill></fill></fills>'
        "</styleSheet>"
    )
    shared_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="1" uniqueCount="1">'
        "<si><t>Total</t></si>"
        "</sst>"
    )
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData>"
        '<row r="1"><c r="B1"><v>250</v></c></row>'
        f'<row r="2"><c r="A2" t="s"><v>0</v></c>{total_cell}{err_cell}</row>'
        "</sheetData>"
        "</worksheet>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("xl/styles.xml", styles_xml)
        zf.writestr("xl/sharedStrings.xml", shared_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)


def _write_synthetic_pptx(path: pathlib.Path, *, bad: bool) -> None:
    if bad:
        words = " ".join(f"word{i}" for i in range(52))
        extra = ""
    else:
        words = "Concise visual anchor slide with key finding"
        extra = "<p:graphicFrame/>"
    slide_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        f"<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>{words}</a:t></a:r></a:p></p:txBody></p:sp>{extra}</p:spTree></p:cSld>"
        "</p:sld>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("ppt/slides/slide1.xml", slide_xml)
        zf.writestr("ppt/slides/slide2.xml", slide_xml)


class TestDeliverableAuditAndDiffFilter(unittest.TestCase):
    def test_deliverable_audit_prose_and_pdf_gate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td) / "LaTrobe"
            ws.mkdir()
            bad_md = ws / "draft.md"
            bad_md.write_text(
                "This report will delve into the landscape \u2014 really bad -- ok.\n"
                "Budget is $100 today.\n"
                "CLI flag `--format json` and escaped \\$50 and `$200` are fine.\n",
                encoding="utf-8",
            )
            pdf = ws / "draft.pdf"
            pdf.write_bytes(b"%PDF-1.4")

            res = deliverable_audit.audit_deliverables(
                paths=[str(bad_md), str(pdf)],
                workspace=str(ws),
                final_signoff=False,
                check_pins=False,
            )
            codes = {v["code"] for v in res["violations"]}
            self.assertFalse(res["passed"])
            self.assertIn("EM_DASH_FORBIDDEN", codes)
            self.assertIn("DOUBLE_HYPHEN_PROSE", codes)
            self.assertIn("BANNED_AI_VOCAB", codes)
            self.assertIn("UNESCAPED_DOLLAR_CURRENCY", codes)
            self.assertIn("PDF_EXPORT_BEFORE_FINAL_SIGNOFF", codes)

            clean_md = ws / "clean.md"
            clean_md.write_text(
                "Revenue reached \\$100 in FY2025, with `$200` projected via `--format json`.\n",
                encoding="utf-8",
            )
            res_ok = deliverable_audit.audit_deliverables(
                paths=[str(clean_md), str(pdf)],
                workspace=str(ws),
                final_signoff=True,
                check_pins=False,
            )
            self.assertEqual(res_ok["passed"], True, res_ok["violations"])

    def test_deliverable_audit_ooxml_docx_xlsx_pptx(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td)
            bad_docx = ws / "bad.docx"
            good_docx = ws / "good.docx"
            bad_xlsx = ws / "bad.xlsx"
            good_xlsx = ws / "good.xlsx"
            bad_pptx = ws / "bad.pptx"
            good_pptx = ws / "good.pptx"

            _write_synthetic_docx(bad_docx, bad_shd=True)
            _write_synthetic_docx(good_docx, bad_shd=False)
            _write_synthetic_xlsx(bad_xlsx, bad=True)
            _write_synthetic_xlsx(good_xlsx, bad=False)
            _write_synthetic_pptx(bad_pptx, bad=True)
            _write_synthetic_pptx(good_pptx, bad=False)

            bad_res = deliverable_audit.audit_deliverables(
                paths=[str(bad_docx), str(bad_xlsx), str(bad_pptx)],
                workspace=str(ws),
                check_pins=False,
            )
            codes = {v["code"] for v in bad_res["violations"]}
            self.assertIn("DOCX_SHD_WITHOUT_TCPR", codes)
            self.assertIn("DOCX_REFERENCES_MISSING_DOI", codes)
            self.assertIn("XLSX_SIX_CHAR_HEX_COLOR", codes)
            self.assertIn("XLSX_FORMULA_ERROR", codes)
            self.assertIn("XLSX_HARDCODED_TOTAL_FORMULA", codes)
            self.assertIn("PPTX_SLIDE_WORD_CEILING", codes)
            self.assertIn("PPTX_MISSING_VISUAL_ANCHOR", codes)

            good_res = deliverable_audit.audit_deliverables(
                paths=[str(good_docx), str(good_xlsx), str(good_pptx)],
                workspace=str(ws),
                check_pins=False,
            )
            self.assertTrue(good_res["passed"], good_res["violations"])

    def test_deliverable_audit_repo_pins_and_type_ignore(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td)
            (ws / ".skill-pilot").mkdir()
            (ws / "AGENTS.md").write_text("rule A\n", encoding="utf-8")
            (ws / "CLAUDE.md").write_text("rule B\n", encoding="utf-8")
            (ws / "study_portal").mkdir()
            (ws / "study_portal" / "app.js").write_text(
                "const x = 1;\n", encoding="utf-8"
            )
            (ws / ".skill-pilot" / "pins.json").write_text(
                json.dumps(
                    {
                        "byte_identical": [["AGENTS.md", "CLAUDE.md"]],
                        "must_contain": [
                            {
                                "path": "study_portal/app.js",
                                "patterns": [r"function\s+resetQuiz"],
                                "reason": "Keep quiz shuffle",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            res = deliverable_audit.audit_deliverables(paths=[], workspace=str(ws))
            codes = {v["code"] for v in res["violations"]}
            self.assertIn("PIN_BYTE_PARITY_BROKEN", codes)
            self.assertIn("PIN_INVARIANT_MISSING", codes)

            # Verify added # type: ignore in git diff is flagged
            subprocess.run(["git", "init", "-q"], cwd=ws, check=True)
            pyf = ws / "mod.py"
            pyf.write_text("x: int = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "mod.py"], cwd=ws, check=True)
            subprocess.run(
                [
                    "git",
                    "-c",
                    "user.name=t",
                    "-c",
                    "user.email=t@t",
                    "commit",
                    "-q",
                    "-m",
                    "init",
                ],
                cwd=ws,
                check=True,
            )
            pyf.write_text("x: int = 'bad'  # type: ignore\n", encoding="utf-8")
            res2 = deliverable_audit.audit_deliverables(
                paths=[str(pyf)], workspace=str(ws)
            )
            self.assertIn(
                "DIFF_TYPE_IGNORE_ADDED", {v["code"] for v in res2["violations"]}
            )

    def test_git_diff_context_lines_preserved(self) -> None:
        lines = [
            "diff --git a/app.py b/app.py",
            "--- a/app.py",
            "+++ b/app.py",
            "@@ -1,100 +1,100 @@",
        ]
        for i in range(1, 101):
            if i == 50:
                lines.append("-old_value = 1")
                lines.append("+new_value = 2")
            else:
                lines.append(f" context_line_{i} = {i}")
        raw_diff = "\n".join(lines)
        filtered = output_filter.filter_git_output(raw_diff, ["git", "diff"])
        self.assertIn(" context_line_48 = 48", filtered)
        self.assertIn(" context_line_49 = 49", filtered)
        self.assertIn("-old_value = 1", filtered)
        self.assertIn("+new_value = 2", filtered)
        self.assertIn(" context_line_51 = 51", filtered)
        self.assertIn(" context_line_52 = 52", filtered)
        self.assertIn("lines omitted", filtered)


@unittest.skipUnless(
    HAS_NODE_SQLITE, "Node 22.5+ with node:sqlite required for agy_hook.mjs tests"
)
class TestAgyHookV53(unittest.TestCase):
    def test_hook_idempotency_stopwords_cortex_thrash_and_deliverable_stop(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as td:
            common = {
                "conversationId": "conv-v53",
                "artifactDirectoryPath": td,
                "cwd": td,
            }
            r1 = _run_hook(
                "PreInvocation",
                {
                    **common,
                    "invocationNum": 0,
                    "lastUserInput": "Lam assignment 2 FIN2003",
                },
            )
            msg1 = str(r1["injectSteps"][0]["systemMessage"]["systemMessage"])
            self.assertIn("Hoang Anh Nguyen", msg1)
            self.assertIn("22854760", msg1)

            # Duplicate prompt on same conversationId returns {}
            r_dup = _run_hook(
                "PreInvocation",
                {
                    **common,
                    "invocationNum": 0,
                    "lastUserInput": "Lam assignment 2 FIN2003",
                },
            )
            self.assertEqual(r_dup, {})

            # Bong course routes to LaTrobe_Bong, not Hoang Anh
            r_bong = _run_hook(
                "PreInvocation",
                {
                    **common,
                    "invocationNum": 0,
                    "lastUserInput": "Lam bai tap FIN1002 cua Bong",
                },
            )
            msg_bong = str(r_bong["injectSteps"][0]["systemMessage"]["systemMessage"])
            self.assertIn("LaTrobe_Bong", msg_bong)
            self.assertNotIn("22854760", msg_bong)

            # Stopword-heavy Vietnamese prompt must not false-match business-analyst / financial-data-analyst
            r_noise = _run_hook(
                "PreInvocation",
                {
                    **common,
                    "invocationNum": 0,
                    "lastUserInput": "hoàn thành tất cả mọi thứ rồi chứ rà soát lại 1 lượt dành nhiều tài nguyên nhất",
                },
            )
            msg_noise = str(
                (r_noise.get("injectSteps") or [{}])[0]
                .get("systemMessage", {})
                .get("systemMessage", "")
            )
            self.assertNotIn("business-analyst", msg_noise)
            self.assertNotIn("financial-data-analyst", msg_noise)

            # 3 consecutive tool errors trigger Anti-Thrash Breaker
            for _ in range(3):
                _run_hook(
                    "PostToolUse",
                    {
                        **common,
                        "toolCall": {
                            "name": "run_command",
                            "args": {"CommandLine": "bad"},
                        },
                        "error": "boom",
                    },
                )
            r_thrash = _run_hook(
                "PreInvocation",
                {
                    **common,
                    "invocationNum": 1,
                    "lastUserInput": "Lam bai tap FIN1002 cua Bong",
                },
            )
            self.assertIn(
                "Anti-Thrash Breaker",
                str(r_thrash["injectSteps"][0]["systemMessage"]["systemMessage"]),
            )

            # Deliverable edit blocks Stop until pilot_verify_deliverable runs
            _run_hook(
                "PostToolUse",
                {
                    **common,
                    "toolCall": {
                        "name": "edit_file",
                        "args": {"Path": str(pathlib.Path(td) / "report.docx")},
                    },
                },
            )
            r_stop_block = _run_hook(
                "Stop",
                {
                    **common,
                    "continuationActive": False,
                    "terminationReason": "NO_TOOL_CALL",
                    "fullyIdle": True,
                },
            )
            self.assertEqual(r_stop_block.get("decision"), "continue")
            self.assertIn("deliverable", str(r_stop_block.get("reason", "")).lower())

            _run_hook(
                "PostToolUse",
                {
                    **common,
                    "toolCall": {
                        "name": "call_mcp_tool",
                        "args": {
                            "ToolName": "pilot_verify_deliverable",
                            "Arguments": {},
                        },
                    },
                },
            )
            r_stop_ok = _run_hook(
                "Stop",
                {
                    **common,
                    "continuationActive": False,
                    "terminationReason": "NO_TOOL_CALL",
                    "fullyIdle": True,
                },
            )
            self.assertEqual(r_stop_ok, {})


@unittest.skipUnless(HAS_MCP, "Power Pack mcp runtime required")
class TestPowerPackV53(unittest.TestCase):
    def test_win_bins_resolves_winget_tools(self) -> None:
        from skill_pilot_mcp import win_bins

        win_bins.clear_cache()
        for tool in ("rg", "fd", "jq", "duckdb", "yt-dlp"):
            resolved = win_bins.resolve_binary(tool)
            self.assertIsNotNone(
                resolved, f"Expected {tool} to resolve via PATH or WinGet"
            )

    def test_boss_lock_and_verify_diff_end_to_end(self) -> None:
        from skill_pilot_mcp import server

        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td)
            subprocess.run(["git", "init", "-q"], cwd=ws, check=True)
            app = ws / "app.py"
            app.write_text("value = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "app.py"], cwd=ws, check=True)
            subprocess.run(
                [
                    "git",
                    "-c",
                    "user.name=t",
                    "-c",
                    "user.email=t@t",
                    "commit",
                    "-q",
                    "-m",
                    "init",
                ],
                cwd=ws,
                check=True,
            )

            lock_res = server.pilot_boss_lock(
                request="Update app value to 2",
                files=["app.py"],
                skills=[],
                workspace=str(ws),
            )
            self.assertTrue(lock_res["ok"])
            self.assertTrue(lock_res["spec_written"])

            app.write_text("value = 2\n", encoding="utf-8")
            ev_path = ws / ".skill-pilot" / "ev.json"
            ev_path.parent.mkdir(parents=True, exist_ok=True)
            ev_path.write_text(
                json.dumps(
                    {
                        "req-1": {
                            "command": "python -c 'import app; assert app.value == 2'",
                            "exit_code": 0,
                            "observed": "app.value evaluated to 2 with exit code 0",
                        }
                    }
                ),
                encoding="utf-8",
            )
            ver = server.pilot_verify_diff(
                session_path=lock_res["session_path"],
                step_id="step-1",
                workspace=str(ws),
                evidence_path=str(ev_path),
            )
            self.assertTrue(ver.get("passed"), ver)

            # Re-locking the same session.json must succeed cleanly (v5.3.1 regression).
            relock_res = server.pilot_boss_lock(
                request="Update app value to 3",
                files=["app.py"],
                skills=[],
                workspace=str(ws),
            )
            self.assertTrue(relock_res["ok"])
            self.assertGreater(relock_res["revision"], lock_res["revision"])

    def test_token_audit_synthetic_transcript(self) -> None:
        from skill_pilot_mcp import token_audit

        with tempfile.TemporaryDirectory() as td:
            tr = pathlib.Path(td) / "transcript.jsonl"
            records = [
                {
                    "tool": "read_file",
                    "args": {"Path": "C:\\skills\\demo\\SKILL.md"},
                    "output": "instruction " * 400,
                },
                {
                    "tool": "read_file",
                    "args": {"Path": "C:\\skills\\other\\SKILL.md"},
                    "output": "rule " * 400,
                },
                {
                    "tool": "run_command",
                    "args": {"CommandLine": "pytest"},
                    "output": "passed " * 800,
                },
                {
                    "tool": "invoke_subagent",
                    "args": {"Model": "inherit", "Role": "Helper"},
                },
                {
                    "tool": "invoke_subagent",
                    "args": {"Model": "inherit", "Role": "Helper2"},
                },
            ]
            tr.write_text(
                "\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8"
            )
            rep = token_audit.audit_session_tokens(transcript_path=str(tr))
            self.assertTrue(rep["ok"])
            self.assertEqual(rep["skill_md_reads"], 2)
            self.assertEqual(rep["subagent_calls"], 2)
            self.assertGreaterEqual(len(rep["recommendations"]), 2)

    def test_token_audit_real_antigravity_schema(self) -> None:
        from skill_pilot_mcp import token_audit

        with tempfile.TemporaryDirectory() as td:
            tr = pathlib.Path(td) / "transcript.jsonl"
            records = [
                {
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "model": "MODEL_TEST",
                    "input_tokens": 1000,
                    "cache_read_tokens": 800,
                    "output_tokens": 120,
                    "tool_calls": [
                        {
                            "name": "read_file",
                            "args": {
                                "Path": json.dumps(
                                    r"C:\Antigravity\tools\skill-pilot\skills\skill-pilot\SKILL.md"
                                )
                            },
                        }
                    ],
                }
            ]
            tr.write_text(
                "\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8"
            )
            rep = token_audit.audit_session_tokens(transcript_path=str(tr))
            self.assertTrue(rep["ok"])
            self.assertEqual(rep["skill_md_reads"], 1)
            self.assertEqual(rep["total_input_tokens"], 1000)
            self.assertEqual(rep["total_cache_read_tokens"], 800)
            self.assertEqual(rep["cache_hit_pct"], 44.4)
            self.assertEqual(rep["models"], {"MODEL_TEST": 1})

    def test_ingest_ooxml_docx_xlsx_pptx_direct(self) -> None:
        try:
            import docx
            import openpyxl
            from pptx import Presentation
            from skill_pilot_mcp import ingest
        except ImportError as exc:
            self.skipTest(f"Optional Power Pack OOXML dependency unavailable: {exc}")

        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            db = base / "vault.db"

            dpath = base / "sample.docx"
            doc = docx.Document()
            doc.add_heading("Revenue Summary", level=1)
            doc.add_paragraph("Net margin reached 18 percent in Q4.")
            tbl = doc.add_table(rows=2, cols=2)
            tbl.cell(0, 0).text = "Metric"
            tbl.cell(0, 1).text = "Value"
            tbl.cell(1, 0).text = "Revenue"
            tbl.cell(1, 1).text = "100"
            doc.save(str(dpath))

            xpath = base / "sample.xlsx"
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.append(["Item", "Amount"])
            ws.append(["Coffee", 50])
            wb.save(str(xpath))

            ppath = base / "sample.pptx"
            prs = Presentation()
            slide = prs.slides.add_slide(prs.slide_layouts[1])
            slide.shapes.title.text = "Key Takeaway"
            prs.save(str(ppath))

            for fpath, expected in (
                (dpath, "Net margin"),
                (xpath, "Coffee"),
                (ppath, "Key Takeaway"),
            ):
                res = ingest.ingest_target(str(fpath), db_path=db)
                self.assertTrue(res["ok"], f"{fpath.name}: {res}")
                self.assertIn(expected, res["preview"])

    @unittest.skipUnless(
        HAS_NODE_SQLITE, "Node 22.5+ with node:sqlite required for agy_hook.mjs tests"
    )
    def test_hook_strips_skill_pilot_prefix_and_updates_track(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            r = _run_hook(
                "PreInvocation",
                {
                    "conversationId": "conv-prefix-v531",
                    "artifactDirectoryPath": td,
                    "cwd": td,
                    "invocationNum": 0,
                    "lastUserInput": "/skill-pilot benchmark kiem tra tinh nang",
                },
            )
            msg = str(
                (r.get("injectSteps") or [{}])[0]
                .get("systemMessage", {})
                .get("systemMessage", "")
            )
            self.assertNotIn("Domain: Vibe-Coding", msg)
            self.assertNotIn("Track hint:", msg)
            self.assertIn("[Skill Router]", msg)

            # Assert real active skill paths resolve and Vietnamese "no" does not zero search.
            from skill_pilot_mcp import hybrid_index

            active_recs = hybrid_index._collect_all_records(REPO_ROOT)
            sp_rec = next(
                (
                    x
                    for x in active_recs
                    if x["tier"] == "active" and "SKILL.md" in str(x["path"])
                ),
                None,
            )
            self.assertIsNotNone(sp_rec)
            self.assertTrue(str(sp_rec["path"]).endswith("SKILL.md"), sp_rec)

    @unittest.skipUnless(
        HAS_NODE_SQLITE, "Node 22.5+ with node:sqlite required for agy_hook.mjs tests"
    )
    def test_resume_capsule_reads_session_ledger_seq(self) -> None:
        import context_vault

        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td)
            vdb = ws / ".skill-pilot" / "context_vault.db"
            context_vault.record_ledger_event(
                vdb,
                session_id="conv-resume",
                kind="decision",
                summary="Keep PDF locked until chot file",
            )
            sdir = ws / "scratch"
            sdir.mkdir(parents=True)
            (sdir / ".sp_hook_state.json").write_text(
                json.dumps(
                    {
                        "dirtyEdits": False,
                        "dirtyCodeFiles": False,
                        "dirtyDeliverables": False,
                        "turnCount": 12,
                        "lastDomainId": "latrobe_hoang_anh",
                    }
                ),
                encoding="utf-8",
            )
            _run_hook(
                "PostToolUse",
                {
                    "conversationId": "conv-resume",
                    "artifactDirectoryPath": str(ws),
                    "cwd": str(ws),
                    "toolCall": {
                        "name": "run_command",
                        "args": {"CommandLine": "python -m unittest"},
                    },
                },
            )
            resume_md = (ws / ".skill-pilot" / "RESUME_READY.md").read_text(
                encoding="utf-8"
            )
            self.assertIn("## Recent Ledger", resume_md)
            self.assertIn("Keep PDF locked until chot file", resume_md)

    def test_sync_ahead_of_remote(self) -> None:
        import skill_pilot_sync

        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            origin = base / "BaconNguyen2510" / "skill-pilot.git"
            origin.parent.mkdir(parents=True)
            subprocess.run(["git", "init", "--bare", "-q", str(origin)], check=True)
            work = base / "work"
            subprocess.run(["git", "clone", "-q", str(origin), str(work)], check=True)
            subprocess.run(["git", "config", "user.name", "t"], cwd=work, check=True)
            subprocess.run(["git", "config", "user.email", "t@t"], cwd=work, check=True)
            f = work / "README.md"
            f.write_text("v1\n", encoding="utf-8")
            subprocess.run(["git", "add", "README.md"], cwd=work, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "v1"], cwd=work, check=True)
            subprocess.run(
                ["git", "push", "-q", "-u", "origin", "HEAD:main"], cwd=work, check=True
            )
            subprocess.run(
                ["git", "checkout", "-q", "-B", "main"], cwd=work, check=True
            )
            f.write_text("v2 local\n", encoding="utf-8")
            subprocess.run(["git", "add", "README.md"], cwd=work, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "v2"], cwd=work, check=True)

            orig_last = skill_pilot_sync.LAST_SYNC_PATH
            try:
                skill_pilot_sync.LAST_SYNC_PATH = base / "last_sync.json"
                res = skill_pilot_sync.auto_sync(work, check_only=True)
            finally:
                skill_pilot_sync.LAST_SYNC_PATH = orig_last

            self.assertTrue(res["ok"])
            self.assertEqual(res["status"], "ahead_of_remote")

    @unittest.skipUnless(HAS_MODEL2VEC, "model2vec optional")
    def test_compiled_card_generation_and_search(self) -> None:
        from skill_pilot_mcp import hybrid_index

        with tempfile.TemporaryDirectory() as td:
            sm = pathlib.Path(td) / "SKILL.md"
            sm.write_text(
                "---\nname: demo-skill\ndescription: Demo tool\n---\n\n"
                "## Workflow\nMUST verify outputs using scripts/run_check.py before closing.\n\n"
                "## Notes\nCall pilot_run for verbose commands.\n",
                encoding="utf-8",
            )
            card = hybrid_index.compile_skill_card("demo-skill", "Demo tool", str(sm))
            self.assertLessEqual(len(card), 900)
            self.assertIn("Slices:", card)
            self.assertIn("Workflow L", card)
            self.assertIn("MUST verify", card)
            self.assertIn("scripts/run_check.py", card)

            tmp_db = pathlib.Path(td) / "test_skill_index.db"
            rb = hybrid_index.rebuild_skill_index(
                db_path=tmp_db, workspace=REPO_ROOT, use_embeddings=False
            )
            self.assertTrue(rb["ok"])
            res = hybrid_index.hybrid_search_skills(
                "excel workbook",
                db_path=tmp_db,
                workspace=REPO_ROOT,
                top_k=2,
                include_cards=True,
            )
            self.assertTrue(res["ok"])
            if res["matches"]:
                self.assertIn("compiled_card", res["matches"][0])
                self.assertTrue(res["matches"][0]["compiled_card"])


if __name__ == "__main__":
    unittest.main()
