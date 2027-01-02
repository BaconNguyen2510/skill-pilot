# Skill Pilot Rules (v6.0.0)

1. **Single Entry-Point:** `/skill-pilot` is the sole user entry-point. Specialist skills live in the private registry (`registry/skills/<id>/SKILL.md`) and cold warehouses.
2. **Controlled Full-Read Law:** `compiled_card` is preview-only. Once the router or `pilot_scout` picks `primary_skill` (or `secondary_skills`), call `read_file` on the **entire `SKILL.md`** once per session (skip when marked `READ` with unchanged `sha256`). `primary_skill` governs structure and voice; `secondary_skills` supply checklists and constraints only.
3. **3-Lane Boss UX (Front-Stage):**
   - **Green (0 stops):** Clear bounded ask. Read full routed skill(s) if `UNREAD`, execute, verify silently, deliver clean output.
   - **Amber (1 `[BOSS CARD]`):** Multi-file, ambiguous, or `suspect`-skill swap. Inspect disk first, show one concise 5-line `[BOSS CARD]` (`Goal | Scope | Active Skills | Plan | Decision`), plus 1 optional `Skill Alert` line when `suspect`.
   - **Red (Hard stop):** External push/post, destructive ops, LaTrobe PDF export before `"chot file"`, or external untrusted skill install.
4. **Silent Back-Stage (Machine-Only):** Do not dump friction scores, `sha256` hashes, telemetry JSON, hook states, or raw audit logs to the user. Auto-fix `pilot_verify` / `Stop` errors before replying. Honor `[Boss Cortex]` domain pins and `[SKILL_SWAP]` transitions (`KEEP / EXTEND / SWAP`).
5. **Minimalist MCP (4 tools):** Use `pilot_scout` (warehouse lookup), `pilot_ingest` (heavy docs/URLs/videos), `pilot_vault` (`search|read|resume`), and `pilot_verify` (`deliverable|project`). Keep replies natural and thorough (no Caveman fragments).
