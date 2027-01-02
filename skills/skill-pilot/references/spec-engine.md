# Kiro Spec Engine (v5)

Use `.skill-pilot/session.json` as canonical machine state. Render Markdown specs only from confirmed session state via `skill_scout.py session spec --write`.

## 1. Track Depth

- **Fast:** Zero-ceremony execution with one relevant check. No session or spec files needed.
- **Guided:** Confirmed EARS requirements and wave `plan_steps` with `ears_refs` and `files` globs. Emits `.skill-pilot/specs/<feature>/tasks.md`.
- **Deep:** Full EARS requirements, `design` architecture, 100% EARS-to-task coverage, and verified wave execution. Emits `requirements.md`, `design.md`, and `tasks.md`.

## 2. Structured EARS Format

Each item in `confirmed_requirements` supports an `ears` object using one of five patterns:

- `ubiquitous`: `THE <system> SHALL <response>` (no `condition`)
- `event_driven`: `WHEN <condition>, THE <system> SHALL <response>`
- `state_driven`: `WHILE <condition>, THE <system> SHALL <response>`
- `unwanted`: `IF <condition>, THEN THE <system> SHALL <response>`
- `optional`: `WHERE <condition>, THE <system> SHALL <response>`

Avoid vague hedges (`maybe`, `hopefully`, `try to`, `if possible`). Agent guesses are automatically demoted to unacknowledged `assumptions`.

## 3. Step Scoping & Wave Execution

Each step in `plan_steps` declares:

- `ears_refs`: list of `confirmed_requirements[].id` verified by this step.
- `files`: relative POSIX globs (`src/**/*.py`, `tests/test_*.py`); no `..`, leading `/`, drive letters, or backslashes.
- `bound_skills`: skill IDs from `plan-search` verified on disk; mounted only while the step's wave is active and unmounted after `session wave --advance`.

## 4. Lifecycle Commands

```text
python <skill-dir>/scripts/skill_scout.py session init --session .skill-pilot/session.json --request "<goal>" --track deep --feature <slug>
python <skill-dir>/scripts/skill_scout.py session spec --session .skill-pilot/session.json --write --workspace <root>
python <skill-dir>/scripts/skill_scout.py session context --session .skill-pilot/session.json --workspace <root>
python <skill-dir>/scripts/skill_scout.py verify-diff --session .skill-pilot/session.json --step <id> --workspace <root> --evidence <evidence.json>
python <skill-dir>/scripts/skill_scout.py session wave --session .skill-pilot/session.json --advance
python <skill-dir>/scripts/skill_scout.py session check-spec --session .skill-pilot/session.json --workspace <root>
```

## 5. `verify-diff` Evidence Contract

Pass `--evidence <file.json>` mapping every `ears_ref` on the step to an observed command result (`exit_code` must be `0` and `observed` must describe concrete output, minimum 10 chars):

```json
{
  "REQ-1": {
    "command": "python -m unittest tests/test_feature.py",
    "exit_code": 0,
    "observed": "4 passed in 0.14s; out-of-scope paths rejected"
  }
}
```

Use `--scope wave` when parallel tasks in the same active wave share dirty files before advancing to the next wave.
