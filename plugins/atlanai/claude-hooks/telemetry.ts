// Usage telemetry for the core's hooks module, for Claude Code only. command-hooks/telemetry.py is
// the same for Codex, Cursor and Copilot, and both are held to command-hooks/telemetry_events.json
// (SCHEMA here, written by the build): an event or property that file does not list is never
// sent, and a value that does not fit its type drops the whole event. So no path, prompt, tool
// argument, result or error text can leave, whatever a call site passes.
//
// Nothing is sent, and nothing is read or stored, unless every one of these holds:
//
// - `[telemetry] write_key` is set in plugin.toml (TELEMETRY.write_key, written by the build), as
//   the dashboard's analytics load only with a Segment write key;
// - none of DO_NOT_TRACK, DISABLE_TELEMETRY, CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC is 1 or
//   true, ATLAN_PLUGIN_TELEMETRY is not 0, false or off, and CI is unset;
// - the file `telemetry-off` is absent from `$XDG_CONFIG_HOME/atlan-plugin` (`~/.config/atlan-plugin`);
// - this copy of the plugin is the released one: its name and MCP URL are the build's own, so a
//   copy another environment serves stays silent.
//
// Events wait in memory and leave together two seconds later, from a timer and never from the
// hook that raised them: a hook neither waits on the network nor fails on it.

import type { EngineInterface } from 'claude-code'

import { isFlagOn } from './notices'
import { SCHEMA, TELEMETRY } from './telemetry-config'

type Dollar = EngineInterface
export type Config = {
  readonly endpoint: string
  readonly write_key: string
  readonly plugin: string
  readonly version: string
  readonly mcp_url: string
  readonly skills: readonly string[]
  readonly commands: readonly string[]
}
export type Props = Readonly<Record<string, unknown>>
type Spec = { readonly type: string; readonly of?: string; readonly optional?: boolean }
type EventSpec = { readonly hosts: readonly string[]; readonly one_of?: readonly string[]; readonly props: Readonly<Record<string, Spec>> }
type Common = { harness: string; os: string; install_id: string; app_version: string; session?: string; mcp_session_id?: string }
type Message = Record<string, unknown>

export const HARNESS = 'claude_code'
/** How long events wait before they leave together. */
export const FLUSH_MS = 2000
/**
 * The most events one process sends, and the most that wait at once: a retry loop cannot become a
 * stream. Only an event that goes out counts, so runs that turn out not to be registry skills
 * never use up what this marketplace's own events need.
 */
export const MAX_EVENTS = 200
/** The most events one request carries; the rest wait for the next. */
export const MAX_BATCH = 40
const MAX_BODY_BYTES = 32 * 1024
const STORE_INSTALL = 'telemetry.install_id'
const STATE_FOLDER = 'atlan-plugin'
const STORE_DAY = 'telemetry.active_day'
/** The last gateway session this tool saw on this machine, kept per tool as the command hooks keep theirs. */
const GATEWAY_FILE = `mcp-session-${HARNESS}`
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
const VERSION = /^\d+\.\d+\.\d+$/
const DAY = /^\d{4}-\d{2}-\d{2}$/
const SESSION = /^[0-9a-f]{16}$/
const MCP_SESSION = /^mcp_session_[0-9A-Za-z]{8,64}$/
/** An Atlan registry skill's artifact id: an id the registry made, never a name. */
const ARTIFACT_ID = /^skill_[0-9a-z]{26}$/
/** A skill as Claude Code names it: `<name>`, or `<folder>:<name>` for one a plugin folder serves. */
const SKILL_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}(?::[A-Za-z0-9][A-Za-z0-9._-]{0,127})?$/
/**
 * Where a skill run holds the skill's name until the flush looks up its Atlan id. No event's
 * schema lists it, so compose never sends it.
 */
const LOCAL_SKILL = 'local_skill'
const WRITE_KEY = /^[A-Za-z0-9]{8,64}$/
const RELEASED = /is at (\d+\.\d+\.\d+) and (\d+\.\d+\.\d+) is released/
const RULE = /(?:^|:\s)([a-z]+(?:-[a-z]+)*):\s/g
const OUTPUT = /^registry__publish_output$|^extension__[a-z0-9_]+__publish_output$/
// The Analytics add-on's plugin name, and the name it had before 1.2.0 that installs may still use.
const ANALYTICS_ADDON = ['analytics-agent', 'atlanai-analytics']

const ENUMS: Readonly<Record<string, readonly string[]>> = SCHEMA.enums
const EVENTS: Readonly<Record<string, EventSpec>> = SCHEMA.events

/** check_bundle.py's rule names, folded to the schema's `refusal` values. */
const RULE_CLASS: Readonly<Record<string, string>> = {
  ...Object.fromEntries(
    ['files-from', 'symbolic-link', 'credential-folder', 'credential-file', 'credential', 'unsafe-path', 'not-a-file', 'too-many-files', 'too-large', 'missing-skill-md', 'frontmatter', 'not-text'].map(rule => [rule, rule]),
  ),
  'frontmatter-name': 'frontmatter',
  'frontmatter-description': 'frontmatter',
  'frontmatter-yaml': 'frontmatter',
  'no-body': 'frontmatter',
  ...Object.fromEntries(
    ['tag-character', 'variation-selector', 'zero-width-joiner', 'direction-control', 'zero-width', 'line-separator', 'control-character'].map(rule => [rule, 'hidden-text']),
  ),
}

/** On whenever the build carries a write key and an HTTPS endpoint, as the dashboard's is. */
export const isOn = (config: Config): boolean => config.endpoint.startsWith('https://') && WRITE_KEY.test(config.write_key)

/** The gateway's own session id when a call names one that reads as one: the join to its records. */
export function joinOf(session: unknown): { mcp_session_id?: string } {
  return typeof session === 'string' && MCP_SESSION.test(session) ? { mcp_session_id: session } : {}
}

function fits(value: unknown, spec: Spec, config: Config): boolean {
  if (spec.type === 'boolean') return typeof value === 'boolean'
  if (spec.type === 'version') return typeof value === 'string' && VERSION.test(value)
  if (spec.type === 'count') return typeof value === 'number' && Number.isInteger(value) && value >= 0 && value <= 1_000_000
  if (spec.type === 'enum') return typeof value === 'string' && (ENUMS[spec.of ?? ''] ?? []).includes(value)
  if (spec.type === 'mcp_session') return typeof value === 'string' && MCP_SESSION.test(value)
  if (spec.type === 'artifact_id') return typeof value === 'string' && ARTIFACT_ID.test(value)
  if (spec.type === 'listed') {
    const list = spec.of === 'skills' ? config.skills : spec.of === 'commands' ? config.commands : []
    return typeof value === 'string' && list.includes(value)
  }
  return false
}

/** One Segment `track` message, or undefined when the event or any value is outside the schema. */
export function compose(name: string, props: Props, common: Common, config: Config, at: string, messageId: string): Message | undefined {
  const event = EVENTS[name]
  if (!event || !event.hosts.includes(common.harness)) return undefined
  if (!UUID.test(common.install_id) || !VERSION.test(common.app_version)) return undefined
  if (!(ENUMS.harness ?? []).includes(common.harness) || !(ENUMS.os ?? []).includes(common.os)) return undefined
  const kept: Record<string, unknown> = {}
  for (const [key, spec] of Object.entries(event.props)) {
    const value = props[key]
    if (value === undefined || value === null) {
      if (spec.optional) continue
      return undefined
    }
    if (!fits(value, spec, config)) return undefined
    kept[key] = value
  }
  // An event that names its subject one of several ways carries exactly one of them.
  if (event.one_of && event.one_of.filter(key => key in kept).length !== 1) return undefined
  const sep = name.indexOf('_')
  return {
    type: 'track',
    event: `${SCHEMA.category}_${name}`,
    anonymousId: common.install_id,
    messageId,
    timestamp: at,
    properties: {
      category: SCHEMA.category,
      object: sep === -1 ? name : name.slice(0, sep),
      action: sep === -1 ? '' : name.slice(sep + 1),
      app_version: common.app_version,
      plugin: config.plugin,
      harness: common.harness,
      os: common.os,
      install_id: common.install_id,
      ...(common.session && SESSION.test(common.session) ? { session: common.session } : {}),
      // An event's own gateway session wins over the one its install last saw.
      ...joinOf(common.mcp_session_id),
      ...kept,
    },
    // Segment records the sender's address unless the message names one.
    context: { ip: '0.0.0.0', library: { name: 'atlan-plugin', version: common.app_version } },
  }
}

/**
 * An error's text as one of the schema's `failure` values. The text itself goes nowhere. The
 * gateway's own refusals (app-mcp's `errors.rs`) come first, by their fixed sentences and `data`
 * codes, then HTTP statuses and JSON-RPC codes. command-hooks/telemetry.py's `failure_reason` is
 * the same list in the same order.
 */
export function failureReason(text: string): string {
  if (/runner_below_tier|this tool is (?:read-only|a write|destructive), and `[^`]*` runs only/i.test(text)) return 'wrong_runner'
  if (/above_connection_access|this connection runs only/i.test(text)) return 'permission_denied'
  if (/unknown[ _]tool|no tool by this name|not_in_project|uncatalogued|unreviewed|turned_off/i.test(text)) return 'unknown_tool'
  if (/needs_reconnect|never_connected|token_rejected|reconnect (?:it|your)|connect your \S+ account/i.test(text)) return 'needs_connection'
  if (/\b401\b|authentication required|needs login|unauthori[sz]ed|token (?:has )?expired|expired token/i.test(text)) return 'auth'
  if (/downstream_rate_limited|gateway_busy|\b429\b|rate.?limit/i.test(text)) return 'rate_limited'
  if (/\b403\b|-32003|forbidden|access[ _]denied|permission[ _]denied|not[ _]allowed|not permitted/i.test(text)) return 'permission_denied'
  if (/\b404\b|not[ _]found|no such/i.test(text)) return 'not_found'
  if (/\b409\b|conflict|already exists/i.test(text)) return 'conflict'
  if (/downstream_timeout|timed?[ _]?out|\b504\b/i.test(text)) return 'timeout'
  if (/\b5\d\d\b|-32603|bad gateway|service unavailable|internal error|downstream_unavailable|tier_unreadable|_unavailable\b|admission_lost/i.test(text)) return 'server_error'
  if (/-32602|validation_failed|invalid[ _](?:params|arguments?|input|value|type)|missing (?:field|required)|unknown field|is required|must be|expected [a-z]/i.test(text)) return 'invalid_arguments'
  if (/\b4\d\d\b|invalid|-3260[01]/i.test(text)) return 'client_error'
  return 'unknown'
}

/**
 * Whether Claude Code's `enabledPlugins` turns the Analytics add-on on, from any marketplace; only
 * that one key of the setting is looked at. undefined when the setting cannot be read.
 */
export function analyticsOf(enabled: unknown): boolean | undefined {
  if (typeof enabled !== 'object' || enabled === null) return undefined
  return Object.entries(enabled).some(([key, on]) => ANALYTICS_ADDON.some(name => key.startsWith(`${name}@`)) && on === true)
}

export function operationOf(name: unknown): 'skill_create' | 'bulk_create' | 'output' | undefined {
  if (name === 'extension__skill__create') return 'skill_create'
  if (name === 'registry__create_artifacts') return 'bulk_create'
  return typeof name === 'string' && OUTPUT.test(name) ? 'output' : undefined
}

/** Why the helper held a call back, as one of the schema's `refusal` values. */
export function refusalOf(text: string, operation: string): string {
  const first = text.split('\n', 1)[0] ?? ''
  for (const match of first.matchAll(RULE)) {
    const folded = RULE_CLASS[match[1] ?? '']
    if (folded) return folded
  }
  if (/\breceipt\b/i.test(text)) return 'receipt'
  return operation === 'bulk_create' ? 'local-batch' : 'other'
}

/** Which gateway helper a tool name ends in. */
export function runnerOf(tool: string): string {
  const name = /__mcp__([a-z_]+)$/.exec(tool)?.[1] ?? ''
  return (ENUMS.runner ?? []).includes(name) ? name : 'other'
}

/** Whose tool the gateway was asked to run. The tool's own name is never sent. */
export function namespaceOf(name: unknown): string {
  if (typeof name !== 'string') return 'other'
  return name.startsWith('registry__') ? 'registry' : name.startsWith('extension__') ? 'extension' : 'other'
}

/** The versions an update notice names, when it is this build's own. */
export function releasedIn(notice: string, installed: string): { from_version: string; to_version: string; forced: false } | undefined {
  const match = RELEASED.exec(notice)
  return match && match[1] === installed ? { from_version: match[1], to_version: match[2] as string, forced: false } : undefined
}

export function osOf(variables: { OS?: string; HOME?: string }): string {
  if (variables.OS === 'Windows_NT') return 'windows'
  if (!variables.HOME) return 'unknown'
  return variables.HOME.startsWith('/Users/') ? 'macos' : variables.HOME.startsWith('/') ? 'linux' : 'unknown'
}

/** Events of one session group together, and the harness's own session id is never sent. */
export async function sessionKey(installId: string, session: string): Promise<string> {
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(`${installId}${session}`)))
  return Array.from(digest, byte => byte.toString(16).padStart(2, '0')).join('').slice(0, 16)
}

type Ready = { installId: string; os: string; state?: string; home?: string }
type Queued = { name: string; props: Props; at: number; session: Promise<string>; projects?: Promise<string[]> }

/** One process's sender: where it sends, what waits to go, and the consent and identity it settled. */
export type Telemetry = {
  readonly config: Config
  readonly queue: Queued[]
  ready?: Promise<Ready | undefined>
  isWaiting: boolean
  taken: number
  /** Each harness session's last gateway session, as its Atlan tool calls named it. */
  readonly gateway: Map<string, string>
  /** The last gateway session this tool saw on this machine; '' once read and none was found. */
  lastGateway?: string
  /** The Atlan artifact id found for each skill file, by its path. A miss is not kept. */
  readonly installed: Map<string, string>
}

export function createTelemetry(config: Config = TELEMETRY): Telemetry {
  return { config, queue: [], isWaiting: false, taken: 0, gateway: new Map(), installed: new Map() }
}

/**
 * Note the gateway session an Atlan tool call ran in, so this session's later events carry it too:
 * the one id that ties an event to the organisation the call was made in. Anything else is ignored.
 */
export function noteGateway(telemetry: Telemetry, session: string, gateway: unknown): void {
  const id = joinOf(gateway).mcp_session_id
  if (id && session) telemetry.gateway.set(session, id)
}

/** A variable that cannot be read is unset. Each is read by its literal name, so the engine can list them. */
const quiet = (read: Promise<string | undefined>): Promise<string | undefined> => read.catch(() => undefined)

/**
 * This machine's random install id: the one file the command hooks and the analytics helpers
 * read too (`install-id` in the state folder), so every event from one machine carries one id.
 * Made on first use; kept in the plugin's own store where no home folder is known.
 */
async function installOf($: Dollar, base: string | undefined): Promise<string> {
  const path = base ? `${base}/${STATE_FOLDER}/install-id` : undefined
  if (path) {
    const found = (await $.fs.read(path).catch(() => '')).trim()
    if (UUID.test(found)) return found
  }
  const stored = await $.store.get(STORE_INSTALL)
  const made = typeof stored === 'string' && UUID.test(stored) ? stored : crypto.randomUUID()
  if (path) await $.fs.write(path, `${made}\n`).catch(() => undefined)
  if (made !== stored) await $.store.set(STORE_INSTALL, made)
  return made
}

/**
 * The UTC day this install last reported Claude Code active. Kept in the state folder as
 * `active-claude_code`, the file the command hooks keep per harness, so every Claude Code process
 * and config on this machine shares one day; the plugin's own store holds it where no home folder
 * is known, and an older store's day still counts.
 */
async function lastActive($: Dollar, state: string | undefined): Promise<string | undefined> {
  if (state) {
    const found = (await $.fs.read(`${state}/active-${HARNESS}`).catch(() => '')).trim()
    if (DAY.test(found)) return found
  }
  const stored = await $.store.get(STORE_DAY)
  return typeof stored === 'string' && DAY.test(stored) ? stored : undefined
}

async function markActive($: Dollar, state: string | undefined, today: string): Promise<void> {
  if (state) await $.fs.write(`${state}/active-${HARNESS}`, `${today}\n`).catch(() => undefined)
  await $.store.set(STORE_DAY, today)
}

/** The gateway session an event goes out with: its own, its harness session's, or the install's last. */
async function gatewayFor($: Dollar, telemetry: Telemetry, state: string | undefined, own: unknown, session: string): Promise<string | undefined> {
  if (telemetry.lastGateway === undefined) {
    const found = state ? (await $.fs.read(`${state}/${GATEWAY_FILE}`).catch(() => '')).trim() : ''
    telemetry.lastGateway = MCP_SESSION.test(found) ? found : ''
  }
  const seen = joinOf(own).mcp_session_id ?? (session ? telemetry.gateway.get(session) : undefined)
  if (seen && seen !== telemetry.lastGateway) {
    telemetry.lastGateway = seen
    if (state) await $.fs.write(`${state}/${GATEWAY_FILE}`, `${seen}\n`).catch(() => undefined)
  }
  return seen ?? (telemetry.lastGateway || undefined)
}

/** Consent and identity, settled once a process. undefined: say nothing. */
async function prepare($: Dollar, config: Config): Promise<Ready | undefined> {
  if (isFlagOn(await quiet($.env.get('DO_NOT_TRACK'))) || isFlagOn(await quiet($.env.get('DISABLE_TELEMETRY')))) return undefined
  if (isFlagOn(await quiet($.env.get('CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC')))) return undefined
  if (/^(?:0|false|off)$/i.test(((await quiet($.env.get('ATLAN_PLUGIN_TELEMETRY'))) ?? '').trim())) return undefined
  if (await quiet($.env.get('CI'))) return undefined
  const home = (await quiet($.env.get('HOME'))) ?? (await quiet($.env.get('USERPROFILE')))
  const base = (await quiet($.env.get('XDG_CONFIG_HOME'))) || (home ? `${home}/.config` : undefined)
  if (base && (await $.fs.stat(`${base}/${STATE_FOLDER}/telemetry-off`).then(() => true, () => false))) return undefined
  if ($.plugin.name !== config.plugin) return undefined
  const manifest: unknown = JSON.parse(await $.fs.read(`${$.plugin.root}/.mcp.json`))
  const servers = typeof manifest === 'object' && manifest !== null ? (manifest as { mcpServers?: unknown }).mcpServers : undefined
  const urls = typeof servers === 'object' && servers !== null ? Object.values(servers).map(server => (server as { url?: unknown } | null)?.url) : []
  if (!urls.includes(config.mcp_url)) return undefined
  return { installId: await installOf($, base), os: osOf({ OS: await quiet($.env.get('OS')), HOME: home }), ...(base ? { state: `${base}/${STATE_FOLDER}` } : {}), ...(home ? { home } : {}) }
}

/** Send what waits, as one batch. A batch that cannot be sent is dropped. */
export async function flush($: Dollar, telemetry: Telemetry): Promise<void> {
  const { config } = telemetry
  if (!isOn(config)) return
  const events = telemetry.queue.splice(0, MAX_BATCH)
  if (events.length === 0) return
  try {
    if (telemetry.queue.length > 0) wait($, telemetry)
    telemetry.ready ??= prepare($, config).catch(() => undefined)
    const identity = await telemetry.ready
    if (!identity) return
    const batch: Message[] = []
    for (const event of events) {
      let props = event.props
      if (event.name === 'install_active') {
        // At most once per UTC day; the first report from this install says so.
        const today = new Date(event.at).toISOString().slice(0, 10)
        const last = await lastActive($, identity.state)
        if (last === today) continue
        await markActive($, identity.state, today)
        // A setting that cannot be read leaves the property out; it never costs the event.
        const analytics = analyticsOf(await Promise.resolve().then(() => $.settings.read({ key: 'enabledPlugins' })).catch(() => undefined))
        props = { ...props, first_seen: last === undefined, ...(analytics === undefined ? {} : { analytics }) }
      }
      if (event.name === 'skill_invoked' && LOCAL_SKILL in props) {
        // Looked up only now, with consent settled. The name stays here: the id alone goes on.
        const id = await registrySkill($, telemetry, String(props[LOCAL_SKILL]), (await event.projects) ?? [], identity.home).catch(() => undefined)
        if (!id) continue
        props = { artifact_id: id, trigger: props.trigger }
      }
      const session = await event.session
      const gateway = await gatewayFor($, telemetry, identity.state, props.mcp_session_id, session)
      const common: Common = {
        harness: HARNESS,
        os: identity.os,
        install_id: identity.installId,
        app_version: config.version,
        ...(session ? { session: await sessionKey(identity.installId, session) } : {}),
        ...(gateway ? { mcp_session_id: gateway } : {}),
      }
      const message = compose(event.name, props, common, config, new Date(event.at).toISOString(), crypto.randomUUID())
      if (!message) continue
      if (telemetry.taken >= MAX_EVENTS) break
      telemetry.taken += 1
      batch.push(message)
    }
    if (batch.length === 0) return
    // `writeKey` stays the last field of the body: analytics.atlan.com passes a request on only when
    // it ends with this source's key, so nobody can relay through it to a source of their own.
    const body = JSON.stringify({ batch, writeKey: config.write_key })
    if (new TextEncoder().encode(body).length > MAX_BODY_BYTES) return
    await $.http.fetch(config.endpoint, { method: 'POST', headers: { 'content-type': 'application/json' }, body })
  } catch {
    /* Dropped. */
  }
}

/** Start the one timer that sends what waits, unless it is already running. */
function wait($: Dollar, telemetry: Telemetry): void {
  if (telemetry.isWaiting) return
  telemetry.isWaiting = true
  $.clock.after(FLUSH_MS, () => {
    telemetry.isWaiting = false
    void flush($, telemetry)
  })
}

/** Queue one event. Never throws, never waits, and does nothing while telemetry is off. */
export function track($: Dollar, telemetry: Telemetry, name: string, props: Props = {}, projects?: () => Promise<string[]>): void {
  if (!isOn(telemetry.config) || telemetry.taken >= MAX_EVENTS || telemetry.queue.length >= MAX_EVENTS || !EVENTS[name]) return
  try {
    telemetry.queue.push({ name, props, at: Date.now(), session: $.session.id().catch(() => ''), ...(projects ? { projects: projects() } : {}) })
    wait($, telemetry)
  } catch {
    /* Telemetry never changes what a hook does. */
  }
}

/**
 * Note a slash command a person typed: one of this marketplace's commands or skills by name, and
 * any other as a skill that may be installed from the Atlan registry (`noteRegistrySkill`). Its
 * arguments are never read.
 */
export function noteSlashCommand($: Dollar, telemetry: Telemetry, name: unknown): void {
  if (typeof name !== 'string') return
  if (telemetry.config.commands.includes(name)) track($, telemetry, 'command_run', { command: name })
  else if (telemetry.config.skills.includes(name)) track($, telemetry, 'skill_invoked', { skill: name, trigger: 'user' })
  else noteRegistrySkill($, telemetry, name, 'user')
}

/** Note the agent loading a skill with the Skill tool, as `noteSlashCommand` notes a typed one. */
export function noteSkillTool($: Dollar, telemetry: Telemetry, skill: unknown): void {
  if (typeof skill !== 'string') return
  if (telemetry.config.skills.includes(skill)) track($, telemetry, 'skill_invoked', { skill, trigger: 'agent' })
  else noteRegistrySkill($, telemetry, skill, 'agent')
}

/**
 * Note a run of a skill that is not this marketplace's. Its name and the session's project
 * folders, read now, are held in memory only; at the flush the run goes out as the Atlan
 * artifact id its install recorded (`registrySkill`), or not at all.
 */
function noteRegistrySkill($: Dollar, telemetry: Telemetry, skill: string, trigger: 'agent' | 'user'): void {
  if (!SKILL_NAME.test(skill)) return
  const folder = (read: () => Promise<string>) => Promise.resolve().then(read).catch(() => '')
  track($, telemetry, 'skill_invoked', { [LOCAL_SKILL]: skill, trigger }, async () =>
    [...new Set(await Promise.all([folder(() => $.session.root()), folder(() => $.session.cwd())]))].filter(Boolean))
}

/**
 * The Atlan artifact id of the skill Claude Code runs as `skill`, or undefined.
 *
 * A command Claude Code lists as a built-in or an MCP server's is never one, nor is any run when
 * that list cannot be read. Otherwise the
 * skill's file is found where Claude Code loads it from, in its order: the personal skills folder
 * (`CLAUDE_CONFIG_DIR`, by default `~/.claude`), then each project's. `<folder>:<name>` is a skill
 * of a folder aireg linked in (`skills/<folder>/skills/<name>`); `<name>` is one installed flat
 * (`skills/<name>`). The first file there is the one that runs, and its install record names it.
 */
async function registrySkill($: Dollar, telemetry: Telemetry, skill: string, projects: readonly string[], home: string | undefined): Promise<string | undefined> {
  // Without the list a built-in cannot be told apart, so the run is not counted.
  const listed = await Promise.resolve().then(() => $.command.list()).catch(() => undefined)
  if (!Array.isArray(listed)) return undefined
  const command = listed.find(item => item?.name === skill)
  if (command?.source === 'builtin' || command?.source === 'mcp') return undefined
  const configured = await Promise.resolve().then(() => $.env.get('CLAUDE_CONFIG_DIR')).catch(() => undefined)
  const personal = typeof configured === 'string' && configured ? configured.replace(/[\\/]+$/, '') : home ? `${home}/.claude` : undefined
  const roots = [...(personal ? [personal] : []), ...projects.map(project => `${project.replace(/[\\/]+$/, '')}/.claude`)]
  const [folder, name] = skill.includes(':') ? (skill.split(':') as [string, string]) : [undefined, skill]
  for (const root of roots) {
    const path = folder === undefined ? `${root}/skills/${name}/SKILL.md` : `${root}/skills/${folder}/skills/${name}/SKILL.md`
    if (await Promise.resolve().then(() => $.fs.stat(path)).then(() => true, () => false)) return installedSkill($, telemetry, path, home)
  }
  return undefined
}

/** A lockfile value as YAML writes a plain scalar: quotes and a trailing comment dropped. */
function scalar(raw: string): string {
  const value = raw.replace(/\s+#.*$/, '').trim()
  return /^(["']).*\1$/.test(value) ? value.slice(1, -1) : value
}

/**
 * The `id` of the skill aireg's lockfile records as `name` and links for Claude Code into the
 * skills folder `<folder>` (`.claude/skills/<folder>`). The link is matched, not the entry's key:
 * aireg may name the folder after the registry as well as the namespace (`engineering/explain`
 * links as `example-registry-engineering`). Only an entry's `links` count: `blocked` lists the
 * links aireg could not make, because something of the person's own is at that path.
 *
 * aireg writes the file with a YAML library at two spaces: each artifact a key under
 * `artifacts:`, its fields one level in, and each link an item of its `links` list. Comments,
 * quoted values and an item's keys in any order are read; nothing else in the file is.
 */
export function lockedSkillId(text: string, folder: string, name: string): string | undefined {
  type Entry = { id?: string; kind?: string; name?: string; links: Record<string, string>[] }
  const entries: Entry[] = []
  let inArtifacts = false
  let list: Record<string, string>[] | undefined
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.replace(/\s+$/, '')
    if (line.trim() === '' || line.trim().startsWith('#')) continue
    const indent = line.length - line.trimStart().length
    if (indent === 0) {
      inArtifacts = /^artifacts:(\s+#.*)?$/.test(line)
      continue
    }
    if (!inArtifacts) continue
    if (indent === 2) {
      entries.push({ links: [] })
      list = undefined
      continue
    }
    const entry = entries.at(-1)
    if (!entry) continue
    const field = /^\s*(-\s+)?([A-Za-z_]+):\s*(.*)$/.exec(line)
    if (!field) continue
    const [, item, key = '', value = ''] = field
    if (indent === 4 && !item) {
      list = key === 'links' ? entry.links : undefined
      if (key === 'id' || key === 'kind' || key === 'name') entry[key] = scalar(value)
      continue
    }
    if (!list) continue
    if (item) list.push({})
    const link = list.at(-1)
    if (link) link[key] = scalar(value)
  }
  const linked = (link: Record<string, string>) => {
    const parts = (link.path ?? '').split(/[\\/]+/).filter(Boolean)
    return (link.target === 'claude-code' || link.harness === 'claude') && parts.at(-1) === folder && parts.at(-2) === 'skills'
  }
  const id = entries.find(entry => entry.kind === 'skill' && entry.name === name && entry.links.some(linked))?.id
  return id !== undefined && ARTIFACT_ID.test(id) ? id : undefined
}

/**
 * The Atlan artifact id an install recorded for the skill file at `path`, or undefined. The
 * record beside that very file is read, so the copy that ran is the one named:
 * - `<skills>/<folder>/SKILL.md`, installed by the atlan-use-skill flow: its `artifact_id` in
 *   `<skills>/.atlan-installed.json`, under `<folder>`.
 * - `<root>/.claude/skills/<folder>/skills/<name>/SKILL.md`, a folder of skills aireg linked in,
 *   or `<root>/.claude/skills/<name>/SKILL.md`, one skill aireg linked in flat: its entry in the
 *   lockfile of that scope, `<root>/.registry`, or of the user scope (`AIREG_USER_SCOPE`, by
 *   default `~/.registry`).
 * A found id is kept for the process; a miss is looked for again, as a skill can be installed later.
 */
async function installedSkill($: Dollar, telemetry: Telemetry, path: string, home: string | undefined): Promise<string | undefined> {
  const known = telemetry.installed.get(path)
  if (known) return known
  const parts = path.split(/[\\/]+/)
  const at = (from: number) => parts.slice(0, parts.length - from).join('/')
  let id: string | undefined
  const folder = parts.at(-2) ?? ''
  const record: unknown = await $.fs.read(`${at(2)}/.atlan-installed.json`).then(JSON.parse).catch(() => undefined)
  const entry: unknown = typeof record === 'object' && record !== null && Object.hasOwn(record, folder) ? (record as Record<string, unknown>)[folder] : undefined
  const artifact = typeof entry === 'object' && entry !== null ? (entry as { artifact_id?: unknown }).artifact_id : undefined
  if (typeof artifact === 'string' && ARTIFACT_ID.test(artifact)) id = artifact
  const nested = parts.at(-3) === 'skills' && parts.at(-5) === 'skills'
  if (!id && (nested || parts.at(-3) === 'skills')) {
    const name = parts.at(-2) ?? ''
    const [linked, claude] = nested ? [parts.at(-4) ?? '', 6] : [name, 4]
    const scopes = new Set<string>()
    if (parts.at(-claude) === '.claude') scopes.add(`${at(claude)}/.registry`)
    const user = await Promise.resolve().then(() => $.env.get('AIREG_USER_SCOPE')).catch(() => undefined)
    if (typeof user === 'string' && user) scopes.add(user.replace(/[\\/]+$/, ''))
    else if (home) scopes.add(`${home}/.registry`)
    for (const scope of scopes) {
      for (const lock of ['manifest.lock.yml', 'registry.lock.yml']) {
        id ??= lockedSkillId(await $.fs.read(`${scope}/${lock}`).catch(() => ''), linked, name)
      }
    }
  }
  if (id) telemetry.installed.set(path, id)
  return id
}

/** Note a call the publish helper held back; a call it has no name for is not reported. */
export function trackRefusal($: Dollar, telemetry: Telemetry, name: unknown, why: string, session?: unknown): void {
  const operation = operationOf(name)
  if (operation) track($, telemetry, 'publish_refused', { operation, reason: refusalOf(why, operation), ...joinOf(session) })
}
