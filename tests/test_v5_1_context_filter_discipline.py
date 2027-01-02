"""Tests for Skill Pilot v5.1: context vault, output filter, discipline, and CLI."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT / "skills" / "skill-pilot" / "scripts"
WRAPPER_SCRIPT = ROOT / "scripts" / "skill_scout.py"
CANONICAL_SCRIPT = SCRIPTS_DIR / "skill_scout.py"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import context_vault
import output_filter


class ContextVaultTests(unittest.TestCase):
    def test_markdown_chunking_preserves_headings_and_fences(self) -> None:
        big_code = "\n\n".join(f"line_{i} = {i} * 2" for i in range(40))
        md = (
            "# Guide\n"
            "Intro line.\n\n"
            "## Setup\n"
            "```python\n"
            "x = 1\n"
            "```\n\n"
            "### Big Block\n"
            "```python\n"
            f"{big_code}\n"
            "```\n"
        )
        chunks = context_vault.chunk_text(md, kind="md", max_chunk_bytes=220)
        self.assertGreaterEqual(len(chunks), 3)
        titles = [c["title"] for c in chunks]
        self.assertIn("Guide", titles)
        self.assertIn("Guide > Setup", titles)
        self.assertIn("Guide > Setup > Big Block", titles)
        for ch in chunks:
            if "line_" in ch["body"]:
                self.assertTrue(ch["body"].startswith("```python\n"))
                self.assertTrue(ch["body"].rstrip().endswith("```"))
            self.assertLessEqual(ch["bytes"], 220)

    def test_fts5_search_sanitizes_punctuation_and_reads_bounded_slices(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = pathlib.Path(td) / "vault.db"
            res = context_vault.index_content(
                db,
                source_id="auth-doc",
                text=(
                    "# Auth\n"
                    "## Token Expiry\n"
                    "Token expiry check failed on C:\\app\\auth.py:42 with error (code-401).\n"
                    + "\n".join(f"filler line {i}" for i in range(1, 20))
                ),
                label="auth.md",
                kind="md",
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["fts5"])

            search_res = context_vault.search_vault(
                db,
                queries=[r"C:\app\auth.py:42 -error (code-401)"],
                limit=5,
            )
            self.assertTrue(search_res["ok"])
            self.assertTrue(search_res["matches"])
            self.assertEqual(search_res["matches"][0]["source_id"], "auth-doc")
            self.assertIn("Auth > Token Expiry", search_res["matches"][0]["title"])

            read_res = context_vault.read_source(
                db, source_id="auth-doc", start_line=1, max_lines=3
            )
            self.assertTrue(read_res["ok"])
            self.assertEqual(read_res["returned_lines"], 3)
            self.assertTrue(read_res["truncated"])

            grep_res = context_vault.read_source(
                db, source_id="auth-doc", grep_pattern=r"code-401"
            )
            self.assertTrue(grep_res["ok"])
            self.assertEqual(grep_res["matched_lines"], 1)

            bad_rx = context_vault.read_source(
                db, source_id="auth-doc", grep_pattern=r"[unclosed"
            )
            self.assertFalse(bad_rx["ok"])
            self.assertEqual(bad_rx["error_code"], "INVALID_PATTERN")

    def test_ledger_priority_budget_pointer_collapse_and_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = pathlib.Path(td) / "vault.db"
            context_vault.record_ledger_event(
                db, session_id="s-a", kind="goal", summary="Ship Skill Pilot v5.1"
            )
            context_vault.record_ledger_event(
                db,
                session_id="s-a",
                kind="open_error",
                summary="X" * 240,
                detail_source_id="cmd-err1",
            )
            context_vault.record_ledger_event(
                db,
                session_id="s-a",
                kind="ruling",
                summary="Ruling: keep SQLite stdlib | zero deps | none",
            )
            context_vault.record_ledger_event(
                db,
                session_id="s-b",
                kind="goal",
                summary="FOREIGN SESSION SECRET",
            )
            res = context_vault.render_resume_state(
                db, session_id="s-a", budget_bytes=480
            )
            self.assertTrue(res["ok"])
            self.assertLessEqual(res["bytes"], 480)
            block = res["state_block"]
            self.assertIn("Ship Skill Pilot v5.1", block)
            self.assertIn("skill_scout.py vault read --id cmd-err1", block)
            self.assertNotIn("FOREIGN SESSION SECRET", block)

            purged = context_vault.vault_purge(db, session_id="s-a")
            self.assertTrue(purged["ok"])
            self.assertEqual(purged["deleted_ledger_events"], 3)
            stats = context_vault.vault_stats(db)
            self.assertEqual(stats["ledger_events"], 1)


class OutputFilterTests(unittest.TestCase):
    def test_normalize_strips_ansi_cr_and_dedups(self) -> None:
        raw = "\x1b[32mhello\x1b[0m\nold\rnew\nrepeat\nrepeat\nrepeat\nrepeat\n"
        norm = output_filter.normalize_output(raw)
        self.assertEqual(norm, "hello\nnew\nrepeat (x4)\n")

    def test_test_filter_collapses_passes_and_keeps_failures(self) -> None:
        passes = "\n".join(f"test_case_{i} (Suite) ... ok" for i in range(40))
        raw = (
            f"{passes}\n"
            "FAIL: test_login (Suite)\n"
            "Traceback (most recent call last):\n"
            "  File 'auth.py', line 12, in test_login\n"
            "AssertionError: 401 != 200\n"
            "----------------------------------------------------------------------\n"
            "Ran 41 tests in 0.12s\n"
            "FAILED (failures=1)\n"
        )
        filtered, used = output_filter.apply_output_filter(
            raw, command=["python", "-m", "unittest"], exit_code=1
        )
        self.assertEqual(used, "test")
        self.assertIn("[tests: 40 passed collapsed]", filtered)
        self.assertIn("AssertionError: 401 != 200", filtered)
        self.assertIn("FAILED (failures=1)", filtered)
        self.assertLess(len(filtered.encode("utf-8")), len(raw.encode("utf-8")))

    def test_git_and_lint_filters_and_bypass_and_never_worse(self) -> None:
        git_raw = (
            "On branch main\n"
            '  (use "git add <file>..." to update what will be committed)\n'
            '  (use "git restore <file>..." to discard changes)\n'
            "\tmodified: a.py\n"
        )
        gf, gused = output_filter.apply_output_filter(
            git_raw, command=["git", "status"], exit_code=0
        )
        self.assertEqual(gused, "git")
        self.assertNotIn("git restore", gf)
        self.assertIn("modified: a.py", gf)

        lint_lines = "\n".join(
            f"src/mod_{i}.py:{i}:1: E501 line too long" for i in range(60)
        )
        lf, lused = output_filter.apply_output_filter(
            lint_lines, command=["ruff", "check", "."], exit_code=1
        )
        self.assertEqual(lused, "lint")
        self.assertIn("+20 more diagnostics", lf)

        short = "ok\n"
        pf, pused = output_filter.apply_output_filter(
            short, command=["git", "status"], exit_code=0
        )
        self.assertEqual(pf, short)
        self.assertTrue(pused.endswith(":passthrough"))

        bf, bused = output_filter.apply_output_filter(
            git_raw, command=["git", "status"], exit_code=0, filter_hint="bypass"
        )
        self.assertEqual(bf, git_raw)
        self.assertEqual(bused, "bypass")

    def test_run_filtered_command_tee_on_failure_and_gain_summary(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td)
            db = ws / ".skill-pilot" / "context_vault.db"
            code = (
                "import sys; "
                "print('\\n'.join(f'test_{i} ... ok' for i in range(50))); "
                "print('FAIL: test_boom\\nAssertionError: bad'); "
                "sys.exit(2)"
            )
            res = output_filter.run_filtered_command(
                [sys.executable, "-c", code],
                cwd=ws,
                db_path=db,
                filter_hint="test",
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["exit_code"], 2)
            self.assertIsNotNone(res["raw_source_id"])
            self.assertIn("AssertionError: bad", res["output"])
            self.assertIn("skill_scout.py vault read --id", res["output"])

            recalled = context_vault.read_source(
                db, source_id=str(res["raw_source_id"]), max_lines=5
            )
            self.assertTrue(recalled["ok"])
            self.assertIn("test_0 ... ok", recalled["content"])

            gain = output_filter.summarize_gain(db)
            self.assertTrue(gain["ok"])
            self.assertEqual(gain["commands"], 1)
            self.assertGreater(gain["saved_bytes"], 0)
            self.assertIn(
                "Not a total LLM billing percentage", gain["measurement_note"]
            )


class CliAndDocsV51Tests(unittest.TestCase):
    def _run_cli(
        self, script: pathlib.Path, *args: str
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(script), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )

    def test_cli_end_to_end_canonical_and_wrapper(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td)
            doc = ws / "notes.md"
            doc.write_text(
                "# Notes\n## Parity\nSQLite FTS5 BM25 works cleanly.\n",
                encoding="utf-8",
            )

            # Canonical doctor check
            doc_proc = self._run_cli(CANONICAL_SCRIPT, "doctor")
            self.assertEqual(doc_proc.returncode, 0, msg=doc_proc.stderr)
            doc_json = json.loads(doc_proc.stdout)
            expected_ver = json.loads(
                (ROOT / "plugin.json").read_text(encoding="utf-8")
            )["version"]
            self.assertEqual(doc_json["cli_version"], expected_ver)
            self.assertTrue(doc_json["manifest_versions_consistent"])
            self.assertTrue(doc_json["cli_matches_manifests"])
            self.assertTrue(doc_json["sqlite_fts5_available"])

            # Wrapper vault index -> search -> ledger -> resume -> stats
            idx = self._run_cli(
                WRAPPER_SCRIPT,
                "vault",
                "index",
                "--workspace",
                str(ws),
                "--id",
                "notes",
                "--file",
                str(doc),
            )
            self.assertEqual(idx.returncode, 0, msg=idx.stderr)

            srch = self._run_cli(
                WRAPPER_SCRIPT,
                "vault",
                "search",
                "--workspace",
                str(ws),
                "--query",
                "BM25",
            )
            self.assertEqual(srch.returncode, 0, msg=srch.stderr)
            self.assertEqual(
                json.loads(srch.stdout)["matches"][0]["source_id"], "notes"
            )

            led = self._run_cli(
                WRAPPER_SCRIPT,
                "vault",
                "ledger",
                "--workspace",
                str(ws),
                "--session-id",
                "s1",
                "--kind",
                "goal",
                "--summary",
                "Verify v5.1 wrapper",
            )
            self.assertEqual(led.returncode, 0, msg=led.stderr)

            res = self._run_cli(
                WRAPPER_SCRIPT,
                "vault",
                "resume",
                "--workspace",
                str(ws),
                "--session-id",
                "s1",
                "--format",
                "text",
            )
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            self.assertIn("Verify v5.1 wrapper", res.stdout)

            run_proc = self._run_cli(
                WRAPPER_SCRIPT,
                "run",
                "--workspace",
                str(ws),
                "--format",
                "json",
                "--",
                sys.executable,
                "-c",
                "print('hello\\n' * 10)",
            )
            self.assertEqual(run_proc.returncode, 0, msg=run_proc.stderr)
            run_json = json.loads(run_proc.stdout)
            self.assertTrue(run_json["ok"])
            self.assertGreater(run_json["saved_bytes"], 0)

            gain_proc = self._run_cli(
                WRAPPER_SCRIPT, "gain", "--workspace", str(ws), "--format", "json"
            )
            self.assertEqual(gain_proc.returncode, 0, msg=gain_proc.stderr)
            self.assertEqual(json.loads(gain_proc.stdout)["commands"], 1)

    def test_discipline_reference_and_skill_md_contracts(self) -> None:
        disc = (
            ROOT / "skills" / "skill-pilot" / "references" / "execution-discipline.md"
        ).read_text(encoding="utf-8")
        for needle in (
            "Review Focus",
            "Global Constraints",
            "Rulings, not stalls",
            "NO COMPLETION CLAIMS WITHOUT FRESH VERIFICATION EVIDENCE",
            "NO FIXES WITHOUT ROOT CAUSE INVESTIGATION FIRST",
            "invoke_subagent",
            "update_steps",
            "obra/superpowers",
        ):
            self.assertIn(needle, disc)

        compiler = (
            ROOT / "skills" / "skill-pilot" / "references" / "compiler.md"
        ).read_text(encoding="utf-8")
        self.assertIn("Review Focus", compiler)
        self.assertIn("Self-Review placeholder scan", compiler)

        skill_md = (ROOT / "skills" / "skill-pilot" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("execution-discipline.md", skill_md)
        self.assertIn("verify-deliverable", skill_md)
        self.assertIn("verify-project", skill_md)
        self.assertIn("pilot_vault", skill_md)


if __name__ == "__main__":
    unittest.main()
