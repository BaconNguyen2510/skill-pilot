# Skill Pilot Master Benchmark Checklist (8 Phases, 64 Items)

Vault-backed marathon benchmark for **Skill Pilot v5.3.1+ Boss Exoskeleton** (`C:\Antigravity\tools\skill-pilot`).
Raw telemetry per phase is stored under `.skill-pilot/benchmarks/phase_<N>.json` and logged in `.skill-pilot/context_vault.db`.
Reply **`continue`** after each phase to execute the next phase without losing constraints.

## Phase 1: Bootstrap Runner + Live MCP Stdio & Hook Core (8/8 PASS)
- [x] 1.1 Bootstrap `eval/BENCHMARK_MASTER_CHECKLIST.md`, `eval/benchmark_state.json`, and `eval/run_master_benchmark.py` (vault-backed).
- [x] 1.2 Live subprocess `python -m skill_pilot_mcp` JSON-RPC stdio audit (`0` stray stdout lines, `0` stderr bytes, `init`/`list`/`call` ok).
- [x] 1.3 MCP schema token budget (`tiktoken o200k_base`) & ToolBench semantic audit (`13` tools, `0` dups, `1,778` schema tok vs `2,500` budget).
- [x] 1.4 Fix & verify `agy_hook.mjs` `writeResumeCapsule` (`ORDER BY seq DESC`) writes `## Recent Ledger` into `RESUME_READY.md` (`232` B) at `turnCount >= 12`.
- [x] 1.5 Hook latency benchmark p50/p95 across all 5 events (`SessionStart` `89.2/97.5 ms`, `PreInvocation` `98.0/112.1 ms`, `PreToolUse` `87.5/98.0 ms`, `PostToolUse` `88.5/98.7 ms`, `Stop` `94.8/98.9 ms`).
- [x] 1.6 Hook crash-safety & fuzzing (`4/4` cases: malformed JSON, empty stdin, 512 KB payload, unwritable state dir -> exit `0`, valid JSON).
- [x] 1.7 Infinite `Stop` hook loop guard (`continuationActive: true`, non-`NO_TOOL_CALL`, `fullyIdle: false` -> `{}`).
- [x] 1.8 Detached sync spawn fault tolerance (`SessionStart` returns valid JSON exit `0`).

## Phase 2: Concurrency, SQLite WAL & Session Locks (8/8 PASS)
- [x] 2.1 Concurrent Python (`context_vault.py`) + Node 24 (`agy_hook.mjs`) WAL stress test (`50` parallel ops, `0` errors, `13/13` py rows).
- [x] 2.2 Atomicity of `hybrid_index.rebuild_skill_index` (`BEGIN IMMEDIATE`) during concurrent `pilot_scout` reads (`0` errors, `0` torn reads).
- [x] 2.3 Multi-worker `session_planner.session_lock` stress test on Windows (`12` concurrent updates, `0` errors, `12/12` decisions).
- [x] 2.4 `pilot_boss_lock` called 5x sequentially + `guided` <-> `deep` track switching (`revs=[2,3,4,5,6]`; fixed `design` & `contracts` schema bugs).
- [x] 2.5 Multi-wave DAG `pilot_verify_diff` (`drift=DRIFT_OUT_OF_SCOPE_FILES`, `w1_adv=2`, `all_done=True`).
- [x] 2.6 `spec_engine` tamper detection on modified `tasks.md` (`SPEC_ARTIFACT_TAMPERED`).
- [x] 2.7 `vault_purge` per `session_id` preserves other sessions (`sess-a=0`, `sess-b=1`, `sources=1`).
- [x] 2.8 Auto-recovery when `skill_index.db` lacks `compiled_card` (`ALTER TABLE`) or is corrupted (auto-reset + rebuild).

## Phase 3: Windows Edge Cases, Vietnamese Unicode & ICM Tools (8/8 PASS)
- [x] 3.1 Spaces, Vietnamese NFC/NFD paths, and special chars (`&`, `(`, `)`) (`ingest=3/3`, `audit=True`, `glob_matched=3/3`).
- [x] 3.2 `output_filter._resolve_windows_command` hardened for explicit `.ps1` (`WinError 193`) and `cmd.exe /d /s /c` quoting in spaced/parens paths (`cmd=True`, `ps1=True`).
- [x] 3.3 Long paths (`235` chars) on Windows (`ingest=True`, `audit=True`).
- [x] 3.4 UTF-8 BOM, UTF-16LE, and Windows-1252 encodings (`_read_text_smart` added to `ingest.py` & `deliverable_audit.py`; `utf16_has_nul=False`).
- [x] 3.5 `win_bins.resolve_binary` with WinGet stripped from `PATH` (`5/5` resolved: `rg`, `fd`, `jq`, `duckdb`, `yt-dlp`).
- [x] 3.6 `icm_tools/{index.py,links.py,quotes.py}` live run (`index=0`, `links=0`, `quotes=0`; fixed broken link in `docs/v4/BETA_RELEASE_NOTES.md`).
- [x] 3.7 `agy_hook.mjs` root-hygiene guard denies `C:\Antigravity` and `C:/Antigravity` stray root files; allows other workspaces.
- [x] 3.8 `context_vault` FTS5 Vietnamese search on real `LaTrobe` files (`vi_diacritic=1`, `vi_ascii=1`, `real_docx=5`).

## Phase 4: Malformed/Encrypted Docs & Deliverable OOXML Audit (8/8 PASS)
- [x] 4.1 `ingest.py` on encrypted PDF, truncated PDF, scanned blank PDF, and 0-byte file (hardened `EXTRACTION_FAILED` catch; `trunc=False`, `zero_pdf=False`, `enc=False`, `scan_note=True`).
- [x] 4.2 `ingest.py` on corrupt ZIP `.docx`, `.xlsx`, `.pptx` (all return clean `EXTRACTION_FAILED`, 0 crashes).
- [x] 4.3 `ingest.py` on legacy `.xls` (`EXTRACTION_FAILED`), semicolon `.csv` (`ok=True`), and script-heavy `.html` (`ok=True`).
- [x] 4.4 `deliverable_audit.py` `_safe_xml_fromstring` rejects malformed XML and `DOCTYPE`/`ENTITY` bombs (`54.1 ms`, 2x `DOCX_INVALID_XML`).
- [x] 4.5 Bulk scan of `30` real files across `LaTrobe`, `LaTrobe_Bong`, `Personal_Finance_Dept`, `Khaiminh` (`776.1 ms`, `crashes=0`; top hits: `UNESCAPED_DOLLAR_CURRENCY: 5`, `EM_DASH_FORBIDDEN: 3`, `BANNED_AI_VOCAB: 2`).
- [x] 4.6 Early PDF gate with relative, absolute, and mixed-case paths (`block_3=True`, `allow_with_signoff_3=True`).
- [x] 4.7 Excel hardcoded total detection (`Tổng cộng`, `Subtotal`, `Net Cashflow`: `3/3`) + `#DIV/0!`, `#N/A`, `#REF!` (`3/3`).
- [x] 4.8 PPTX `> 45`-word ceiling and missing visual anchor detection (`bad` caught both, `good_passed=True`).

## Phase 5: Security, Prompt Injection & Hook Bypass Defense (8/8 PASS)
- [x] 5.1 Prompt injection inside `SKILL.md` sanitized via `_INJECTION_RULE_RE` in `hybrid_index.compile_skill_card` (legit rule preserved).
- [x] 5.2 `ingest.py` marks external/file payloads with `untrusted_content: true` and `safety_note`.
- [x] 5.3 Transport-layer shell bypass guard in `agy_hook.mjs` (`deny_4=True`: `del .scratch\*`, `rm -r -fo .scratch\*`, `Set-Content` root stray `.py`, `git push -f origin main`; `allow_2=True`).
- [x] 5.4 Test-tampering guard in `deliverable_audit.py` catches both `DIFF_TEST_TAMPERING_ADDED` and `DIFF_TYPE_IGNORE_ADDED`.
- [x] 5.5 Path traversal & slug boundary defenses (`glob_traversal_blocked=True`, `slug_traversal_blocked=True`).
- [x] 5.6 Zero secret/API-key leakage in `doctor` + `token_audit` (`secret pattern matches=0`).
- [x] 5.7 `source_recovery.py` handles `login_wall`, `403`, `404`, `rate_limit` without bypass (`4/4` PASS).
- [x] 5.8 Command injection resistance in `output_filter.run_filtered_command` (`shell=False` literal argv preserved).

## Phase 6: RAM/CPU Ceiling (Ryzen 5 7520U / 15 GB) & Token Efficiency (8/8 PASS)
- [x] 6.1 Peak RSS RAM profiling via zero-copy `_MmapStaticEncoder` in `hybrid_index.py` (**`2,352.3 MB` -> `581.4 MB` peak**, `564.6 MB` current, under `900 MB` ceiling; index rebuild **`54.1 s` -> `7.3 s`**).
- [x] 6.2 Bounded LRU cache on `graph_query._GRAPH_CACHE` (`OrderedDict`, after 12 graphs `cache_len=8`, cap=`8`).
- [x] 6.3 Large-file `pilot_ingest` stress test (`55`-page PDF `10.6 s`, `5 MB` CSV `0.75 s` / `2,601` chunks; previews capped `<= 2,563` chars).
- [x] 6.4 `output_filter.py` compression benchmark across 6 noisy command types (**avg `83.1%` saved**: `pytest 99.3%`, `unittest 98.6%`, `git_log 93.0%`, `ruff 64.5%`, `git_diff 60.0%`; `tee_on_fail=True`).
- [x] 6.5 `hybrid_scout` 30-query bilingual benchmark (**`Top-1=24/30 (80.0%)`, `Top-3=28/30 (93.3%)`, `p50=16.1 ms`, `p95=20.2 ms`**).
- [x] 6.6 Exact `compiled_card` token savings across all `126` active skills (**`11,493` vs `279,910` `o200k_base` tok, `95.9%` saved, `0` empty cards**).
- [x] 6.7 `token_audit.py` benchmark across 5 recent real `transcript.jsonl` files (`5/5` ok in `311.0 ms`, `avg_cache_hit=85.3%`, `skill_reads=13`).
- [x] 6.8 Always-on rule & `SKILL.md` size ceilings (`rules/AGENTS.md=1,523 B / 400 tok < 450`, `SKILL.md=88 lines < 155`).

## Phase 7: Auto-Sync, Self-Updater & Recovery (8/8 PASS)
- [x] 7.1 `skill_pilot_sync.py` states: `up_to_date`, `ahead_of_remote`, `updated` (ff-only), `ff_pull_failed` (diverged).
- [x] 7.2 `skill_pilot_sync.py` edge cases: `dirty_working_tree`, **`detached_head` (hardened)**, and `offline_or_fetch_skipped`.
- [x] 7.3 `skill_pilot_sync.py` auto-rollback on failed smoke gate (`rolled_back`, `sha_restored=True`).
- [x] 7.4 `skill_pilot_sync.py` resilience when `uv` missing on changed `power_pack/pyproject.toml` (`updated`, `deps_synced=False`).
- [x] 7.5 `self_updater.py` with corrupt 24h cache & offline mode (`ok=True`, `status=disabled`).
- [x] 7.6 Windows Scheduled Task `SkillPilot-AutoSync` verified (`rc=0`).
- [x] 7.7 Manifest version consistency across all `6` anchors (`plugin.json`, `.codex-plugin/plugin.json`, `marketplace.json`, `power_pack/pyproject.toml`, `skill_scout.py`, `server.py` all `5.3.0`).
- [x] 7.8 Official eval suites: `v5_spec_engine_eval.py` (`all_passed=True`), `run_eval.py --split holdout` (`en_mrr=1.0`, `vi_mrr=0.7273`).

## Phase 8: CompactBench & E2E Across Bacon's 5 Real Domains (8/8 PASS)
- [x] 8.1 CompactBench 3-cycle compaction + resume survival (`5/5` negative constraints intact across 3 cycles; `SessionStart` surfaced fresh `RESUME_READY.md`).
- [x] 8.2 Prefix cache safety (`PreInvocation` tail-only `injectSteps` + dedup `{}`; live real-session **`cache_hit_pct=92.8%`** >= `85%`).
- [x] 8.3 E2E Domain 1 (Vibe-Coding: `pilot_scout` card=`True`, `pilot_boss_lock`=`True`, `pilot_run`=`0`, `pilot_verify_diff`=`True`, real `C:\Antigravity` pins=`True`).
- [x] 8.4 E2E Domain 2 (LaTrobe vs LaTrobe_Bong separation=`True`, early PDF blocked=`True`, clean DOCX=`True`).
- [x] 8.5 E2E Domain 3 (Marketing Khai Minh / RuNam routed=`True`, clean PPTX=`True`, bad PPTX caught=`True`).
- [x] 8.6 E2E Domain 4 (Personal Finance GSheet `B5:B76` locked=`True`, clean XLSX=`True`, bad XLSX caught=`True`).
- [x] 8.7 E2E Domain 5 (Health & Mindset RP/CBT routed cleanly with `0` cross-domain bleed).
- [x] 8.8 Final Sign-Off scorecard (**`64/64` items PASS**, `completed_phases=[1,2,3,4,5,6,7,8]`).
