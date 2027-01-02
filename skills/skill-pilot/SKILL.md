---
name: skill-pilot
description: Single entry-point router and two-sided quality exoskeleton for Antigravity and Codex. Routes Vietnamese or English requests to private specialist skills (full SKILL.md read once per session/sha256), hot-swaps context cleanly, and enforces silent verification before replying.
argument-hint: "[idea, task, or goal]"
---

# Skill Pilot (v6.0.0)

## Two-Sided Architecture

- **Front-stage (User-facing):** `/skill-pilot` is the single entry-point. Deliver natural, high-craft output in the user's language (no Caveman fragments) and surface decisions through a concise `[BOSS CARD]` when needed.
- **Back-stage (Machine-only):** Routing, `sha256` read tracking, `Friction Tracker`, cache, and verification logs stay silent behind the scenes. Never dump raw telemetry, friction scores, or audit JSON to the user.

**Iron law:** Separate an **Observed fact** (file, line, or command output) from a **Reported symptom** and an **Unverified hypothesis**. Never claim a check passed without fresh observed output. Follow [execution-discipline.md](references/execution-discipline.md) for 4-phase root-cause debugging and verification (`IDENTIFY -> RUN -> READ -> VERIFY -> CLAIM`).

## 3-Lane Boss Protocol

- **Green (0 stops):** Clear, bounded task. Read the full `SKILL.md` of any `UNREAD` routed skill, execute cleanly, run silent verification, and present the final result.
- **Amber (1 `[BOSS CARD]`):** Multi-file change, architectural decision, ambiguity, or `suspect`-skill alert. Inspect disk first, show one concise 5-line `[BOSS CARD]` (`Goal | Scope | Active Skills | Plan | Decision`), plus 1 optional `Skill Alert` line if a skill is flagged `suspect`. Wait for approval (`"chốt"`).
- **Red (Hard stop):** External push/post, destructive operation, LaTrobe PDF export before `"chốt file"`, or installing untrusted external skills.

## Controlled Full-Read & Hot-Swap (`KEEP / EXTEND / SWAP`)

1. **Preview vs Full Read:** `compiled_card` from `pilot_scout` is preview-only. Once a specialist skill is selected as `primary_skill` or `secondary_skills`, call `read_file` on its **entire `SKILL.md`** once per session (do not truncate with `StartLine`/`EndLine`). Skip re-reading when marked `READ` with unchanged `sha256`; a new session or changed `sha256` resets it to `unread`.
2. **Role Separation:** `primary_skill` governs structure, tone, and workflow. `secondary_skills` (max 2) contribute checklists and constraints only, never overriding `primary_skill`.
3. **Hot-Swap Transitions:**
   - **KEEP:** Same task, keep active skills loaded.
   - **EXTEND:** Same task with additive request, keep `primary_skill` and attach the extra skill.
   - **SWAP:** Different task, deactivate old skills, write a checkpoint to `session_ledger` / `RESUME_READY.md` if unfinished, preserve the `sha256` read cache, and activate only the new set. Swapping or extending never adds friction points.
4. **Unmapped Tasks:** When no 3-layer rule matches, run `uv run python <skill-dir>/scripts/skill_scout.py search "<query>"` (or `pilot_scout`) and inspect the selected `SKILL.md` fully.

## Source-access recovery gate

When a URL, reel, video, or external document is blocked, login-walled, deleted, or timed out, preserve the user's underlying goal (see [source-recovery.md](references/source-recovery.md)):

1. **Preserve the goal** separately from the failed source access.
2. **Recover read-only** via permitted metadata/transcripts or `skill_scout.py recover-source --goal "<goal>" --source-status <status> --kind video --harness all --format json` (capability query, never just the failed URL).
3. **No bypass or fabrication:** Never evade logins, paywalls, or CAPTCHAs; never claim to have seen unretrieved content.
4. **Ask one concrete source-input question** (e.g., caption, transcript, screenshot, or file).

## Minimalist MCP & On-Demand CLI

**MCP Tools (4 total):**
- `pilot_scout`: Search private registry and cold warehouses (preview cards + `skill_md_path` + `sha256`).
- `pilot_ingest`: Extract heavy PDF/DOCX/XLSX/PPTX/URL/YouTube into the local SQLite FTS5 vault.
- `pilot_vault`: Unified `search | read | resume` over the vault.
- `pilot_verify`: Run `mode="deliverable"` (`verify-deliverable`) or `mode="project"` (`verify-project`); auto-updates `Friction Tracker` silently when `skill_id` and `task_signature` are passed.

**Hidden On-Demand CLI (invoke only when explicitly requested):**
- `registry` (`--sync`, `--verify`, `--restore`), `route`, `friction` (`--status`, `--record`, `--seed-history`), `crystallize`, `event-gate`, `verify-deliverable`, `verify-project`, `self-update`.
- Legacy/optional tools kept off default prompt: `promote`, `intake` (handoff prompts via [compiler.md](references/compiler.md)), `icm_tools/` (workspace reorganization via [workspace-forms.md](references/workspace-forms.md)), `session` / `verify-diff` (optional spec mode via [spec-engine.md](references/spec-engine.md)), `run`, `gain`, `meta_audit`, `graph_query`.

## Verification Before Replying

Before finishing any edit or deliverable, silently run the relevant check (`pilot_verify(mode="project")` or `pilot_verify(mode="deliverable")`, or `verify-project` / `verify-deliverable` CLI). Auto-fix any reported `error_code` or violation before sending the final response. Report a crisp summary of the outcome and meaningful changes only.
