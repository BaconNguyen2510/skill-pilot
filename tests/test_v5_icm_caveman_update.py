"""Tests for Skill Pilot v5 ICM Forms, Caveman discipline, and self-updater."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "skill-pilot" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import self_updater
import session_planner


class SelfUpdaterTests(unittest.TestCase):
    def test_semver_comparison(self) -> None:
        self.assertTrue(self_updater.is_newer_version("5.1.0", "5.0.0"))
        self.assertTrue(self_updater.is_newer_version("v6.0.0", "5.9.9"))
        self.assertFalse(self_updater.is_newer_version("5.0.0", "5.0.0"))
        self.assertFalse(self_updater.is_newer_version("4.9.9", "5.0.0"))
        self.assertFalse(self_updater.is_newer_version("invalid", "5.0.0"))

    def test_check_for_update_cache_and_offline(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td) / "plugin"
            state = pathlib.Path(td) / "state"
            root.mkdir()
            (root / "plugin.json").write_text(
                json.dumps({"version": "5.0.0"}), encoding="utf-8"
            )

            calls = 0

            def fake_fetch() -> dict[str, object]:
                nonlocal calls
                calls += 1
                return {
                    "ok": True,
                    "latest_version": "5.1.0",
                    "tag": "v5.1.0",
                    "url": "https://github.com/BaconNguyen2510/skill-pilot/releases/tag/v5.1.0",
                    "source": "release",
                }

            res1 = self_updater.check_for_update(
                repo_root=root, state_dir=state, fetch_fn=fake_fetch
            )
            self.assertTrue(res1["ok"])
            self.assertTrue(res1["update_available"])
            self.assertFalse(res1["cached"])
            self.assertEqual(calls, 1)
            self.assertIn("5.1.0", self_updater.format_update_banner(res1))

            res2 = self_updater.check_for_update(
                repo_root=root, state_dir=state, fetch_fn=fake_fetch
            )
            self.assertTrue(res2["cached"])
            self.assertEqual(calls, 1)

            off = self_updater.check_for_update(
                repo_root=root, state_dir=state, offline=True, fetch_fn=fake_fetch
            )
            self.assertEqual(off["status"], "disabled")
            self.assertEqual(calls, 1)

    def test_check_for_update_fails_open(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td) / "plugin"
            state = pathlib.Path(td) / "state"
            root.mkdir()
            (root / "plugin.json").write_text(
                json.dumps({"version": "5.0.0"}), encoding="utf-8"
            )

            def broken_fetch() -> dict[str, object]:
                return {
                    "ok": False,
                    "error_code": "NETWORK_UNAVAILABLE",
                    "message": "timeout",
                }

            res = self_updater.check_for_update(
                repo_root=root, state_dir=state, fetch_fn=broken_fetch
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["status"], "check_unavailable")
            self.assertFalse(res["update_available"])

    def test_apply_update_rejects_static_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td) / "plugin"
            state = pathlib.Path(td) / "state"
            root.mkdir()
            (root / "plugin.json").write_text(
                json.dumps({"version": "5.0.0"}), encoding="utf-8"
            )
            res = self_updater.apply_update(repo_root=root, state_dir=state)
            self.assertFalse(res["ok"])
            self.assertEqual(res["error_code"], "NOT_GIT_INSTALL")


class ScopedContextIcmLayersTests(unittest.TestCase):
    def test_build_scoped_context_emits_factory_product_and_budget(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td)
            (ws / "src").mkdir()
            (ws / "src" / "app.py").write_text("print('hi')\n", encoding="utf-8")
            session = {
                "session_id": "s1",
                "revision": 2,
                "skill_selection_confirmed": True,
                "confirmed_requirements": [
                    {"id": "REQ-1", "statement": "App prints hi"}
                ],
                "plan_steps": [
                    {
                        "id": "S1",
                        "title": "Edit app",
                        "depends_on": [],
                        "ears_refs": ["REQ-1"],
                        "files": ["src/**/*.py"],
                        "bound_skills": ["python-skill"],
                    }
                ],
                "wave_state": {
                    "active_wave": 1,
                    "unmounted_skills": ["old-wave-skill"],
                },
            }
            ctx = session_planner.build_scoped_context(session, workspace=ws)
            self.assertTrue(ctx["ok"])
            self.assertIn("reference_factory", ctx)
            self.assertIn("working_product", ctx)
            self.assertIn("do_not_load", ctx)
            self.assertIn("estimated_tokens", ctx)
            self.assertEqual(ctx["token_budget_limit"], 8000)
            self.assertFalse(ctx["token_budget_warning"])
            self.assertEqual(ctx["working_product"]["matched_files"], ["src/app.py"])
            self.assertTrue(
                any("old-wave-skill" in item for item in ctx["do_not_load"])
            )


class IcmToolsAndDocsSmokeTests(unittest.TestCase):
    def test_cli_self_update_offline(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "skill_scout.py"),
                "self-update",
                "--check",
                "--offline",
                "--format",
                "json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["status"], "disabled")

    def test_icm_tools_and_reference_files_exist(self) -> None:
        icm_dir = SCRIPTS_DIR / "icm_tools"
        for rel in (
            "ATTRIBUTION.md",
            "index.py",
            "links.py",
            "quotes.py",
            "templates/keep-out.txt",
            "templates/questionnaire.md",
        ):
            self.assertTrue((icm_dir / rel).is_file(), f"Missing {rel}")

        forms_md = (
            REPO_ROOT / "skills" / "skill-pilot" / "references" / "workspace-forms.md"
        ).read_text(encoding="utf-8")
        for needle in (
            "Pipeline",
            "Record library",
            "Knowledge bundle",
            "Context map",
            "System map",
            "investigate-first",
            "safe-refactor",
            "migration",
            "verify-and-stop",
            "Do NOT load",
        ):
            self.assertIn(needle, forms_md)

    def test_icm_links_script_passes_on_valid_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td)
            (ws / "AGENTS.md").write_text(
                "# Root\nSee [guide](guide.md).\n", encoding="utf-8"
            )
            (ws / "guide.md").write_text("# Guide\nDone.\n", encoding="utf-8")
            proc = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(SCRIPTS_DIR / "icm_tools" / "links.py"),
                    str(ws),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
