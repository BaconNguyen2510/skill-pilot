"""Tests for Skill Pilot v5.2.0 Power Edition fixes, Node hooks, and MCP sidecar."""

from __future__ import annotations

import importlib.util
import json
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT / "skills" / "skill-pilot" / "scripts"
POWER_DIR = ROOT / "power_pack"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import context_vault
import output_filter
import session_planner
import spec_engine


class P0CoreFixesTests(unittest.TestCase):
    def test_spec_engine_prefix_pruning_fast_and_exact(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td)
            (ws / "scripts").mkdir()
            (ws / "scripts" / "a.py").write_text("x = 1\n", encoding="utf-8")
            (ws / "other").mkdir()
            (ws / "other" / "b.py").write_text("y = 2\n", encoding="utf-8")
            (ws / "_archive").mkdir()
            (ws / "_archive" / "old.py").write_text("z = 3\n", encoding="utf-8")

            t0 = time.perf_counter()
            files, trunc = spec_engine.collect_scoped_workspace_files(
                ws, ["scripts/*.py"]
            )
            ms = (time.perf_counter() - t0) * 1000.0
            self.assertEqual(files, ["scripts/a.py"])
            self.assertFalse(trunc)
            self.assertLess(ms, 500.0)

    def test_context_vault_wal_vietnamese_d_fold_and_and_first(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = pathlib.Path(td) / "v.db"
            res = context_vault.index_content(
                db,
                source_id="fin",
                text="Định giá doanh nghiệp bằng phương pháp DCF.\nMột dòng khác.",
                kind="md",
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["fts5"])

            hit = context_vault.search_vault(db, queries=["dinh gia"])
            self.assertEqual(len(hit["matches"]), 1)
            self.assertEqual(hit["matches"][0]["source_id"], "fin")

            # Verify AND-first query narrows to the exact multi-term chunk
            context_vault.index_content(
                db,
                source_id="noise",
                text="Phương pháp nghiên cứu định tính.\nKhông có từ khóa thứ hai.",
                kind="md",
            )
            narrow = context_vault.search_vault(db, queries=["dinh gia dcf"])
            self.assertEqual(narrow["matches"][0]["source_id"], "fin")

            # Verify WAL journal mode is active
            conn, _ = context_vault.open_vault(db)
            try:
                mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
                self.assertEqual(str(mode).lower(), "wal")
            finally:
                conn.close()

    def test_output_filter_unwraps_launchers_and_handles_missing_and_timeout(
        self,
    ) -> None:
        self.assertEqual(
            output_filter.detect_filter_kind(["uv", "run", "pytest", "-q"]), "test"
        )
        self.assertEqual(
            output_filter.detect_filter_kind(["uvx", "ruff", "check", "."]), "lint"
        )
        self.assertEqual(
            output_filter.detect_filter_kind(["npx", "vitest", "run"]), "test"
        )
        self.assertEqual(
            output_filter.detect_filter_kind(["npm", "run", "test"]), "test"
        )
        self.assertEqual(
            output_filter.detect_filter_kind(["uv", "run", "ty", "check"]), "lint"
        )

        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td)
            db = ws / "vault.db"
            miss = output_filter.run_filtered_command(
                ["__nonexistent_skill_pilot_binary_xyz__"],
                cwd=ws,
                db_path=db,
            )
            self.assertFalse(miss["ok"])
            self.assertEqual(miss["error_code"], "COMMAND_NOT_FOUND")
            self.assertEqual(miss["exit_code"], 127)

            timed = output_filter.run_filtered_command(
                [sys.executable, "-c", "import time; time.sleep(5)"],
                cwd=ws,
                db_path=db,
                timeout=0.3,
            )
            self.assertFalse(timed["ok"])
            self.assertEqual(timed["error_code"], "COMMAND_TIMEOUT")
            self.assertEqual(timed["exit_code"], 124)

    def test_session_planner_counts_oversized_files_and_real_skills(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td)
            big = ws / "big.txt"
            big.write_bytes(b"a" * (300 * 1024))
            sk_dir = ws / ".agents" / "skills" / "demo-skill"
            sk_dir.mkdir(parents=True)
            (sk_dir / "SKILL.md").write_text("x" * 12000, encoding="utf-8")

            session = {
                "session_id": "s1",
                "revision": 1,
                "skill_selection_confirmed": True,
                "confirmed_requirements": [{"id": "R1", "statement": "Keep big file"}],
                "plan_steps": [
                    {
                        "id": "S1",
                        "title": "Check big file",
                        "depends_on": [],
                        "ears_refs": ["R1"],
                        "files": ["big.txt"],
                        "bound_skills": ["demo-skill"],
                    }
                ],
                "wave_state": {"active_wave": 1, "unmounted_skills": []},
            }
            ctx = session_planner.build_scoped_context(session, workspace=ws)
            self.assertTrue(ctx["ok"])
            self.assertEqual(ctx["oversized_files"], ["big.txt"])
            self.assertTrue(ctx["token_budget_warning"])
            self.assertGreater(ctx["estimated_tokens"], 70000)


def _has_node_sqlite() -> bool:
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


class NodeHooksAndSyncTests(unittest.TestCase):
    @unittest.skipUnless(_has_node_sqlite(), "Node 22.5+ with node:sqlite required")
    def test_agy_hook_self_test(self) -> None:
        proc = subprocess.run(
            [
                "node",
                "--no-warnings",
                str(ROOT / "hooks" / "agy_hook.mjs"),
                "--self-test",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])

    def test_manifests_and_hooks_json_valid(self) -> None:
        hooks_cfg = json.loads((ROOT / "hooks.json").read_text(encoding="utf-8"))
        self.assertIn("skill-pilot-power", hooks_cfg)
        for ev in (
            "SessionStart",
            "PreInvocation",
            "PreToolUse",
            "PostToolUse",
            "Stop",
        ):
            self.assertIn(ev, hooks_cfg["skill-pilot-power"])

        rules = (ROOT / "rules" / "AGENTS.md").read_text(encoding="utf-8")
        self.assertLess(len(rules.encode("utf-8")), 2048)

        mcp_cfg = json.loads((ROOT / "mcp_config.json").read_text(encoding="utf-8"))
        self.assertIn("skill-pilot", mcp_cfg["mcpServers"])

    def test_sync_rollback_on_failed_smoke_gate(self) -> None:
        spec = importlib.util.spec_from_file_location(
            "_sp_sync_test", POWER_DIR / "skill_pilot_sync.py"
        )
        assert spec is not None and spec.loader is not None
        sync_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sync_mod)

        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            origin = base / "BaconNguyen2510" / "skill-pilot.git"
            origin.parent.mkdir(parents=True)
            work = base / "work"
            subprocess.run(
                ["git", "init", "--bare", str(origin)], check=True, capture_output=True
            )
            subprocess.run(
                ["git", "clone", str(origin), str(work)],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "-C", str(work), "config", "user.email", "t@t.local"],
                check=True,
            )
            subprocess.run(
                ["git", "-C", str(work), "config", "user.name", "Test"], check=True
            )
            (work / "a.txt").write_text("v1\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(work), "add", "a.txt"], check=True)
            subprocess.run(
                ["git", "-C", str(work), "commit", "-m", "v1"],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "-C", str(work), "push", "-u", "origin", "HEAD"],
                check=True,
                capture_output=True,
            )
            sha1 = subprocess.check_output(
                ["git", "-C", str(work), "rev-parse", "HEAD"], text=True
            ).strip()

            # Push a second commit from another clone
            other = base / "other"
            subprocess.run(
                ["git", "clone", str(origin), str(other)],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "-C", str(other), "config", "user.email", "t@t.local"],
                check=True,
            )
            subprocess.run(
                ["git", "-C", str(other), "config", "user.name", "Test"], check=True
            )
            (other / "a.txt").write_text("v2-broken\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(other), "add", "a.txt"], check=True)
            subprocess.run(
                ["git", "-C", str(other), "commit", "-m", "v2"],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "-C", str(other), "push"], check=True, capture_output=True
            )

            # Point sync state to temp files so real ~/.skill-pilot is untouched
            sync_mod.LAST_SYNC_PATH = base / "last_sync.json"
            sync_mod.ROLLBACK_PATH = base / "rollback.json"

            res = sync_mod.auto_sync(
                work,
                smoke_fn=lambda _r: {"ok": False, "checks": {"mcp_self_test": False}},
            )
            self.assertFalse(res["ok"])
            self.assertEqual(res["status"], "rolled_back")
            sha_after = subprocess.check_output(
                ["git", "-C", str(work), "rev-parse", "HEAD"], text=True
            ).strip()
            self.assertEqual(sha_after, sha1)
            self.assertEqual((work / "a.txt").read_text(encoding="utf-8"), "v1\n")


class PowerPackMcpTests(unittest.TestCase):
    def test_power_pack_mcp_self_test_and_ingest(self) -> None:
        if importlib.util.find_spec("mcp") is None:
            self.skipTest(
                "Power Pack venv packages not installed in stdlib interpreter"
            )
        if str(POWER_DIR) not in sys.path:
            sys.path.insert(0, str(POWER_DIR))
        from skill_pilot_mcp import graph_query, ingest, server

        st = server.run_self_test()
        self.assertTrue(st["ok"], msg=str(st))

        with tempfile.TemporaryDirectory() as td:
            ws = pathlib.Path(td)
            csv_file = ws / "sales.csv"
            csv_file.write_text("item,revenue\napple,100\npear,200\n", encoding="utf-8")
            db = ws / ".skill-pilot" / "context_vault.db"
            ing = ingest.ingest_target(str(csv_file), db_path=db)
            self.assertTrue(ing["ok"])
            self.assertGreater(ing["tokens"], 0)
            self.assertIn("apple", ing["preview"])

            (ws / "graphify-out").mkdir()
            (ws / "graphify-out" / "graph.json").write_text(
                json.dumps(
                    {
                        "nodes": [
                            {
                                "id": "auth",
                                "label": "AuthService",
                                "source_file": "src/auth.py",
                            },
                            {"id": "db", "label": "UserDB", "source_file": "src/db.py"},
                        ],
                        "links": [
                            {"source": "auth", "target": "db", "relation": "queries"}
                        ],
                    }
                ),
                encoding="utf-8",
            )
            gq = graph_query.query_graph("auth", workspace=ws, depth=1)
            self.assertTrue(gq["available"])
            self.assertEqual(gq["matched_seeds"], 1)
            self.assertEqual(len(gq["edges"]), 1)


if __name__ == "__main__":
    unittest.main()
