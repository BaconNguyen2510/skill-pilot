"""Tests for the rolling-main GitHub Actions CI workflow."""

from __future__ import annotations

import pathlib
import unittest

WORKFLOW = pathlib.Path(__file__).resolve().parents[1] / "workflows" / "ci.yml"


class RollingCiWorkflowTests(unittest.TestCase):
    def test_ci_targets_rolling_main_only(self) -> None:
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("branches: [main]", text)
        self.assertNotIn("tags:", text)
        self.assertIn("contents: read", text)
        self.assertIn("persist-credentials: false", text)

    def test_ci_runs_ruff_hook_tests_and_deliverable_audit(self) -> None:
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("ruff format --check --no-cache .", text)
        self.assertIn("ruff check --no-cache .", text)
        self.assertIn("node --no-warnings hooks/agy_hook.mjs --self-test", text)
        self.assertIn("python -m unittest discover -s tests -q", text)
        self.assertIn("verify-deliverable", text)


if __name__ == "__main__":
    unittest.main()
