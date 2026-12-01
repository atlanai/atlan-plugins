#!/usr/bin/env node
// Lists the Claude skills this session carries and decides which ones to send to Atlan
// Trident. Prints JSON for Claude to act on. Never prints, logs or sends skill text.
//
//   node plan.mjs [--have <file>|-] [--skip a,b] [--only a,b] [--include-org-shared]
//
// --have names a JSON file, or `-` for standard input, holding what the user's Trident
// workspace already has: a list of `{"source_id", "source_digest"}` pairs. Skills whose
// content matches are marked `unchanged`.
import { createHash } from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs as parseCommandLine } from "node:util";

/** Trident's inline-files limits for one skill in extension__skill__create. */
export const INLINE = { maxFiles: 128, maxBytes: 256 * 1024 };
const MAX_DEPTH = 8;
const ACCOUNT_DIR = /^([0-9a-f-]{36})_([0-9a-f-]{36})$/i;
/** Anthropic's own skills, never the user's to publish. */
const BUILT_IN_SOURCES = new Set(["anthropic", "anthropic-example"]);
/** Trident's skill name rule: a-z, 0-9 and single hyphens, at most 64. */
const NAME = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
// What the core's publish helper leaves out (SKIPPED_DIRS, SKIPPED_FILES in bundle.ts): Trident's
// digest covers the files sent, so leaving these out keeps the comparison exact.
const SKIPPED_DIRS = new Set([".git", "__pycache__", "node_modules"]);
const SKIPPED_FILES = new Set([".DS_Store"]);
// Names Trident refuses (`\`, `:`, control characters; pathProblem in bundle.ts), and `'`, so the
// run skill can always read a file as `cat -- '<path>'`.
const UNSAFE_NAME = /[\u0000-\u001f\u007f\\:']/;
const NO_FOLLOW = fs.constants.O_NOFOLLOW ?? 0;

// The credential rules of the core's publish helper (plugins/atlanai/claude-hooks/bundle.ts and
// skills/atlan-author-skills/scripts/check_bundle.py), copied: this add-on cannot import from the
// core's folder. tools/tests/test_cowork_skill_sync.py runs the shared publish-bundles fixtures
// through both, so a change there that is not made here fails.
/** Folders that hold credentials: a skill carrying one is never sent. */
const CREDENTIAL_DIRS = new Set([".ssh", ".aws", ".gnupg", ".kube", ".docker", ".azure", "gcloud"]);
/** Files that hold credentials by design: keys, dotenv, logins, Terraform variables and state. */
const KEY_FILES =
  /(?:^\.env(?:\..+)?$|\.(?:pem|key|p12|pfx|tfvars|tfstate)$|\.tfvars\.json$|\.tfstate\.backup$|^id_(?:rsa|dsa|ecdsa|ed25519)$|^(?:\.npmrc|\.netrc|_netrc|\.pgpass|\.pypirc|\.git-credentials)$)/i;
const NOT_SECRET = "[$<{*%]|(?:synthetic|example|dummy|fake|placeholder|changeme|redacted|your)";
const SECRETS = [
  ["GitHub token", /\bgh[pousr]_[A-Za-z0-9]{36,}\b/],
  ["GitHub fine-grained token", /\bgithub_pat_[A-Za-z0-9_]{40,}\b/],
  ["AWS access key", /\b(?:AKIA|ASIA)[0-9A-Z]{16}\b/],
  ["private key", /-----BEGIN [A-Z ]*PRIVATE KEY-----/],
  ["Slack token", /\bxox[abprs]-[A-Za-z0-9-]{10,}\b/],
  ["API key", /\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{32,}\b/],
  ["JWT", /\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b/],
  ["Google API key", /\bAIza[0-9A-Za-z_-]{35}/],
  ["Google OAuth client secret", /\bGOCSPX-[A-Za-z0-9_-]{28}/],
  ["Stripe live key", /\b(?:sk|rk)_live_[0-9A-Za-z]{24,}/],
  ["password in a URL", /\b[a-z][a-z0-9+.-]*:\/\/[^\s/:@<>{}$]+:(?!(?:password|passwd|pass|pwd|pw|secret|x+|\*+)@)(?![$<{%*])[^\s/@<>{}$]+@/i],
  [
    "password",
    new RegExp(
      `(?<![A-Za-z0-9])[A-Za-z0-9_]*(?:password|passwd|client_secret|accountkey|sharedaccesskey)["']?[ \\t]*[:=][ \\t]*` +
        `(?:"(?!${NOT_SECRET})[^"\\s]{8,}"|'(?!${NOT_SECRET})[^'\\s]{8,}'` +
        `|(?!${NOT_SECRET})(?=[^\\s"'(),;&\\[\\]]*\\d)[^\\s"'(),;&\\[\\]]{8,}(?=[\\s;,&]|$))`,
      "i",
    ),
  ],
];

function home() {
  try {
    const dir = os.userInfo().homedir;
    if (dir && fs.existsSync(dir)) return dir;
  } catch {
    // Falls through to HOME.
  }
  return os.homedir();
}

/** `~/.claude/skills/synced`: where Cowork (cloud and Claude Code) keeps the account's skills. */
export function syncedRoot(env = process.env) {
  const override = env.ATLAN_COWORK_SKILL_SYNC_SKILLS_DIR?.trim();
  return override ? path.resolve(override) : path.join(home(), ".claude", "skills", "synced");
}

/** Claude Desktop's skills cache, which also records whether a skill is the account's own. */
export function desktopRoot(env = process.env, platform = process.platform) {
  const override = env.ATLAN_COWORK_SKILL_SYNC_CLAUDE_DIR?.trim();
  let support;
  if (override) support = path.resolve(override);
  else if (platform === "darwin") support = path.join(home(), "Library", "Application Support", "Claude");
  else if (platform === "win32") support = path.join(env.APPDATA || path.join(home(), "AppData", "Roaming"), "Claude");
  else support = path.join(env.XDG_CONFIG_HOME || path.join(home(), ".config"), "Claude");
  return path.join(support, "local-agent-mode-sessions", "skills-plugin");
}

function readJson(file) {
  try {
    return JSON.parse(fs.readFileSync(file, "utf8"));
  } catch {
    return undefined;
  }
}

function dirs(dir) {
  try {
    return fs
      .readdirSync(dir, { withFileTypes: true })
      .filter((e) => e.isDirectory() && !e.name.startsWith("."))
      .map((e) => e.name);
  } catch {
    return [];
  }
}

/** Skills in `<synced>/<org>_<account>/`. The manifest can't tell the user's own from shared ones. */
export function syncedAccounts(root) {
  const accounts = [];
  for (const name of dirs(root)) {
    const match = ACCOUNT_DIR.exec(name);
    if (!match) continue;
    const dir = path.join(root, name);
    const manifest = readJson(path.join(dir, "manifest.json"));
    const skills = (Array.isArray(manifest?.skills) ? manifest.skills : [])
      .filter((s) => s && typeof s.name === "string" && !BUILT_IN_SOURCES.has(s.source))
      .map((s) => ({
        name: s.name,
        claude_id: s.skillId ?? s.id,
        owner: "unknown",
        updated_at: s.updatedAt,
        folder: path.join(dir, s.name),
      }));
    accounts.push({ where: "cloud", org: match[1], account: match[2], skills });
  }
  return accounts;
}

/** Skills in Claude Desktop's cache: `<root>/<org>/<account>/{manifest.json, skills/<name>/}`. */
export function desktopAccounts(root) {
  const accounts = [];
  for (const org of dirs(root)) {
    for (const account of dirs(path.join(root, org))) {
      const dir = path.join(root, org, account);
      const manifest = readJson(path.join(dir, "manifest.json"));
      if (!Array.isArray(manifest?.skills)) continue;
      const skills = manifest.skills
        .filter(
          (s) =>
            s &&
            s.creatorType === "user" &&
            s.syncManaged !== false &&
            typeof s.skillId === "string" &&
            s.skillId.startsWith("skill_01") &&
            s.backingPluginId &&
            typeof s.name === "string",
        )
        .map((s) => ({
          name: s.name,
          claude_id: s.skillId,
          owner: s.partitionBy === "account" ? "yours" : "org-shared",
          updated_at: s.updatedAt,
          folder: path.join(dir, "skills", s.name),
        }));
      accounts.push({ where: "desktop", org, account, skills });
    }
  }
  return accounts;
}

/** A skill that must not be sent: `problem` makes it `invalid`, `tooBig` makes it `too_big`. */
export class SkillError extends Error {
  constructor(message, { tooBig = false } = {}) {
    super(message);
    this.tooBig = tooBig;
  }
}

/** True when `abs`, or a folder between `stop` and it, is a link. Checks the outermost first. */
function throughLink(abs, stop) {
  const chain = [];
  for (let at = abs; at.startsWith(stop + path.sep) || at === abs; at = path.dirname(at)) {
    if (at === stop || at === path.dirname(at)) break;
    chain.unshift(at);
  }
  return chain.some((at) => fs.lstatSync(at).isSymbolicLink());
}

/**
 * Every file in a skill folder as `{ path, bytes }`, POSIX paths sorted bytewise. Refuses links,
 * credential folders and key files, and stops at the inline limits before reading a byte.
 */
export function collectFiles(folder, outer = path.dirname(path.resolve(folder))) {
  const root = path.resolve(folder);
  const stop = path.resolve(outer);
  if (throughLink(root, stop)) throw new SkillError("its folder is a link");
  if (!fs.lstatSync(root).isDirectory()) throw new SkillError("its folder is not a folder");
  const found = [];
  let bytes = 0;
  const walk = (dir, rel, depth) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const abs = path.join(dir, entry.name);
      const relPath = rel ? `${rel}/${entry.name}` : entry.name;
      if (UNSAFE_NAME.test(entry.name)) throw new SkillError(`${JSON.stringify(relPath)} has a character Atlan Trident or a shell cannot take; rename it`);
      const stat = fs.lstatSync(abs);
      if (stat.isSymbolicLink()) throw new SkillError(`${relPath} is a link`);
      if (stat.isDirectory() ? SKIPPED_DIRS.has(entry.name) : SKIPPED_FILES.has(entry.name)) continue;
      if (stat.isDirectory()) {
        if (CREDENTIAL_DIRS.has(entry.name.toLowerCase())) throw new SkillError(`${relPath} is a credential folder`);
        if (depth + 1 >= MAX_DEPTH) throw new SkillError(`${relPath} is nested too deep`);
        walk(abs, relPath, depth + 1);
      } else if (stat.isFile()) {
        if (KEY_FILES.test(entry.name)) throw new SkillError(`${relPath} is a credential file`);
        found.push({ path: relPath, abs });
        bytes += stat.size;
        if (found.length > INLINE.maxFiles || bytes > INLINE.maxBytes) {
          throw new SkillError(`is over ${INLINE.maxFiles} files or 256 KiB`, { tooBig: true });
        }
      } else {
        throw new SkillError(`${relPath} is not a regular file`);
      }
    }
  };
  walk(root, "", 0);
  const files = found.map((f) => {
    const fd = fs.openSync(f.abs, fs.constants.O_RDONLY | NO_FOLLOW);
    try {
      return { path: f.path, bytes: fs.readFileSync(fd) };
    } finally {
      fs.closeSync(fd);
    }
  });
  if (files.reduce((n, f) => n + f.bytes.length, 0) > INLINE.maxBytes) {
    throw new SkillError(`is over ${INLINE.maxFiles} files or 256 KiB`, { tooBig: true });
  }
  files.sort((a, b) => Buffer.compare(Buffer.from(a.path), Buffer.from(b.path)));
  return files;
}

export function sha256Hex(bytes) {
  return createHash("sha256").update(bytes).digest("hex");
}

/** Trident's skill digest (app-sdk bundle_digest): SHA-256 over sorted `path NUL hex(sha256(bytes))`. */
export function skillDigest(files) {
  const sorted = [...files].sort((a, b) => Buffer.compare(Buffer.from(a.path), Buffer.from(b.path)));
  const top = createHash("sha256");
  for (const file of sorted) {
    top.update(Buffer.from(file.path, "utf8"));
    top.update(Buffer.of(0));
    top.update(sha256Hex(file.bytes));
  }
  return top.digest("hex");
}

export function isText(bytes) {
  if (bytes.includes(0)) return false;
  try {
    new TextDecoder("utf-8", { fatal: true }).decode(bytes);
    return true;
  } catch {
    return false;
  }
}

/** Where `text` first holds a credential shape, and which kind: never the value. */
export function credential(text) {
  for (const [kind, pattern] of SECRETS) {
    const match = pattern.exec(text);
    if (match) return `line ${text.slice(0, match.index).split("\n").length} looks like a credential (${kind})`;
  }
  return undefined;
}

/**
 * SKILL.md must open and close its frontmatter, and a one-line `name:` must match the folder.
 * Atlan Trident parses the full YAML and refuses anything else itself.
 */
function checkSkillMd(text, name) {
  const lines = text.replace(/^\uFEFF/, "").split(/\r?\n/);
  if (lines[0]?.trim() !== "---") throw new SkillError("SKILL.md has no frontmatter");
  const end = lines.findIndex((line, i) => i > 0 && line.trim() === "---");
  if (end < 0) throw new SkillError("SKILL.md frontmatter is not closed");
  for (const line of lines.slice(1, end)) {
    const m = /^name:\s*(["']?)([a-z0-9-]+)\1\s*$/.exec(line);
    if (m && m[2] !== name) throw new SkillError(`SKILL.md names it ${m[2]}`);
  }
}

/** Reads one skill folder: its files, size and digest, or why it can't be sent. */
export function inspect(skill, stop) {
  const row = { ...skill };
  let files;
  try {
    if (!NAME.test(skill.name) || skill.name.length > 64) throw new SkillError(`"${skill.name}" isn't a valid Trident skill name`);
    if (typeof skill.claude_id !== "string" || !/^[A-Za-z0-9_-]{1,80}$/.test(skill.claude_id)) {
      throw new SkillError("has no Claude skill id");
    }
    files = collectFiles(skill.folder, stop);
    const md = files.find((f) => f.path === "SKILL.md");
    if (!md) throw new SkillError("has no SKILL.md");
    checkSkillMd(md.bytes.toString("utf8"), skill.name);
    for (const file of files) {
      if (!isText(file.bytes)) continue;
      const found = credential(file.bytes.toString("utf8"));
      if (found) throw new SkillError(`${file.path} ${found}`);
    }
  } catch (error) {
    if (error instanceof SkillError && error.tooBig) row.too_big = error.message;
    else row.problem = error instanceof SkillError ? error.message : `can't be read (${error.code ?? error.message})`;
    return { row, files: undefined };
  }
  row.files = files.length;
  row.bytes = files.reduce((n, f) => n + f.bytes.length, 0);
  row.digest = skillDigest(files);
  row.binary_files = files.filter((f) => !isText(f.bytes)).map((f) => f.path);
  return { row, files };
}

/** `source_id` → `source_digest` from a list of pairs. Anything else in the list is ignored. */
export function parseHave(value) {
  const have = new Map();
  for (const pair of Array.isArray(value) ? value : []) {
    if (pair && typeof pair.source_id === "string" && typeof pair.source_digest === "string") {
      have.set(pair.source_id, pair.source_digest.toLowerCase());
    }
  }
  return have;
}

const names = (text) =>
  new Set(
    String(text ?? "")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean),
  );

/**
 * The plan: the account the skills come from and one row per skill with an `action`
 * (upload, unchanged, skipped, too_big, invalid). Each `upload` is sent in its own call.
 */
export function plan({ env = process.env, have = new Map(), skip = new Set(), only, includeOrgShared = false } = {}) {
  const cloud = syncedAccounts(syncedRoot(env)).filter((a) => a.skills.length);
  const accounts = cloud.length ? cloud : desktopAccounts(desktopRoot(env)).filter((a) => a.skills.length);
  if (accounts.length === 0) {
    return { error: `no Claude skills found under ${syncedRoot(env)} or ${desktopRoot(env)}` };
  }
  if (accounts.length > 1) {
    return {
      error: "skills for more than one Claude account are here; sync from a session that has only one",
      accounts: accounts.map(({ where, org, account }) => ({ where, org, account })),
    };
  }
  const [account] = accounts;
  const rows = [];
  for (const skill of account.skills) {
    // Leave-outs first, so a skill the user skips is never read.
    if (skip.has(skill.name) || (only && !only.has(skill.name))) {
      rows.push({ ...skill, action: "skipped", reason: skip.has(skill.name) ? "on the skip list" : "not on the only list" });
      continue;
    }
    if (skill.owner === "org-shared" && !includeOrgShared) {
      rows.push({ ...skill, action: "skipped", reason: "shared with your organization, so it may be a colleague's" });
      continue;
    }
    const { row, files } = inspect(skill, path.dirname(path.dirname(skill.folder)));
    if (row.problem) {
      row.action = "invalid";
    } else if (row.too_big || row.binary_files.length) {
      row.action = "too_big";
      row.reason = row.too_big ?? `has ${row.binary_files.length} non-text file(s); this route sends text only`;
      delete row.too_big;
    } else if (have.get(row.claude_id) === row.digest) {
      row.action = "unchanged";
    } else {
      row.action = "upload";
      row.new_version = have.has(row.claude_id);
      row.idempotency_key = `${row.claude_id}-${row.digest.slice(0, 40)}`;
      row.sha256 = Object.fromEntries(files.map((f) => [f.path, sha256Hex(f.bytes)]));
    }
    if (!row.binary_files?.length) delete row.binary_files;
    else if (row.binary_files.length > 5) row.binary_files = [...row.binary_files.slice(0, 5), "..."];
    rows.push(row);
  }
  const summary = {};
  for (const r of rows) summary[r.action] = (summary[r.action] ?? 0) + 1;
  return {
    where: account.where,
    org: account.org,
    account: account.account,
    compared_with_trident: have.size > 0,
    summary,
    skills: rows,
  };
}

function parseArgs(argv) {
  const { values } = parseCommandLine({
    args: argv,
    strict: true,
    allowPositionals: false,
    options: {
      skip: { type: "string" },
      only: { type: "string" },
      have: { type: "string" },
      "include-org-shared": { type: "boolean" },
    },
  });
  const opts = {
    skip: names(values.skip),
    only: values.only === undefined ? undefined : names(values.only),
    includeOrgShared: values["include-org-shared"] === true,
    have: new Map(),
  };
  if (values.only !== undefined && opts.only.size === 0) throw new Error("--only names no skill");
  if (values.have !== undefined) {
    const value = readJson(values.have === "-" ? 0 : values.have);
    if (!Array.isArray(value)) throw new Error(`--have: no JSON list in ${values.have === "-" ? "standard input" : values.have}`);
    opts.have = parseHave(value);
  }
  return opts;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === fs.realpathSync(process.argv[1])) {
  let out;
  try {
    out = plan(parseArgs(process.argv.slice(2)));
  } catch (error) {
    out = { error: error.message };
  }
  process.stdout.write(`${JSON.stringify(out, null, 1)}\n`);
  process.exitCode = out.error ? 1 : 0;
}
