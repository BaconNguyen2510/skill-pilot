"""Tests for Skill Pilot v5.4.0 Lauren Tan / pstack Agent Ops features."""

from __future__ import annotations

import contextlib
import importlib.util
import json
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "skill-pilot" / "scripts"
POWER_PACK_DIR = REPO_ROOT / "power_pack"
SKILL_SCOUT = SCRIPTS_DIR / "skill_scout.py"


def _load_module(mod_name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(mod_name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


crystallizer = _load_module(
    "_test_v54_crystallizer", SCRIPTS_DIR / "skill_crystallizer.py"
)
event_gate = _load_module("_test_v54_event_gate", SCRIPTS_DIR / "event_gate.py")
deliverable_audit = _load_module(
    "_test_v54_deliverable_audit", SCRIPTS_DIR / "deliverable_audit.py"
)
token_audit = _load_module(
    "_test_v54_token_audit", POWER_PACK_DIR / "skill_pilot_mcp" / "token_audit.py"
)
context_vault = _load_module(
    "_test_v54_context_vault", SCRIPTS_DIR / "context_vault.py"
)


class TestSkillCrystallizer(unittest.TestCase):
    def test_requires_forbidden_and_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            res_missing_forb = crystallizer.crystallize_skill(
                name="demo-skill",
                workspace=tmp,
                forbidden=[],
                evidence=["tests pass"],
            )
            self.assertFalse(res_missing_forb["ok"])
            self.assertEqual(
                res_missing_forb["error_code"], "MISSING_REQUIRED_GUARDRAILS"
            )

            res_missing_ev = crystallizer.crystallize_skill(
                name="demo-skill",
                workspace=tmp,
                forbidden=["do not guess"],
                evidence=[],
            )
            self.assertFalse(res_missing_ev["ok"])
            self.assertEqual(
                res_missing_ev["error_code"], "MISSING_REQUIRED_GUARDRAILS"
            )

    def test_creates_skill_and_run_task_receipt_with_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            secret_tok = "sk-1234567890abcdef12345678"
            res = crystallizer.crystallize_skill(
                name="weekly-audit",
                workspace=tmp,
                description="Audit reports \u2014 fast",
                when_to_use="Every Friday",
                steps=[f"Authenticate with token {secret_tok}"],
                forbidden=["Never guess missing numbers"],
                evidence=["1-line receipt status=ok"],
                script_commands=[[sys.executable, "-c", "print('hello')"]],
                disable_model_invocation=True,
                version="1.2.0",
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["disable_model_invocation"])
            self.assertGreaterEqual(res["secrets_redacted"], 1)

            skill_md = pathlib.Path(res["skill_md_path"]).read_text(encoding="utf-8")
            self.assertIn("disable-model-invocation: true", skill_md)
            self.assertIn('version: "1.2.0"', skill_md)
            self.assertIn("## Forbidden (Không)", skill_md)
            self.assertIn("## Evidence (Bằng chứng)", skill_md)
            self.assertIn("[REDACTED_SECRET]", skill_md)
            self.assertNotIn(secret_tok, skill_md)
            self.assertNotIn("\u2014", skill_md)

            script_path = pathlib.Path(res["script_path"])
            self.assertTrue(script_path.is_file())
            proc = subprocess.run(
                [sys.executable, str(script_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0)
            lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
            self.assertEqual(len(lines), 1)
            self.assertTrue(lines[0].startswith("status=ok steps=1 errors=0 "))

            # Refuses overwrite unless overwrite=True
            dup = crystallizer.crystallize_skill(
                name="weekly-audit",
                workspace=tmp,
                forbidden=["Never skip checks"],
                evidence=["Receipt printed"],
            )
            self.assertFalse(dup["ok"])
            self.assertEqual(dup["error_code"], "SKILL_ALREADY_EXISTS")

    def test_blocks_path_traversal_and_invalid_slug(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = crystallizer.crystallize_skill(
                name="../evil",
                workspace=tmp,
                forbidden=["x"],
                evidence=["y"],
            )
            self.assertFalse(bad["ok"])
            self.assertEqual(bad["error_code"], "INVALID_SKILL_NAME")

    def test_backfills_from_vault_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = pathlib.Path(tmp) / ".skill-pilot" / "context_vault.db"
            context_vault.record_ledger_event(
                db_path, session_id="s-1", kind="goal", summary="Ship weekly summary"
            )
            context_vault.record_ledger_event(
                db_path, session_id="s-1", kind="task_done", summary="Ran audit script"
            )
            context_vault.record_ledger_event(
                db_path,
                session_id="s-1",
                kind="changed_file",
                summary="reports/summary.md",
            )
            res = crystallizer.crystallize_skill(
                name="ledger-skill",
                workspace=tmp,
                session_id="s-1",
                forbidden=["Never edit raw data"],
            )
            self.assertTrue(res["ok"])
            text = pathlib.Path(res["skill_md_path"]).read_text(encoding="utf-8")
            self.assertIn("Ship weekly summary", text)
            self.assertIn("Ran audit script", text)
            self.assertIn("reports/summary.md", text)


class TestEventGate(unittest.TestCase):
    def test_watch_paths_wake_and_skip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            watch_dir = pathlib.Path(tmp) / "inbox"
            watch_dir.mkdir()
            item = watch_dir / "note.txt"
            item.write_text("hello", encoding="utf-8")
            ignored = watch_dir / "skip.tmp"
            ignored.write_text("ignore", encoding="utf-8")

            r1 = event_gate.check_event_gate(
                gate_name="inbox-watch",
                workspace=tmp,
                watch_paths=["inbox"],
                ignore_patterns=["*.tmp"],
            )
            self.assertTrue(r1["ok"])
            self.assertTrue(r1["wake_agent"])
            self.assertEqual(r1["reason"], "initial_run")

            # Unchanged run skips waking the agent.
            r2 = event_gate.check_event_gate(
                gate_name="inbox-watch",
                workspace=tmp,
                watch_paths=["inbox"],
                ignore_patterns=["*.tmp"],
            )
            self.assertTrue(r2["ok"])
            self.assertFalse(r2["wake_agent"])
            self.assertEqual(r2["reason"], "no_changes_detected")

            # Modifying ignored file still skips.
            ignored.write_text("ignore-updated-bytes", encoding="utf-8")
            r3 = event_gate.check_event_gate(
                gate_name="inbox-watch",
                workspace=tmp,
                watch_paths=["inbox"],
                ignore_patterns=["*.tmp"],
            )
            self.assertFalse(r3["wake_agent"])

            # Modifying watched file wakes the agent.
            item.write_text("hello world updated", encoding="utf-8")
            r4 = event_gate.check_event_gate(
                gate_name="inbox-watch",
                workspace=tmp,
                watch_paths=["inbox"],
                ignore_patterns=["*.tmp"],
            )
            self.assertTrue(r4["wake_agent"])
            self.assertEqual(r4["reason"], "changes_detected")
            self.assertTrue(any("note.txt" in c for c in r4["changes"]))

    def test_audit_schedule_cadence(self) -> None:
        res = event_gate.audit_schedule_cadence(
            schedules=[
                {"name": "fast-poll", "interval_minutes": 15, "event_capable": True},
                {"name": "hourly-job", "interval_minutes": 60},
                {"name": "daily-job", "interval_minutes": 1440},
            ]
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["violation_count"], 1)
        self.assertEqual(res["violations"][0]["name"], "fast-poll")
        self.assertEqual(res["violations"][0]["daily_runs"], 96.0)
        self.assertEqual(res["violations"][0]["code"], "POLLING_TOO_FREQUENT")

        ok_res = event_gate.audit_schedule_cadence(
            schedules=[{"name": "hourly", "interval_minutes": 60}]
        )
        self.assertTrue(ok_res["ok"])
        self.assertEqual(ok_res["violation_count"], 0)


class TestPinnedVerifyAndMetaAudit(unittest.TestCase):
    def test_run_pinned_verifications_receipts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = pathlib.Path(tmp)
            sp_dir = ws / ".skill-pilot"
            sp_dir.mkdir()
            pins = {
                "verify_commands": {
                    "ok_proj": {
                        "cmd": [sys.executable, "-c", "print('all green 4 tests')"],
                        "cwd": ".",
                    },
                    "bad_proj": {
                        "cmd": [
                            sys.executable,
                            "-c",
                            "import sys; print('boom'); sys.exit(3)",
                        ],
                        "cwd": ".",
                    },
                }
            }
            (sp_dir / "pins.json").write_text(json.dumps(pins), encoding="utf-8")

            ok_res = deliverable_audit.run_pinned_verifications(
                workspace=tmp, project="ok_proj"
            )
            self.assertTrue(ok_res["passed"])
            self.assertEqual(len(ok_res["receipts"]), 1)
            self.assertIn("project=ok_proj status=pass exit=0", ok_res["receipts"][0])
            self.assertIn("all green 4 tests", ok_res["receipts"][0])

            bad_res = deliverable_audit.run_pinned_verifications(
                workspace=tmp, project="bad_proj"
            )
            self.assertFalse(bad_res["passed"])
            self.assertIn("project=bad_proj status=fail exit=3", bad_res["receipts"][0])

            unk = deliverable_audit.run_pinned_verifications(
                workspace=tmp, project="missing"
            )
            self.assertFalse(unk["passed"])
            self.assertEqual(unk["error_code"], "UNKNOWN_VERIFY_PROJECT")

    def test_meta_audit_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = pathlib.Path(tmp)
            brain = ws / "brain"
            log_dir = brain / "conv-1" / ".system_generated" / "logs"
            log_dir.mkdir(parents=True)
            transcript = log_dir / "transcript.jsonl"
            lines = [
                json.dumps(
                    {
                        "tool": "run_command",
                        "args": {"CommandLine": "uv run pytest -q"},
                    }
                )
                for _ in range(4)
            ]
            transcript.write_text("\n".join(lines), encoding="utf-8")

            # Seed context_vault.db with recurring open_error and command_gain rows
            db_path = ws / ".skill-pilot" / "context_vault.db"
            context_vault.record_ledger_event(
                db_path, session_id="s1", kind="open_error", summary="ImportError: foo"
            )
            context_vault.record_ledger_event(
                db_path, session_id="s2", kind="open_error", summary="ImportError: foo"
            )
            with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
                conn.execute(
                    """
                    INSERT INTO command_gain
                    (created_at, command, filter_used, exit_code, raw_bytes, emitted_bytes, saved_bytes, savings_pct)
                    VALUES (1.0, 'uv run ruff check', 'lint', 0, 100, 20, 80, 80.0)
                    """
                )
                conn.execute(
                    """
                    INSERT INTO command_gain
                    (created_at, command, filter_used, exit_code, raw_bytes, emitted_bytes, saved_bytes, savings_pct)
                    VALUES (2.0, 'uv run ruff check', 'lint', 0, 100, 20, 80, 80.0)
                    """
                )
                conn.execute(
                    """
                    INSERT INTO command_gain
                    (created_at, command, filter_used, exit_code, raw_bytes, emitted_bytes, saved_bytes, savings_pct)
                    VALUES (3.0, 'uv run ruff check', 'lint', 0, 100, 20, 80, 80.0)
                    """
                )
                conn.commit()

            # Create one bloated skill (> 300 lines)
            bloated_dir = ws / ".agents" / "skills" / "huge-skill"
            bloated_dir.mkdir(parents=True)
            (bloated_dir / "SKILL.md").write_text(
                "\n".join(["line"] * 320), encoding="utf-8"
            )

            res = token_audit.meta_audit_workspace(
                workspace=tmp,
                brain_dir=str(brain),
                min_repeat_count=3,
                max_skill_lines=300,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["transcripts_scanned"], 1)
            cmds = [c["command"] for c in res["script_candidates"]]
            self.assertIn("uv run pytest -q", cmds)
            self.assertIn("uv run ruff check", cmds)
            self.assertEqual(res["recurring_errors"][0]["error"], "ImportError: foo")
            self.assertEqual(res["bloated_skills"][0]["name"], "huge-skill")


class TestCliAndPowerPack(unittest.TestCase):
    def test_cli_crystallize_event_gate_and_verify_project(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = pathlib.Path(tmp)
            (ws / "a.txt").write_text("v1", encoding="utf-8")

            c_proc = subprocess.run(
                [
                    sys.executable,
                    str(SKILL_SCOUT),
                    "crystallize",
                    "--name",
                    "cli-demo",
                    "--workspace",
                    tmp,
                    "--forbidden",
                    "No blind edits",
                    "--evidence",
                    "Receipt ok",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(c_proc.returncode, 0, c_proc.stderr)
            c_data = json.loads(c_proc.stdout)
            self.assertTrue(c_data["ok"])

            # First event-gate run exits 0 (wake_agent=True)
            e1 = subprocess.run(
                [
                    sys.executable,
                    str(SKILL_SCOUT),
                    "event-gate",
                    "--workspace",
                    tmp,
                    "--gate",
                    "g1",
                    "--watch",
                    "a.txt",
                    "--exit-code",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(e1.returncode, 0, e1.stderr)
            self.assertTrue(json.loads(e1.stdout)["wake_agent"])

            # Second unchanged run exits 10 (wake_agent=False)
            e2 = subprocess.run(
                [
                    sys.executable,
                    str(SKILL_SCOUT),
                    "event-gate",
                    "--workspace",
                    tmp,
                    "--gate",
                    "g1",
                    "--watch",
                    "a.txt",
                    "--exit-code",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(e2.returncode, 10, e2.stdout + e2.stderr)
            self.assertFalse(json.loads(e2.stdout)["wake_agent"])

            sp_dir = ws / ".skill-pilot"
            sp_dir.mkdir(exist_ok=True)
            (sp_dir / "pins.json").write_text(
                json.dumps(
                    {
                        "verify_commands": {
                            "mini": {
                                "cmd": [sys.executable, "-c", "print('ok-cli')"],
                                "cwd": ".",
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            vp = subprocess.run(
                [
                    sys.executable,
                    str(SKILL_SCOUT),
                    "verify-project",
                    "--workspace",
                    tmp,
                    "--project",
                    "mini",
                    "--format",
                    "compact",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(vp.returncode, 0, vp.stderr)
            self.assertIn("project=mini status=pass exit=0", vp.stdout)

    def test_doctor_reports_6_0_0(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(SKILL_SCOUT), "doctor", "--workspace", str(REPO_ROOT)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["cli_version"], "6.0.0")
        self.assertTrue(data["manifest_versions_consistent"])
        self.assertTrue(data["cli_matches_manifests"])

    def test_power_pack_server_tools_callable(self) -> None:
        if str(POWER_PACK_DIR) not in sys.path:
            sys.path.insert(0, str(POWER_PACK_DIR))
        try:
            from skill_pilot_mcp import server  # type: ignore[import-not-found]
        except ImportError as exc:
            self.skipTest(f"Power Pack mcp dependency not installed in this env: {exc}")

        st = server.run_self_test()
        self.assertEqual(st["version"], "6.0.0")
        self.assertTrue(st["ok"])

        with tempfile.TemporaryDirectory() as tmp:
            cr = server.pilot_crystallize(
                name="mcp-demo",
                workspace=tmp,
                forbidden=["No guessing"],
                evidence=["Receipt printed"],
            )
            self.assertTrue(cr["ok"])

            eg = server.pilot_event_gate(
                audit_schedules=True,
                schedules=[{"name": "p1", "interval_minutes": 10}],
            )
            self.assertFalse(eg["ok"])
            self.assertEqual(eg["violation_count"], 1)

            ma = server.pilot_meta_audit(workspace=tmp)
            self.assertTrue(ma["ok"])

            sp_dir = pathlib.Path(tmp) / ".skill-pilot"
            sp_dir.mkdir(exist_ok=True)
            (sp_dir / "pins.json").write_text(
                json.dumps(
                    {
                        "verify_commands": {
                            "mcp_ok": {
                                "cmd": [sys.executable, "-c", "print('mcp-green')"],
                                "cwd": ".",
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            vp = server.pilot_verify_project(workspace=tmp, project="mcp_ok")
            self.assertTrue(vp["passed"])
            self.assertIn("status=pass", vp["receipts"][0])


if __name__ == "__main__":
    unittest.main()
