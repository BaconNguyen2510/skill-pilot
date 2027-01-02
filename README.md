<div align="center">

<img src="assets/logo.svg" width="72" height="72" alt="Skill Pilot logo" />

<h1>Skill Pilot</h1>

**Single entry-point skill router and two-sided quality exoskeleton for Antigravity and Codex.**

[![CI](https://github.com/BaconNguyen2510/skill-pilot/actions/workflows/ci.yml/badge.svg)](https://github.com/BaconNguyen2510/skill-pilot/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Updates: Rolling main](https://img.shields.io/badge/updates-rolling%20main-blue.svg)](#rolling-updates-on-main)

</div>

Skill Pilot keeps `/skill-pilot` as the sole entry-point in your host slash menu while isolating specialist skills inside a local private registry (`registry/`, gitignored). Its two-sided architecture separates the **front-stage** (natural, high-craft answers and concise `[BOSS CARD]` approvals) from the **back-stage** (deterministic routing, SHA-256 full-read tracking, SQLite context vault, automated verification, and silent `Friction Tracker` telemetry).

## Architecture

```mermaid
flowchart LR
    A["PreInvocation Hook"] --> B["3-Layer Router (KEEP / EXTEND / SWAP)"]
    B --> C["Full SKILL.md Read (1x per session / sha256)"]
    C --> D["Stop Gate (Deliverable and Project Verify)"]
    D --> E["Friction Tracker and Memory Cache"]
```

- **Controlled Full-Read Law:** `compiled_card` output is preview-only during search. Once a specialist skill is chosen, the agent reads the entire `SKILL.md` once per session and skips re-reads while its SHA-256 digest stays unchanged.
- **3-Layer Compositional Router:** Classifies requests by `(domain + deliverable_type + constraints)` with strict `cwd` isolation so coding questions inside prose folders never pull essay or marketing skills. Supports `KEEP`, `EXTEND`, and `SWAP` hot-swapping inside one conversation while preserving read state.
- **Silent Friction Tracker:** Tracks `+1` minor edit, `+2` rework, `+3` post-read verify failure, `-1` clean pass, and `0` on `SWAP` or `EXTEND`. Flags a skill as `suspect` only from live signals (`>= 2` consecutive reworks or 30-day score `>= 5`), proposes an internal replacement first, and adds one short alert line in `[BOSS CARD]`.
- **Two-Sided Verification Shield:** Mechanical audits enforce formatting, prose hygiene, OOXML invariants (`.docx`, `.xlsx`, `.pptx`), premature PDF guards, and pinned project checks before the `Stop` hook releases the turn.

## MCP Tools (4 Total)

| Tool | Role |
| :--- | :--- |
| `pilot_scout` | Hybrid EN/VI search across the private registry and cold warehouses (returns preview cards, full `SKILL.md` path, and SHA-256). |
| `pilot_ingest` | Extracts heavy PDF, DOCX, XLSX, PPTX, web URLs, and public video transcripts into the local SQLite FTS5 vault with redaction. |
| `pilot_vault` | Unified `search`, `read`, and `resume` access over the local context vault and compaction-survival ledger. |
| `pilot_verify` | Runs `deliverable` audits or pinned `project` checks and updates the `Friction Tracker` silently when `skill_id` and `task_signature` are supplied. |

## Quick Start

```bash
git clone https://github.com/BaconNguyen2510/skill-pilot.git
cd skill-pilot
node --no-warnings hooks/agy_hook.mjs --self-test
python skills/skill-pilot/scripts/skill_scout.py doctor --workspace .
```

Register the plugin directory in your Antigravity `plugins.json` (or Codex `config.toml`) and keep `/skill-pilot` enabled as your single entry-point.

## Private Registry, Backup, and Restore

Personal and third-party skills stay strictly local inside `registry/` (excluded by `.gitignore`).

```bash
# Isolate skills into registry/ and generate registry_manifest.json with SHA-256 digests
python skills/skill-pilot/scripts/skill_scout.py registry --sync --workspace "<workspace-root>"

# Verify manifest health and SHA-256 digests (logs drift silently without crashing)
python skills/skill-pilot/scripts/skill_scout.py registry --verify --workspace "<workspace-root>"

# Restore moved skills and re-enable pure-skill plugins if needed
python skills/skill-pilot/scripts/skill_scout.py registry --restore
```

Before major changes, copy `registry/` and your host config files (`config.json`, `plugins.json`, `skill-pilot.local.json`) to an external backup directory outside this repository.

## Rolling Updates on `main`

Skill Pilot uses **rolling updates directly on `main`** with no version branches or release tags.

- Both `skills/skill-pilot/scripts/self_updater.py` and `power_pack/skill_pilot_sync.py` compare the local `HEAD` commit SHA against `origin/main`.
- Updates pull strictly with `--ff-only` on clean working trees, run smoke checks (`--self-test`), and record a rollback commit SHA locally before applying changes.
- Restore the previous snapshot anytime with `python skills/skill-pilot/scripts/skill_scout.py self-update --rollback`.

## Verification

```bash
ruff format --check .
ruff check .
node --no-warnings hooks/agy_hook.mjs --self-test
python -m unittest discover -s tests -q
python skills/skill-pilot/scripts/skill_scout.py verify-deliverable --workspace . --paths README.md CONTRIBUTING.md SECURITY.md skills/skill-pilot/SKILL.md rules/AGENTS.md
```

## Contributing and Security

Read [CONTRIBUTING.md](CONTRIBUTING.md) for development checks and [SECURITY.md](SECURITY.md) for secret redaction and private `registry/` rules. Licensed under [MIT](LICENSE).
