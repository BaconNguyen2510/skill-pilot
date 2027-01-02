"""Unit tests for v5 EARS requirement validation, wave topology, and traceability."""

from __future__ import annotations

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "skill-pilot" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import session_planner
import spec_engine


class V5EarsAndWavesTests(unittest.TestCase):
    def test_all_five_ears_patterns_en_and_vi_roundtrip(self) -> None:
        cases = [
            {
                "pattern": "ubiquitous",
                "system": "spec engine",
                "response": "validate EARS syntax before planning",
            },
            {
                "pattern": "event_driven",
                "condition": "verify-diff runs for a task",
                "system": "CLI",
                "response": "reject out-of-scope file modifications",
            },
            {
                "pattern": "state_driven",
                "condition": "a wave is active",
                "system": "session manager",
                "response": "mount only skills bound to that wave",
            },
            {
                "pattern": "unwanted",
                "condition": "a Markdown spec file is edited outside session",
                "system": "integrity checker",
                "response": "report SPEC_ARTIFACT_TAMPERED",
            },
            {
                "pattern": "optional",
                "condition": "track is set to deep",
                "system": "spec writer",
                "response": "emit requirements, design, and tasks files",
            },
        ]
        for ears in cases:
            en_text = spec_engine.synthesize_ears_text(ears, language="en")
            parsed_en = spec_engine.parse_ears_text(en_text)
            self.assertIsNotNone(parsed_en, en_text)
            self.assertEqual(parsed_en["pattern"], ears["pattern"])

            vi_text = spec_engine.synthesize_ears_text(ears, language="vi")
            parsed_vi = spec_engine.parse_ears_text(vi_text)
            self.assertIsNotNone(parsed_vi, vi_text)
            self.assertEqual(parsed_vi["pattern"], ears["pattern"])

    def test_malformed_ears_and_hedge_words_fail_closed(self) -> None:
        bad_pattern = {
            "id": "REQ-1",
            "ears": {
                "pattern": "imaginary",
                "condition": "x",
                "response": "do something",
            },
        }
        res_pat = spec_engine.validate_ears_requirement(bad_pattern)
        self.assertFalse(res_pat["valid"])

        bad_ubiq = {
            "id": "REQ-2",
            "ears": {
                "pattern": "ubiquitous",
                "condition": "when clicking",
                "response": "save state immediately",
            },
        }
        self.assertFalse(spec_engine.validate_ears_requirement(bad_ubiq)["valid"])

        hedged = {
            "id": "REQ-3",
            "ears": {
                "pattern": "event_driven",
                "condition": "tests fail",
                "response": "maybe retry if possible later",
            },
        }
        self.assertFalse(spec_engine.validate_ears_requirement(hedged)["valid"])

        hedged_prose = {
            "id": "REQ-4",
            "text": "WHEN user submits, THE SYSTEM SHALL hopefully save data.",
        }
        self.assertFalse(spec_engine.validate_ears_requirement(hedged_prose)["valid"])

    def test_agent_guess_with_ears_is_still_demoted_to_assumptions(self) -> None:
        session = session_planner.init_session(
            "Add auth", track="deep", feature_slug="add-auth"
        )
        updated = session_planner.update_session(
            session,
            {
                "intent_confirmed": True,
                "confirmed_requirements": [
                    {
                        "id": "REQ-1",
                        "source": "agent_guess",
                        "ears": {
                            "pattern": "ubiquitous",
                            "system": "API",
                            "response": "require JWT bearer tokens",
                        },
                    }
                ],
            },
        )
        self.assertEqual(updated["confirmed_requirements"], [])
        self.assertEqual(len(updated["assumptions"]), 1)
        self.assertIn(
            "SHALL require JWT bearer tokens", updated["assumptions"][0]["text"]
        )
        self.assertFalse(
            session_planner.compute_readiness(updated)["ready_for_planning"]
        )

    def test_layered_dependency_waves_and_cycle_rejection(self) -> None:
        steps = [
            {"id": "db", "title": "Schema", "depends_on": []},
            {"id": "auth", "title": "Auth", "depends_on": []},
            {"id": "api", "title": "API", "depends_on": ["db", "auth"]},
            {"id": "ui", "title": "UI", "depends_on": ["api"]},
            {"id": "docs", "title": "Docs", "depends_on": ["api"]},
        ]
        dep = session_planner.validate_plan_dependencies(steps)
        self.assertTrue(dep["valid"])
        self.assertEqual(dep["waves"], [["db", "auth"], ["api"], ["ui", "docs"]])
        self.assertEqual(
            dep["step_wave"], {"db": 1, "auth": 1, "api": 2, "ui": 3, "docs": 3}
        )

        cyclic = [
            {"id": "a", "title": "A", "depends_on": ["b"]},
            {"id": "b", "title": "B", "depends_on": ["a"]},
        ]
        cdep = session_planner.validate_plan_dependencies(cyclic)
        self.assertFalse(cdep["valid"])
        self.assertEqual(cdep["waves"], [])

    def test_dangling_ears_refs_and_deep_coverage_readiness(self) -> None:
        session = session_planner.init_session("Spec check", track="deep")
        patched = session_planner.update_session(
            session,
            {
                "intent_confirmed": True,
                "confirmed_requirements": [
                    {
                        "id": "REQ-1",
                        "source": "user_confirmed",
                        "ears": {
                            "pattern": "ubiquitous",
                            "response": "persist user records safely",
                        },
                    },
                    {
                        "id": "REQ-2",
                        "source": "user_confirmed",
                        "ears": {
                            "pattern": "event_driven",
                            "condition": "delete is clicked",
                            "response": "soft-delete the record",
                        },
                    },
                ],
                "success_criteria": [{"id": "SC-1", "text": "CRUD tests pass"}],
                "design": {
                    "architecture_summary": "Repository service",
                    "components": [{"id": "C1", "name": "Repo", "files": ["src/**"]}],
                },
                "plan_steps": [
                    {
                        "id": "impl",
                        "title": "Implement CRUD",
                        "depends_on": [],
                        "ears_refs": ["REQ-1", "REQ-999"],
                        "files": ["src/**"],
                    }
                ],
            },
        )
        r_bad = session_planner.compute_readiness(patched)
        self.assertFalse(r_bad["ready_for_discovery"])
        self.assertFalse(r_bad["criteria"]["ears_refs_valid"])

        # Fix dangling ref, but leave REQ-2 uncovered -> blocked for deep spec write
        patched2 = session_planner.update_session(
            patched,
            {
                "replace_plan": True,
                "plan_steps": [
                    {
                        "id": "impl",
                        "title": "Implement CRUD",
                        "depends_on": [],
                        "ears_refs": ["REQ-1"],
                        "files": ["src/**"],
                    }
                ],
            },
        )
        r_uncovered = session_planner.compute_readiness(patched2)
        self.assertTrue(r_uncovered["ready_for_discovery"])
        self.assertFalse(r_uncovered["spec_readiness"]["ready_for_spec_write"])
        self.assertIn(
            "all_ears_covered", r_uncovered["spec_readiness"]["missing_for_spec_write"]
        )
        self.assertEqual(
            r_uncovered["spec_readiness"]["uncovered_requirement_ids"], ["REQ-2"]
        )


if __name__ == "__main__":
    unittest.main()
