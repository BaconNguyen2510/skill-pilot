"""Tests for Python 3.12-safe globs, git diff drift gates, wave unmounting, and scoped context."""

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
SCRIPTS = ROOT / "skills" / "skill-pilot" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import spec_engine

SCOUT_PATH = SCRIPTS / "skill_scout.py"


def _load_scout():
    spec = importlib.util.spec_from_file_location("skill_scout_v5_diff", SCOUT_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("Cannot load skill_scout.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


scout = _load_scout()


class V5VerifyDiffAndScopingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.wh = self.root / "wh"
        self.wh.mkdir()
        skills = [
            ("postgres-db", "Design PostgreSQL database schemas and migrations."),
            ("fastapi-backend", "Build Python FastAPI REST endpoints and handlers."),
            ("react-ui", "Build React frontend components and forms."),
        ]
        records = []
        for sid, desc in skills:
            sdir = self.wh / "skills" / sid
            sdir.mkdir(parents=True)
            (sdir / "SKILL.md").write_text(
                f"---\nname: {sid}\ndescription: {desc}\n---\n# {sid}\n{desc}\n",
                encoding="utf-8",
            )
            records.append(
                {
                    "id": sid,
                    "name": sid,
                    "description": desc,
                    "risk": "low",
                    "tags": [],
                    "path": f"skills/{sid}",
                }
            )
        (self.wh / "skills_index.json").write_text(
            json.dumps(records), encoding="utf-8"
        )

        self.ws = self.root / "repo"
        self.ws.mkdir()
        (self.ws / "AGENTS.md").write_text("# Root rules\n", encoding="utf-8")
        (self.ws / "db").mkdir()
        (self.ws / "db" / "schema.sql").write_text(
            "CREATE TABLE users(id INT);\n", encoding="utf-8"
        )
        (self.ws / "api").mkdir()
        (self.ws / "api" / "AGENTS.md").write_text("# API rules\n", encoding="utf-8")
        (self.ws / "api" / "routes.py").write_text(
            "def health(): return True\n", encoding="utf-8"
        )
        (self.ws / "web").mkdir()
        (self.ws / "web" / "App.tsx").write_text(
            "export const App = () => null;\n", encoding="utf-8"
        )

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
            ["git", "add", "."], cwd=self.ws, capture_output=True, check=True
        )
        subprocess.run(
            ["git", "commit", "-m", "initial"],
            cwd=self.ws,
            capture_output=True,
            check=True,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run_cli(self, argv: list[str]) -> tuple[int, dict]:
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
        raw = buf.getvalue().strip()
        return rc, json.loads(raw) if raw else {}

    def test_glob_engine_matching_and_unsafe_pattern_rejection(self) -> None:
        self.assertTrue(spec_engine.match_any_glob("src/app.py", ["src/**/*.py"]))
        self.assertTrue(spec_engine.match_any_glob("src/a/b/app.py", ["src/**/*.py"]))
        self.assertFalse(
            spec_engine.match_any_glob("src_other/app.py", ["src/**/*.py"])
        )
        self.assertTrue(spec_engine.match_any_glob("test_a.py", ["**/test_*.py"]))
        self.assertTrue(
            spec_engine.match_any_glob("tests/unit/test_a.py", ["**/test_*.py"])
        )
        self.assertTrue(spec_engine.match_any_glob("api/v1.py", ["api/v?.py"]))
        self.assertFalse(spec_engine.match_any_glob("api/v10.py", ["api/v?.py"]))

        unsafe = [
            [],
            ["../secret.py"],
            ["/etc/passwd"],
            ["C:/Windows/System32"],
            ["src\\app.py"],
            ["src/**/../*.py"],
            ["src/a**b.py"],
        ]
        for bad in unsafe:
            res = spec_engine.validate_file_globs(bad)
            self.assertFalse(res["valid"], f"Expected invalid glob list: {bad}")

    def _setup_two_wave_session(self) -> pathlib.Path:
        sess = self.ws / ".skill-pilot" / "session.json"
        self._run_cli(
            [
                "session",
                "init",
                "--session",
                str(sess),
                "--request",
                "Fullstack feature",
                "--track",
                "deep",
                "--feature",
                "fullstack-feature",
            ]
        )
        patch = {
            "intent_confirmed": True,
            "confirmed_requirements": [
                {
                    "id": "REQ-1",
                    "source": "user_confirmed",
                    "ears": {
                        "pattern": "ubiquitous",
                        "response": "store users in SQL schema",
                    },
                },
                {
                    "id": "REQ-2",
                    "source": "user_confirmed",
                    "ears": {
                        "pattern": "event_driven",
                        "condition": "GET /health is called",
                        "response": "return HTTP 200 JSON",
                    },
                },
                {
                    "id": "REQ-3",
                    "source": "user_confirmed",
                    "ears": {
                        "pattern": "event_driven",
                        "condition": "user opens dashboard",
                        "response": "render React UI",
                    },
                },
            ],
            "success_criteria": [{"id": "SC-1", "text": "All waves verified"}],
            "design": {
                "architecture_summary": "DB + API wave 1, React UI wave 2.",
                "components": [
                    {"id": "C1", "name": "DB", "files": ["db/**"]},
                    {"id": "C2", "name": "API", "files": ["api/**"]},
                    {"id": "C3", "name": "Web", "files": ["web/**"]},
                ],
            },
            "plan_steps": [
                {
                    "id": "db-step",
                    "title": "Database schema",
                    "query": "postgres database schemas",
                    "depends_on": [],
                    "ears_refs": ["REQ-1"],
                    "files": ["db/**"],
                    "bound_skills": ["postgres-db"],
                    "coverage_level": "direct",
                    "capability_evidence": '"Design PostgreSQL database schemas and migrations."',
                },
                {
                    "id": "api-step",
                    "title": "FastAPI endpoints",
                    "query": "fastapi endpoints",
                    "depends_on": [],
                    "ears_refs": ["REQ-2"],
                    "files": ["api/**"],
                    "bound_skills": ["fastapi-backend"],
                    "coverage_level": "direct",
                    "capability_evidence": '"Build Python FastAPI REST endpoints and handlers."',
                },
                {
                    "id": "ui-step",
                    "title": "React UI",
                    "query": "react frontend",
                    "depends_on": ["db-step", "api-step"],
                    "ears_refs": ["REQ-3"],
                    "files": ["web/**"],
                    "bound_skills": ["react-ui"],
                    "coverage_level": "direct",
                    "capability_evidence": '"Build React frontend components and forms."',
                },
            ],
        }
        pfile = self.root / "patch.json"
        pfile.write_text(json.dumps(patch), encoding="utf-8")
        self._run_cli(
            ["session", "update", "--session", str(sess), "--patch", str(pfile)]
        )
        rc_ps, ps_out = self._run_cli(["plan-search", "--session", str(sess)])
        self.assertEqual(rc_ps, 0, ps_out)
        self.assertEqual(
            ps_out["dependency_validation"]["waves"],
            [["db-step", "api-step"], ["ui-step"]],
        )
        rc_ap, ap_out = self._run_cli(
            ["session", "approve-selection", "--session", str(sess), "--note", "ok"]
        )
        self.assertEqual(rc_ap, 0, ap_out)
        self.assertEqual(
            ap_out["session"]["wave_state"]["mounted_skills"],
            ["postgres-db", "fastapi-backend"],
        )
        self.assertEqual(
            ap_out["session"]["wave_state"]["unmounted_skills"], ["react-ui"]
        )
        return sess

    def test_drift_gate_wave_lock_cumulative_scope_and_skill_unmount(self) -> None:
        sess = self._setup_two_wave_session()

        # Context scoping checks wave 1 files and rules only
        rc_ctx, ctx = self._run_cli(
            [
                "session",
                "context",
                "--session",
                str(sess),
                "--workspace",
                str(self.ws),
                "--step",
                "api-step",
            ]
        )
        self.assertEqual(rc_ctx, 0, ctx)
        self.assertEqual(ctx["matched_files"], ["api/AGENTS.md", "api/routes.py"])
        self.assertEqual(ctx["applicable_rules"], ["AGENTS.md", "api/AGENTS.md"])
        self.assertEqual(ctx["mounted_skills"], ["fastapi-backend"])
        self.assertEqual(ctx["unmounted_skills"], ["react-ui"])

        # Wave 2 step is locked in wave 1
        ev_ui = self.root / "ev_ui.json"
        ev_ui.write_text(
            json.dumps(
                {
                    "REQ-3": {
                        "command": "npm test",
                        "exit_code": 0,
                        "observed": "UI rendered cleanly",
                    }
                }
            ),
            encoding="utf-8",
        )
        rc_lock, lock_out = self._run_cli(
            [
                "verify-diff",
                "--session",
                str(sess),
                "--step",
                "ui-step",
                "--workspace",
                str(self.ws),
                "--evidence",
                str(ev_ui),
            ]
        )
        self.assertEqual(rc_lock, 1)
        self.assertEqual(lock_out["error_code"], "WAVE_LOCKED")

        # Out-of-scope untracked file triggers drift failure
        (self.ws / "web" / "stray.ts").write_text(
            "export const x = 1;\n", encoding="utf-8"
        )
        (self.ws / "db" / "schema.sql").write_text(
            "CREATE TABLE users(id INT PRIMARY KEY);\n", encoding="utf-8"
        )
        ev_db = self.root / "ev_db.json"
        ev_db.write_text(
            json.dumps(
                {
                    "REQ-1": {
                        "command": "sqlite3 test",
                        "exit_code": 0,
                        "observed": "Schema applied cleanly",
                    }
                }
            ),
            encoding="utf-8",
        )
        rc_drift, drift_out = self._run_cli(
            [
                "verify-diff",
                "--session",
                str(sess),
                "--step",
                "db-step",
                "--workspace",
                str(self.ws),
                "--evidence",
                str(ev_db),
            ]
        )
        self.assertEqual(rc_drift, 1)
        self.assertEqual(drift_out["error_code"], "DRIFT_OUT_OF_SCOPE_FILES")
        self.assertIn("web/stray.ts", drift_out["out_of_scope_files"])

        # Remove stray file, add api change too -> --scope step rejects api change, --scope wave allows sibling wave 1
        (self.ws / "web" / "stray.ts").unlink()
        (self.ws / "api" / "routes.py").write_text(
            "def health(): return {'ok': True}\n", encoding="utf-8"
        )
        rc_step_reject, step_reject = self._run_cli(
            [
                "verify-diff",
                "--session",
                str(sess),
                "--step",
                "db-step",
                "--workspace",
                str(self.ws),
                "--evidence",
                str(ev_db),
            ]
        )
        self.assertEqual(rc_step_reject, 1)
        self.assertEqual(step_reject["error_code"], "DRIFT_OUT_OF_SCOPE_FILES")

        # Missing/placeholder EARS evidence fails
        bad_ev = self.root / "bad_ev.json"
        bad_ev.write_text(
            json.dumps(
                {"REQ-1": {"command": "pytest", "exit_code": 0, "observed": "ok"}}
            ),
            encoding="utf-8",
        )
        rc_bad_ev, bad_ev_out = self._run_cli(
            [
                "verify-diff",
                "--session",
                str(sess),
                "--step",
                "db-step",
                "--workspace",
                str(self.ws),
                "--scope",
                "wave",
                "--evidence",
                str(bad_ev),
            ]
        )
        self.assertEqual(rc_bad_ev, 1)
        self.assertEqual(bad_ev_out["error_code"], "MISSING_EARS_EVIDENCE")

        # Verify db-step and api-step in wave 1 with --scope wave and --auto-advance
        rc_db_ok, db_ok = self._run_cli(
            [
                "verify-diff",
                "--session",
                str(sess),
                "--step",
                "db-step",
                "--workspace",
                str(self.ws),
                "--scope",
                "wave",
                "--evidence",
                str(ev_db),
            ]
        )
        self.assertEqual(rc_db_ok, 0, db_ok)

        # Cannot advance wave before api-step is verified
        rc_premature, premature = self._run_cli(
            ["session", "wave", "--session", str(sess), "--advance"]
        )
        self.assertEqual(rc_premature, 1)
        self.assertEqual(premature["error_code"], "WAVE_INCOMPLETE")

        ev_api = self.root / "ev_api.json"
        ev_api.write_text(
            json.dumps(
                {
                    "REQ-2": {
                        "command": "pytest tests/test_api.py",
                        "exit_code": 0,
                        "observed": "GET /health returned 200 OK",
                    }
                }
            ),
            encoding="utf-8",
        )
        rc_api_ok, api_ok = self._run_cli(
            [
                "verify-diff",
                "--session",
                str(sess),
                "--step",
                "api-step",
                "--workspace",
                str(self.ws),
                "--scope",
                "wave",
                "--evidence",
                str(ev_api),
                "--auto-advance",
            ]
        )
        self.assertEqual(rc_api_ok, 0, api_ok)
        self.assertEqual(api_ok["wave_state"]["active_wave"], 2)
        self.assertEqual(api_ok["wave_state"]["mounted_skills"], ["react-ui"])
        self.assertEqual(
            sorted(api_ok["wave_state"]["unmounted_skills"]),
            ["fastapi-backend", "postgres-db"],
        )

    def test_malicious_git_base_ref_and_missing_bound_skill_rejected(self) -> None:
        sess = self._setup_two_wave_session()
        ev_db = self.root / "ev_db.json"
        ev_db.write_text(
            json.dumps(
                {
                    "REQ-1": {
                        "command": "pytest",
                        "exit_code": 0,
                        "observed": "All schema assertions passed",
                    }
                }
            ),
            encoding="utf-8",
        )
        rc_ref, ref_out = self._run_cli(
            [
                "verify-diff",
                "--session",
                str(sess),
                "--step",
                "db-step",
                "--workspace",
                str(self.ws),
                "--evidence",
                str(ev_db),
                "--base=--output=pwn.txt",
            ]
        )
        self.assertEqual(rc_ref, 1)
        self.assertEqual(ref_out["error_code"], "INVALID_GIT_REF")

        # Unverified bound skill triggers bound_skill_gaps in plan-search
        sess2 = self.root / "bad_bound.json"
        self._run_cli(["session", "init", "--session", str(sess2), "--request", "Test"])
        p2 = self.root / "p2.json"
        p2.write_text(
            json.dumps(
                {
                    "intent_confirmed": True,
                    "confirmed_requirements": [{"id": "r1", "text": "Use DB"}],
                    "success_criteria": [{"id": "s1", "text": "Works"}],
                    "plan_steps": [
                        {
                            "id": "db",
                            "title": "DB",
                            "query": "postgres database schemas",
                            "depends_on": [],
                            "bound_skills": ["nonexistent-skill"],
                            "coverage_level": "direct",
                            "capability_evidence": '"Design PostgreSQL database schemas and migrations."',
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        self._run_cli(
            ["session", "update", "--session", str(sess2), "--patch", str(p2)]
        )
        rc_ps, ps = self._run_cli(["plan-search", "--session", str(sess2)])
        self.assertEqual(rc_ps, 0)
        self.assertEqual(ps["steps"][0]["bound_skill_gaps"], ["nonexistent-skill"])
        self.assertTrue(ps["steps"][0]["capability_gap"])


if __name__ == "__main__":
    unittest.main()
