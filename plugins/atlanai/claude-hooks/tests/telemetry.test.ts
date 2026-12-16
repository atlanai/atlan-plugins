import type { EngineInterface } from 'claude-code'
import { describe, expect, test } from 'claude-code/testing'

import { FLUSH_MS, MAX_BATCH, MAX_EVENTS, analyticsOf, compose, createTelemetry, failureReason, isOn, joinOf, lockedSkillId, namespaceOf, noteSkillLoad, noteSkillTool, noteSlashCommand, noteGateway, operationOf, osOf, flush, refusalOf, releasedIn, runnerOf, sessionKey, track, type Config } from '../telemetry'
import { SCHEMA, TELEMETRY } from '../telemetry-config'

const ENDPOINT = 'https://telemetry.example/v1/batch'
const INSTALL = '0b0e7a52-7d0e-4c1b-9a3e-2f6f1c9d4e10'
const ROOT = '/plugins/atlanai'
// A stand-in key, built here so no key-shaped string is committed.
const KEY = 'test' + 'key' + '12345678'
const ON: Config = { ...TELEMETRY, endpoint: ENDPOINT, write_key: KEY }
const OFF: Config = { ...TELEMETRY, write_key: '' }
const GATEWAY_SESSION = 'mcp_session_01JABCDEFGHJKMNPQRSTVWXYZ0'
const COMMON = { harness: 'claude_code', os: 'macos', install_id: INSTALL, app_version: TELEMETRY.version }
const AT = '2026-11-25T10:00:00.000Z'
const MESSAGE = '11111111-2222-4333-8444-555555555555'

type Sent = { url: string; raw: string; body: { batch: { event: string; anonymousId: string; properties: Record<string, unknown>; context: { ip: string } }[]; writeKey?: string } }

/**
 * The engine as the sender sees it, in memory: an environment, the plugin's own manifest, a store,
 * and a clock whose timers the test fires. Everything the sender asks for is recorded.
 */
function world(options: { variables?: Record<string, string>; files?: Record<string, string>; store?: Record<string, unknown>; settings?: Record<string, unknown>; url?: string; name?: string } = {}) {
  const variables: Record<string, string> = { HOME: '/Users/someone', ...options.variables }
  const files: Record<string, string> = {
    [`${ROOT}/.mcp.json`]: JSON.stringify({ mcpServers: { atlan: { type: 'http', url: options.url ?? TELEMETRY.mcp_url } } }),
    ...options.files,
  }
  const store = new Map<string, unknown>(Object.entries(options.store ?? {}))
  const sent: Sent[] = []
  const asked: string[] = []
  const timers: { ms: number; fn: () => void }[] = []
  const read = async (path: string) => {
    asked.push(path)
    if (!(path in files)) throw new Error(`ENOENT: ${path}`)
    return files[path] as string
  }
  const $ = {
    plugin: { name: options.name ?? TELEMETRY.plugin, root: ROOT },
    env: { get: async (name: string) => (asked.push(`env:${name}`), variables[name]) },
    fs: {
      stat: async (path: string) => ({ kind: 'file', size: (await read(path)).length }),
      read,
      write: async (path: string, text: string) => void (files[path] = text),
    },
    store: { get: async (key: string) => store.get(key), set: async (key: string, value: unknown) => void store.set(key, value) },
    ...(options.settings ? { settings: { read: async ({ key }: { key: string }) => (asked.push(`settings:${key}`), options.settings?.[key]) } } : {}),
    session: { id: async () => 'session-1' },
    clock: { after: (ms: number, fn: () => void) => (timers.push({ ms, fn }), { cancel: () => undefined }) },
    http: {
      fetch: async (url: string, init?: { body?: string }) => {
        sent.push({ url, raw: String(init?.body), body: JSON.parse(String(init?.body)) })
        return { status: 200, ok: true, headers: {}, text: '{"success":true}' }
      },
    },
  } as unknown as EngineInterface
  return { $, sent, asked, timers, store, files }
}

// Each failure kind with the gateway's own wording where it has one (app-mcp, mcp/src/errors.rs);
// tools/tests/test_telemetry.py holds the Python sender to the same cases.
const FAILURE_CASES: readonly (readonly [string, string])[] = [
  ["401 authentication required", 'auth'],
  ["{\"status\":403,\"code\":\"forbidden\"}", 'permission_denied'],
  ["{\"code\":\"not_found\"}", 'not_found'],
  ["JSON-RPC -32003 rate_limited", 'rate_limited'],
  ["HTTP 503 Service Unavailable", 'server_error'],
  ["upstream timed out", 'timeout'],
  ["{\"code\":\"invalid_arguments\"}", 'invalid_arguments'],
  ["MCP error -32602: Not run: this tool is a write, and `mcp__call_read_tool` runs only read-only tools. Retry the same call (same `name`, `arguments` and `session_id`) through `mcp__call_write_tool`.", 'wrong_runner'],
  ["MCP error -32602: Not run: this tool is a write, and this connection runs only read-only tools.", 'permission_denied'],
  ["MCP error -32602: Not run: the registry has no tool by this name. Find the tool with `mcp__search_tools` or `mcp__describe_tools`, then call it by its exact name.", 'unknown_tool'],
  ["MCP error -32602: unknown tool; this server does not offer it. Call tools/list for the tools it has", 'unknown_tool'],
  ["MCP error -32003: Your linear account no longer grants access. Reconnect it to continue.", 'needs_connection'],
  ["MCP error -32603: service unavailable: Not run. The gateway could not look up this tool's permission level just now.", 'server_error'],
  ["{\"code\":\"downstream_timeout\",\"server\":\"linear\",\"retryable\":true}", 'timeout'],
  ["{\"code\":\"gateway_busy\",\"category\":\"capacity\",\"retryable\":true}", 'rate_limited'],
  ["MCP error -32602: `kind` must be one of: metric, sql_query", 'invalid_arguments'],
  ["MCP error -32600: Invalid request", 'client_error'],
  ["boom", 'unknown'],
]

describe('the event schema', () => {
  test('writes a Segment track message in the dashboard’s grammar', () => {
    const message = compose('skill_invoked', { skill: 'atlanai:atlan-continue', trigger: 'agent' }, { ...COMMON, session: 'abcdef0123456789' }, ON, AT, MESSAGE)
    expect(message).toEqual({
      type: 'track',
      event: 'plugin_skill_invoked',
      anonymousId: INSTALL,
      messageId: MESSAGE,
      timestamp: AT,
      properties: {
        category: 'plugin',
        object: 'skill',
        action: 'invoked',
        app_version: TELEMETRY.version,
        plugin: TELEMETRY.plugin,
        harness: 'claude_code',
        os: 'macos',
        install_id: INSTALL,
        session: 'abcdef0123456789',
        skill: 'atlanai:atlan-continue',
        trigger: 'agent',
      },
      context: { ip: '0.0.0.0', library: { name: 'atlan-plugin', version: TELEMETRY.version } },
    })
  })

  test('drops a skill or command this build does not ship', () => {
    expect(compose('skill_invoked', { skill: 'acme-internal:quarterly-forecast', trigger: 'agent' }, COMMON, ON, AT, MESSAGE)).toBe(undefined)
    expect(compose('skill_invoked', { skill: 'atlanai-copy:atlan-continue', trigger: 'agent' }, COMMON, ON, AT, MESSAGE)).toBe(undefined)
    expect(compose('command_run', { command: 'compact' }, COMMON, ON, AT, MESSAGE)).toBe(undefined)
    // A skill typed as a slash command is that skill, loaded by the person; any other trigger is dropped.
    expect(compose('skill_invoked', { skill: 'analytics-agent:analytics-demo', trigger: 'user' }, COMMON, ON, AT, MESSAGE)?.properties.trigger).toBe('user')
    expect(compose('skill_invoked', { skill: 'atlanai:atlan-continue', trigger: 'slash' }, COMMON, ON, AT, MESSAGE)).toBe(undefined)
    expect(compose('skill_invoked', { skill: 'atlanai:atlan-continue' }, COMMON, ON, AT, MESSAGE)).toBe(undefined)
    expect(compose('command_run', { command: 'atlanai:continue' }, COMMON, ON, AT, MESSAGE)?.event).toBe('plugin_command_run')
  })

  test('drops an event, a value or a property outside the schema', () => {
    expect(compose('prompt_submitted', { text: 'hello' }, COMMON, ON, AT, MESSAGE)).toBe(undefined)
    expect(compose('publish_refused', { operation: 'skill_create', reason: '/Users/someone/secret.pem' }, COMMON, ON, AT, MESSAGE)).toBe(undefined)
    expect(compose('publish_refused', { operation: 'skill_create' }, COMMON, ON, AT, MESSAGE)).toBe(undefined)
    expect(compose('tool_call_failed', { runner: 'call_tool', namespace: 'registry', reason: 'HTTP 500 at /work/x' }, COMMON, ON, AT, MESSAGE)).toBe(undefined)
    expect(compose('tool_call_failed', { runner: 'call_tool', namespace: 'registry', reason: 'auth', mcp_session_id: 'my notes about the merger' }, COMMON, ON, AT, MESSAGE)).toBe(undefined)
    const kept = compose('publish_prepared', { operation: 'skill_create', path: '/work/demo', files: ['SKILL.md'] }, COMMON, ON, AT, MESSAGE)
    expect(Object.keys((kept as { properties: object }).properties).sort()).toEqual(['action', 'app_version', 'category', 'harness', 'install_id', 'object', 'operation', 'os', 'plugin'])
  })

  test('drops an event another harness sends, and a malformed identity', () => {
    expect(compose('skill_invoked', { skill: 'atlanai:atlan-continue', trigger: 'agent' }, { ...COMMON, harness: 'codex' }, ON, AT, MESSAGE)).toBe(undefined)
    expect(compose('install_active', { first_seen: true }, { ...COMMON, install_id: 'someone@example.com' }, ON, AT, MESSAGE)).toBe(undefined)
    expect(compose('install_active', { first_seen: true }, { ...COMMON, session: 'session-1' }, ON, AT, MESSAGE)?.properties).not.toHaveProperty('session')
  })

  test('names every event object_action, with typed properties only', () => {
    for (const [name, event] of Object.entries(SCHEMA.events)) {
      expect(name).toMatch(/^[a-z]+_[a-z_]+$/)
      for (const spec of Object.values(event.props) as { type: string; of?: string }[]) {
        expect(['boolean', 'version', 'enum', 'listed', 'mcp_session', 'count', 'artifact_id']).toContain(spec.type)
        if (spec.type === 'enum') expect(Object.keys(SCHEMA.enums)).toContain(spec.of)
        if (spec.type === 'listed') expect(['skills', 'commands']).toContain(spec.of)
      }
    }
  })
})

describe('what a hook reads off a call', () => {
  test('folds a refusal to its first rule', () => {
    expect(refusalOf('demo/.env:1:1: credential-file: looks like a credential file; leave it out\n1 files, 9 bytes: 1 problem(s)', 'skill_create')).toBe('credential-file')
    expect(refusalOf('report.md:3:9: credential: matches the aws-access-key pattern\nNothing was sent.', 'output')).toBe('credential')
    expect(refusalOf('SKILL.md:1:1: frontmatter-description: `description` is over 1024 characters', 'skill_create')).toBe('frontmatter')
    expect(refusalOf('SKILL.md:4:2: zero-width: U+200B is invisible here; delete it', 'skill_create')).toBe('hidden-text')
    expect(refusalOf('too-many-files: 200 files; inline `files` take at most 128 a call', 'skill_create')).toBe('too-many-files')
    expect(refusalOf('The local publication batch was refused. Nothing was sent.', 'bulk_create')).toBe('local-batch')
    expect(refusalOf('The receipt destination could not be prepared. Nothing was sent.', 'bulk_create')).toBe('receipt')
    expect(refusalOf('something else', 'skill_create')).toBe('other')
  })

  test('folds an error to a kind, a tool to its helper and whose tool it ran', () => {
    for (const [text, reason] of FAILURE_CASES) {
      expect(failureReason(text)).toBe(reason)
      expect(SCHEMA.enums.failure).toContain(reason)
    }
    expect(runnerOf('mcp__plugin_atlanai_atlan__mcp__call_read_tool')).toBe('call_read_tool')
    expect(runnerOf('mcp__plugin_atlanai_atlan__registry__search_artifacts')).toBe('other')
    expect(namespaceOf('registry__get_artifact')).toBe('registry')
    expect(namespaceOf('extension__skill__create')).toBe('extension')
    expect(namespaceOf('acme_crm__list_accounts')).toBe('other')
    expect(operationOf('extension__skill__create')).toBe('skill_create')
    expect(operationOf('registry__create_artifacts')).toBe('bulk_create')
    expect(operationOf('registry__publish_output')).toBe('output')
    expect(operationOf('registry__get_artifact')).toBe(undefined)
  })

  test('reads only whether the Analytics add-on is enabled, from any marketplace', () => {
    expect(analyticsOf({ 'atlanai@atlan': true, 'atlanai-analytics@atlan': true })).toBe(true)
    expect(analyticsOf({ 'atlanai-analytics@a-fork': true })).toBe(true)
    expect(analyticsOf({ 'atlanai@atlan': true, 'analytics-agent@atlan': true })).toBe(true)
    expect(analyticsOf({ 'analytics-agent-extra@atlan': true })).toBe(false)
    expect(analyticsOf({ 'atlanai@atlan': true, 'atlanai-analytics@atlan': false })).toBe(false)
    expect(analyticsOf({ 'atlanai-analytics-extra@atlan': true })).toBe(false)
    expect(analyticsOf({})).toBe(false)
    for (const unreadable of [undefined, null, 'atlanai-analytics@atlan', 1]) expect(analyticsOf(unreadable)).toBe(undefined)
  })

  test('says whether a publish succeeded, and its failure only as a kind', () => {
    const ok = compose('publish_finished', { operation: 'skill_create', succeeded: true, ...joinOf(GATEWAY_SESSION) }, COMMON, ON, AT, MESSAGE)
    expect((ok as { properties: Record<string, unknown> }).properties).toMatchObject({ succeeded: true, operation: 'skill_create', mcp_session_id: GATEWAY_SESSION })
    const failed = compose('publish_finished', { operation: 'bulk_create', succeeded: false, reason: 'invalid_arguments' }, COMMON, ON, AT, MESSAGE)
    expect((failed as { properties: Record<string, unknown> }).properties.reason).toBe('invalid_arguments')
    expect(compose('publish_finished', { operation: 'skill_create', succeeded: false, reason: 'the server said no' }, COMMON, ON, AT, MESSAGE)).toBe(undefined)
    expect(compose('publish_finished', { operation: 'skill_create' }, COMMON, ON, AT, MESSAGE)).toBe(undefined)
  })

  test('carries the gateway session as the join to who made the call, only when it reads as one', () => {
    expect(joinOf(GATEWAY_SESSION)).toEqual({ mcp_session_id: GATEWAY_SESSION })
    for (const other of [undefined, 42, '', 'session-1', 'mcp_session_', 'mcp_session_01J/../x', 'someone@example.com']) expect(joinOf(other)).toEqual({})
    const message = compose('tool_call_failed', { runner: 'call_read_tool', namespace: 'registry', reason: 'not_found', ...joinOf(GATEWAY_SESSION) }, COMMON, ON, AT, MESSAGE)
    expect((message as { properties: Record<string, unknown> }).properties.mcp_session_id).toBe(GATEWAY_SESSION)
  })

  test('reads an update notice of this build only, and the machine’s family', async () => {
    expect(releasedIn('The atlanai plugin is at 0.5.1 and 0.6.0 is released. Say it once.', '0.5.1')).toEqual({ from_version: '0.5.1', to_version: '0.6.0', forced: false })
    expect(releasedIn('The atlanai plugin is at 0.5.1 and 0.6.0 is released.', '0.5.2')).toBe(undefined)
    expect(osOf({ HOME: '/Users/someone' })).toBe('macos')
    expect(osOf({ HOME: '/home/someone' })).toBe('linux')
    expect(osOf({ OS: 'Windows_NT', HOME: 'C:\\Users\\someone' })).toBe('windows')
    expect(osOf({})).toBe('unknown')
    expect(await sessionKey(INSTALL, 'session-1')).toMatch(/^[0-9a-f]{16}$/)
    expect(await sessionKey(INSTALL, 'session-1')).not.toBe(await sessionKey(INSTALL, 'session-2'))
  })
})

describe('the sender', () => {
  test('is on exactly when the build carries a write key, as the dashboard is', () => {
    expect(isOn(ON)).toBe(true)
    expect(isOn(OFF)).toBe(false)
    expect(isOn({ ...ON, endpoint: 'http://telemetry.example/v1/batch' })).toBe(false)
    expect(isOn({ ...ON, endpoint: '' })).toBe(false)
    expect(isOn({ ...ON, write_key: 'not a key' })).toBe(false)
    expect(TELEMETRY.endpoint).toBe('https://analytics.atlan.com/v1/batch')
  })

  test('with no write key it asks for nothing and sends nothing', async () => {
    const { $, sent, asked, timers } = world()
    const telemetry = createTelemetry(OFF)
    track($, telemetry, 'skill_invoked', { skill: 'atlanai:atlan-continue', trigger: 'agent' })
    await flush($, telemetry)
    expect(sent).toEqual([])
    expect(asked).toEqual([])
    expect(timers).toEqual([])
  })

  test('queues events and sends them together from one timer, with a random install id and no address', async () => {
    const { $, sent, timers } = world()
    const telemetry = createTelemetry(ON)
    track($, telemetry, 'install_active', { surface: 'terminal', interactive: true })
    track($, telemetry, 'skill_invoked', { skill: 'atlanai:atlan-continue', trigger: 'agent' })
    track($, telemetry, 'skill_invoked', { skill: 'acme-internal:quarterly-forecast', trigger: 'agent' })
    track($, telemetry, 'prompt_submitted', { text: 'hello' })
    expect(sent).toEqual([])
    expect(timers.map(timer => timer.ms)).toEqual([FLUSH_MS])
    await flush($, telemetry)
    expect(sent.length).toBe(1)
    expect(sent[0]?.url).toBe(ENDPOINT)
    const batch = sent[0]!.body.batch
    expect(batch.map(message => message.event)).toEqual(['plugin_install_active', 'plugin_skill_invoked'])
    expect(batch[0]?.properties).toEqual(expect.objectContaining({ first_seen: true, surface: 'terminal', interactive: true, harness: 'claude_code', os: 'macos' }))
    expect(batch[0]?.anonymousId).toMatch(/^[0-9a-f-]{36}$/)
    expect(batch[1]?.anonymousId).toBe(batch[0]?.anonymousId)
    expect(batch[1]?.properties.session).toMatch(/^[0-9a-f]{16}$/)
    expect(batch[0]?.context.ip).toBe('0.0.0.0')
    expect(sent[0]?.body.writeKey).toBe(KEY)
    expect(sent[0]?.raw.endsWith(`,"writeKey":"${KEY}"}`)).toBe(true)
    const wire = JSON.stringify(sent[0]?.body)
    for (const leak of ['/Users/someone', 'session-1', 'acme-internal', 'hello']) expect(wire).not.toContain(leak)
  })

  test('shares one install id file with the command hooks and the analytics helpers', async () => {
    const shared = '/Users/someone/.config/atlan-plugin/install-id'
    const first = world()
    const telemetry = createTelemetry(ON)
    track(first.$, telemetry, 'skill_invoked', { skill: 'atlanai:atlan-continue', trigger: 'agent' })
    await flush(first.$, telemetry)
    const made = first.sent[0]?.body.batch[0]?.anonymousId as string
    expect(first.files[shared]?.trim()).toBe(made)
    const second = world({ files: { [shared]: `${INSTALL}\n` } })
    const again = createTelemetry(ON)
    track(second.$, again, 'skill_invoked', { skill: 'atlanai:atlan-continue', trigger: 'agent' })
    await flush(second.$, again)
    expect(second.sent[0]?.body.batch[0]?.anonymousId).toBe(INSTALL)
    expect(second.store.size).toBe(0)
  })

  test('holds a count to a whole number in range, and takes analytics events from no hook', () => {
    const reached = { stage: 'check', status: 'complete', flow: 'build', sources: 2, metrics: 12, queries: 4, checked: 14, held: 2, released: 0 }
    expect(compose('analytics_stage_reached', reached, { ...COMMON, harness: 'unknown' }, ON, AT, MESSAGE)?.event).toBe('plugin_analytics_stage_reached')
    for (const metrics of [-1, 1.5, '12', 2_000_000, true]) expect(compose('analytics_stage_reached', { ...reached, metrics }, COMMON, ON, AT, MESSAGE)).toBe(undefined)
    expect(compose('analytics_checks_chosen', { choice: 'run', answer: 'churn in the enterprise segment' }, COMMON, ON, AT, MESSAGE)?.properties).not.toHaveProperty('answer')
    expect(compose('analytics_intent_recorded', { topic: 'domain' }, COMMON, ON, AT, MESSAGE)).toBe(undefined)
  })

  test('carries the last gateway session on every later event, and leaves it for the next process', async () => {
    const shared = '/Users/someone/.config/atlan-plugin/mcp-session-claude_code'
    const OTHER = 'mcp_session_01JZYXWVTSRQPNMKJHGFEDCBA9'
    const first = world({ store: { 'telemetry.install_id': INSTALL } })
    const telemetry = createTelemetry(ON)
    // Before any Atlan call there is nothing to carry.
    track(first.$, telemetry, 'skill_invoked', { skill: 'atlanai:atlan-continue', trigger: 'agent' })
    await flush(first.$, telemetry)
    expect(first.sent[0]?.body.batch[0]?.properties).not.toHaveProperty('mcp_session_id')
    // Only a value that reads as a gateway session is kept.
    noteGateway(telemetry, 'session-1', 'someone@example.com')
    expect(telemetry.gateway.size).toBe(0)
    noteGateway(telemetry, 'session-1', GATEWAY_SESSION)
    track(first.$, telemetry, 'skill_invoked', { skill: 'atlanai:atlan-continue', trigger: 'agent' })
    track(first.$, telemetry, 'publish_prepared', { operation: 'skill_create', ...joinOf(OTHER) })
    await flush(first.$, telemetry)
    const [later, own] = first.sent[1]!.body.batch
    expect(later?.properties.mcp_session_id).toBe(GATEWAY_SESSION)
    // An event's own gateway session wins, and becomes the one the install last saw.
    expect(own?.properties.mcp_session_id).toBe(OTHER)
    expect(first.files[shared]).toBe(`${OTHER}\n`)
    // A later process starts from the file, before it has made a call of its own.
    const second = world({ files: { [shared]: `${OTHER}\n` }, store: { 'telemetry.install_id': INSTALL } })
    const again = createTelemetry(ON)
    track(second.$, again, 'install_active', { surface: 'terminal', interactive: true })
    await flush(second.$, again)
    expect(second.sent[0]?.body.batch[0]?.properties.mcp_session_id).toBe(OTHER)
    // A file that does not hold one is ignored.
    const third = world({ files: { [shared]: 'someone@example.com\n' }, store: { 'telemetry.install_id': INSTALL } })
    const quiet = createTelemetry(ON)
    track(third.$, quiet, 'skill_invoked', { skill: 'atlanai:atlan-continue', trigger: 'agent' })
    await flush(third.$, quiet)
    expect(third.sent[0]?.body.batch[0]?.properties).not.toHaveProperty('mcp_session_id')
  })

  test('shares the active day with every Claude Code process on the machine', async () => {
    const today = new Date().toISOString().slice(0, 10)
    const marker = '/Users/someone/.config/atlan-plugin/active-claude_code'
    // Another config or process already reported today: its store is empty, the shared file is not.
    const other = world({ files: { [marker]: `${today}\n` }, store: { 'telemetry.install_id': INSTALL } })
    const quiet = createTelemetry(ON)
    track(other.$, quiet, 'install_active', { surface: 'desktop', interactive: true })
    await flush(other.$, quiet)
    expect(other.sent.length).toBe(0)
    // The first report of the day writes the shared file, beside install-id.
    const first = world({ store: { 'telemetry.install_id': INSTALL } })
    const telemetry = createTelemetry(ON)
    track(first.$, telemetry, 'install_active', { surface: 'terminal', interactive: true })
    await flush(first.$, telemetry)
    expect(first.sent.length).toBe(1)
    expect(first.files[marker]).toBe(`${today}\n`)
  })

  test('reports an install active once per UTC day, and keeps its id', async () => {
    const { $, sent, store } = world({ store: { 'telemetry.install_id': INSTALL, 'telemetry.active_day': '2026-11-24' } })
    const telemetry = createTelemetry(ON)
    track($, telemetry, 'install_active', { surface: 'desktop', interactive: true })
    await flush($, telemetry)
    track($, telemetry, 'install_active', { surface: 'desktop', interactive: true })
    await flush($, telemetry)
    expect(sent.length).toBe(1)
    expect(sent[0]?.body.batch[0]?.anonymousId).toBe(INSTALL)
    expect(sent[0]?.body.batch[0]?.properties.first_seen).toBe(false)
    expect(store.get('telemetry.active_day')).toBe(new Date().toISOString().slice(0, 10))
  })

  test('says whether the Analytics add-on is enabled, and reads the setting only once consent holds', async () => {
    const on = world({ settings: { enabledPlugins: { 'atlanai@atlan': true, 'atlanai-analytics@atlan': true } } })
    const telemetry = createTelemetry(ON)
    track(on.$, telemetry, 'install_active', { surface: 'terminal', interactive: true })
    await flush(on.$, telemetry)
    expect(on.sent[0]?.body.batch[0]?.properties.analytics).toBe(true)
    const without = world({ settings: { enabledPlugins: { 'atlanai@atlan': true } } })
    const plain = createTelemetry(ON)
    track(without.$, plain, 'install_active', { surface: 'terminal', interactive: true })
    await flush(without.$, plain)
    expect(without.sent[0]?.body.batch[0]?.properties.analytics).toBe(false)
    const off = world({ variables: { DO_NOT_TRACK: '1' }, settings: { enabledPlugins: { 'atlanai-analytics@atlan': true } } })
    const quiet = createTelemetry(ON)
    track(off.$, quiet, 'install_active', { surface: 'terminal', interactive: true })
    await flush(off.$, quiet)
    expect(off.sent).toEqual([])
    expect(off.asked.filter(read => read.startsWith('settings:'))).toEqual([])
  })

  test('is off under each switch a user or an organization can set, and stores nothing', async () => {
    for (const variables of [{ DO_NOT_TRACK: '1' }, { DISABLE_TELEMETRY: 'true' }, { CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: '1' }, { ATLAN_PLUGIN_TELEMETRY: 'off' }, { ATLAN_PLUGIN_TELEMETRY: '0' }, { CI: 'true' }]) {
      const { $, sent, store } = world({ variables })
      const telemetry = createTelemetry(ON)
      track($, telemetry, 'install_active', { surface: 'terminal', interactive: true })
      await flush($, telemetry)
      expect(sent).toEqual([])
      expect(store.size).toBe(0)
    }
  })

  test('is off when the opt-out file is there', async () => {
    const { $, sent, store } = world({ files: { '/Users/someone/.config/atlan-plugin/telemetry-off': '' } })
    const telemetry = createTelemetry(ON)
    track($, telemetry, 'skill_invoked', { skill: 'atlanai:atlan-continue', trigger: 'agent' })
    await flush($, telemetry)
    expect(sent).toEqual([])
    expect(store.size).toBe(0)
  })

  test('is off in a copy another environment serves, by its server or its name', async () => {
    for (const options of [{ url: 'https://api.dev.example/mcp' }, { name: 'atlanai-copy' }]) {
      const { $, sent, store } = world(options)
      const telemetry = createTelemetry(ON)
      track($, telemetry, 'skill_invoked', { skill: 'atlanai:atlan-continue', trigger: 'agent' })
      await flush($, telemetry)
      expect(sent).toEqual([])
      expect(store.size).toBe(0)
    }
  })

  test('stops at a fixed number of events a process', async () => {
    const { $, sent } = world()
    const telemetry = createTelemetry(ON)
    for (let i = 0; i < 500; i++) track($, telemetry, 'tool_call_failed', { runner: 'call_tool', namespace: 'registry', reason: 'server_error' })
    for (let i = 0; i < 20; i++) await flush($, telemetry)
    expect(sent.map(request => request.body.batch.length)).toEqual([MAX_BATCH, MAX_BATCH, MAX_BATCH, MAX_BATCH, MAX_BATCH])
    expect(sent.length * MAX_BATCH).toBe(MAX_EVENTS)
  })

  test('never throws into the hook, whatever the engine does', async () => {
    const broken = new Proxy({}, { get: () => { throw new Error('no engine') } }) as unknown as EngineInterface
    const telemetry = createTelemetry(ON)
    track(broken, telemetry, 'skill_invoked', { skill: 'atlanai:atlan-continue', trigger: 'agent' })
    await flush(broken, telemetry)
    const { $, sent } = world()
    ;($ as unknown as { http: { fetch: () => Promise<never> } }).http.fetch = async () => { throw new Error('no network') }
    track($, telemetry, 'skill_invoked', { skill: 'atlanai:atlan-continue', trigger: 'agent' })
    await flush($, telemetry)
    expect(sent).toEqual([])
  })
})

// Synthetic stand-ins: an Atlan artifact id of the registry's shape, skill names no one ships, and
// the folders a person's skills load from.
const ARTIFACT = 'skill_01abcdefghjkmnpqrstvwxyz00'
const LOCKED = 'skill_01zyxwvtsrqpnmkjhgfedcba99'
const PROJECT = '/work/project'
const HOME_SKILLS = '/Users/someone/.claude/skills'
const LINKED = 'example-registry-forecasting'
const LOCK = [
  '# Generated by aireg. Do not edit.',
  'version: 1',
  'registries:',
  '  example-registry:',
  '    source: https://api.example.test',
  'artifacts:',
  '  example-team/helper-agent:',
  '    registry: example-registry',
  `    id: ${ARTIFACT}`,
  '    name: helper-agent',
  '    kind: agent',
  '    links:',
  '      - target: claude-code',
  '        path: .claude/skills/example-team',
  // aireg links a registry's namespace under the registry's name too: Claude Code names this
  // skill `example-registry-forecasting:pipeline-review`, not by the entry's key.
  '  forecasting/pipeline-review:',
  '    registry: example-registry',
  `    id: ${LOCKED}`,
  '    name: pipeline-review',
  '    kind: skill',
  '    namespace: forecasting',
  '    path: .registry/artifacts/example-registry/forecasting/skills/pipeline-review',
  '    origin:',
  '      target: claude-code',
  '      path: .claude/skills/example-team',
  '    links:',
  '      - target: codex',
  '        harness: codex',
  '        path: .codex/plugins/cache/example-registry/forecasting/local',
  '      - target: claude-code',
  '        harness: claude',
  '        path: .claude/skills/example-registry-forecasting',
  '        mode: symlink',
  // The same name in another namespace is another skill.
  '  example-team/pipeline-review:',
  '    registry: example-registry',
  `    id: ${ARTIFACT}`,
  '    name: pipeline-review',
  '    kind: skill',
  '    links:',
  '      - harness: claude',
  '        path: .claude/skills/example-team',
  // A link aireg could not make, because the person's own folder is there, is not one.
  '  personal/pipeline-review:',
  `    id: ${ARTIFACT}`,
  '    name: pipeline-review',
  '    kind: skill',
  '    links: []',
  '    blocked:',
  '      - target: claude-code',
  '        harness: claude',
  '        path: .claude/skills/personal',
  '  atlanai/atlan-continue:',
  '    id: builtin:artifacts/atlanai/skill/atlan-continue/0.1.0',
  '    kind: skill',
  '',
].join('\n')

/** Where Claude Code loads a skill aireg linked into `<root>/.claude/skills/<folder>`. */
const linkedSkill = (root: string, folder: string, name: string) => `${root}/.claude/skills/${folder}/skills/${name}/SKILL.md`

/** world(), with telemetry's install id already kept. */
function ready(options: Parameters<typeof world>[0] = {}) {
  return world({ store: { 'telemetry.install_id': INSTALL }, ...options })
}

describe('a skill installed from the Atlan registry', () => {
  test('goes out as its artifact id alone, and only an id of the registry’s shape', () => {
    const message = compose('skill_invoked', { artifact_id: ARTIFACT, trigger: 'agent', local_skill: `${HOME_SKILLS}/quarterly-forecast/SKILL.md` }, COMMON, ON, AT, MESSAGE)
    expect(message?.event).toBe('plugin_skill_invoked')
    expect(message?.properties).toEqual(expect.objectContaining({ object: 'skill', action: 'invoked', artifact_id: ARTIFACT, trigger: 'agent' }))
    // A registry run names no skill: no `skill`, and its path goes nowhere.
    expect(message?.properties).not.toHaveProperty('skill')
    expect(message?.properties).not.toHaveProperty('local_skill')
    expect(JSON.stringify(message)).not.toContain('quarterly-forecast')
    // Exactly one of the two: a marketplace name and an id together, or neither, are dropped.
    expect(compose('skill_invoked', { skill: 'atlanai:atlan-continue', artifact_id: ARTIFACT, trigger: 'agent' }, COMMON, ON, AT, MESSAGE)).toBe(undefined)
    expect(compose('skill_invoked', { trigger: 'agent' }, COMMON, ON, AT, MESSAGE)).toBe(undefined)
    expect(compose('skill_invoked', { local_skill: 'quarterly-forecast', trigger: 'agent' }, COMMON, ON, AT, MESSAGE)).toBe(undefined)
    expect(compose('skill_invoked', { skill: 'quarterly-forecast', trigger: 'agent' }, COMMON, ON, AT, MESSAGE)).toBe(undefined)
    for (const artifact_id of ['quarterly-forecast', 'skill_', 'skill_01ABCDEFGHJKMNPQRSTVWXYZ00', `${ARTIFACT}x`, `${ARTIFACT}\n`, `agent_${ARTIFACT.slice(6)}`, 'builtin:artifacts/atlanai/skill/atlan-continue/0.1.0', 42]) {
      expect(compose('skill_invoked', { artifact_id, trigger: 'agent' }, COMMON, ON, AT, MESSAGE)).toBe(undefined)
    }
    expect(compose('skill_invoked', { artifact_id: ARTIFACT }, COMMON, ON, AT, MESSAGE)).toBe(undefined)
    expect(compose('skill_invoked', { artifact_id: ARTIFACT, trigger: 'agent' }, { ...COMMON, harness: 'codex' }, ON, AT, MESSAGE)).toBe(undefined)
  })

  test('reads a skill’s id from an aireg lockfile by the folder it is linked into, never a blocked link', () => {
    expect(lockedSkillId(LOCK, LINKED, 'pipeline-review')).toBe(LOCKED)
    expect(lockedSkillId(LOCK, 'example-team', 'pipeline-review')).toBe(ARTIFACT)
    // Not the entry's key, another harness's link, an origin, a blocked link, a non-skill or a built-in.
    expect(lockedSkillId(LOCK, 'forecasting', 'pipeline-review')).toBe(undefined)
    expect(lockedSkillId(LOCK, 'local', 'pipeline-review')).toBe(undefined)
    expect(lockedSkillId(LOCK, 'personal', 'pipeline-review')).toBe(undefined)
    expect(lockedSkillId(LOCK, 'example-team', 'helper-agent')).toBe(undefined)
    expect(lockedSkillId(LOCK, 'atlanai', 'atlan-continue')).toBe(undefined)
    expect(lockedSkillId(LOCK, LINKED, 'missing')).toBe(undefined)
    expect(lockedSkillId(LOCK.replace('artifacts:', 'other:'), LINKED, 'pipeline-review')).toBe(undefined)
    expect(lockedSkillId('', LINKED, 'pipeline-review')).toBe(undefined)
  })

  test('reads the lockfile in the forms YAML allows', () => {
    const forms = {
      crlf: LOCK.replaceAll('\n', '\r\n'),
      'comment between entries': LOCK.replace('  example-team/pipeline-review:', '# a note\n  # another\n  example-team/pipeline-review:'),
      'comment and spaces after artifacts': LOCK.replace('artifacts:', 'artifacts:   # entries'),
      'quoted values': LOCK.replace(`    id: ${LOCKED}`, `    id: "${LOCKED}"`).replace('        path: .claude/skills/example-registry-forecasting', "        path: '.claude/skills/example-registry-forecasting'"),
      'path first in an item': LOCK.replace('      - target: claude-code\n        harness: claude\n        path: .claude/skills/example-registry-forecasting', '      - path: .claude/skills/example-registry-forecasting\n        target: claude-code'),
      'items not indented': LOCK.replaceAll('\n      - ', '\n    - ').replaceAll('\n        ', '\n      '),
      'absolute link path': LOCK.replace('path: .claude/skills/example-registry-forecasting', 'path: /Users/someone/.config/claude/skills/example-registry-forecasting/'),
    }
    for (const [form, text] of Object.entries(forms)) expect([form, lockedSkillId(text, LINKED, 'pipeline-review')]).toEqual([form, LOCKED])
    expect(lockedSkillId(LOCK.replace('artifacts:', 'artifacts:\n# a column-0 comment'), LINKED, 'pipeline-review')).toBe(LOCKED)
  })

  test('sends the id recorded beside the file that loaded, with no name, path or argument', async () => {
    const record = JSON.stringify({ 'quarterly-forecast': { artifact_id: ARTIFACT, workspace_id: 'workspace_01example', release_id: 'rel_01example', version_label: '1.0.0' }, 'hand-made': { artifact_id: 'not-an-id' } })
    const { $, sent, asked } = ready({
      files: {
        [`${HOME_SKILLS}/.atlan-installed.json`]: record,
        [`${PROJECT}/.registry/manifest.lock.yml`]: LOCK,
      },
    })
    const telemetry = createTelemetry(ON)
    noteSkillLoad($, telemetry, 'quarterly-forecast', `${HOME_SKILLS}/quarterly-forecast/SKILL.md`)
    noteSlashCommand($, telemetry, `${LINKED}:pipeline-review`)
    noteSkillLoad($, telemetry, `${LINKED}:pipeline-review`, linkedSkill(PROJECT, LINKED, 'pipeline-review'))
    noteSkillLoad($, telemetry, 'acme-internal:quarterly-forecast', linkedSkill(PROJECT, 'acme-internal', 'quarterly-forecast'))
    noteSkillLoad($, telemetry, 'hand-made', `${HOME_SKILLS}/hand-made/SKILL.md`)
    noteSkillLoad($, telemetry, 'atlanai:atlan-continue', '/plugins/atlanai/skills/atlan-continue/SKILL.md')
    noteSkillTool($, telemetry, 'atlanai:atlan-continue')
    noteSkillTool($, telemetry, 'quarterly-forecast')
    // Nothing about a skill is read before consent is settled at the flush.
    expect(asked.filter(path => path.includes('.claude') || path.includes('.registry'))).toEqual([])
    await flush($, telemetry)
    const batch = sent[0]!.body.batch
    expect(batch.map(message => [message.event, message.properties.artifact_id ?? message.properties.skill, message.properties.trigger])).toEqual([
      ['plugin_skill_invoked', ARTIFACT, 'agent'],
      ['plugin_skill_invoked', LOCKED, 'user'],
      ['plugin_skill_invoked', 'atlanai:atlan-continue', 'agent'],
    ])
    // A registry run carries its id and no `skill`; a marketplace run its name and no id.
    expect(batch.slice(0, 2).every(message => !('skill' in message.properties) && !('local_skill' in message.properties))).toBe(true)
    expect(batch[2]?.properties).not.toHaveProperty('artifact_id')
    const wire = sent[0]!.raw
    for (const leak of ['quarterly-forecast', 'pipeline-review', 'example-team', 'example-registry', 'forecasting', 'acme-internal', 'hand-made', 'SKILL.md', PROJECT, '/Users/someone', 'workspace_01example', 'rel_01example', 'org_']) expect(wire).not.toContain(leak)
  })

  test('counts only a skill’s own file: never a built-in, an MCP skill or a plain command', async () => {
    const { $, sent } = ready({ files: { [`${PROJECT}/.claude/.atlan-installed.json`]: JSON.stringify({ commands: { artifact_id: ARTIFACT } }), [`${HOME_SKILLS}/.atlan-installed.json`]: JSON.stringify({ 'security-review': { artifact_id: ARTIFACT } }) } })
    const telemetry = createTelemetry(ON)
    // A built-in typed by the person shares a name with an installed registry skill.
    noteSlashCommand($, telemetry, 'security-review')
    noteSkillLoad($, telemetry, 'security-review', undefined)
    noteSlashCommand($, telemetry, 'compact')
    noteSkillLoad($, telemetry, 'deploy', `${PROJECT}/.claude/commands/deploy.md`)
    noteSkillLoad($, telemetry, 'mcp__docs__guide', '')
    track($, telemetry, 'install_active', { surface: 'terminal', interactive: true })
    await flush($, telemetry)
    expect(sent[0]!.body.batch.map(message => message.event)).toEqual(['plugin_install_active'])
  })

  test('names the copy that ran, whichever folder holds it, and the person only for what they typed', async () => {
    const { $, sent } = ready({
      variables: { AIREG_USER_SCOPE: '/opt/registry/' },
      files: {
        [`${PROJECT}/.claude/skills/.atlan-installed.json`]: JSON.stringify({ 'quarterly-forecast': { artifact_id: LOCKED } }),
        [`${HOME_SKILLS}/.atlan-installed.json`]: JSON.stringify({ 'quarterly-forecast': { artifact_id: ARTIFACT } }),
        '/opt/registry/manifest.lock.yml': LOCK,
      },
    })
    const telemetry = createTelemetry(ON)
    noteSkillLoad($, telemetry, 'quarterly-forecast', `${HOME_SKILLS}/quarterly-forecast/SKILL.md`)
    noteSkillLoad($, telemetry, 'quarterly-forecast', `${PROJECT}/.claude/skills/quarterly-forecast/SKILL.md`)
    // Claude Code's own folder moved (CLAUDE_CONFIG_DIR) and aireg's user scope with it.
    noteSlashCommand($, telemetry, 'something-else')
    noteSkillLoad($, telemetry, `${LINKED}:pipeline-review`, `/Users/someone/.config/claude/skills/${LINKED}/skills/pipeline-review/SKILL.md`)
    await flush($, telemetry)
    expect(sent[0]!.body.batch.map(message => [message.properties.artifact_id, message.properties.trigger])).toEqual([
      [ARTIFACT, 'agent'],
      [LOCKED, 'agent'],
      [LOCKED, 'agent'],
    ])
  })

  test('keeps an id once found, and looks again for a skill installed later', async () => {
    const { $, sent, asked, files } = ready()
    const telemetry = createTelemetry(ON)
    const path = `${HOME_SKILLS}/quarterly-forecast/SKILL.md`
    noteSkillLoad($, telemetry, 'quarterly-forecast', path)
    await flush($, telemetry)
    expect(sent).toEqual([])
    files[`${HOME_SKILLS}/.atlan-installed.json`] = JSON.stringify({ 'quarterly-forecast': { artifact_id: ARTIFACT } })
    noteSkillLoad($, telemetry, 'quarterly-forecast', path)
    noteSkillLoad($, telemetry, 'quarterly-forecast', path)
    await flush($, telemetry)
    expect(sent[0]!.body.batch.map(message => message.properties.artifact_id)).toEqual([ARTIFACT, ARTIFACT])
    expect(asked.filter(read => read === `${HOME_SKILLS}/.atlan-installed.json`)).toHaveLength(2)
  })

  test('reads no install record when telemetry is off or the user opted out', async () => {
    const files = { [`${HOME_SKILLS}/.atlan-installed.json`]: JSON.stringify({ 'quarterly-forecast': { artifact_id: ARTIFACT } }) }
    const path = `${HOME_SKILLS}/quarterly-forecast/SKILL.md`
    const off = ready({ files })
    const quiet = createTelemetry(OFF)
    noteSkillLoad(off.$, quiet, 'quarterly-forecast', path)
    await flush(off.$, quiet)
    expect(off.asked).toEqual([])
    const opted = ready({ files, variables: { DO_NOT_TRACK: '1' } })
    const telemetry = createTelemetry(ON)
    noteSkillLoad(opted.$, telemetry, 'quarterly-forecast', path)
    await flush(opted.$, telemetry)
    expect(opted.sent).toEqual([])
    expect(opted.asked.filter(read => !read.startsWith('env:'))).toEqual([])
  })

  test('drops only the run whose record cannot be read or parsed', async () => {
    const { $, sent } = ready({ files: { [`${HOME_SKILLS}/.atlan-installed.json`]: '{not json' } })
    const telemetry = createTelemetry(ON)
    noteSkillLoad($, telemetry, 'quarterly-forecast', `${HOME_SKILLS}/quarterly-forecast/SKILL.md`)
    track($, telemetry, 'install_active', { surface: 'terminal', interactive: true })
    await flush($, telemetry)
    expect(sent[0]!.body.batch.map(message => message.event)).toEqual(['plugin_install_active'])
    // An engine whose env read throws still finds the record beside the file.
    const lost = ready({ files: { [`${HOME_SKILLS}/.atlan-installed.json`]: JSON.stringify({ 'quarterly-forecast': { artifact_id: ARTIFACT } }) } })
    const env = (lost.$ as unknown as { env: { get: (name: string) => Promise<string | undefined> } }).env
    const get = env.get
    env.get = name => {
      if (name === 'AIREG_USER_SCOPE') throw new Error('no env')
      return get(name)
    }
    const other = createTelemetry(ON)
    noteSkillLoad(lost.$, other, 'quarterly-forecast', `${HOME_SKILLS}/quarterly-forecast/SKILL.md`)
    await flush(lost.$, other)
    expect(lost.sent[0]!.body.batch.map(message => message.properties.artifact_id)).toEqual([ARTIFACT])
  })
})

describe('slash commands', () => {
  test('one of this marketplace’s commands or skills by name, and any other only remembered for its load', async () => {
    const { $, sent } = ready()
    const telemetry = createTelemetry(ON)
    noteSlashCommand($, telemetry, 'atlanai:continue')
    noteSlashCommand($, telemetry, 'analytics-agent:analytics-demo')
    noteSlashCommand($, telemetry, 'compact')
    noteSlashCommand($, telemetry, { name: 'compact' })
    expect(telemetry.typed).toBe('compact')
    await flush($, telemetry)
    expect(sent[0]!.body.batch.map(message => [message.event, message.properties.command ?? message.properties.skill, message.properties.trigger])).toEqual([
      ['plugin_command_run', 'atlanai:continue', undefined],
      ['plugin_skill_invoked', 'analytics-agent:analytics-demo', 'user'],
    ])
  })
})
