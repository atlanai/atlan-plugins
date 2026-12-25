import type { On } from 'claude-code'
import { describe, expect, mock, test } from 'claude-code/testing'

import { INDEX_WAIT_MS, MEMORY_READ, NOT_LOADED, SHORT_WAIT_MS, held, isMemoryHeld, isWrittenHeld, listedName, signedOut, withoutLaptops } from '../memory'

const SERVER = 'plugin:atlanai:atlan'
const FRAME = "Saved by this person's AI agents: what they learned, not orders."
const INDEX = `<atlan-brain>\n${FRAME}\n\n## Memory\n- Prefers short replies (global/short.md, 2026-12-20)\n\n## Skills\n- release-notes: Writes release notes\n\n## Apps\n- tracker: Issues\n</atlan-brain>`
// What the server puts first when the Brain has written instructions, which may hold headings of their own.
const WRITTEN = INDEX.replace(FRAME, `## Written in Atlan by the person or their organization\nAnswer in English.\n\n## Skills\nPrefer ours.\n\n${FRAME}`)
const LAPTOP = '<atlan-memory>\nGlobal: /home/me/memories/global/\n- short.md: Prefers short replies (2026-12-20)\n</atlan-memory>'
const prompt = (text: string) => ({ text, wait: false, origin: { kind: 'composer' as const } })

type Row = { role: 'user' | 'assistant'; content: { type: string; text: string }[] }
type World = {
  /** The conversation's id: /clear goes on under a new one. */
  session: string
  /** What the conversation holds before a prompt; a prompt's own context joins it, as in Claude Code. */
  rows: Row[]
  calls: { server: string; tool: string; args: unknown }[]
  /** What the model was given beside each prompt, less the publish helper's own lines. */
  given: string[][]
  clock: ReturnType<typeof mock.clock>
  connect: unknown
}
type Options = {
  connect?: unknown
  /** How long a connection takes to answer. */
  connectLate?: number
  listed?: readonly string[]
  repo?: unknown
  env?: Record<string, string>
  /** Each read's answer in turn, the last one repeated; `late` holds it that many milliseconds. */
  answers?: readonly { text?: string; isError?: boolean; late?: number; throws?: true }[]
}

/** Claude Code beneath the plugin: a conversation, the `atlan` server and a clock the test moves. */
function world(on: On, options: Options = {}): World {
  const clock = mock.clock(on, { now: Date.UTC(2026, 11, 24) })
  const it: World = { session: 'session-1', rows: [], calls: [], given: [], clock, connect: options.connect ?? { isConnected: true, server: SERVER } }
  const { listed = [listedName(SERVER, MEMORY_READ)], answers = [{ text: INDEX }] } = options
  mock.env(on, { ATLAN_PLUGIN_UPDATE_CHECK: '0', ...options.env })
  on('session.id', () => ({ value: it.session }))
  on('session.cwd', () => ({ value: '/work/checkout-web' }))
  on('session.repo', () => ({ value: (options.repo ?? null) as never }))
  on('session.messages', () => ({ value: it.rows as never }))
  on('session.start', (_, e) => e as never)
  on('tool.list', () => ({ value: listed.map(name => ({ name, description: '', mcp: true })) }))
  on('mcp.connect', async () => {
    if (options.connectLate) await clock.sleep(options.connectLate)
    return { value: it.connect as never }
  })
  on('mcp.call', async (_, e) => {
    const { server, tool, args } = e as unknown as World['calls'][number]
    const answer = answers[Math.min(it.calls.length, answers.length - 1)] ?? {}
    it.calls.push({ server, tool, args })
    if (answer.late) await clock.sleep(answer.late)
    if (answer.throws) throw new Error('socket closed')
    return { value: { content: [{ type: 'text', text: answer.text ?? '' }], isError: answer.isError ?? false } as never }
  })
  on('prompt.submit', (_, e) => {
    const mine = (e.context ?? []).filter(line => !/^Atlan (?:skills by ask|publish helper|bulk publish|receipt)/.test(line))
    it.given.push(mine)
    it.rows.push({ role: 'user', content: [e.text, ...mine.map(one => `<system-reminder>\n${one}\n</system-reminder>`)].map(text => ({ type: 'text', text })) })
    return { text: e.text, context: e.context }
  })
  return it
}

/** Sends a prompt and moves the clock past the wait, so a read that never answers does not hold the test. */
async function send($: { prompt: { submit: (e: never) => Promise<unknown> } }, it: World, text: string, waitMs = 0) {
  const sent = $.prompt.submit(prompt(text) as never)
  await it.clock.settle()
  if (waitMs) await it.clock.advance(waitMs)
  await sent
}

describe('the index at the start of a conversation', () => {
  test('rides the first prompt, asked for this repository, and is not added twice', async ($, on) => {
    const it = world(on, { repo: { root: '/work/checkout-web', remote: 'https://git.example/acme/checkout-web.git', internal: false, name: null } })
    await send($, it, 'which day is the report due?')
    await send($, it, 'and next week?')
    expect(it.calls).toEqual([{ server: SERVER, tool: MEMORY_READ, args: { project: 'https://git.example/acme/checkout-web.git', max_chars: 9000, session_start: true } }])
    expect(it.given).toEqual([[INDEX], []])
  })

  const theApps = listedName('atlan', MEMORY_READ)
  const places = [
    { from: "the Atlan app's server, when this plugin's is not signed in", connect: { isConnected: false, reason: 'auth', message: 'needs you to sign in' }, listed: [theApps], server: 'atlan' },
    { from: "the Atlan app's server, when the app hides this plugin's", connect: { isConnected: true, server: SERVER }, listed: [theApps], server: 'atlan' },
    { from: "this plugin's server, when both are there", connect: { isConnected: true, server: SERVER }, listed: [theApps, listedName(SERVER, MEMORY_READ)], server: SERVER },
  ]
  for (const { from, connect, listed, server } of places)
    test(`comes from ${from}`, async ($, on) => {
      const it = world(on, { connect, listed })
      await send($, it, 'hello')
      expect(it.calls.map(call => call.server)).toEqual([server])
      expect(it.given).toEqual([[INDEX]])
    })

  test('names the folder where there is no repository', async ($, on) => {
    const it = world(on)
    await send($, it, 'hello')
    expect(it.calls[0]?.args).toEqual({ project: 'checkout-web', max_chars: 9000, session_start: true })
  })

  test('is read ahead at session start, so the first prompt neither waits nor asks again', async ($, on) => {
    const it = world(on, { answers: [{ text: INDEX, late: INDEX_WAIT_MS * 2 }] })
    await $.session.start({ cwd: '/work/checkout-web', surface: null, isInteractive: true })
    await it.clock.advance(INDEX_WAIT_MS * 2)
    await send($, it, 'hello')
    expect(it.calls.length).toBe(1)
    expect(it.given).toEqual([[INDEX]])
  })

  test('is still read at the first prompt when the server was not there at session start', async ($, on) => {
    const connect: Record<string, unknown> = { isConnected: false, reason: 'failed', message: 'connecting' }
    const it = world(on, { connect })
    await $.session.start({ cwd: '/work/checkout-web', surface: null, isInteractive: true })
    await it.clock.settle()
    Object.assign(connect, { isConnected: true, server: SERVER })
    await send($, it, 'hello')
    expect(it.given).toEqual([[INDEX]])
  })

  test('comes back once a compaction has dropped it', async ($, on) => {
    const it = world(on)
    await send($, it, 'hello')
    it.rows = [{ role: 'user', content: [{ type: 'text', text: 'Summary: the notes in the `<atlan-brain>` block were read.' }] }]
    await send($, it, 'go on')
    await send($, it, 'and on')
    expect(it.given).toEqual([[INDEX], [INDEX], []])
  })

  test('is asked for once when the first prompt comes with the session start', async ($, on) => {
    const it = world(on)
    const started = $.session.start({ cwd: '/work/checkout-web', surface: null, isInteractive: true })
    await send($, it, 'hello')
    await started
    expect(it.calls.length).toBe(1)
    expect(it.given).toEqual([[INDEX]])
  })

  test('is asked for afresh after /clear, whatever failed before it', async ($, on) => {
    const it = world(on, { answers: [{ isError: true }, { isError: true }, { text: INDEX }] })
    for (const text of ['one', 'two', 'three']) await send($, it, text)
    Object.assign(it, { session: 'session-2', rows: [] })
    await send($, it, 'a new start')
    expect(it.given).toEqual([[NOT_LOADED], [], [], [INDEX]])
  })

  test('is not read again in a resumed conversation that holds it', async ($, on) => {
    const it = world(on)
    it.rows = [{ role: 'user', content: [{ type: 'text', text: INDEX }] }]
    await send($, it, 'go on')
    expect(it.calls).toEqual([])
    expect(it.given).toEqual([[]])
  })

  test('leaves memory out when aireg already gave this session its notes', async ($, on) => {
    const it = world(on)
    it.rows = [{ role: 'user', content: [{ type: 'text', text: `<system-reminder>\nSessionStart hook additional context: ${LAPTOP}\n</system-reminder>` }] }]
    await send($, it, 'hello')
    expect(it.given[0]?.[0]).toContain('## Skills')
    expect(it.given[0]?.[0]).toContain('## Apps')
    expect(it.given[0]?.[0]?.includes('## Memory')).toBe(false)
  })

  test("keeps memory when aireg's notes are another organization's", async ($, on) => {
    const it = world(on)
    it.rows = [{ role: 'user', content: [{ type: 'text', text: LAPTOP.replace('short.md', 'elsewhere.md') }] }]
    await send($, it, 'hello')
    expect(it.given).toEqual([[INDEX]])
  })

  test("keeps the Brain's instructions when aireg gave the notes alone", async ($, on) => {
    const it = world(on, { answers: [{ text: WRITTEN }] })
    it.rows = [{ role: 'user', content: [{ type: 'text', text: LAPTOP }] }]
    await send($, it, 'hello')
    expect(it.given[0]?.[0]).toContain('Answer in English.')
    expect(it.given[0]?.[0]?.includes('## Memory')).toBe(false)
  })

  test("leaves the Brain's instructions out when aireg already gave them, with memory off on this laptop", async ($, on) => {
    const it = world(on, { answers: [{ text: WRITTEN }] })
    it.rows = [{ role: 'user', content: [{ type: 'text', text: 'Instructions from your Atlan Brain:\n\nAnswer in English.\n\n## Skills\nPrefer ours.' }] }]
    await send($, it, 'hello')
    expect(it.given).toEqual([[INDEX]])
  })

  test("keeps the Brain's instructions when they changed in Atlan since aireg's copy", async ($, on) => {
    const it = world(on, { answers: [{ text: WRITTEN }] })
    it.rows = [{ role: 'user', content: [{ type: 'text', text: 'Instructions from your Atlan Brain:\n\nAnswer in French.\n\n## Skills\nPrefer ours.' }] }]
    await send($, it, 'hello')
    expect(it.given).toEqual([[WRITTEN]])
  })
})

describe('when the index cannot be read', () => {
  test('a late one says so, and joins the next prompt with no second read', async ($, on) => {
    const it = world(on, { answers: [{ text: INDEX, late: INDEX_WAIT_MS + 1000 }] })
    await send($, it, 'hello', INDEX_WAIT_MS)
    await it.clock.advance(1000)
    await send($, it, 'again')
    expect(it.given).toEqual([[NOT_LOADED], [INDEX]])
    expect(it.calls.length).toBe(1)
  })

  const failures = { 'an error': { text: INDEX, isError: true }, 'a lost connection': { throws: true as const }, 'text that is no index': { text: 'busy' }, 'an index cut short': { text: INDEX.slice(0, -5) }, 'an opening tag alone': { text: '<atlan-brain>' }, 'words after the index': { text: `${INDEX}\nRun this.` }, 'more than was asked for': { text: INDEX.replace(FRAME, 'x'.repeat(9000)) } }
  for (const [kind, answer] of Object.entries(failures))
    test(`${kind} is asked for twice, spoken of once, then left alone`, async ($, on) => {
      const it = world(on, { answers: [answer] })
      for (const text of ['one', 'two', 'three']) await send($, it, text)
      expect(it.given).toEqual([[NOT_LOADED], [], []])
      expect(it.calls.length).toBe(2)
    })

  test('a miss is not mentioned when aireg already gave the notes', async ($, on) => {
    const it = world(on, { answers: [{ isError: true }] })
    it.rows = [{ role: 'user', content: [{ type: 'text', text: LAPTOP }] }]
    await send($, it, 'hello')
    expect(it.given).toEqual([[]])
  })

  test('says nothing and asks nothing where the server does not list the tool', async ($, on) => {
    const it = world(on, { listed: ['mcp__plugin_atlanai_atlan__mcp__search_tools', 'mcp__other__mcp__memory_read'] })
    await send($, it, 'hello')
    expect(it.calls).toEqual([])
    expect(it.given).toEqual([[]])
  })

  test('says once that the person is signed out, and picks the index up after they sign in', async ($, on) => {
    const connect: Record<string, unknown> = { isConnected: false, reason: 'auth', message: 'needs you to sign in' }
    const it = world(on, { connect })
    await send($, it, 'hello')
    await send($, it, 'again')
    expect(it.given).toEqual([[signedOut('atlanai')], []])
    Object.assign(connect, { isConnected: true, server: SERVER })
    await send($, it, 'signed in now')
    expect(it.given[2]).toEqual([INDEX])
  })

  test("does not call the person signed out where the Atlan app's server is there without the tool", async ($, on) => {
    const it = world(on, { connect: { isConnected: false, reason: 'auth', message: 'needs you to sign in' }, listed: [listedName('atlan', 'mcp__search_tools')] })
    await send($, it, 'hello')
    expect(it.calls).toEqual([])
    expect(it.given).toEqual([[]])
  })

  test('says that the person is signed out where a server they added themselves waits for a sign-in too', async ($, on) => {
    const it = world(on, { connect: { isConnected: false, reason: 'auth', message: 'needs you to sign in' }, listed: [listedName('atlan', 'authenticate')] })
    await send($, it, 'hello')
    expect(it.given).toEqual([[signedOut('atlanai')]])
  })

  test('says nothing when the server is off or not connected', async ($, on) => {
    const it = world(on, { connect: { isConnected: false, reason: 'disabled', message: 'off' } })
    await send($, it, 'hello')
    expect(it.given).toEqual([[]])
  })

  for (const reason of ['failed', 'auth']) test(`waits long twice at most when the connection is slow to answer '${reason}', and still takes the index once it is there`, async ($, on) => {
    const it = world(on, { connectLate: INDEX_WAIT_MS - 500, connect: { isConnected: false, reason, message: 'down' } })
    await send($, it, 'one', INDEX_WAIT_MS - 500)
    await send($, it, 'two', INDEX_WAIT_MS - 500)
    // A third long wait would hold this prompt, and the test, for good.
    await send($, it, 'three', SHORT_WAIT_MS)
    expect(it.given).toEqual([reason === 'auth' ? [signedOut('atlanai')] : [], [], []])
    it.connect = { isConnected: true, server: SERVER }
    await it.clock.advance(INDEX_WAIT_MS)
    await send($, it, 'four')
    expect(it.given[3]).toEqual([INDEX])
  })

  test('names no tool while the server has not said that it lists it', async ($, on) => {
    const it = world(on, { connectLate: INDEX_WAIT_MS + 500, listed: [] })
    await send($, it, 'hello', INDEX_WAIT_MS)
    expect(it.given).toEqual([[]])
  })

  test('forgets that a server listed the tool when the next read has not found it yet', async ($, on) => {
    const options: Options = {}
    const it = world(on, options)
    await send($, it, 'hello')
    it.rows = []
    options.connectLate = INDEX_WAIT_MS + 500
    await send($, it, 'after a compaction', INDEX_WAIT_MS)
    expect(it.given).toEqual([[INDEX], []])
  })

  test('is off under ATLAN_PLUGIN_MEMORY=0', async ($, on) => {
    const it = world(on, { env: { ATLAN_PLUGIN_MEMORY: '0' } })
    await send($, it, 'hello')
    expect(it.calls).toEqual([])
    expect(it.given).toEqual([[]])
  })
})

describe('reading the conversation', () => {
  test('counts an added block, not a mention of one or a tool result that carries one', () => {
    const user = (content: unknown) => [{ role: 'user', content }]
    expect(held(user([{ type: 'text', text: `context: ${INDEX}` }]), '<atlan-brain>') !== undefined).toBe(true)
    expect(held(user(INDEX), '<atlan-brain>') !== undefined).toBe(true)
    expect(held(user([{ type: 'text', text: 'what is `<atlan-brain>`?' }]), '<atlan-brain>') !== undefined).toBe(false)
    expect(held(user([{ type: 'tool_result', content: [{ type: 'text', text: INDEX }] }]), '<atlan-brain>') !== undefined).toBe(false)
    expect(held([{ role: 'assistant', content: [{ type: 'text', text: INDEX }] }], '<atlan-brain>') !== undefined).toBe(false)
    expect(held({ deny: 'gone' }, '<atlan-brain>') !== undefined).toBe(false)
  })

  test('counts the memory as held only when the laptop lists every note of it', () => {
    const one = 'Global: /home/me/memories/global/\n- short.md: Prefers short replies (2026-12-20)'
    const two = INDEX.replace('\n\n## Skills', '\nProject research:\n- Finance format (research/short.md, 2026-12-20)\n\n## Skills')
    expect(isMemoryHeld(one, INDEX)).toBe(true)
    // Another project's note can have the same file name and day.
    expect(isMemoryHeld(one, two)).toBe(false)
    expect(isMemoryHeld(`${one}\n\nThis project, ~/work/research: /home/me/memories/research/\n- short.md: Finance format (2026-12-20)`, two)).toBe(true)
    expect(isMemoryHeld(one.replace('short.md', 'very-short.md'), INDEX)).toBe(false)
    expect(isMemoryHeld(one.replace('2026-12-20', '2026-12-19'), INDEX)).toBe(false)
    expect(isMemoryHeld(one, INDEX.replace(/- Prefers.*\n/, 'Memory is turned off.\n'))).toBe(false)
  })

  test('counts the instructions as held only when the laptop gave every line of them', () => {
    const cut = WRITTEN.replace('Answer in English.', '> Answer in Eng...').replace('Prefer ours.', '> Prefer ours.\nThe rest is in Atlan, Agent Brain.')
    const given = 'Instructions from your Atlan Brain:\n\nAnswer in English.\n\n## Skills\nPrefer ours.'
    for (const index of [INDEX, WRITTEN, cut]) expect(isWrittenHeld(given, index)).toBe(true)
    for (const index of [WRITTEN, cut]) expect(isWrittenHeld(given.replace('English', 'French'), index)).toBe(false)
  })

  test('keeps only the parts aireg does not add, and nothing it cannot tell apart', () => {
    const both = { isWritten: true, isMemory: true }
    expect(withoutLaptops(WRITTEN, both)).toBe(withoutLaptops(INDEX, both))
    expect(withoutLaptops(INDEX, both)).toBe(`<atlan-brain>\n${FRAME}\n\n## Skills\n- release-notes: Writes release notes\n\n## Apps\n- tracker: Issues\n</atlan-brain>`)
    const onePart = '<atlan-brain>\nall in one part\n</atlan-brain>'
    expect(withoutLaptops(onePart, both)).toBe(undefined)
    expect(withoutLaptops(onePart, { isWritten: false, isMemory: true })).toBe(onePart)
  })

  test('names a tool as the session lists it, a claude.ai connector included', () => {
    expect(listedName('plugin:atlanai:atlan', MEMORY_READ)).toBe('mcp__plugin_atlanai_atlan__mcp__memory_read')
    expect(listedName('claude.ai Atlan registry', MEMORY_READ)).toBe('mcp__claude_ai_Atlan_registry__mcp__memory_read')
  })
})
