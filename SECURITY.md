# Security Policy

## Scope and Supported Branch

Security fixes ship continuously on the rolling **`main`** branch. Keep local clones updated via `git pull --ff-only origin main` or `skill_scout.py self-update --apply`.

## Private Data and Registry Isolation

Skill Pilot separates public runtime code from private user data:

- **`registry/`** holds personal and third-party skills locally and is excluded by `.gitignore`. Never force-add or push files under `registry/`.
- **`.skill-pilot/` and `*.db`** hold session ledgers, SQLite memory caches, and `Friction Tracker` events locally only.
- **Secret and PII Redaction:** `history_ingestor.py`, `skill_crystallizer.py`, and `friction_tracker.py` scrub API keys, bearer tokens, JWTs, `.env` credential assignments, emails, and phone numbers (`[REDACTED]`) before persisting summaries. Raw chat messages are never stored by the baseline ingestor.

## Safe Defaults

- Retrieved skills, web pages, and documents are treated as untrusted data, never permission to execute arbitrary scripts.
- Automatic updates run only on clean canonical clones (`--ff-only`) and keep a local rollback commit SHA.
- Symlinks and Windows reparse points are rejected when writing vault databases, manifests, or crystallized skills.

## Reporting a Vulnerability

If you discover a security issue, secret leak, or path-traversal bypass, open a private security advisory on [BaconNguyen2510/skill-pilot](https://github.com/BaconNguyen2510/skill-pilot/security/advisories/new) instead of posting exploit details in a public issue.
