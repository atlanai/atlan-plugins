// The person's shared memory at the start of a Claude Code conversation: one read of the server's
// index (their notes, skills and connected apps) over the plugin's own signed-in connection, put
// beside the first prompt and again once a compaction or /clear has dropped it.
//
// It rides prompt.submit, and learns what the conversation already holds by reading it: where an
// organization manages Claude Code, a user plugin's prompt.context, session.compact, session.append
// and classic.SessionStart hooks are all skipped. Nothing here logs, stores or reports a note.

import type { EngineInterface } from 'claude-code'

type Dollar = EngineInterface

/** The memory read's name on the server. The start text in plugin.toml and the skills name it too. */
export const MEMORY_READ = 'mcp__memory_read'
/** The server's key in this plugin's .mcp.json. */
const SERVER = 'atlan'
/** How long a prompt waits for the index before going on; a late one joins the next prompt. */
export const INDEX_WAIT_MS = 2500
/** The same, once the connection has failed twice: enough for one that is back, too little to notice. */
export const SHORT_WAIT_MS = 250
const INDEX_CHARS = 9000
/** Reads that may fail before the session stops asking, and failed connections before a prompt waits only a moment for one. */
const MAX_FAILURES = 2
const INDEX_OPEN = '<atlan-brain>'
const INDEX_CLOSE = '</atlan-brain>'
/** How `aireg brain hook` opens the notes, and the Brain's instructions, it adds from this laptop's own copy. */
const LAPTOP_OPEN = '<atlan-memory>'
const LAPTOP_WRITTEN = 'Instructions from your Atlan Brain:'
/** The index's own lines around the Brain's instructions. */
const WRITTEN_HEADING = '## Written in Atlan by the person or their organization'
const WRITTEN_MORE = 'The rest is in Atlan, Agent Brain.'

/** Facts, never orders: a hook's text that commands reads as an injection. Each is said once a conversation. */
export const signedOut = (plugin: string) =>
  "Atlan Trident is not signed in here, so this person's saved notes, skills and apps did not load. They sign in from " +
  `\`/mcp\` (\`plugin:${plugin}:${SERVER}\`, or \`${SERVER}\` if they added it by hand), from the MCP settings of an app ` +
  `without \`/mcp\`, or with \`claude mcp login plugin:${plugin}:${SERVER}\` in a terminal. The atlan-get-started skill has ` +
  "each app's step."
export const NOT_LOADED =
  "This person's saved notes from Atlan have not loaded into this conversation, which does not mean there are none. " +
  `\`${MEMORY_READ}\` on the \`${SERVER}\` server returns them.`

type Loaded = { state: 'ready'; text: string } | { state: 'none' | 'signed-out' | 'failed' }

export type Memory = {
  load?: Promise<Loaded>
  hasWaited: boolean
  /** Whether the server lists the tool, as this read found it: until it is known to, nothing names the tool. */
  isListed: boolean
  failures: number
  /** Prompts that found no server, no sign-in or no tool. */
  misses: number
  told: Set<string>
}
export const newMemory = (): Memory => ({ hasWaited: false, isListed: false, failures: 0, misses: 0, told: new Set() })

/** `line` the first time, then nothing. */
function once(memory: Memory, line: string): string | undefined {
  if (memory.told.has(line)) return undefined
  memory.told.add(line)
  return line
}

/** A server's tool as the session lists it: `plugin:atlanai:atlan` is `mcp__plugin_atlanai_atlan__…`. */
export const listedName = (server: string, tool: string) => `mcp__${server.replace(/[^A-Za-z0-9_-]/g, '_')}__${tool}`

/**
 * The index less what aireg gave the session: the Brain's instructions, its memory, or both. One that is not in the
 * index's own parts is dropped only when aireg gave both.
 * The last heading of a name is the index's own: only the instructions, which come first, can repeat one.
 */
export function withoutLaptops(text: string, told: { isWritten: boolean; isMemory: boolean }): string | undefined {
  if (!told.isWritten && !told.isMemory) return text
  const memory = text.lastIndexOf('\n## Memory\n')
  const skills = text.lastIndexOf('\n## Skills\n')
  if (memory < 0 || skills < memory) return told.isWritten && told.isMemory ? undefined : text
  const opening = text.slice(0, memory).trimEnd()
  const kept = told.isWritten ? `${INDEX_OPEN}\n${opening.split('\n').pop()}` : opening
  return `${kept}\n${text.slice(told.isMemory ? skills : memory)}`
}

/**
 * The conversation's text that holds the block now. The tag must end its line, so a summary or a question that only
 * names it does not count, and neither does a tool's result.
 */
export function held(rows: unknown, opening: string): string | undefined {
  if (!Array.isArray(rows)) return undefined
  const texts = rows.flatMap(row => {
    if (row?.role !== 'user') return []
    return Array.isArray(row.content) ? row.content.map((block: { type?: unknown; text?: unknown }) => (block?.type === 'text' ? block.text : undefined)) : [row.content]
  })
  return texts.find((text): text is string => typeof text === 'string' && text.includes(`${opening}\n`))
}

/**
 * Whether the laptop's list already holds every note of the index's memory, each by its folder, file name and day. The
 * two can be other copies, or other organizations' memories, and neither names its own: in any doubt the index's stays.
 */
export function isMemoryHeld(laptop: string, index: string): boolean {
  const from = index.lastIndexOf('\n## Memory\n')
  const notes = index.slice(from, index.lastIndexOf('\n## Skills\n')).split('\n').filter(line => line.startsWith('- '))
  const listed = new Set<string>()
  let folder: string | undefined
  for (const line of laptop.split('\n')) {
    // A section opens with the folder its notes are in: `Global: /home/me/memories/global/`.
    if (/^(?:Global|This project, .+): .+[\\/]$/.test(line)) folder = lastPart(line)
    const [, file, day] = /^- (\S+\.md): .*\((\d{4}-\d{2}-\d{2})\)$/.exec(line) ?? []
    if (folder && file) listed.add(`${folder}/${file}, ${day}`)
  }
  return notes.length > 0 && notes.every(note => listed.has(/\(([^()]+\.md, \d{4}-\d{2}-\d{2})\)$/.exec(note)?.[1] ?? ''))
}

/**
 * Whether the laptop gave every line of the Brain's instructions that the index holds. Its copy can be older than an
 * edit made in Atlan, and a line the server cut or cleaned is at worst said twice.
 */
export function isWrittenHeld(laptop: string, index: string): boolean {
  const opening = index.slice(0, Math.max(index.lastIndexOf('\n## Memory\n'), 0)).trimEnd().split('\n')
  const from = opening.indexOf(WRITTEN_HEADING)
  if (from < 0) return true
  const given = laptop.split('\n').map(line => line.trim())
  return opening
    .slice(from + 1, -1)
    .map(line => line.replace(/^> ?/, '').trim())
    .filter(line => line && line !== WRITTEN_MORE)
    .every(line => (line.endsWith('...') ? given.some(one => one.startsWith(line.slice(0, -3))) : given.includes(line)))
}

const lastPart = (path: string) => path.split(/[\\/]+/).filter(Boolean).pop()

/** The repository's address, which Claude Code gives without credentials, or else the folder's name. */
async function projectOf($: Dollar): Promise<string | undefined> {
  const repo = await $.session.repo().catch(() => null)
  return repo?.remote ?? lastPart(repo?.root ?? (await $.session.cwd()))
}

async function load($: Dollar, memory: Memory): Promise<Loaded> {
  const at = await $.mcp.connect(SERVER).catch(() => undefined)
  const names = (await $.tool.list()).map(tool => tool.name)
  // The Atlan app signs its own `atlan` in to the sessions it starts, and hides this plugin's there.
  const servers = [...(at?.isConnected ? [at.server] : []), SERVER]
  // A server older than the tool does not list it, and is never asked.
  const server = servers.find(one => names.includes(listedName(one, MEMORY_READ)))
  if (!server) {
    // One that waits for its own sign-in lists only `mcp__atlan__authenticate`.
    const isReached = names.some(name => name.startsWith(listedName(SERVER, 'mcp__')))
    return { state: at?.isConnected === false && at.reason === 'auth' && !isReached ? 'signed-out' : 'none' }
  }
  memory.isListed = true
  const project = await projectOf($)
  const args = { ...(project ? { project } : {}), max_chars: INDEX_CHARS, session_start: true }
  const result = await $.mcp.call(server, MEMORY_READ, args).catch(() => undefined)
  const text = (result?.content ?? []).map(block => (block.type === 'text' ? (block.text ?? '') : '')).join('\n').trim()
  // Only the whole block goes beside a prompt: nothing after it, and no more than was asked for.
  const isIndex = text.startsWith(INDEX_OPEN) && text.endsWith(INDEX_CLOSE) && text.indexOf(INDEX_CLOSE) === text.lastIndexOf(INDEX_CLOSE) && [...text].length <= INDEX_CHARS
  return result?.isError === false && isIndex ? { state: 'ready', text } : { state: 'failed' }
}

async function isOff($: Dollar): Promise<boolean> {
  return /^(?:0|false)$/i.test((await $.env.get('ATLAN_PLUGIN_MEMORY').catch(() => undefined)) ?? '')
}

async function startLoad($: Dollar, memory: Memory): Promise<void> {
  if (memory.load || memory.failures >= MAX_FAILURES || (await isOff($))) return
  // The read-ahead and the first prompt can both be past that await.
  if (memory.load) return
  memory.hasWaited = false
  memory.isListed = false
  memory.load = load($, memory).catch((): Loaded => ({ state: 'none' }))
}

/** Reads ahead at session start, so the first prompt seldom waits. A server not connected yet is left to that prompt. */
export async function readAhead($: Dollar, memory: Memory): Promise<void> {
  if (held(await $.session.messages({ as: 'api' }), INDEX_OPEN)) return
  await startLoad($, memory)
  const ahead = memory.load
  const loaded = await ahead
  if (loaded?.state !== 'ready' && memory.load === ahead) memory.load = undefined
}

/** What to put beside this prompt: the index when the conversation does not hold it, one line once when it could not load, or nothing. */
export async function indexFor($: Dollar, memory: Memory): Promise<string | undefined> {
  const rows = await $.session.messages({ as: 'api' })
  if (held(rows, INDEX_OPEN)) return undefined
  await startLoad($, memory)
  if (!memory.load) return undefined
  const laptop = held(rows, LAPTOP_OPEN)
  const miss = (line: string) => (laptop ? undefined : once(memory, line))
  // One wait a read: a read still out after it is only picked up, never waited on again.
  const wait = memory.hasWaited ? 0 : memory.misses >= MAX_FAILURES ? SHORT_WAIT_MS : INDEX_WAIT_MS
  const loaded = await Promise.race([memory.load, $.clock.sleep(wait).then(() => undefined)])
  memory.hasWaited = true
  if (!loaded) return memory.isListed ? miss(NOT_LOADED) : undefined
  memory.load = undefined
  if (loaded.state === 'ready') {
    const written = held(rows, LAPTOP_WRITTEN)
    const isWritten = written !== undefined && isWrittenHeld(written, loaded.text)
    const isMemory = laptop !== undefined && isMemoryHeld(laptop, loaded.text)
    return withoutLaptops(loaded.text, { isWritten, isMemory })
  }
  if (loaded.state !== 'failed') {
    memory.misses += 1
    return loaded.state === 'signed-out' ? miss(signedOut($.plugin.name)) : undefined
  }
  memory.failures += 1
  return miss(NOT_LOADED)
}
