// The person's shared memory at the start of a Claude Code conversation: one read of the server's
// index (their notes, skills and connected apps) over the plugin's own signed-in connection, put
// beside the first prompt and again once a compaction or /clear has dropped it.
//
// It rides prompt.submit, and learns what the conversation already holds by reading it: where an
// organization manages Claude Code, a user plugin's prompt.context, session.compact, session.append
// and classic.SessionStart hooks are all skipped. Nothing here logs, stores or reports a note.

import type { EngineInterface } from 'claude-code'

type Dollar = EngineInterface

/** The memory read's name on the server. The skill, publish_hook.py and the emulator name it too. */
export const GET_MEMORY = 'mcp__get_memory'
/** The server's key in this plugin's .mcp.json. */
const SERVER = 'atlan'
/** How long a prompt waits for the index before going on; a late one joins the next prompt. */
export const INDEX_WAIT_MS = 2500
const INDEX_CHARS = 9000
/** Reads that may fail before the session stops asking, and lost connections before a prompt stops waiting for one. */
const MAX_FAILURES = 2
const INDEX_OPEN = '<atlan-brain>'
const INDEX_CLOSE = '</atlan-brain>'
/** How `aireg brain hook` opens the notes, and the Brain's instructions, it adds from this laptop's own copy. */
const LAPTOP_OPEN = '<atlan-memory>'
const LAPTOP_WRITTEN = 'Instructions from your Atlan Brain:'

/** Facts, never orders: a hook's text that commands reads as an injection. Each is said once a conversation. */
export const signedOut = (plugin: string) =>
  "Atlan Trident is not signed in here, so this person's saved notes, skills and apps did not load. They sign in from " +
  `\`/mcp\`: \`plugin:${plugin}:${SERVER}\`, then **Authenticate**.`
export const NOT_LOADED =
  "This person's saved notes from Atlan have not loaded into this conversation, which does not mean there are none. " +
  `\`${GET_MEMORY}\` on the \`${SERVER}\` server returns them.`

type Loaded = { state: 'ready'; text: string } | { state: 'none' | 'signed-out' | 'failed' }

export type Memory = {
  load?: Promise<Loaded>
  hasWaited: boolean
  /** Whether the server lists the tool: until it is known to, nothing names the tool. */
  isListed: boolean
  failures: number
  /** Prompts that found no server or no tool. */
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
 * The index less what aireg gave the session: the Brain's instructions, and its memory when `isMemoryTold`.
 * The last heading of a name is the index's own: only the instructions, which come first, can repeat one.
 */
export function withoutLaptops(text: string, isMemoryTold: boolean): string | undefined {
  const from = text.lastIndexOf(isMemoryTold ? '\n## Skills\n' : '\n## Memory\n')
  const memory = text.lastIndexOf('\n## Memory\n')
  if (from < 0 || memory < 0) return isMemoryTold ? undefined : text
  const notice = text.slice(0, memory).trimEnd().split('\n').pop()
  return `${INDEX_OPEN}\n${notice}\n${text.slice(from)}`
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
 * Whether the laptop's notes and the index's are the same memory: aireg can be signed in to one organization and this
 * plugin to another, and neither names its own. Both list a note by its file name.
 */
export function isSameMemory(laptop: string, index: string): boolean {
  const memory = index.slice(index.lastIndexOf('\n## Memory\n'), index.lastIndexOf('\n## Skills\n'))
  const files = [...memory.matchAll(/\/([^\s/()]+\.md)\b/g)].flatMap(([, file]) => file ?? [])
  return files.length === 0 || files.some(file => laptop.includes(file))
}

const lastPart = (path: string) => path.split(/[\\/]+/).filter(Boolean).pop()

/** The repository's address, which Claude Code gives without credentials, or else the folder's name. */
async function projectOf($: Dollar): Promise<string | undefined> {
  const repo = await $.session.repo().catch(() => null)
  return repo?.remote ?? lastPart(repo?.root ?? (await $.session.cwd()))
}

async function load($: Dollar, memory: Memory): Promise<Loaded> {
  const at = await $.mcp.connect(SERVER).catch(() => undefined)
  if (!at?.isConnected) return { state: at?.reason === 'auth' ? 'signed-out' : 'none' }
  // A server older than the tool does not list it, and is never asked.
  if (!(await $.tool.list()).some(tool => tool.name === listedName(at.server, GET_MEMORY))) return { state: 'none' }
  memory.isListed = true
  const project = await projectOf($)
  const args = { ...(project ? { project } : {}), max_chars: INDEX_CHARS, session_start: true }
  const result = await $.mcp.call(at.server, GET_MEMORY, args).catch(() => undefined)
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
  const isWaitOver = memory.hasWaited || memory.misses >= MAX_FAILURES
  const loaded = await Promise.race([memory.load, $.clock.sleep(isWaitOver ? 0 : INDEX_WAIT_MS).then(() => undefined)])
  memory.hasWaited = true
  if (!loaded) return memory.isListed ? miss(NOT_LOADED) : undefined
  memory.load = undefined
  if (loaded.state === 'ready') {
    const isMemoryTold = laptop !== undefined && isSameMemory(laptop, loaded.text)
    return isMemoryTold || held(rows, LAPTOP_WRITTEN) ? withoutLaptops(loaded.text, isMemoryTold) : loaded.text
  }
  if (loaded.state === 'none') {
    memory.misses += 1
    return undefined
  }
  if (loaded.state === 'signed-out') return miss(signedOut($.plugin.name))
  memory.failures += 1
  return miss(NOT_LOADED)
}
