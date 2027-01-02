# Handoff compiler

First read the applicable project rules and named source files. Run the scout's `intake` for a known project root, then inspect its rule and test pointers. If inspection fails, report what is missing; do not invent a root cause, file, command, or output.

Output one copyable prompt in the user's language. Front-load outcome, target state, exact scope, prohibited actions, and actual stop/approval conditions; then add evidence pointers, constraints, actions, and done criteria. Label reported symptoms separately from observed facts and hypotheses. For reasoning models use a concise Outcome / Scope / Done schema with a clear depth requirement. For a weak or fast model use a flat ordered checklist: inspect listed files, perform each bounded action, run the verified command, and report observed output or an explicit inability to verify. Do not request hidden chain of thought.

Micro-example (illustrative, never substitute for project evidence):

```text
Outcome: fix the reported login failure in src/login.py. Scope: that file and its tests.
Reported symptom: login fails. Cause: unknown; reproduce before deciding.
Inspect: src/login.py and the applicable project rules. Verify: use the documented login test command; report actual output, or say it could not run.
```

Preserve source pointers and user restrictions when compressing context. Do not output both an execution contract and a second copy of the prompt. If a requested target tool cannot inspect files, tell the recipient what verified input to provide and mark unverified items explicitly.

## Adaptive framing for lazy prompts

When the user asks for an outcome in plain language without specifying structure:

1. **Auto-pick the deliverable form** (when multi-step or non-code): `Pipeline`, `Record library`, `Knowledge bundle`, `Context map`, or `System map` (see [workspace-forms.md](workspace-forms.md)). Do not over-structure simple one-off tasks.
2. **Assign one execution posture**: `investigate-first`, `surgical-patch`, `lean-build`, `safe-refactor`, `migration`, or `verify-and-stop`.
3. **Separate inputs cleanly**: list `Reference (Factory)` (rules, voice, templates), `Working (Product)` (this run's target files/inputs), and `Do NOT load` (unrelated modules, old runs, inactive-wave skills).
4. **Keep output tight, payload verbatim**: lead with outcome and action, drop filler, never alter code blocks, commands, paths, URLs, numbers, or negations. Keep full sentences for safety warnings, irreversible actions, and option questions.

## Positive Plan & Handoff Recipe

For multi-step plans or delegated handoffs, include these concrete sections (see [execution-discipline.md](execution-discipline.md)):

- **`Global Constraints`**: exact version floors, dependency limits, naming rules, and platform constraints copied verbatim.
- **`Review Focus`**: top 5 edge cases or failure modes implied by the goal that could break real usage, each pinned to a check or test.
- **Per-step positive checklist**: exact file path(s), concrete interface/action, runnable verification command, and expected output.
- **Self-Review placeholder scan**: check the finished prompt/plan for `TBD`, `TODO`, `implement later`, `appropriate error handling`, `handle edge cases`, `Similar to Task N`, or `Write tests for the above`, and replace each with concrete detail before emitting.
