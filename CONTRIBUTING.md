# Contributing to Skill Pilot

Skill Pilot follows a **single rolling `main` branch** workflow. Keep changes minimal, tested, and verified on disk before opening a pull request.

## Local Setup

1. Fork or branch locally from `main`.
2. Require Python 3.12+ and Node 24+ (Tier A scripts use only the Python standard library).
3. Keep personal or third-party skills strictly inside `registry/`, which is gitignored.

## Required Checks Before Opening a PR

Run these commands from the repository root:

```bash
ruff format --check .
ruff check .
node --no-warnings hooks/agy_hook.mjs --self-test
python -m unittest discover -s tests -q
python skills/skill-pilot/scripts/skill_scout.py verify-deliverable --workspace . --paths README.md CONTRIBUTING.md SECURITY.md skills/skill-pilot/SKILL.md rules/AGENTS.md
```

## Style and Architecture Rules

- Never commit `registry/`, `.skill-pilot/`, `*.db`, backups, logs, or chat transcripts.
- Keep `skills/skill-pilot/SKILL.md` concise and aligned with the two-sided architecture (front-stage clarity, back-stage machine telemetry).
- Keep the MCP server surface minimal (`pilot_scout`, `pilot_ingest`, `pilot_vault`, `pilot_verify`).
- Write clear, direct English prose without em-dashes or filler phrasing.
- Add focused unit tests for every behavioral change or bug fix.
