#!/usr/bin/env node
// Zero-dependency Node 24 lifecycle hook handler for Skill Pilot v6.0.0.
// Two-sided architecture: front-stage keeps `/skill-pilot` clean and high quality;
// back-stage runs deterministic 3-layer routing, KEEP/EXTEND/SWAP hot-swap, controlled
// full SKILL.md read tracking (sha256), passive Friction Tracker, and machine Stop gate.

import crypto from "node:crypto";
import { DatabaseSync } from "node:sqlite";
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const HOME = os.homedir();
const STATE_DIR = path.join(HOME, ".skill-pilot");
const REGISTRY_DIR = "C:\\Antigravity\\tools\\skill-pilot\\registry";
const REGISTRY_MANIFEST = path.join(REGISTRY_DIR, "registry_manifest.json");
const LAST_SYNC_FILE = path.join(STATE_DIR, "last_sync.json");
const CANONICAL_SYNC_SCRIPT = "C:\\Antigravity\\tools\\skill-pilot\\power_pack\\skill_pilot_sync.py";
const POWER_PYTHON = path.join(STATE_DIR, "venv", "Scripts", "python.exe");
const SCOUT_SCRIPT = "C:\\Antigravity\\tools\\skill-pilot\\skills\\skill-pilot\\scripts\\skill_scout.py";

const STRAY_ROOT_PATTERNS = [
  /^(fix|inspect|print|check|clean|scan|audit|test|purge)_.*\.py$/i,
  /\.log$/i,
  /^test_.*\.(xlsx|docx|pdf|csv)$/i,
  /^(scratch|temp)_.*\.txt$/i,
];

const DESTRUCTIVE_CMD_PATTERNS = [
  /(?:remove-item|rm|ri|del|erase)\s+[^\n]*\.scratch[\\/]\*/i,
  /\brm\s+-rf\s+\/(\s|$)/i,
  /\bgit\s+push\s+.*--force(?!-with-lease)\b.*\b(main|master)\b/i,
  /\bgit\s+push\s+-f\b.*\b(main|master)\b/i,
  /(?:set-content|out-file|add-content|>\s*)[ "'`]*c:[\\/]antigravity[\\/](?:fix|inspect|print|check|clean|scan|audit|test|purge)_[^\\/\s"']+\.py/i,
];

const VERIFY_CMD_RE = /\b(pytest|unittest|ruff|verify-diff|pilot_verify_diff|pilot_verify|pilot_run|npm\s+test|vitest|jest|cargo\s+test|go\s+test|ty\s+check|verify-project)\b/i;
const DELIVERABLE_VERIFY_RE = /\b(verify-deliverable|deliverable_audit|pilot_verify_deliverable|pilot_verify|parity_audit)\b/i;
const DOC_OR_URL_RE = /(https?:\/\/\S+|\.(?:pdf|docx|xlsx|pptx|csv)\b)/i;
const DELIVERABLE_EXT_RE = /\.(?:md|docx|xlsx|pptx)$/i;
const EPHEMERAL_PATH_RE = /(\.scratch[\\/]|[\\/]\.sp_hook_state\.json$|RESUME_READY\.md$)/i;

const SLASH_PREFIX_RE = /^\s*(?:\/(?:skill-pilot|goal|plan|boost|teamwork|compact)\b\s*)+/i;
const META_AUDIT_RE = /\b(?:buoc goi skill|goi skill|danh gia skill|thao ca cai skill|xem lai moi tinh nang|ket qua dau ra|skill-pilot.*(?:refactor|audit|loc lai|tinh nang)|cam giac dao gan day)\b/i;
const ADDITIVE_CUE_RE = /\b(?:them|kem theo|kem|bo sung|cong them|cung voi|them phan|also add|plus|in addition)\b/i;
const REWORK_CUE_RE = /\b(?:lam lai|sai yeu cau|khong dung y|chua dung y|dap di lam lai|do it again|wrong output|redo)\b/i;
const MINOR_EDIT_CUE_RE = /\b(?:sua nhe|chinh lai cho|chinh nhe|doi chut|tweak|minor fix|small tweak)\b/i;

const DOMAIN_CAPSULES = {
  latrobe_bong: "Domain: LaTrobe_Bong (student: Bong, NOT Hoang Anh ID). Path: C:\\Antigravity\\LaTrobe_Bong. Rules: .md/.docx ONLY (NO PDF before 'chot file'), 7-gate rubric & formula-only Excel, zero em-dashes.",
  latrobe_hoang_anh: "Domain: LaTrobe (Hoang Anh Nguyen, ID 22854760). Path: C:\\Antigravity\\LaTrobe. Rules: .md/.docx ONLY (NO PDF before 'chot file'), APA 7th active HTTPS DOIs, TEEL, tcPr before w:shd, zero em-dashes.",
  personal_finance: "Domain: Personal Finance. Anchors: Personal_Finance_Dept & GSheet 1F5_11BRPPPBL62o5ZWRuBkx_3wNHUCoJHIbeZuqGPEA. Rules: NEVER shift 'GHI CHU & DU LIEU'!B5:B76, 100% live Excel formulas, 8-char ARGB 00XXXXXX.",
  marketing_client: "Domain: Marketing/Client. Anchors: projects/Khaiminh + tools/mkt-research-os (.venv free local CLI only, zero paid APIs) & Runam. Slides <=45 words + visual anchor, zero em-dashes.",
  health_mindset: "Domain: Health & Mindset. Anchors: projects/bacon-health-coach (RP hypertrophy/diet) & Personal_Therapist (CBT 00_..04_ flow, Stanford HAI/APA safety).",
  vibe_coding: "Domain: Vibe-Coding. Pins: AGENTS.md == CLAUDE.md byte-identical, study_portal/app.js keep shuffleArray & renderMathInElement, zero # type: ignore, uv/ruff/pytest verify.",
};

function foldViAscii(text) {
  return String(text || "")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .replaceAll("đ", "d")
    .replaceAll("Đ", "D")
    .toLowerCase();
}

function hasAny(hay, phrases) {
  for (const p of phrases) {
    if (p.includes(" ") || p.includes("_") || p.includes("-") || p.includes("\\") || p.includes("/") || p.includes(".")) {
      if (hay.includes(p)) return true;
    } else {
      const rx = new RegExp(`\\b${p.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b`, "i");
      if (rx.test(hay)) return true;
    }
  }
  return false;
}

function readJsonSafe(filePath) {
  try {
    if (!fs.existsSync(filePath)) return null;
    return JSON.parse(fs.readFileSync(filePath, "utf8"));
  } catch {
    return null;
  }
}

function writeJsonSafe(filePath, obj) {
  try {
    fs.mkdirSync(path.dirname(filePath), { recursive: true });
    fs.writeFileSync(filePath, JSON.stringify(obj, null, 2) + "\n", "utf8");
  } catch {
    // fail-open
  }
}

function openSqliteWal(dbPath) {
  const db = new DatabaseSync(dbPath);
  db.exec("PRAGMA journal_mode=WAL; PRAGMA busy_timeout=2000;");
  return db;
}

function logMachineEvent(cwd, code, detail) {
  const vaultDb = cwd ? path.join(cwd, ".skill-pilot", "context_vault.db") : "";
  if (!vaultDb || !fs.existsSync(vaultDb)) return;
  let db;
  try {
    db = openSqliteWal(vaultDb);
    db.exec(`
      CREATE TABLE IF NOT EXISTS machine_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at REAL NOT NULL,
        code TEXT NOT NULL,
        detail TEXT NOT NULL DEFAULT ''
      )
    `);
    db.prepare("INSERT INTO machine_events (created_at, code, detail) VALUES (?, ?, ?)").run(
      Date.now() / 1000,
      code,
      String(detail || "").slice(0, 300)
    );
  } catch {
    // fail-open
  } finally {
    try { db?.close(); } catch { /* ignore */ }
  }
}

function hookStatePath(input) {
  const artDir = input?.artifactDirectoryPath;
  if (artDir && typeof artDir === "string") {
    return path.join(artDir, "scratch", ".sp_hook_state.json");
  }
  const conv = String(input?.conversationId || "default").replace(/[^a-zA-Z0-9_-]/g, "_");
  return path.join(STATE_DIR, "hook_state", `${conv}.json`);
}

function defaultState() {
  return {
    dirtyEdits: false,
    dirtyCodeFiles: false,
    dirtyDeliverables: false,
    consecutiveErrors: 0,
    thrashWarnedForErrorCount: 0,
    turnCount: 0,
    lastRadarHash: "",
    taskSignature: "",
    activePrimary: null,
    activeSecondary: [],
    readSkills: {},
    lastDomainId: "",
    lastVerifiedAt: null,
  };
}

function loadRegistryManifest() {
  const data = readJsonSafe(REGISTRY_MANIFEST);
  return data && typeof data.skills === "object" ? data.skills : null;
}

function classifyRequest(prompt, cwd = "") {
  const cleanedRaw = String(prompt || "").replace(SLASH_PREFIX_RE, "").trim() || String(prompt || "");
  const hay = foldViAscii(cleanedRaw);
  const hayCwd = foldViAscii(String(cwd || "")).replaceAll("/", "\\");

  if (
    META_AUDIT_RE.test(hay) &&
    !hasAny(hay, ["latrobe", "fin2003", "acc1001", "bus1003", "pptx", "xlsx", "excel", "seeding", "tiktok", "rp-diet"])
  ) {
    return {
      domain: hay.includes("skill") ? "vibe_coding" : "general",
      deliverableType: "meta_or_audit",
      matchedDeliverables: [],
      extraDeliverableSkills: [],
      taskSignature: "skill_pilot:meta_or_audit",
      primarySkill: null,
      secondarySkills: [],
      unmapped: false,
      domainCapsule: "",
    };
  }

  const matchedDeliverables = [];
  if (hasAny(hay, ["assignment", "essay", "rubric", "apa 7", "apa7", "teel", "literature review", "bai luan", "bai tap lon", "de cuong", "bao cao hoc thuat"])) {
    matchedDeliverables.push("academic_prose");
  }
  if (hasAny(hay, ["xlsx", "excel", "spreadsheet", "gsheet", "google sheet", "sheets.google.com", "dong tien", "cashflow", "wacc", "dcf", "safe to spend", "bang tinh", "cong thuc excel", "spaylater", "masterplan tai chinh"])) {
    matchedDeliverables.push("spreadsheet_finance");
  }
  if (hasAny(hay, ["pptx", "powerpoint", "slide", "pitch deck", "deck", "thuyet trinh"])) {
    matchedDeliverables.push("presentation_slides");
  }
  if (hasAny(hay, ["giao dien", "ui/ux", "landing page", "css", "tailwind", "responsive", "component", "dashboard ui", "thiet ke web", "frontend"])) {
    matchedDeliverables.push("frontend_ui");
  }
  if (hasAny(hay, ["imc", "seeding", "tiktok script", "kich ban tiktok", "bai dang facebook", "threads post", "press release", "mkt-os", "google news", "chien dich marketing", "social research"])) {
    matchedDeliverables.push("marketing_content");
  }
  if (hasAny(hay, ["rp-diet", "rp-training", "lich tap", "hypertrophy", "cutting", "bulking", "macro", "calo", "burnout", "cbt", "overwhelmed", "tam ly", "stress", "meal plan", "workout routine"])) {
    matchedDeliverables.push("coaching_program");
  }
  if (hasAny(hay, ["viet prompt", "toi uu prompt", "sua prompt", "midjourney prompt", "system prompt", "prompt engineering"])) {
    matchedDeliverables.push("prompt_engineering");
  }
  if (hasAny(hay, ["bug", "refactor", "pytest", "unittest", "ruff", "api", "cli", "git", "branch", "sql", "postgres", "database", "script python", "python", "typescript", "node", "hook", "mcp", "fix loi", "sua code", "code"])) {
    matchedDeliverables.push("code_or_tech");
  }
  const deliv = matchedDeliverables.length > 0 ? matchedDeliverables[0] : "unmapped";

  let domain = "general";
  if (hasAny(hay, ["latrobe_bong", "bai cua bong", "cua bong", "acc1001", "bus1003", "fin1002", "fin1fsa"])) {
    domain = "latrobe_bong";
  } else if (hasAny(hay, ["fin2003", "mkt2001", "mkt3imk", "mkt3sem", "latrobe"])) {
    domain = "latrobe_hoang_anh";
  } else if (hasAny(hay, ["dong tien", "safe to spend", "tk con", "spaylater", "cake", "momo", "personal_finance_dept", "masterplan tai chinh"])) {
    domain = "personal_finance";
  } else if (hasAny(hay, ["khai minh", "khaiminh", "dong fest", "mkt-os", "runam"])) {
    domain = "marketing_client";
  } else if (hasAny(hay, ["bacon-health-coach", "personal_therapist", "rp-diet", "rp-training", "cbt", "burnout", "lich tap"])) {
    domain = "health_mindset";
  } else if (hasAny(hay, ["study_portal", "baconx", "skill-pilot", "ielts-tutor-hub", "agents.md", "claude.md"])) {
    domain = "vibe_coding";
  } else if (deliv !== "code_or_tech") {
    if (hayCwd.includes("latrobe_bong")) domain = "latrobe_bong";
    else if (hayCwd.includes("latrobe")) domain = "latrobe_hoang_anh";
    else if (hayCwd.includes("personal_finance_dept") || hayCwd.includes("financing")) domain = "personal_finance";
    else if (hayCwd.includes("khaiminh") || hayCwd.includes("mkt-research-os") || hayCwd.includes("runam")) domain = "marketing_client";
    else if (hayCwd.includes("bacon-health-coach") || hayCwd.includes("personal_therapist")) domain = "health_mindset";
  }

  const constraints = [];
  if (hasAny(hay, ["mermaid", "flowchart", "so do"])) constraints.push("mermaid-guardian");
  if (hasAny(hay, ["omml", "word equation", "cong thuc toan"])) constraints.push("word-equation");

  let primary = null;
  let secondary = [];
  let unmapped = false;

  if (deliv === "academic_prose" && (domain === "latrobe_bong" || domain === "latrobe_hoang_anh")) {
    primary = "latrobe-assignment-copilot";
    secondary.push("academic-writer");
    if (hasAny(hay, ["fin", "wacc", "dcf", "valuation", "accounting", "acc1001"])) secondary.push("latrobe-finance-modeler");
    else if (hasAny(hay, ["mkt", "marketing"])) secondary.push("latrobe-marketing-strategist");
    else if (hasAny(hay, ["literature review", "prisma"])) secondary.push("literature-review-synthesizer");
  } else if (deliv === "academic_prose") {
    primary = "academic-writer";
    if (hasAny(hay, ["literature review", "prisma"])) secondary.push("literature-review-synthesizer");
  } else if (deliv === "spreadsheet_finance" && (domain === "latrobe_bong" || domain === "latrobe_hoang_anh")) {
    primary = "latrobe-finance-modeler";
    secondary.push("xlsx");
  } else if (deliv === "spreadsheet_finance" && domain === "personal_finance") {
    primary = "personal-finance-coach";
    secondary.push("xlsx");
    if (hasAny(hay, ["gsheet", "google sheet", "sheets.google.com"])) secondary.push("gsheets");
  } else if (deliv === "spreadsheet_finance") {
    primary = "xlsx";
    if (hasAny(hay, ["wacc", "dcf", "valuation", "regression", "econometric"])) secondary.push("financial-data-analyst");
  } else if (deliv === "presentation_slides") {
    primary = hasAny(hay, ["pptx", "powerpoint"]) ? "ppt-master" : "slide-maestro";
  } else if (deliv === "frontend_ui") {
    primary = "impeccable";
    secondary.push("frontend-ui-engineering");
  } else if (deliv === "marketing_content") {
    if (hasAny(hay, ["google news", "social research", "mkt-os", "insight", "research"])) {
      primary = "social-research-orchestrator";
      secondary.push("social-insight-analyst");
    } else {
      primary = "content-strategist-vn";
      if (hasAny(hay, ["seeding", "binh luan", "comment"])) secondary.push("comment-seeding");
    }
  } else if (deliv === "coaching_program") {
    if (hasAny(hay, ["cbt", "burnout", "overwhelmed", "tam ly", "stress"])) primary = "mindset-counselor";
    else if (hasAny(hay, ["rp-diet", "macro", "calo", "cutting", "bulking", "meal plan"])) primary = "rp-diet";
    else if (hasAny(hay, ["rp-training", "hypertrophy", "lich tap"])) primary = "rp-training";
    else primary = "program-creation";
  } else if (deliv === "prompt_engineering") {
    primary = "prompt-master";
  } else if (deliv === "code_or_tech") {
    primary = hasAny(hay, ["bug", "loi", "fix", "error", "fail", "debug"]) ? "debugging-and-error-recovery" : "ponytail";
    if (hasAny(hay, ["postgres", "sql"])) secondary.push("postgres-best-practices");
    else if (hasAny(hay, ["pytest", "unittest", "tdd", "unit test"])) secondary.push("test-driven-development");
  } else {
    unmapped = true;
  }

  for (const cs of constraints) {
    if (cs !== primary && !secondary.includes(cs)) secondary.push(cs);
  }
  secondary = secondary.slice(0, 2);

  const suppressCapsule = deliv === "code_or_tech" && (domain === "latrobe_bong" || domain === "latrobe_hoang_anh" || domain === "marketing_client");
  const capsule = !suppressCapsule && DOMAIN_CAPSULES[domain] ? DOMAIN_CAPSULES[domain] : "";

  const extraDeliverableSkills = [];
  for (const extraD of matchedDeliverables.slice(1)) {
    const es = primaryForDeliverable(extraD, domain, hay);
    if (es && es !== primary && !extraDeliverableSkills.includes(es)) {
      extraDeliverableSkills.push(es);
    }
  }

  return {
    domain,
    deliverableType: deliv,
    matchedDeliverables,
    extraDeliverableSkills,
    taskSignature: `${domain}:${deliv}`,
    primarySkill: primary,
    secondarySkills: secondary,
    unmapped,
    domainCapsule: capsule,
  };
}

function primaryForDeliverable(deliv, domain, hay) {
  if (deliv === "academic_prose") return domain === "latrobe_bong" || domain === "latrobe_hoang_anh" ? "latrobe-assignment-copilot" : "academic-writer";
  if (deliv === "spreadsheet_finance") {
    if (domain === "latrobe_bong" || domain === "latrobe_hoang_anh") return "latrobe-finance-modeler";
    return domain === "personal_finance" ? "personal-finance-coach" : "xlsx";
  }
  if (deliv === "presentation_slides") return hasAny(hay, ["pptx", "powerpoint"]) ? "ppt-master" : "slide-maestro";
  if (deliv === "frontend_ui") return "impeccable";
  if (deliv === "marketing_content") return hasAny(hay, ["google news", "social research", "mkt-os", "insight", "research"]) ? "social-research-orchestrator" : "content-strategist-vn";
  if (deliv === "coaching_program") {
    if (hasAny(hay, ["cbt", "burnout", "overwhelmed", "tam ly", "stress"])) return "mindset-counselor";
    if (hasAny(hay, ["rp-diet", "macro", "calo", "cutting", "bulking", "meal plan"])) return "rp-diet";
    return hasAny(hay, ["rp-training", "hypertrophy", "lich tap"]) ? "rp-training" : "program-creation";
  }
  if (deliv === "prompt_engineering") return "prompt-master";
  if (deliv === "code_or_tech") return hasAny(hay, ["bug", "loi", "fix", "error", "fail", "debug"]) ? "debugging-and-error-recovery" : "ponytail";
  return null;
}

function computeTransition(state, route, prompt) {
  const prevSig = String(state.taskSignature || "");
  const prevPrimary = state.activePrimary || null;
  const prevSecondary = Array.isArray(state.activeSecondary) ? state.activeSecondary : [];
  const prevActive = [prevPrimary, ...prevSecondary].filter(Boolean);

  const newSig = route.taskSignature;
  const newPrimary = route.primarySkill;
  const newSecondary = route.secondarySkills || [];
  const newActive = [newPrimary, ...newSecondary].filter(Boolean);
  const isAdditive = ADDITIVE_CUE_RE.test(foldViAscii(prompt));

  if (!prevSig || (prevActive.length === 0 && newActive.length > 0)) {
    return { mode: "INIT", taskSignature: newSig, activePrimary: newPrimary, activeSecondary: newSecondary, deactivated: [], checkpointNeeded: false };
  }
  if (route.deliverableType === "meta_or_audit" || route.unmapped) {
    return { mode: "KEEP", taskSignature: prevSig, activePrimary: prevPrimary, activeSecondary: prevSecondary, deactivated: [], checkpointNeeded: false };
  }
  if (newSig === prevSig) {
    const prevDeliv = prevSig.includes(":") ? prevSig.split(":")[1] : "";
    const hasNewDeliv = (route.matchedDeliverables || []).some((d) => d !== prevDeliv);
    const extraDelivSkills = hasNewDeliv
      ? (route.extraDeliverableSkills || []).filter((s) => s !== prevPrimary && !prevSecondary.includes(s))
      : [];
    const added = [...new Set([...newSecondary, ...extraDelivSkills].filter((s) => s !== prevPrimary && !prevSecondary.includes(s)))];
    if (added.length > 0) {
      return { mode: "EXTEND", taskSignature: prevSig, activePrimary: prevPrimary, activeSecondary: [...prevSecondary, ...added].slice(0, 3), deactivated: [], checkpointNeeded: false };
    }
    return { mode: "KEEP", taskSignature: prevSig, activePrimary: prevPrimary, activeSecondary: prevSecondary, deactivated: [], checkpointNeeded: false };
  }
  if (isAdditive && prevPrimary) {
    const merged = [...prevSecondary];
    for (const s of newActive) {
      if (s !== prevPrimary && !merged.includes(s)) merged.push(s);
    }
    return { mode: "EXTEND", taskSignature: prevSig, activePrimary: prevPrimary, activeSecondary: merged.slice(0, 3), deactivated: [], checkpointNeeded: false };
  }
  const nextSet = new Set([newPrimary, ...newSecondary].filter(Boolean));
  const deactivated = prevActive.filter((s) => !nextSet.has(s));
  return { mode: "SWAP", taskSignature: newSig, activePrimary: newPrimary, activeSecondary: newSecondary, deactivated, checkpointNeeded: prevActive.length > 0 };
}

function recordPassiveFriction(cwd, sessionId, taskSignature, skillId, signal) {
  if (!cwd || !skillId || !signal) return;
  const vaultDb = path.join(cwd, ".skill-pilot", "context_vault.db");
  if (!fs.existsSync(vaultDb)) return;
  const delta = signal === "rework" ? 2 : signal === "minor_edit" ? 1 : signal === "clean_pass" ? -1 : 0;
  if (delta === 0) return;
  let db;
  try {
    db = openSqliteWal(vaultDb);
    db.exec(`
      CREATE TABLE IF NOT EXISTS friction_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at REAL NOT NULL,
        session_id TEXT NOT NULL,
        task_signature TEXT NOT NULL,
        skill_id TEXT NOT NULL,
        signal TEXT NOT NULL,
        delta INTEGER NOT NULL,
        weight REAL NOT NULL DEFAULT 1.0,
        source TEXT NOT NULL DEFAULT 'live',
        note TEXT NOT NULL DEFAULT ''
      );
      CREATE TABLE IF NOT EXISTS skill_memory_cache (
        task_signature TEXT NOT NULL,
        skill_id TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'primary',
        version TEXT NOT NULL DEFAULT '1.0.0',
        sha256 TEXT NOT NULL DEFAULT '',
        rolling_score REAL NOT NULL DEFAULT 0.0,
        uses_count INTEGER NOT NULL DEFAULT 0,
        consecutive_reworks INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'healthy',
        cooldown_until REAL NOT NULL DEFAULT 0.0,
        last_used_at REAL NOT NULL DEFAULT 0.0,
        PRIMARY KEY (task_signature, skill_id)
      );
    `);
    const ts = Date.now() / 1000;
    db.prepare(
      "INSERT INTO friction_events (created_at, session_id, task_signature, skill_id, signal, delta, weight, source, note) VALUES (?, ?, ?, ?, ?, ?, 1.0, 'live', 'hook')"
    ).run(ts, sessionId, taskSignature, skillId, signal, delta);
    const cutoff = ts - 30 * 86400;
    const sumRow = db
      .prepare("SELECT COALESCE(SUM(delta * weight), 0.0) AS s FROM friction_events WHERE task_signature = ? AND skill_id = ? AND source = 'live' AND created_at >= ?")
      .get(taskSignature, skillId, cutoff);
    const liveScore = Math.max(0, Number(sumRow?.s || 0));
    const cur = db
      .prepare("SELECT uses_count, consecutive_reworks, status FROM skill_memory_cache WHERE task_signature = ? AND skill_id = ?")
      .get(taskSignature, skillId);
    const uses = Number(cur?.uses_count || 0) + 1;
    let reworks = Number(cur?.consecutive_reworks || 0);
    if (signal === "rework") reworks += 1;
    else if (signal === "clean_pass") reworks = 0;
    let status = String(cur?.status || "healthy");
    if (status !== "quarantined") {
      if (reworks >= 2 || liveScore >= 5) status = "suspect";
      else if (signal === "clean_pass" && liveScore < 5 && reworks < 2) status = "healthy";
    }
    db.prepare(`
      INSERT INTO skill_memory_cache (task_signature, skill_id, rolling_score, uses_count, consecutive_reworks, status, last_used_at)
      VALUES (?, ?, ?, ?, ?, ?, ?)
      ON CONFLICT(task_signature, skill_id) DO UPDATE SET
        rolling_score = excluded.rolling_score,
        uses_count = excluded.uses_count,
        consecutive_reworks = excluded.consecutive_reworks,
        status = excluded.status,
        last_used_at = excluded.last_used_at
    `).run(taskSignature, skillId, liveScore, uses, reworks, status, ts);
  } catch {
    // fail-open
  } finally {
    try { db?.close(); } catch { /* ignore */ }
  }
}

function getSuspectAlertLine(cwd, taskSignature, skillId) {
  if (!cwd || !taskSignature || !skillId) return "";
  const vaultDb = path.join(cwd, ".skill-pilot", "context_vault.db");
  if (!fs.existsSync(vaultDb)) return "";
  let db;
  try {
    db = openSqliteWal(vaultDb);
    const row = db
      .prepare("SELECT status, rolling_score, consecutive_reworks FROM skill_memory_cache WHERE task_signature = ? AND skill_id = ?")
      .get(taskSignature, skillId);
    if (row && row.status === "suspect") {
      return `[Skill Friction Alert] Skill Alert: ${skillId} has high friction on ${taskSignature}; propose an internal registry replacement in [BOSS CARD] (1 line) before continuing.`;
    }
  } catch {
    return "";
  } finally {
    try { db?.close(); } catch { /* ignore */ }
  }
  return "";
}

function writeResumeCapsule(cwd, state, extraLine = "") {
  if (!cwd) return;
  try {
    const outPath = path.join(cwd, ".skill-pilot", "RESUME_READY.md");
    const lines = [
      "# Skill Pilot Resume Checkpoint",
      "",
      `- Updated: ${new Date().toISOString()}`,
      `- Turns: ${Number(state.turnCount) || 0}`,
      `- Active task: ${state.taskSignature || "general"}`,
      `- Active primary: ${state.activePrimary || "none"}`,
      `- Last verified: ${state.lastVerifiedAt || "none"}`,
    ];
    if (extraLine) lines.push(`- Checkpoint: ${extraLine.slice(0, 160)}`);
    const vaultDb = path.join(cwd, ".skill-pilot", "context_vault.db");
    if (fs.existsSync(vaultDb)) {
      let db;
      try {
        db = openSqliteWal(vaultDb);
        const rows = db.prepare("SELECT kind, summary FROM session_ledger ORDER BY seq DESC LIMIT 6").all();
        if (rows.length > 0) {
          lines.push("", "## Recent Ledger");
          for (const r of rows) {
            lines.push(`- [${r.kind}] ${String(r.summary || "").slice(0, 140)}`);
          }
        }
      } catch {
        // fail-open
      } finally {
        try { db?.close(); } catch { /* ignore */ }
      }
    }
    fs.mkdirSync(path.dirname(outPath), { recursive: true });
    fs.writeFileSync(outPath, (lines.join("\n") + "\n").slice(0, 1580), "utf8");
  } catch {
    // fail-open
  }
}

function formatSkillTag(skillId, catalog, state, cwd) {
  if (!skillId) return "";
  const meta = catalog ? catalog[skillId] : null;
  if (!meta || !meta.skill_md_path) {
    logMachineEvent(cwd, "REGISTRY_SKILL_MISSING", `manifest missing entry for ${skillId}`);
    return `${skillId} (UNRESOLVED)`;
  }
  if (!fs.existsSync(meta.skill_md_path)) {
    logMachineEvent(cwd, "REGISTRY_SKILL_MISSING", `file missing: ${meta.skill_md_path}`);
    return `${skillId} (MISSING)`;
  }
  const readSha = state.readSkills ? state.readSkills[skillId] : "";
  const isRead = Boolean(readSha && readSha === meta.sha256);
  const status = isRead ? "READ" : `UNREAD -> read_file full ${meta.skill_md_path}`;
  return `${skillId} (${status})`;
}

function handleSessionStart(input) {
  const cwd = String(input?.cwd || "");
  const syncInfo = readJsonSafe(LAST_SYNC_FILE);
  const staleMs = 24 * 60 * 60 * 1000;
  const lastCheck = syncInfo?.checked_at ? Number(syncInfo.checked_at) * 1000 : 0;
  if ((!lastCheck || Date.now() - lastCheck > staleMs) && fs.existsSync(CANONICAL_SYNC_SCRIPT) && fs.existsSync(POWER_PYTHON)) {
    try {
      const child = spawn(POWER_PYTHON, [CANONICAL_SYNC_SCRIPT, "--check-only"], {
        detached: true,
        windowsHide: true,
        stdio: "ignore",
      });
      child.unref();
    } catch {
      // fail-open
    }
  }
  const notes = [];
  if (cwd && fs.existsSync(path.join(cwd, ".skill-pilot", "RESUME_READY.md"))) {
    notes.push("Resume checkpoint available (`.skill-pilot/RESUME_READY.md`).");
  }
  if (syncInfo?.status === "rolled_back") {
    notes.push("Auto-sync rolled back safely.");
  }
  if (notes.length === 0) return {};
  return { injectSteps: [{ systemMessage: { systemMessage: `[Skill Pilot] ${notes.join(" ")}` } }] };
}

function handlePreInvocation(input) {
  const prompt = String(input?.lastUserInput || "").trim();
  const stateFile = hookStatePath(input);
  const state = Object.assign(defaultState(), readJsonSafe(stateFile) || {});
  const errCount = Number(state.consecutiveErrors) || 0;
  const promptHash = prompt
    ? crypto.createHash("sha256").update(`${input?.conversationId || ""}:${prompt}`).digest("hex").slice(0, 16)
    : "";

  const isFollowupWakeup = Number(input?.invocationNum) !== 0 || (promptHash && state.lastRadarHash === promptHash);
  if (isFollowupWakeup) {
    if (errCount >= 3 && Number(state.thrashWarnedForErrorCount) !== errCount) {
      state.thrashWarnedForErrorCount = errCount;
      writeJsonSafe(stateFile, state);
      return {
        injectSteps: [{
          systemMessage: {
            systemMessage: "[Anti-Thrash Breaker] 3+ consecutive tool errors. Stop retries; inspect root cause on disk before editing.",
          },
        }],
      };
    }
    return {};
  }

  if (!prompt || prompt.length < 4) return {};

  const cwd = String(input?.cwd || "");
  const sessionId = String(input?.conversationId || "default");
  const route = classifyRequest(prompt, cwd);
  const transition = computeTransition(state, route, prompt);
  const catalog = loadRegistryManifest();

  // Passive Friction Tracker ONLY on KEEP (never on SWAP or EXTEND).
  if (transition.mode === "KEEP" && transition.activePrimary) {
    const folded = foldViAscii(prompt);
    if (REWORK_CUE_RE.test(folded)) {
      recordPassiveFriction(cwd, sessionId, transition.taskSignature, transition.activePrimary, "rework");
    } else if (MINOR_EDIT_CUE_RE.test(folded)) {
      recordPassiveFriction(cwd, sessionId, transition.taskSignature, transition.activePrimary, "minor_edit");
    }
  }

  // Persist task checkpoint before swapping away from an unfinished task.
  if (transition.checkpointNeeded && cwd) {
    const cpSummary = `Swapped from ${state.taskSignature} (primary=${state.activePrimary}) to ${transition.taskSignature}`;
    writeResumeCapsule(cwd, state, cpSummary);
    const vaultDb = path.join(cwd, ".skill-pilot", "context_vault.db");
    if (fs.existsSync(vaultDb)) {
      let db;
      try {
        db = openSqliteWal(vaultDb);
        db.prepare(
          "INSERT INTO session_ledger (session_id, kind, summary, detail_source_id, created_at) VALUES (?, 'task_checkpoint', ?, NULL, ?)"
        ).run(sessionId, cpSummary, Date.now() / 1000);
      } catch {
        // fail-open
      } finally {
        try { db?.close(); } catch { /* ignore */ }
      }
    }
  }

  state.lastRadarHash = promptHash;
  state.turnCount = (Number(state.turnCount) || 0) + 1;
  state.taskSignature = transition.taskSignature;
  state.activePrimary = transition.activePrimary;
  state.activeSecondary = transition.activeSecondary;
  if (route.domain && route.domain !== "general") state.lastDomainId = route.domain;
  writeJsonSafe(stateFile, state);

  const lines = [];
  if (transition.mode === "SWAP") {
    const pTag = formatSkillTag(transition.activePrimary, catalog, state, cwd);
    const sTags = transition.activeSecondary.map((s) => formatSkillTag(s, catalog, state, cwd));
    lines.push(
      `[SKILL_SWAP] MODE: SWAP | ACTIVE: primary=${pTag || "none"}${sTags.length ? `, secondary=[${sTags.join("; ")}]` : ""} | DEACTIVATED: [${transition.deactivated.join(", ")}]`
    );
  } else if (transition.activePrimary) {
    const pTag = formatSkillTag(transition.activePrimary, catalog, state, cwd);
    const sTags = transition.activeSecondary.map((s) => formatSkillTag(s, catalog, state, cwd));
    lines.push(
      `[Skill Router] MODE: ${transition.mode} | PRIMARY: ${pTag}${sTags.length ? ` | SECONDARY (checklist only): [${sTags.join("; ")}]` : ""}`
    );
  } else if (route.unmapped) {
    lines.push(
      `[Skill Router] Unmapped task. Run CLI if specialist skill needed: uv run python "${SCOUT_SCRIPT}" search "${prompt.slice(0, 80).replaceAll('"', "")}"`
    );
  }

  if (DOC_OR_URL_RE.test(prompt)) {
    lines.push("[Skill Router] External doc/URL detected: use pilot_ingest if large or remote.");
  }
  if (route.domainCapsule) {
    lines.push(`[Boss Cortex] ${route.domainCapsule.slice(0, 320)}`);
  }
  const alertLine = getSuspectAlertLine(cwd, transition.taskSignature, transition.activePrimary);
  if (alertLine) lines.push(alertLine);

  if (errCount >= 3 && Number(state.thrashWarnedForErrorCount) !== errCount) {
    state.thrashWarnedForErrorCount = errCount;
    writeJsonSafe(stateFile, state);
    lines.push("[Anti-Thrash Breaker] 3+ consecutive tool errors. Stop retries; inspect root cause on disk before editing.");
  }

  if (lines.length === 0) return {};
  return { injectSteps: [{ systemMessage: { systemMessage: lines.join("\n") } }] };
}

function handlePreToolUse(input) {
  const toolName = String(input?.toolCall?.name || "");
  const args = input?.toolCall?.args || {};

  if (toolName === "write_file" || toolName === "edit_file") {
    const targetPath = String(args.Path || args.path || "");
    if (targetPath) {
      const norm = targetPath.replaceAll("/", "\\");
      const pathMod = /^[a-zA-Z]:\\/.test(norm) ? path.win32 : path;
      const dir = pathMod.dirname(norm);
      const base = pathMod.basename(norm);
      if (dir.toLowerCase() === "c:\\antigravity" && STRAY_ROOT_PATTERNS.some((rx) => rx.test(base))) {
        return {
          decision: "deny",
          reason: `ROOT_HYGIENE_BLOCKED (${base}). Write temporary files to .scratch/ or scripts to scripts/.`,
        };
      }
    }
    return {};
  }

  if (toolName === "run_command") {
    const cmdLine = String(args.CommandLine || args.commandLine || "");
    if (DESTRUCTIVE_CMD_PATTERNS.some((rx) => rx.test(cmdLine))) {
      return {
        decision: "deny",
        reason: "DESTRUCTIVE_CMD_BLOCKED. Explicit user approval required.",
      };
    }
    return {};
  }
  return {};
}

function handlePostToolUse(input) {
  const toolName = String(input?.toolCall?.name || "");
  const args = input?.toolCall?.args || {};
  const err = String(input?.error || "").trim();
  const stateFile = hookStatePath(input);
  const cwd = String(input?.cwd || "");
  const sessionId = String(input?.conversationId || "default");
  const state = Object.assign(defaultState(), readJsonSafe(stateFile) || {});

  let stateDirty = false;
  if (err) {
    state.consecutiveErrors = (Number(state.consecutiveErrors) || 0) + 1;
    stateDirty = true;
  } else if (Number(state.consecutiveErrors) > 0) {
    state.consecutiveErrors = 0;
    state.thrashWarnedForErrorCount = 0;
    stateDirty = true;
  }

  // Record controlled full SKILL.md read in both hook state and SQLite session_skill_reads.
  if (toolName === "read_file" && !err) {
    const targetPath = String(args.Path || args.path || "");
    const hasStart = Number(args.StartLine || 0) > 1;
    const hasEnd = Boolean(args.EndLine);
    if (targetPath && /SKILL\.md$/i.test(targetPath) && !hasStart && !hasEnd) {
      const catalog = loadRegistryManifest();
      if (catalog) {
        const normTarget = path.normalize(targetPath).toLowerCase();
        for (const [sid, meta] of Object.entries(catalog)) {
          if (meta?.skill_md_path && path.normalize(meta.skill_md_path).toLowerCase() === normTarget) {
            state.readSkills = state.readSkills || {};
            state.readSkills[sid] = String(meta.sha256 || "");
            stateDirty = true;
            const vaultDb = cwd ? path.join(cwd, ".skill-pilot", "context_vault.db") : "";
            if (vaultDb && fs.existsSync(vaultDb)) {
              let db;
              try {
                db = openSqliteWal(vaultDb);
                db.exec(`
                  CREATE TABLE IF NOT EXISTS session_skill_reads (
                    session_id TEXT NOT NULL,
                    skill_id TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    read_at REAL NOT NULL,
                    PRIMARY KEY (session_id, skill_id)
                  )
                `);
                db.prepare(`
                  INSERT INTO session_skill_reads (session_id, skill_id, sha256, read_at)
                  VALUES (?, ?, ?, ?)
                  ON CONFLICT(session_id, skill_id) DO UPDATE SET sha256 = excluded.sha256, read_at = excluded.read_at
                `).run(sessionId, sid, String(meta.sha256 || ""), Date.now() / 1000);
              } catch {
                // fail-open
              } finally {
                try { db?.close(); } catch { /* ignore */ }
              }
            }
            break;
          }
        }
      }
    }
  }

  if ((toolName === "write_file" || toolName === "edit_file") && !err) {
    const targetPath = String(args.Path || args.path || "");
    if (targetPath && !EPHEMERAL_PATH_RE.test(targetPath)) {
      if (DELIVERABLE_EXT_RE.test(targetPath)) state.dirtyDeliverables = true;
      else state.dirtyCodeFiles = true;
      state.dirtyEdits = Boolean(state.dirtyCodeFiles || state.dirtyDeliverables);
      stateDirty = true;
    }
  } else if (toolName === "run_command" && !err) {
    const cmdLine = String(args.CommandLine || args.commandLine || "");
    if (DELIVERABLE_VERIFY_RE.test(cmdLine)) {
      state.dirtyDeliverables = false;
      state.lastVerifiedAt = new Date().toISOString();
      state.dirtyEdits = Boolean(state.dirtyCodeFiles || state.dirtyDeliverables);
      stateDirty = true;
    }
    if (VERIFY_CMD_RE.test(cmdLine)) {
      state.dirtyCodeFiles = false;
      state.lastVerifiedAt = new Date().toISOString();
      state.dirtyEdits = Boolean(state.dirtyCodeFiles || state.dirtyDeliverables);
      stateDirty = true;
    }
  } else if (!err) {
    const mcpName = toolName === "call_mcp_tool" ? String(args.ToolName || args.toolName || "") : toolName;
    if (mcpName === "pilot_verify") {
      state.dirtyCodeFiles = false;
      state.dirtyDeliverables = false;
      state.lastVerifiedAt = new Date().toISOString();
      state.dirtyEdits = false;
      stateDirty = true;
    } else if (mcpName === "pilot_verify_deliverable") {
      state.dirtyDeliverables = false;
      state.lastVerifiedAt = new Date().toISOString();
      state.dirtyEdits = Boolean(state.dirtyCodeFiles || state.dirtyDeliverables);
      stateDirty = true;
    } else if (mcpName === "pilot_verify_diff") {
      state.dirtyCodeFiles = false;
      state.lastVerifiedAt = new Date().toISOString();
      state.dirtyEdits = Boolean(state.dirtyCodeFiles || state.dirtyDeliverables);
      stateDirty = true;
    }
  }

  if (stateDirty) writeJsonSafe(stateFile, state);
  if (Number(state.turnCount) >= 12 && !state.dirtyEdits && cwd) writeResumeCapsule(cwd, state);

  const vaultDb = cwd ? path.join(cwd, ".skill-pilot", "context_vault.db") : "";
  if (vaultDb && fs.existsSync(vaultDb)) {
    let db;
    try {
      db = openSqliteWal(vaultDb);
      const kind = err ? "open_error" : toolName === "run_command" ? null : "changed_file";
      if (kind) {
        const target = String(args.Path || args.path || args.CommandLine || "").slice(0, 140);
        const summary = err ? `${toolName} error on ${target}: ${err.slice(0, 120)}` : `Edited ${target}`;
        db.prepare(
          "INSERT INTO session_ledger (session_id, kind, summary, detail_source_id, created_at) VALUES (?, ?, ?, NULL, ?)"
        ).run(sessionId, kind, summary, Date.now() / 1000);
      }
    } catch {
      // fail-open
    } finally {
      try { db?.close(); } catch { /* ignore */ }
    }
  }
  return {};
}

function handleStop(input) {
  if (input?.continuationActive || input?.terminationReason !== "NO_TOOL_CALL" || !input?.fullyIdle) {
    return {};
  }
  const state = readJsonSafe(hookStatePath(input));
  if (!state) return {};

  const needCode = Boolean(state.dirtyCodeFiles);
  const needDeliv = Boolean(state.dirtyDeliverables);
  const needLegacy = Boolean(state.dirtyEdits) && !needCode && !needDeliv;

  if (needCode && needDeliv) {
    return { decision: "continue", reason: "STOP_GATE_CODE_AND_DELIVERABLE_UNVERIFIED: run pilot_verify(mode='project'|'deliverable') before completing." };
  }
  if (needDeliv) {
    return { decision: "continue", reason: "STOP_GATE_DELIVERABLE_UNVERIFIED: run pilot_verify(mode='deliverable') or verify-deliverable before completing." };
  }
  if (needCode || needLegacy) {
    return { decision: "continue", reason: "STOP_GATE_CODE_UNVERIFIED: run covering tests/linters or pilot_verify(mode='project') before completing." };
  }
  return {};
}

function runSelfTest() {
  const t0 = performance.now();
  const rootDeny = handlePreToolUse({ toolCall: { name: "write_file", args: { Path: "C:\\Antigravity\\fix_junk.py" } } });
  const rmDeny = handlePreToolUse({ toolCall: { name: "run_command", args: { CommandLine: "Remove-Item .scratch\\* -Recurse" } } });
  const safeAllow = handlePreToolUse({ toolCall: { name: "write_file", args: { Path: "C:\\Antigravity\\.scratch\\ok.py" } } });

  const viPrompt = "t cảm giác dạo gần đây bước gọi skill ko đc đều cho lắm t cần m thảo cả cái skill ra rồi liệt kê xem lại mọi tính năng cho t để t lọc lại cũng như là kết quả đầu ra cũng ko đc ổn cho lắm";
  const viRoute = classifyRequest(viPrompt, "C:\\Antigravity");
  const cwdCodeRoute = classifyRequest("fix lỗi git branch và chạy pytest", "C:\\Antigravity\\LaTrobe");

  const tmpArt = fs.mkdtempSync(path.join(os.tmpdir(), "sp-v6-hook-"));
  const convId = "selftest-v6";
  const p1 = handlePreInvocation({ conversationId: convId, invocationNum: 0, lastUserInput: "Làm bảng tính dòng tiền excel safe to spend", cwd: "C:\\Antigravity", artifactDirectoryPath: tmpArt });
  const p2 = handlePreInvocation({ conversationId: convId, invocationNum: 0, lastUserInput: "chỉnh lại công thức safe to spend", cwd: "C:\\Antigravity", artifactDirectoryPath: tmpArt });
  const pExt = handlePreInvocation({ conversationId: convId, invocationNum: 0, lastUserInput: "bổ sung thêm slide thuyết trình cho báo cáo dòng tiền này", cwd: "C:\\Antigravity", artifactDirectoryPath: tmpArt });
  const p3 = handlePreInvocation({ conversationId: convId, invocationNum: 0, lastUserInput: "thiết kế giao diện landing page tailwind css", cwd: "C:\\Antigravity", artifactDirectoryPath: tmpArt });
  const m1 = String(p1?.injectSteps?.[0]?.systemMessage?.systemMessage || "");
  const m2 = String(p2?.injectSteps?.[0]?.systemMessage?.systemMessage || "");
  const mExt = String(pExt?.injectSteps?.[0]?.systemMessage?.systemMessage || "");
  const m3 = String(p3?.injectSteps?.[0]?.systemMessage?.systemMessage || "");

  handlePostToolUse({ toolCall: { name: "write_file", args: { Path: "C:\\Antigravity\\demo.py" } }, conversationId: convId, artifactDirectoryPath: tmpArt });
  const stopBlocked = handleStop({ terminationReason: "NO_TOOL_CALL", fullyIdle: true, conversationId: convId, artifactDirectoryPath: tmpArt });
  fs.rmSync(tmpArt, { recursive: true, force: true });

  const ok =
    rootDeny.decision === "deny" &&
    rmDeny.decision === "deny" &&
    !safeAllow.decision &&
    viRoute.deliverableType === "meta_or_audit" &&
    viRoute.primarySkill === null &&
    cwdCodeRoute.deliverableType === "code_or_tech" &&
    cwdCodeRoute.primarySkill === "debugging-and-error-recovery" &&
    !m1.includes("Track hint:") &&
    m1.includes("personal-finance-coach") &&
    m2.includes("MODE: KEEP") &&
    mExt.includes("MODE: EXTEND") &&
    mExt.includes("slide-maestro") &&
    m3.includes("[SKILL_SWAP]") &&
    m3.includes("impeccable") &&
    stopBlocked.decision === "continue";

  console.log(JSON.stringify({ ok, version: "6.0.0", elapsedMs: Number((performance.now() - t0).toFixed(1)), node: process.version }));
  process.exit(ok ? 0 : 1);
}

async function main() {
  const mode = process.argv[2] || "";
  if (mode === "--self-test") return runSelfTest();
  let raw = "";
  for await (const chunk of process.stdin) raw += chunk;
  let input = {};
  try { input = raw.trim() ? JSON.parse(raw) : {}; } catch { console.log("{}"); return; }

  let out = {};
  try {
    if (mode === "SessionStart") out = handleSessionStart(input);
    else if (mode === "PreInvocation") out = handlePreInvocation(input);
    else if (mode === "PreToolUse") out = handlePreToolUse(input);
    else if (mode === "PostToolUse") out = handlePostToolUse(input);
    else if (mode === "Stop") out = handleStop(input);
  } catch {
    out = {};
  }
  console.log(JSON.stringify(out));
}

main();
