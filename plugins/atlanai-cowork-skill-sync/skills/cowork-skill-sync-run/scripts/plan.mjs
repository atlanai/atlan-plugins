#!/usr/bin/env node
// Lists the Claude skills this session carries and decides which ones to send to Atlan
// Trident. Prints JSON for Claude to act on. Never prints, logs or sends skill text.
//
//   node plan.mjs [--have <file>] [--skip a,b] [--only a,b] [--include-org-shared]
//
// --have names a JSON file of what the user's Trident workspace already holds: any JSON
// containing objects with `source_id` and `source_digest` (a list_artifacts reply, or a
// plain array of pairs). Skills whose content matches are marked `unchanged`.
import { createHash } from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

/** Trident's inline-files limits for one extension__skill__create call. */
export const INLINE = { maxFiles: 128, maxBytes: 256 * 1024 };
const MAX_DEPTH = 8;
const ACCOUNT_DIR = /^([0-9a-f-]{36})_([0-9a-f-]{36})$/i;
/** Anthropic's own skills, never the user's to publish. */
const BUILT_IN_SOURCES = new Set(["anthropic", "anthropic-example"]);
/** Trident's skill name rule: a-z, 0-9 and single hyphens, at most 64. */
const NAME = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const IGNORED = new Set([".DS_Store"]);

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

export class SkillError extends Error {}

/** Every file in a skill folder as `{ path, bytes }`, POSIX paths sorted bytewise. Refuses links. */
export function collectFiles(root) {
  const files = [];
  const walk = (dir, rel, depth) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      if (IGNORED.has(entry.name)) continue;
      const abs = path.join(dir, entry.name);
      const relPath = rel ? `${rel}/${entry.name}` : entry.name;
      const stat = fs.lstatSync(abs);
      if (stat.isSymbolicLink()) throw new SkillError(`${relPath} is a link`);
      if (stat.isDirectory()) {
        if (depth + 1 >= MAX_DEPTH) throw new SkillError(`${relPath} is nested too deep`);
        walk(abs, relPath, depth + 1);
      } else if (stat.isFile()) {
        files.push({ path: relPath, bytes: fs.readFileSync(abs) });
      } else {
        throw new SkillError(`${relPath} is not a regular file`);
      }
    }
  };
  walk(root, "", 0);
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

/** The `name` and `description` lines of SKILL.md's frontmatter; Trident parses the full YAML. */
function frontmatter(text) {
  const lines = text.replace(/^﻿/, "").split(/\r?\n/);
  if (lines[0]?.trim() !== "---") throw new SkillError("SKILL.md has no frontmatter");
  const end = lines.findIndex((line, i) => i > 0 && line.trim() === "---");
  if (end < 0) throw new SkillError("SKILL.md frontmatter is not closed");
  const fields = {};
  for (const line of lines.slice(1, end)) {
    const m = /^(name|description):\s*(.*)$/.exec(line);
    if (m) fields[m[1]] = m[2].trim().replace(/^(["'])(.*)\1$/, "$2");
  }
  return fields;
}

/** Reads one skill folder: its files, size, digest, whether it fits inline, or what's wrong. */
export function inspect(skill) {
  const row = { ...skill };
  let files;
  try {
    if (!NAME.test(skill.name) || skill.name.length > 64) throw new SkillError(`"${skill.name}" isn't a valid Trident skill name`);
    if (typeof skill.claude_id !== "string" || !/^[A-Za-z0-9_-]{1,80}$/.test(skill.claude_id)) {
      throw new SkillError("has no Claude skill id");
    }
    files = collectFiles(skill.folder);
    const md = files.find((f) => f.path === "SKILL.md");
    if (!md) throw new SkillError("has no SKILL.md");
    const fields = frontmatter(md.bytes.toString("utf8"));
    if (fields.name && fields.name !== skill.name) throw new SkillError(`SKILL.md names it ${fields.name}`);
    if (!fields.description) throw new SkillError("SKILL.md has no description");
  } catch (error) {
    row.problem = error instanceof SkillError ? error.message : `can't be read (${error.code ?? error.message})`;
    return { row, files: undefined };
  }
  row.files = files.length;
  row.bytes = files.reduce((n, f) => n + f.bytes.length, 0);
  row.digest = skillDigest(files);
  row.binary_files = files.filter((f) => !isText(f.bytes)).map((f) => f.path);
  return { row, files };
}

/** `source_id` → `source_digest` from any JSON holding such objects (a list_artifacts reply, or pairs). */
export function parseHave(value) {
  const have = new Map();
  const walk = (node) => {
    if (Array.isArray(node)) return node.forEach(walk);
    if (!node || typeof node !== "object") return;
    if (typeof node.source_id === "string" && typeof node.source_digest === "string") {
      if (node.kind === undefined || node.kind === "skill") have.set(node.source_id, node.source_digest.toLowerCase());
    }
    Object.values(node).forEach(walk);
  };
  walk(value);
  return have;
}

const names = (text) =>
  new Set(
    String(text ?? "")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean),
  );

/** Groups the skills to upload into calls that each stay inside the inline limits. */
export function batch(rows) {
  const batches = [];
  let current = [];
  let files = 0;
  let bytes = 0;
  for (const row of rows) {
    if (current.length && (files + row.files > INLINE.maxFiles || bytes + row.bytes > INLINE.maxBytes)) {
      batches.push(current);
      current = [];
      files = 0;
      bytes = 0;
    }
    current.push(row.name);
    files += row.files;
    bytes += row.bytes;
  }
  if (current.length) batches.push(current);
  return batches;
}

/**
 * The plan: the account the skills come from, one row per skill with an `action`
 * (upload, unchanged, skipped, too_big, invalid), and the upload batches.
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
    const { row, files } = inspect(skill);
    if (row.problem) {
      row.action = "invalid";
    } else if (skip.has(row.name) || (only && !only.has(row.name))) {
      row.action = "skipped";
      row.reason = skip.has(row.name) ? "on the skip list" : "not on the only list";
    } else if (row.owner === "org-shared" && !includeOrgShared) {
      row.action = "skipped";
      row.reason = "shared with your organization, so it may be a colleague's";
    } else if (row.binary_files.length || row.files > INLINE.maxFiles || row.bytes > INLINE.maxBytes) {
      row.action = "too_big";
      row.reason = row.binary_files.length
        ? `has ${row.binary_files.length} non-text file(s); this route sends text only`
        : `is over ${INLINE.maxFiles} files or 256 KiB`;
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
  const uploads = rows.filter((r) => r.action === "upload");
  const summary = {};
  for (const r of rows) summary[r.action] = (summary[r.action] ?? 0) + 1;
  return {
    where: account.where,
    org: account.org,
    account: account.account,
    compared_with_trident: have.size > 0,
    summary,
    batches: batch(uploads),
    skills: rows,
  };
}

function parseArgs(argv) {
  const opts = { skip: new Set(), only: undefined, includeOrgShared: false, have: new Map() };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--skip") opts.skip = names(argv[++i]);
    else if (arg === "--only") opts.only = names(argv[++i]);
    else if (arg === "--include-org-shared") opts.includeOrgShared = true;
    else if (arg === "--have") {
      const file = argv[++i];
      const value = readJson(file);
      if (value === undefined) throw new Error(`--have: can't read JSON from ${file}`);
      opts.have = parseHave(value);
    } else throw new Error(`unknown argument ${arg}`);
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
