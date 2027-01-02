# Execution Discipline, Verification, and Debugging

Use this reference when planning multi-step work, executing approved waves, verifying completion, or diagnosing failures. Adapted from `obra/superpowers` (MIT License).

## 1. Look Before You Ask + Lazy-Boss Default Proposal

- **Inspect first:** Read relevant files, rules, tests, and git history before writing your first question. Never ask what the repository or conversation already answers.
- **Offer a sensible default proposal:** When the user did not ask for a long brainstorming session and a rough request has safe defaults, pair your single Interview Gate question with a concise default proposal ("If I run this with sensible defaults, I will...") so they can approve in one reply.

## 2. Positive Plan Recipe + Review Focus

Prefer positive recipes over prose prohibitions at composition time; keep banned tokens as a review-time scan list.

Every multi-step plan should contain:
1. **`Global Constraints`:** Exact version floors, dependency limits, naming rules, platform constraints (one line each).
2. **`Review Focus`:** The top 5 input classes or failure modes implied by the spec that could bite real users (one line each, stating expected behavior, each pinned to a test).
3. **Per-step positive checklist:**
   - Exact file paths (create / modify / test).
   - Concrete interfaces, signatures, or actions.
   - Runnable verification command with expected output.
   - Expected commit or checkpoint boundary.
4. **Self-Review placeholder scan:** Before starting execution, scan the plan for tokens like `TBD`, `TODO`, `implement later`, `appropriate error handling`, `handle edge cases`, `Similar to Task N`, or `Write tests for the above`. Fill every hit concretely.

## 3. Continuous Execution, Two-Stage Review, and Bounded Fix Loop

- **Two-stage review per task:**
  1. *Spec compliance:* Confirm every referenced EARS requirement and scope boundary is satisfied.
  2. *Code/artifact quality:* Confirm minimal change, clean readability, and targeted test proof.
- **Rulings, not stalls:** Once the user approves the plan and skills, execute all active-wave tasks continuously without pausing for "Should I continue?" check-ins. Stop and ask ONLY for:
  1. Irreversible or destructive operations.
  2. Security-sensitive actions or credential changes.
  3. External side effects (git push, merge to shared branch, publish, install).
  4. A plan so broken that every path forward is a guess.
- **Ledger every decision and minor issue:** Record mid-execution rulings as `Ruling: <decision> | <why> | <cost if wrong>` and minor deferred items as `deferred_minor` using `skill_scout.py vault ledger` so nothing is silently discarded and compaction cannot erase context.
- **Bounded fix loop (max 3 to 5 rounds):**
  - Rounds 1-3: fix in the same context or resume the same implementer with verbatim open findings.
  - Rounds 4-5: switch to fresh eyes or higher capability with the full attempt history.
  - At the cap (round 5): adjudicate each remaining open finding explicitly in the ledger (`parked` with ruling, or structural ruling to unblock dependent work).

## 4. Verification Iron Law

```text
NO COMPLETION CLAIMS WITHOUT FRESH VERIFICATION EVIDENCE
```

Gate sequence before claiming done, fixed, or passing:
1. **IDENTIFY** the exact command proving the claim.
2. **RUN** it fresh and completely (never rely on memory or partial runs).
3. **READ** the full output, exit code, and failure count.
4. **VERIFY** output matches the claim; report actual failure or unavailability honestly.
5. **CLAIM** completion citing exact command output.

| Excuse | Reality |
| :--- | :--- |
| "Should pass now" | Run the command and inspect exit code. |
| "Linter passed so build works" | Linter does not replace tests or builds. |
| "I read the code, it looks right" | Reading is not runtime proof. |
| "Subagent reported success" | Verify the git diff and command output directly. |
| "Only a small change" | Run the focused covering check anyway. |

## 5. Four-Phase Systematic Debugging

```text
NO FIXES WITHOUT ROOT CAUSE INVESTIGATION FIRST
```

1. **Root cause investigation:** Read the full error/stack trace, reproduce consistently, check recent diffs, and log inputs/outputs at component boundaries.
2. **Pattern analysis:** Compare working vs failing cases and trace ownership/invariants.
3. **Single hypothesis test:** State one mechanism explaining the evidence; test it with the smallest probe before editing product code.
4. **Regression-first fix:** Add a focused test proving the failure, apply the narrowest fix, verify green, and stop.

## 6. Antigravity & Codex Tool Mapping

| Workflow action | Antigravity | Codex / CLI |
| :--- | :--- | :--- |
| Dispatch subagent | `invoke_subagent` (`self` or `research`) | Dedicated worker session / subagent |
| Track multi-step checklist | `update_steps` (never `manage_task`, which controls background processes) | Session task ledger (`vault ledger`) |
| Run noisy shell/test commands | `skill_scout.py run --workspace "<root>" -- <cmd>` | Same CLI command |
| Recall compressed/failed output | `skill_scout.py vault read --id <cmd-id>` | Same CLI command |
| Check compaction-safe resume state | `skill_scout.py vault resume --session-id <id>` | Same CLI command |
| View command-output savings | `skill_scout.py gain --workspace "<root>" --format text` | Same CLI command |

## Attribution

Adapted from `obra/superpowers` (MIT License): https://github.com/obra/superpowers
