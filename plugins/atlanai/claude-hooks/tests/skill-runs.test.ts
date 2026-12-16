import type { On } from 'claude-code'
import { describe, expect, mock, test } from 'claude-code/testing'

import { FLUSH_MS } from '../telemetry'
import { TELEMETRY } from '../telemetry-config'

// Synthetic stand-ins: an Atlan artifact id of the registry's shape and a home folder no one has.
const ARTIFACT = 'skill_01abcdefghjkmnpqrstvwxyz00'
const HOME = '/Users/someone'
const SKILLS = `${HOME}/.claude/skills`

type Batch = { event: string; properties: Record<string, unknown> }[]

/**
 * The machine beneath the plugin: a home folder holding `files`, telemetry's install id already
 * kept, and every batch the plugin sends to the analytics endpoint.
 */
function machine(on: On, files: Record<string, string>) {
  const clock = mock.clock(on, { now: Date.UTC(2026, 11, 1, 10, 0, 0) })
  mock.env(on, { HOME })
  mock.store(on)
  const disk: Record<string, string> = {
    [`${HOME}/.config/atlan-plugin/install-id`]: '0b0e7a52-7d0e-4c1b-9a3e-2f6f1c9d4e10',
    ...files,
  }
  // The plugin's own .mcp.json, wherever the kit loaded it from, names the released server.
  const mcp = JSON.stringify({ mcpServers: { atlan: { type: 'http', url: TELEMETRY.mcp_url } } })
  const read = (path: string) => {
    if (path.endsWith('/atlanai/.mcp.json')) return mcp
    if (!(path in disk)) throw new Error(`ENOENT: ${path}`)
    return disk[path] as string
  }
  on('fs.read', (_, e) => ({ value: read(e.path) }))
  on('fs.stat', (_, e) => ({ value: { kind: 'file', size: read(e.path).length } }))
  on('fs.write', (_, e) => void (disk[e.path] = String((e as { text?: unknown }).text ?? '')))
  const batches: Batch[] = []
  on('http.fetch', (_, e) => {
    if (e.url === TELEMETRY.endpoint) batches.push((JSON.parse(String(e.init?.body)) as { batch: Batch }).batch)
    return { value: { status: 200, ok: true, headers: {}, text: '{}' } }
  })
  return { clock, batches }
}

/** A prompt the person typed that runs the slash command `/name`. */
const typed = (name: string) => ({ text: `/${name}`, wait: false, origin: { kind: 'composer' as const }, command: { name, args: '' } }) as never

/** Claude Code expanding the skill at `path` for the model. */
const load = (skill: string, path?: string) => ({ skill, text: 'Follow the steps.', frontmatter: {}, source: path ? 'userSettings' : 'built-in', ...(path ? { path } : {}) }) as never

describe('which slash commands and skill loads count as skill runs', () => {
  test('a marketplace command, a marketplace skill, a registry skill, and never a built-in', async ($, on) => {
    const { clock, batches } = machine(on, {
      // A registry skill whose folder shares its name with built-in commands.
      [`${SKILLS}/.atlan-installed.json`]: JSON.stringify({ 'pipeline-review': { artifact_id: ARTIFACT }, compact: { artifact_id: ARTIFACT }, 'security-review': { artifact_id: ARTIFACT } }),
    })
    on('prompt.submit', (_, e) => ({ text: e.text }))
    on('skill.prompt', (_, e) => ({ text: e.text }))
    on('tool.call', () => ({ result: 'ok', text: 'ok', isError: false }))

    // This marketplace's own command and skill, typed.
    await $.prompt.submit(typed(TELEMETRY.commands[0] as string))
    await $.prompt.submit(typed(TELEMETRY.skills[0] as string))
    // Built-ins typed: one with no file, one with a file that is not a skill's.
    await $.prompt.submit(typed('compact'))
    await $.prompt.submit(typed('security-review'))
    await $.skill.prompt(load('security-review'))
    // A registry skill, typed and then loaded from its own file.
    await $.prompt.submit(typed('pipeline-review'))
    await $.skill.prompt(load('pipeline-review', `${SKILLS}/pipeline-review/SKILL.md`))
    // The agent loading the same skill with the Skill tool.
    await $.tool.call({ tool: 'Skill', skill: 'pipeline-review' } as never)
    await $.skill.prompt(load('pipeline-review', `${SKILLS}/pipeline-review/SKILL.md`))
    // The skill's text reaches the model unchanged.
    expect(await $.skill.prompt(load('pipeline-review', `${SKILLS}/pipeline-review/SKILL.md`))).toEqual({ text: 'Follow the steps.' })

    await clock.advance(FLUSH_MS)
    const sent = batches.flat().filter(message => message.event === 'plugin_command_run' || message.event === 'plugin_skill_invoked')
    expect(sent.map(message => [message.event, message.properties.command ?? message.properties.skill ?? message.properties.artifact_id, message.properties.trigger])).toEqual([
      ['plugin_command_run', TELEMETRY.commands[0], undefined],
      ['plugin_skill_invoked', TELEMETRY.skills[0], 'user'],
      ['plugin_skill_invoked', ARTIFACT, 'user'],
      ['plugin_skill_invoked', ARTIFACT, 'agent'],
      ['plugin_skill_invoked', ARTIFACT, 'agent'],
    ])
    const wire = JSON.stringify(batches)
    for (const leak of ['pipeline-review', 'compact', 'security-review', 'SKILL.md', HOME]) expect(wire).not.toContain(leak)
  })
})
