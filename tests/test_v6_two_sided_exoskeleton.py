"""Comprehensive verification tests for Skill Pilot v6.0.0 two-sided architecture."""

from __future__ import annotations

import contextlib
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
HOOK_SCRIPT = REPO_ROOT / "hooks" / "agy_hook.mjs"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import friction_tracker
import history_ingestor
import registry_manager
import skill_router


def _run_hook(mode: str, payload: dict) -> dict:
    proc = subprocess.run(
        ["node", "--no-warnings", str(HOOK_SCRIPT), mode],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=10,
    )
    if proc.returncode != 0:
        raise AssertionError(f"Hook {mode} failed: {proc.stderr or proc.stdout}")
    return json.loads(proc.stdout.strip() or "{}")


class TestRegistryAndFullRead(unittest.TestCase):
    def test_manifest_verify_missing_and_sha256_read_reset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reg = pathlib.Path(tmp) / "registry"
            skill_dir = reg / "skills" / "demo-skill"
            skill_dir.mkdir(parents=True)
            sm = skill_dir / "SKILL.md"
            sm.write_text(
                "---\nname: demo-skill\ndescription: Demo\nversion: 1.0.0\n---\n# Demo\n",
                encoding="utf-8",
            )
            db = pathlib.Path(tmp) / ".skill-pilot" / "context_vault.db"

            manifest = registry_manager.build_registry_manifest(reg)
            self.assertEqual(manifest["skill_count"], 1)
            sha1 = manifest["skills"]["demo-skill"]["sha256"]

            ver_ok = registry_manager.verify_registry(
                reg, skill_ids=["demo-skill"], db_path=db
            )
            self.assertEqual(ver_ok["status"], "healthy")

            # Record full read for session s1
            registry_manager.record_skill_full_read(
                db, session_id="s1", skill_id="demo-skill", sha256=sha1
            )
            self.assertEqual(
                registry_manager.check_skill_read_state(
                    db, session_id="s1", skill_id="demo-skill", current_sha256=sha1
                ),
                "read",
            )
            # New session resets to unread
            self.assertEqual(
                registry_manager.check_skill_read_state(
                    db, session_id="s2", skill_id="demo-skill", current_sha256=sha1
                ),
                "unread",
            )
            # Changed sha256 resets to unread and logs drift without crashing
            sm.write_text(
                "---\nname: demo-skill\ndescription: Demo v2\nversion: 1.1.0\n---\n# Demo v2\n",
                encoding="utf-8",
            )
            ver_drift = registry_manager.verify_registry(
                reg, skill_ids=["demo-skill"], db_path=db
            )
            self.assertEqual(ver_drift["status"], "degraded")
            self.assertIn("REGISTRY_SHA256_DRIFT", ver_drift["error_codes"])
            sha2 = ver_drift["valid_skills"]["demo-skill"]["sha256"]
            self.assertNotEqual(sha1, sha2)
            self.assertEqual(
                registry_manager.check_skill_read_state(
                    db, session_id="s1", skill_id="demo-skill", current_sha256=sha2
                ),
                "unread",
            )

            # Missing skill degrades safely and logs error_code
            ver_miss = registry_manager.verify_registry(
                reg, skill_ids=["ghost-skill"], db_path=db
            )
            self.assertTrue(ver_miss["ok"])
            self.assertEqual(ver_miss["status"], "degraded")
            self.assertIn("REGISTRY_SKILL_MISSING", ver_miss["error_codes"])
            with contextlib.closing(sqlite3.connect(str(db))) as conn:
                codes = [
                    r[0]
                    for r in conn.execute("SELECT code FROM machine_events").fetchall()
                ]
            self.assertIn("REGISTRY_SHA256_DRIFT", codes)
            self.assertIn("REGISTRY_SKILL_MISSING", codes)


class TestVietnameseRouterAndHotSwap(unittest.TestCase):
    def test_no_false_positive_gan_or_track_hint_fast(self) -> None:
        prompt = (
            "t cảm giác dạo gần đây bước gọi skill ko đc đều cho lắm "
            "t cần m thảo cả cái skill ra rồi liệt kê xem lại mọi tính năng cho t "
            "để t lọc lại cũng như là kết quả đầu ra cũng ko đc ổn cho lắm"
        )
        r = skill_router.classify_request(prompt, cwd=r"C:\Antigravity")
        self.assertEqual(r["deliverable_type"], "meta_or_audit")
        self.assertIsNone(r["primary_skill"])

        with tempfile.TemporaryDirectory() as tmp:
            hook_out = _run_hook(
                "PreInvocation",
                {
                    "conversationId": "vi-fp-test",
                    "invocationNum": 0,
                    "lastUserInput": prompt,
                    "cwd": tmp,
                    "artifactDirectoryPath": tmp,
                },
            )
            msg = str(
                (hook_out.get("injectSteps") or [{}])[0]
                .get("systemMessage", {})
                .get("systemMessage", "")
            )
            self.assertNotIn("gan-style-harness", msg)
            self.assertNotIn("Track hint: Fast", msg)
            self.assertNotIn("Track hint:", msg)

    def test_cwd_isolation_and_compositional_routing(self) -> None:
        # Code question inside LaTrobe folder must NOT load prose/assignment skills.
        code_r = skill_router.classify_request(
            "fix lỗi git branch và chạy pytest cho script parser",
            cwd=r"C:\Antigravity\LaTrobe",
        )
        self.assertEqual(code_r["deliverable_type"], "code_or_tech")
        self.assertEqual(code_r["primary_skill"], "debugging-and-error-recovery")
        self.assertNotIn("latrobe-assignment-copilot", code_r["secondary_skills"])
        self.assertNotIn("academic-writer", code_r["secondary_skills"])

        # Academic prose with OMML math combines primary + academic-writer + word-equation.
        lat_r = skill_router.classify_request(
            "viết bài luận FIN2003 có công thức toán OMML",
            cwd=r"C:\Antigravity\LaTrobe",
        )
        self.assertEqual(lat_r["domain"], "latrobe_hoang_anh")
        self.assertEqual(lat_r["primary_skill"], "latrobe-assignment-copilot")
        self.assertIn("academic-writer", lat_r["secondary_skills"])
        self.assertIn("word-equation", lat_r["secondary_skills"])

    def test_keep_extend_swap_and_read_cache(self) -> None:
        s0 = {"read_skills": {"personal-finance-coach": "sha-pfc"}}
        r1 = skill_router.classify_request(
            "làm bảng tính dòng tiền excel safe to spend"
        )
        t1 = skill_router.compute_session_transition(s0, r1, "làm bảng tính dòng tiền")
        self.assertEqual(t1["mode"], "INIT")
        self.assertEqual(t1["active_primary"], "personal-finance-coach")

        # Same task -> KEEP
        t2 = skill_router.compute_session_transition(
            t1, r1, "chỉnh công thức safe to spend"
        )
        self.assertEqual(t2["mode"], "KEEP")
        self.assertEqual(t2["active_primary"], "personal-finance-coach")

        # Additive request -> EXTEND
        r_ext = skill_router.classify_request(
            "bổ sung thêm sơ đồ mermaid cho dòng tiền"
        )
        t3 = skill_router.compute_session_transition(
            t2, r_ext, "bổ sung thêm sơ đồ mermaid cho dòng tiền"
        )
        self.assertEqual(t3["mode"], "EXTEND")
        self.assertEqual(t3["active_primary"], "personal-finance-coach")
        self.assertIn("mermaid-guardian", t3["active_secondary"])

        # Multi-deliverable prompt keeping old domain keyword ("dong tien") MUST EXTEND, not KEEP.
        r_ext_deliv = skill_router.classify_request(
            "bổ sung thêm slide thuyết trình cho báo cáo dòng tiền này"
        )
        t3b = skill_router.compute_session_transition(
            t2,
            r_ext_deliv,
            "bổ sung thêm slide thuyết trình cho báo cáo dòng tiền này",
        )
        self.assertEqual(t3b["mode"], "EXTEND")
        self.assertEqual(t3b["active_primary"], "personal-finance-coach")
        self.assertIn("slide-maestro", t3b["active_secondary"])

        # Different task -> SWAP (preserves read_skills sha256 cache)
        r_swap = skill_router.classify_request(
            "thiết kế giao diện landing page tailwind css"
        )
        t4 = skill_router.compute_session_transition(
            t3, r_swap, "thiết kế giao diện landing page tailwind css"
        )
        self.assertEqual(t4["mode"], "SWAP")
        self.assertEqual(t4["active_primary"], "impeccable")
        self.assertIn("personal-finance-coach", t4["deactivated_skills"])
        self.assertTrue(t4["checkpoint_needed"])
        self.assertEqual(t4["read_skills"].get("personal-finance-coach"), "sha-pfc")


class TestFrictionTrackerAndHistoryIngest(unittest.TestCase):
    def test_friction_deltas_exemptions_and_suspect_loop_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = pathlib.Path(tmp) / ".skill-pilot" / "context_vault.db"
            reg = pathlib.Path(tmp) / "registry"
            for sid, desc in (
                ("skill-a", "finance spreadsheet excel report"),
                ("skill-b", "finance spreadsheet excel cashflow"),
                ("skill-c", "finance spreadsheet excel budget"),
            ):
                sdir = reg / "skills" / sid
                sdir.mkdir(parents=True)
                (sdir / "SKILL.md").write_text(
                    f"---\nname: {sid}\ndescription: {desc}\n---\n# {sid}\n",
                    encoding="utf-8",
                )
            registry_manager.build_registry_manifest(reg)

            # SWAP / EXTEND / new_requirement MUST add 0 points.
            ex1 = friction_tracker.record_friction_signal(
                db,
                session_id="s1",
                task_signature="personal_finance:spreadsheet_finance",
                skill_id="skill-a",
                signal="rework",
                mode="SWAP",
            )
            self.assertEqual(ex1["applied_delta"], 0)
            ex2 = friction_tracker.record_friction_signal(
                db,
                session_id="s1",
                task_signature="personal_finance:spreadsheet_finance",
                skill_id="skill-a",
                signal="new_requirement",
                mode="KEEP",
            )
            self.assertEqual(ex2["applied_delta"], 0)

            # verify_fail_after_read MUST be 0 if skill was NOT full-read in session.
            unread_fail = friction_tracker.record_friction_signal(
                db,
                session_id="s1",
                task_signature="personal_finance:spreadsheet_finance",
                skill_id="skill-a",
                signal="verify_fail_after_read",
                mode="KEEP",
            )
            self.assertEqual(unread_fail["applied_delta"], 0)
            self.assertEqual(unread_fail["exempt_reason"], "unread_skill")

            # After full read: +3 applies, +1 minor_edit, +2 rework -> score=6 -> suspect!
            registry_manager.record_skill_full_read(
                db, session_id="s1", skill_id="skill-a", sha256="abc"
            )
            f1 = friction_tracker.record_friction_signal(
                db,
                session_id="s1",
                task_signature="personal_finance:spreadsheet_finance",
                skill_id="skill-a",
                signal="verify_fail_after_read",
            )
            self.assertEqual(f1["applied_delta"], 3)
            f2 = friction_tracker.record_friction_signal(
                db,
                session_id="s1",
                task_signature="personal_finance:spreadsheet_finance",
                skill_id="skill-a",
                signal="minor_edit",
            )
            self.assertEqual(f2["applied_delta"], 1)
            f3 = friction_tracker.record_friction_signal(
                db,
                session_id="s1",
                task_signature="personal_finance:spreadsheet_finance",
                skill_id="skill-a",
                signal="rework",
            )
            self.assertEqual(f3["applied_delta"], 2)
            self.assertEqual(f3["status"], "suspect")

            # Cooldown blocks skill-b so proposal selects skill-c (no ping-pong loop).
            friction_tracker.quarantine_or_cooldown_skill(
                db,
                task_signature="personal_finance:spreadsheet_finance",
                skill_id="skill-b",
                cooldown_days=7,
            )
            prop = friction_tracker.propose_replacement_candidate(
                db,
                task_signature="personal_finance:spreadsheet_finance",
                suspect_skill_id="skill-a",
                query_text="finance spreadsheet excel",
                registry_dir=reg,
            )
            self.assertEqual(prop["candidate"], "skill-c")
            self.assertEqual(prop["search_scope"], "internal_registry")
            self.assertIn("Skill Alert:", prop["boss_card_line"])
            self.assertNotIn("\u2014", prop["boss_card_line"])

            # Clean pass reduces score (-1) and resets consecutive_reworks.
            cp = friction_tracker.record_friction_signal(
                db,
                session_id="s1",
                task_signature="personal_finance:spreadsheet_finance",
                skill_id="skill-a",
                signal="clean_pass",
            )
            self.assertEqual(cp["applied_delta"], -1)
            self.assertEqual(cp["consecutive_reworks"], 0)

    def test_history_ingest_redacts_and_never_marks_suspect(self) -> None:
        raw = "token sk-1234567890abcdef1234567890 email bacon@example.com phone 0912345678"
        cleaned, count = history_ingestor.redact_sensitive_text(raw)
        self.assertGreaterEqual(count, 3)
        self.assertNotIn("sk-1234567890", cleaned)
        self.assertNotIn("bacon@example.com", cleaned)
        self.assertNotIn("0912345678", cleaned)

        with tempfile.TemporaryDirectory() as tmp:
            db = pathlib.Path(tmp) / "vault.db"
            brain = pathlib.Path(tmp) / "brain"
            log_dir = brain / "conv-1" / ".system_generated" / "logs"
            log_dir.mkdir(parents=True)
            (log_dir / "transcript.jsonl").write_text(
                '{"tool":"read_file","args":{"Path":"C:/x/academic-writer/SKILL.md"}}\n'
                '{"msg":"latrobe assignment làm lại sai yêu cầu sk-1234567890abcdef1234567890"}\n',
                encoding="utf-8",
            )
            r1 = history_ingestor.seed_baseline_from_history(db, brain_dir=brain)
            self.assertTrue(r1["ok"])
            self.assertFalse(r1["already_seeded"])
            self.assertGreaterEqual(r1["seeded_events"], 1)
            # Idempotent second run
            r2 = history_ingestor.seed_baseline_from_history(db, brain_dir=brain)
            self.assertTrue(r2["already_seeded"])

            # Historical seed MUST NOT mark skill as suspect.
            rows = friction_tracker.get_cached_skill_status(
                db, task_signature="latrobe_hoang_anh:academic_prose"
            )
            for row in rows:
                self.assertNotEqual(row["status"], "suspect")


class TestMinimalistMcpServer(unittest.TestCase):
    def test_mcp_exposes_exactly_four_tools_and_v6_version(self) -> None:
        if str(POWER_PACK_DIR) not in sys.path:
            sys.path.insert(0, str(POWER_PACK_DIR))
        try:
            from skill_pilot_mcp import server  # type: ignore[import-not-found]
        except ImportError as exc:
            self.skipTest(f"Power Pack mcp dependency unavailable: {exc}")

        st = server.run_self_test()
        self.assertEqual(st["version"], "6.0.0")
        self.assertEqual(
            st["exposed_tools"],
            ["pilot_scout", "pilot_ingest", "pilot_vault", "pilot_verify"],
        )
        # Inspect actual registered MCP tools on the FastMCP instance.
        tool_mgr = getattr(server.mcp, "_tool_manager", None)
        if tool_mgr is not None and hasattr(tool_mgr, "_tools"):
            names = sorted(tool_mgr._tools.keys())
            self.assertEqual(
                names,
                ["pilot_ingest", "pilot_scout", "pilot_vault", "pilot_verify"],
            )


if __name__ == "__main__":
    unittest.main()
