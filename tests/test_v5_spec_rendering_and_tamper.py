"""Unit and CLI tests for v5 spec artifact rendering, tamper checks, and path safety."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCOUT_PATH = ROOT / "skills" / "skill-pilot" / "scripts" / "skill_scout.py"


def _load_scout():
    spec = importlib.util.spec_from_file_location("skill_scout_v5_spec", SCOUT_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("Cannot load skill_scout.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


scout = _load_scout()


class V5SpecRenderingAndTamperTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.wh = self.root / "wh"
        self.wh.mkdir()
        sdir = self.wh / "skills" / "test-driven-development"
        sdir.mkdir(parents=True)
        (sdir / "SKILL.md").write_text(
            "---\nname: test-driven-development\ndescription: Drives development with tests using the red-green-refactor loop.\n---\n"
            "# test-driven-development\nDrives development with tests using the red-green-refactor loop.\n",
            encoding="utf-8",
        )
        (self.wh / "skills_index.json").write_text(
            json.dumps(
                [
                    {
                        "id": "test-driven-development",
                        "name": "test-driven-development",
                        "description": "Drives development with tests using the red-green-refactor loop.",
                        "risk": "low",
                        "tags": ["tests"],
                        "path": "skills/test-driven-development",
                    }
                ]
            ),
            encoding="utf-8",
        )
        self.ws = self.root / "ws"
        self.ws.mkdir()
        (self.ws / "src").mkdir()
        (self.ws / "src" / "app.py").write_text("print('v1')\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run_cli(self, argv: list[str]) -> tuple[int, str]:
        buf = io.StringIO()
        err = io.StringIO()
        with (
            mock.patch.object(scout, "resolve_warehouses", return_value=[self.wh]),
            mock.patch.object(scout, "collect_active_skills", return_value=[]),
            mock.patch.object(scout, "collect_codex_skills", return_value=[]),
            mock.patch.object(sys, "argv", ["skill_scout.py", *argv]),
            contextlib.redirect_stdout(buf),
            contextlib.redirect_stderr(err),
        ):
            rc = scout.main()
        return rc, buf.getvalue()

    def _init_ready_session(self, track: str = "deep") -> pathlib.Path:
        sess = self.ws / ".skill-pilot" / "session.json"
        rc, _ = self._run_cli(
            [
                "session",
                "init",
                "--session",
                str(sess),
                "--request",
                "Add Spec Engine",
                "--track",
                track,
                "--feature",
                "spec-engine",
            ]
        )
        self.assertEqual(rc, 0)
        patch = {
            "intent_confirmed": True,
            "confirmed_requirements": [
                {
                    "id": "REQ-1",
                    "source": "user_confirmed",
                    "ears": {
                        "pattern": "event_driven",
                        "condition": "verify-diff executes",
                        "system": "spec engine",
                        "response": "validate changed paths against step globs",
                    },
                }
            ],
            "success_criteria": [{"id": "SC-1", "text": "All spec tests pass"}],
            "plan_steps": [
                {
                    "id": "step-1",
                    "title": "Implement TDD module",
                    "query": "red-green-refactor tests",
                    "depends_on": [],
                    "ears_refs": ["REQ-1"],
                    "files": ["src/**"],
                    "bound_skills": ["test-driven-development"],
                    "coverage_level": "direct",
                    "capability_evidence": '"Drives development with tests using the red-green-refactor loop."',
                }
            ],
        }
        if track == "deep":
            patch["design"] = {
                "architecture_summary": "State-first renderer and diff verifier.",
                "components": [
                    {
                        "id": "C-1",
                        "name": "Spec Engine",
                        "responsibility": "Render specs and check diffs",
                        "files": ["src/**"],
                    }
                ],
                "contracts": [
                    {
                        "id": "API-1",
                        "interface": "verify-diff",
                        "input": "--session --step --workspace --evidence",
                        "output": "JSON verdict",
                        "errors": ["DRIFT_OUT_OF_SCOPE_FILES"],
                    }
                ],
                "security_boundaries": ["Reject symlinked spec directories"],
            }
        patch_path = self.root / f"patch_{track}.json"
        patch_path.write_text(json.dumps(patch), encoding="utf-8")
        rc_u, _ = self._run_cli(
            ["session", "update", "--session", str(sess), "--patch", str(patch_path)]
        )
        self.assertEqual(rc_u, 0)
        rc_p, _ = self._run_cli(["plan-search", "--session", str(sess)])
        self.assertEqual(rc_p, 0)
        rc_a, _ = self._run_cli(
            ["session", "approve-selection", "--session", str(sess), "--note", "ok"]
        )
        self.assertEqual(rc_a, 0)
        return sess

    def test_guided_writes_tasks_only_and_deep_writes_full_triad(self) -> None:
        sess_guided = self._init_ready_session("guided")
        rc, out = self._run_cli(
            [
                "session",
                "spec",
                "--session",
                str(sess_guided),
                "--write",
                "--workspace",
                str(self.ws),
            ]
        )
        self.assertEqual(rc, 0, out)
        payload = json.loads(out)
        self.assertEqual(payload["spec_artifacts"]["files"], ["tasks.md"])
        spec_dir = self.ws / ".skill-pilot" / "specs" / "spec-engine"
        self.assertTrue((spec_dir / "tasks.md").is_file())
        self.assertFalse((spec_dir / "requirements.md").exists())

        # Stdout backward compatibility preserved
        rc_stdout, md_stdout = self._run_cli(
            ["session", "spec", "--session", str(sess_guided)]
        )
        self.assertEqual(rc_stdout, 0)
        self.assertIn("## 6. Dependency Order & Next Action", md_stdout)

        # Deep track writes triad into a fresh workspace
        ws2 = self.root / "ws2"
        ws2.mkdir()
        orig_ws = self.ws
        self.ws = ws2
        try:
            sess_deep = self._init_ready_session("deep")
        finally:
            self.ws = orig_ws
        rc_d, out_d = self._run_cli(
            [
                "session",
                "spec",
                "--session",
                str(sess_deep),
                "--write",
                "--workspace",
                str(ws2),
            ]
        )
        self.assertEqual(rc_d, 0, out_d)
        deep_payload = json.loads(out_d)
        self.assertEqual(
            deep_payload["spec_artifacts"]["files"],
            ["design.md", "requirements.md", "tasks.md"],
        )
        deep_dir = ws2 / ".skill-pilot" / "specs" / "spec-engine"
        req_text = (deep_dir / "requirements.md").read_text(encoding="utf-8")
        des_text = (deep_dir / "design.md").read_text(encoding="utf-8")
        tsk_text = (deep_dir / "tasks.md").read_text(encoding="utf-8")
        self.assertIn("WHEN verify-diff executes, THE spec engine SHALL", req_text)
        self.assertIn("flowchart LR", des_text)
        self.assertIn("- [ ] `step-1`", tsk_text)

    def test_tamper_and_stale_revision_detection(self) -> None:
        sess = self._init_ready_session("deep")
        rc, _ = self._run_cli(
            [
                "session",
                "spec",
                "--session",
                str(sess),
                "--write",
                "--workspace",
                str(self.ws),
            ]
        )
        self.assertEqual(rc, 0)

        rc_ok, out_ok = self._run_cli(
            [
                "session",
                "check-spec",
                "--session",
                str(sess),
                "--workspace",
                str(self.ws),
            ]
        )
        self.assertEqual(rc_ok, 0, out_ok)
        self.assertTrue(json.loads(out_ok)["valid"])

        # Tamper with tasks.md manually
        tasks_file = self.ws / ".skill-pilot" / "specs" / "spec-engine" / "tasks.md"
        tasks_file.write_text(
            tasks_file.read_text(encoding="utf-8") + "\n# hacked\n", encoding="utf-8"
        )
        rc_tamp, out_tamp = self._run_cli(
            [
                "session",
                "check-spec",
                "--session",
                str(sess),
                "--workspace",
                str(self.ws),
            ]
        )
        self.assertEqual(rc_tamp, 1)
        tamp_payload = json.loads(out_tamp)
        self.assertEqual(tamp_payload["status"], "tampered")
        self.assertIn("tasks.md", tamp_payload["tampered_files"])

        # Rewrite specs cleanly, then update session -> stale_revision
        self._run_cli(
            [
                "session",
                "spec",
                "--session",
                str(sess),
                "--write",
                "--workspace",
                str(self.ws),
            ]
        )
        p_upd = self.root / "upd.json"
        p_upd.write_text(
            json.dumps({"constraints": [{"id": "c1", "text": "Stdlib only"}]}),
            encoding="utf-8",
        )
        self._run_cli(
            ["session", "update", "--session", str(sess), "--patch", str(p_upd)]
        )
        rc_stale, out_stale = self._run_cli(
            [
                "session",
                "check-spec",
                "--session",
                str(sess),
                "--workspace",
                str(self.ws),
            ]
        )
        self.assertEqual(rc_stale, 1)
        self.assertEqual(json.loads(out_stale)["status"], "stale_revision")

    def test_live_tasks_checkbox_flips_on_verify_diff_and_escapes_rejected(
        self,
    ) -> None:
        # Initialize git repo in self.ws
        subprocess.run(["git", "init"], cwd=self.ws, capture_output=True, check=True)
        subprocess.run(
            ["git", "config", "user.name", "Test"],
            cwd=self.ws,
            capture_output=True,
            check=True,
        )
        subprocess.run(
            ["git", "config", "user.email", "test@example.com"],
            cwd=self.ws,
            capture_output=True,
            check=True,
        )
        subprocess.run(
            ["git", "add", "src/app.py"], cwd=self.ws, capture_output=True, check=True
        )
        subprocess.run(
            ["git", "commit", "-m", "init"],
            cwd=self.ws,
            capture_output=True,
            check=True,
        )

        sess = self._init_ready_session("deep")
        rc, _ = self._run_cli(
            [
                "session",
                "spec",
                "--session",
                str(sess),
                "--write",
                "--workspace",
                str(self.ws),
            ]
        )
        self.assertEqual(rc, 0)

        # Reject escaping --out-dir
        outside = self.root / "outside_dir"
        outside.mkdir()
        rc_esc, out_esc = self._run_cli(
            [
                "session",
                "spec",
                "--session",
                str(sess),
                "--write",
                "--workspace",
                str(self.ws),
                "--out-dir",
                str(outside),
            ]
        )
        self.assertEqual(rc_esc, 1)
        self.assertEqual(json.loads(out_esc)["error_code"], "CLI_EXECUTION_ERROR")

        # Reject invalid feature slug
        rc_slug, _ = self._run_cli(
            [
                "session",
                "init",
                "--session",
                str(self.root / "bad_slug.json"),
                "--request",
                "x",
                "--feature",
                "../escape",
            ]
        )
        self.assertEqual(rc_slug, 1)

        # Modify in-scope file & run verify-diff -> tasks.md updates checkbox and remains tamper-valid
        (self.ws / "src" / "app.py").write_text("print('v2')\n", encoding="utf-8")
        ev_file = self.root / "ev.json"
        ev_file.write_text(
            json.dumps(
                {
                    "REQ-1": {
                        "command": "python -m unittest",
                        "exit_code": 0,
                        "observed": "1 passed in 0.02s; glob checked",
                    }
                }
            ),
            encoding="utf-8",
        )
        rc_vd, out_vd = self._run_cli(
            [
                "verify-diff",
                "--session",
                str(sess),
                "--step",
                "step-1",
                "--workspace",
                str(self.ws),
                "--evidence",
                str(ev_file),
            ]
        )
        self.assertEqual(rc_vd, 0, out_vd)
        tasks_md = (
            self.ws / ".skill-pilot" / "specs" / "spec-engine" / "tasks.md"
        ).read_text(encoding="utf-8")
        self.assertIn("- [x] `step-1`", tasks_md)

        rc_chk, out_chk = self._run_cli(
            [
                "session",
                "check-spec",
                "--session",
                str(sess),
                "--workspace",
                str(self.ws),
            ]
        )
        self.assertEqual(rc_chk, 0, out_chk)
        self.assertTrue(json.loads(out_chk)["valid"])


if __name__ == "__main__":
    unittest.main()
