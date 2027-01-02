# Workspace Forms, Execution Postures, and Output Discipline

Use this reference only when a request benefits from choosing a deliverable form, restructuring a messy folder/repo, assigning a step execution posture, or compressing routine output. Adapted from `RinDig/icm-architect` (MIT, arXiv:2603.16021) and `JuliusBrussee/caveman` (Apache-2.0).

## 1. Don't Over-Structure Ladder

Always pick the lowest rung that solves the user's goal cleanly:

1. **Single reply / outline** (one short source, one small artifact). Stop here; do not create folders.
2. **Saved prompt or skill** (repeatable task without multi-stage artifacts).
3. **Structured workspace (5 Forms below)** (repeating production line, accumulating records, multi-source knowledge, team workflow audit, or editable repo/vault map).

## 2. Deliverable Forms (Auto-Pick for Lazy Prompts)

When a user gives a short, high-level request ("làm sếp"), pick the matching form instead of making them design the structure:

| Form | Trigger cue | Primitives | Key quality gate |
| :--- | :--- | :--- | :--- |
| **Pipeline** | Repeating deliverable (weekly video, report, content series) | Numbered sequence (`01_`, `02_`, ...) + `_shared/` factory | **U-curve editing:** make the first stage (direction) and last stage (final polish) easiest to inspect and edit. Stop at stage checks. |
| **Record library** | Accumulating uniform items (clients, courses, deals, sessions) | Shelf of same-shaped folders/files copied from `_templates/` + generated `_index.md` | Every record carries one `status:` line in frontmatter; rebuild `_index.md` via `icm_tools/index.py`, never hand-edit. |
| **Knowledge bundle (from sources)** | Turning transcripts, PDFs, notes, or interviews into lectures, scripts, or reports | `sources/raw/` (verbatim, read-only), `concepts/`, `claims/`, `plans/` | Separate verbatim quotes (**In their words**) from AI synthesis (**Note**) and missing info (**Open**). Run `icm_tools/quotes.py` to catch misquotes, dropped negations, and `keep-out.txt` leaks. |
| **Context map** | Auditing a team/org to find automation opportunities | Node cards (`team`, `job`, `process`, `data-asset`) with `consumes:` / `produces:` | Score each process: `value (1-5)`, `pain (1-5)`, `ai-level (L0-L3)`. High value + high pain surfaces pilot priorities. |
| **System map** | Mapping an unfamiliar repo/vault before editing | `objects/` (nouns), `processes/` (verbs), `effects/` (change-impact index) | Mark each area `live` / `leftover` / `ghost`. Every card states **Hits** and **Does not hit** (first-order impact). |

**Optional stdlib scaffold tools** (located in `<skill-dir>/scripts/icm_tools/`):
- `index.py`: rebuild `_index.md` from frontmatter/first headings/status.
- `links.py`: validate relative Markdown links, `@AGENTS.md` pointers, `consumes:/produces:`, and backticked `Inputs` paths (`--graph` exports JSONL).
- `quotes.py`: verify verbatim quotes against `sources/raw/`, flag dropped negations, and enforce `_meta/keep-out.txt`.
- Templates: `templates/questionnaire.md` (configure stable factory rules/voice once per user) and `templates/keep-out.txt` (confidential phrases guard).

## 3. ICM Context Rules (Factory vs. Product)

- Separate **Reference (Factory)** (stable rules, voice, templates, schemas) from **Working (Product)** (this run's drafts/outputs).
- Name **`Do NOT load`** explicitly so agents ignore other stages' references, prior runs, and inactive-wave skills.
- Keep one step's active context under about **8,000 tokens**. If it grows larger, split the wave or narrow `files` globs instead of dumping everything in.
- Keep one home per fact; link instead of duplicating (`CLAUDE.md` holds `@AGENTS.md`, `GEMINI.md` holds `@./AGENTS.md`).

## 4. Restructure Mode Checklist (Existing Messy Folder/Repo)

1. **Inventory first** (never move/delete in pass 1).
2. **Classify every item**: `Catalog` / `Contract` / `Factory` / `Product` / `Dead` (`_archive/` candidate, never hard-delete).
3. **Find referrers** inside and **outside** the tree (ask the user about external configs, scripts, scheduled jobs).
4. **Windows/macOS case-fold check:** before renaming or moving, check whether destination collides case-insensitively (e.g., `CONTEXT.md` vs `context.md`).
5. **Propose migration map** and get approval before moving. Copy, verify parity/hashes, then remove originals.
6. **Cold walk test:** root routes in <=2 hops, status readable from disk, zero duplicate facts, `links.py` passes.

## 5. Six Execution Postures (Auto-Assign per Step)

Attach the matching posture to each `plan_step` or handoff prompt:

| Posture | When to use | Core rule |
| :--- | :--- | :--- |
| `investigate-first` | Unknown root cause, intermittent bug, regression | Gather evidence and rank hypotheses before editing. Do not patch until one mechanism explains evidence. |
| `surgical-patch` | Bug fix or small behavior change | Change only the narrowest responsible layer; add focused regression proof only. |
| `lean-build` | New feature with overbuilding risk | Deliver the narrowest end-to-end slice reusing existing seams; omit speculative config/modes. |
| `safe-refactor` | Extraction, consolidation, cleanup | Preserve behavior; bracket structural edits with passing verification. |
| `migration` | Schema, API, config, dependency transition | Compatibility-safe, reversible steps with rollback proof. |
| `verify-and-stop` | Audit, validation, completion check | Prove acceptance conditions with smallest sufficient checks; edit nothing unless asked; stop immediately when proven. |

Compact micro-contracts:
- **Cold exploration (`explore`):** read-only, return `path:line` citations only (keep bulk reads out of main context).
- **Diff review (`review`):** one line per finding (`<path>:<line> <issue>. <fix>.`).
- **Commit (`commit`):** Conventional Commit line focused on intent only.

## 6. Output Brevity Discipline (Caveman Rules)

Apply to **Fast track**, routine tool status, and concise summaries:
- **Answer first:** `[thing] [action] [reason]. [next step].`
- **No ceremony:** skip greetings, "Let me...", recaps, closers, and chatter between routine tool calls.
- **Meaning never dropped:** never drop `not`, `never`, `no`, `only`, `except` (or Vietnamese equivalents: `không`, `chưa`, `chỉ`, `trừ`). Keep numbers and units exact.
- **Payload verbatim:** never alter code blocks, commands, paths, API names, URLs, or error text.
- **Compress style, not language:** match the user's language naturally.

**Break the rules (use full plain sentences) for:**
1. Interview Gate questions and `approve-selection` / option prompts.
2. Security warnings and irreversible actions.
3. Step sequences where fragments could scramble order.
4. Confused users repeating a question.
5. Persisted artifacts (code comments, commits, docs, PRs, specs).
