"""Deterministic Skill Pilot v5 Spec Engine qualification benchmark."""

from __future__ import annotations

import importlib.util
import json
import pathlib
import subprocess
import sys
import tempfile
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "skill-pilot" / "scripts"


def _load_module(name: str, path: pathlib.Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load {path}")
    mod = sys.modules.get(name)
    if mod is None:
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return mod


spec_engine = _load_module("spec_engine", SCRIPTS / "spec_engine.py")
session_planner = _load_module("session_planner", SCRIPTS / "session_planner.py")

SCENARIOS_PATH = ROOT / "eval" / "v5_spec_engine_scenarios.jsonl"


def load_scenarios(path: pathlib.Path = SCENARIOS_PATH) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        if raw.strip():
            rows.append(json.loads(raw))
    return rows


def _init_temp_git_workspace(ws: pathlib.Path) -> None:
    (ws / "api").mkdir(parents=True, exist_ok=True)
    (ws / "db").mkdir(parents=True, exist_ok=True)
    (ws / "web").mkdir(parents=True, exist_ok=True)
    (ws / "api" / "routes.py").write_text("def ok(): return True\n", encoding="utf-8")
    (ws / "db" / "schema.sql").write_text("CREATE TABLE t(id INT);\n", encoding="utf-8")
    (ws / "web" / "App.tsx").write_text(
        "export const App = () => null;\n", encoding="utf-8"
    )
    subprocess.run(["git", "init"], cwd=ws, capture_output=True, check=True)
    subprocess.run(
        ["git", "config", "user.name", "Eval"], cwd=ws, capture_output=True, check=True
    )
    subprocess.run(
        ["git", "config", "user.email", "eval@example.com"],
        cwd=ws,
        capture_output=True,
        check=True,
    )
    subprocess.run(["git", "add", "."], cwd=ws, capture_output=True, check=True)
    subprocess.run(
        ["git", "commit", "-m", "init"], cwd=ws, capture_output=True, check=True
    )


def _make_deep_session() -> dict[str, Any]:
    s = session_planner.init_session(
        "Spec benchmark", track="deep", feature_slug="bench"
    )
    s = session_planner.update_session(
        s,
        {
            "intent_confirmed": True,
            "confirmed_requirements": [
                {
                    "id": "REQ-1",
                    "source": "user_confirmed",
                    "ears": {
                        "pattern": "ubiquitous",
                        "response": "serve API endpoints cleanly",
                    },
                },
                {
                    "id": "REQ-2",
                    "source": "user_confirmed",
                    "ears": {
                        "pattern": "ubiquitous",
                        "response": "persist DB migrations cleanly",
                    },
                },
                {
                    "id": "REQ-3",
                    "source": "user_confirmed",
                    "ears": {
                        "pattern": "ubiquitous",
                        "response": "render web UI cleanly",
                    },
                },
            ],
            "success_criteria": [{"id": "SC-1", "text": "All waves pass"}],
            "design": {
                "architecture_summary": "Modular API, DB, and Web layers.",
                "components": [{"id": "C1", "name": "API", "files": ["api/**"]}],
            },
            "plan_steps": [
                {
                    "id": "api",
                    "title": "API",
                    "depends_on": [],
                    "ears_refs": ["REQ-1"],
                    "files": ["api/**"],
                    "bound_skills": ["s-api"],
                },
                {
                    "id": "db",
                    "title": "DB",
                    "depends_on": [],
                    "ears_refs": ["REQ-2"],
                    "files": ["db/**"],
                    "bound_skills": ["s-db"],
                },
                {
                    "id": "ui",
                    "title": "UI",
                    "depends_on": ["api", "db"],
                    "ears_refs": ["REQ-3"],
                    "files": ["web/**"],
                    "bound_skills": ["s-ui"],
                },
            ],
        },
    )
    s["discovery_stale"] = False
    s["last_discovery"] = {"for_revision": s["revision"], "steps": []}
    s["skill_selection_confirmed"] = True
    s["wave_state"]["mounted_skills"] = ["s-api", "s-db"]
    s["wave_state"]["unmounted_skills"] = ["s-ui"]
    return s


def evaluate_all() -> dict[str, Any]:
    scenarios = load_scenarios()
    ears_total = ears_ok = 0
    wave_total = wave_ok = 0
    drift_total = drift_caught = 0
    clean_diff_total = clean_false_pos = 0
    diff_total = diff_ok = 0
    tamper_total = tamper_caught = 0
    tamper_all_ok = tamper_all_total = 0

    for row in scenarios:
        cat = row["category"]
        if cat == "ears":
            ears_total += 1
            res = spec_engine.validate_ears_requirement(
                row["req"], language=row["language"]
            )
            if (
                res["valid"] == row["expected_valid"]
                and res["structured"] == row["expected_structured"]
            ):
                ears_ok += 1

        elif cat == "wave":
            wave_total += 1
            dep = session_planner.validate_plan_dependencies(row["steps"])
            passed = (
                dep["valid"] == row["expected_valid"]
                and dep["waves"] == row["expected_waves"]
            )
            if passed and dep["valid"]:
                dummy = {"plan_steps": row["steps"]}
                m1, _ = session_planner._compute_wave_skill_mounts(
                    dummy, 1, dep["waves"]
                )
                m2, _ = session_planner._compute_wave_skill_mounts(
                    dummy, 2, dep["waves"]
                )
                passed = (
                    m1 == row["expected_wave1_mounted"]
                    and m2 == row["expected_wave2_mounted"]
                )
            if passed:
                wave_ok += 1

        elif cat == "diff":
            diff_total += 1
            with tempfile.TemporaryDirectory() as tmp:
                ws = pathlib.Path(tmp) / "repo"
                _init_temp_git_workspace(ws)
                for rel in row["changed"]:
                    p = ws / rel
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text("# modified\n", encoding="utf-8")
                for rel in row["untracked"]:
                    p = ws / rel
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text("# new\n", encoding="utf-8")
                sess = _make_deep_session()
                verdict = spec_engine.verify_step_diff(
                    sess,
                    step_id=row["step_id"],
                    workspace=ws,
                    evidence_payload=row["evidence"],
                    scope=row["scope"],
                )
                if (
                    verdict["passed"] == row["expected_passed"]
                    and verdict["error_code"] == row["expected_error"]
                ):
                    diff_ok += 1
                if row["is_drift_case"]:
                    drift_total += 1
                    if (
                        not verdict["passed"]
                        and verdict["error_code"] == "DRIFT_OUT_OF_SCOPE_FILES"
                    ):
                        drift_caught += 1
                elif row["expected_passed"]:
                    clean_diff_total += 1
                    if not verdict["passed"]:
                        clean_false_pos += 1

        elif cat == "tamper":
            tamper_all_total += 1
            with tempfile.TemporaryDirectory() as tmp:
                root = pathlib.Path(tmp)
                ws = root / "repo"
                _init_temp_git_workspace(ws)
                sess_path = ws / ".skill-pilot" / "session.json"
                sess = _make_deep_session()
                session_planner.create_session_file_locked(sess_path, sess)
                session_planner.write_session_specs_locked(sess_path, workspace_root=ws)
                action = row["action"]
                if action == "edit_design":
                    tamper_total += 1
                    dfile = ws / ".skill-pilot" / "specs" / "bench" / "design.md"
                    dfile.write_text(
                        dfile.read_text(encoding="utf-8") + "\ntampered\n",
                        encoding="utf-8",
                    )
                elif action == "bump_revision":
                    session_planner.update_session_file_locked(
                        sess_path, {"constraints": [{"id": "c1", "text": "Offline"}]}
                    )
                elif action == "verify_step":
                    (ws / "api" / "routes.py").write_text(
                        "def ok(): return False\n", encoding="utf-8"
                    )
                    session_planner.record_step_verification_locked(
                        sess_path,
                        step_id="api",
                        workspace=ws,
                        evidence_payload={
                            "REQ-1": {
                                "command": "pytest tests/test_api.py",
                                "exit_code": 0,
                                "observed": "3 passed in 0.09s",
                            }
                        },
                    )
                loaded = session_planner.load_json_file(sess_path)
                chk = spec_engine.check_spec_integrity(loaded, workspace_root=ws)
                if (
                    action == "edit_design"
                    and not chk["valid"]
                    and chk["status"] == "tampered"
                ):
                    tamper_caught += 1
                if (
                    chk["status"] == row["expected_status"]
                    and chk["valid"] == row["expected_valid"]
                ):
                    tamper_all_ok += 1

    metrics = {
        "total_scenarios": len(scenarios),
        "ears_gate_accuracy": round(ears_ok / ears_total, 4),
        "wave_order_accuracy": round(wave_ok / wave_total, 4),
        "diff_gate_accuracy": round(diff_ok / diff_total, 4),
        "drift_catch_rate": round(drift_caught / drift_total, 4),
        "false_positive_rate": round(clean_false_pos / clean_diff_total, 4),
        "tamper_catch_rate": round(tamper_caught / tamper_total, 4),
        "tamper_suite_accuracy": round(tamper_all_ok / tamper_all_total, 4),
    }
    all_passed = (
        metrics["ears_gate_accuracy"] == 1.0
        and metrics["wave_order_accuracy"] == 1.0
        and metrics["diff_gate_accuracy"] == 1.0
        and metrics["drift_catch_rate"] == 1.0
        and metrics["false_positive_rate"] == 0.0
        and metrics["tamper_catch_rate"] == 1.0
        and metrics["tamper_suite_accuracy"] == 1.0
    )
    return {"all_passed": all_passed, "metrics": metrics}


def main() -> int:
    report = evaluate_all()
    print(json.dumps(report, indent=2))
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
