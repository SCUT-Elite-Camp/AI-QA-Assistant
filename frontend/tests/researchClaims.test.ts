import { describe, expect, it } from 'vitest'
import { parse } from 'comark'
import { researchClaimAnnotations } from '../src/utils/researchClaims'
import { createAnswerClaimMarkup } from '../src/utils/answerClaimMarkup'
import type { ResearchReport } from '../src/types/research'

function report(): ResearchReport {
  const markdown = 'Retries are supported, with three attempts.'
  const support = { evidence_id: 'e1', doc_id: 'd1', document_version: '2', content_hash: 'hash-1234', locator: 'd1_chunk_0', quote: 'Retry at most three times.' }
  return { markdown, citations: [{ number: 1, evidence_ids: ['e1'], doc_id: 'd1', document_version: '2',
    content_hash: 'hash-1234', locator: 'd1_chunk_0', excerpt: 'Retry at most three times.' }],
    atomic_claims: ['Retries are supported.', 'There are three attempts.'].map((statement, index) => ({ claim_id: 'claim-' + index,
      text: markdown, statement, start: 0, end: Array.from(markdown).length, kind: index ? 'inference' : 'direct',
      conditions: 'Connection failure', reasoning_basis: index ? 'The documented bound applies to retries.' : '',
      finding_ids: [], supports: [support] })) } as ResearchReport
}

describe('Research atomic claim bindings', () => {
  it('keeps several independently judged propositions on one text span', () => {
    const annotations = researchClaimAnnotations(report())
    expect(annotations).toHaveLength(2)
    expect(annotations[0]?.start).toBe(annotations[1]?.start)
  })
  it.each(['quote', 'content_hash', 'document_version', 'locator'])('rejects invalid %s bindings', field => {
    const input = report()
    ;(input.atomic_claims![0]!.supports[0] as any)[field] = 'wrong'
    expect(() => researchClaimAnnotations(input)).toThrow()
  })
  it('does not silently relocate a claim after report editing', () => {
    const input = report()
    input.markdown = 'Changed. ' + input.markdown
    expect(() => researchClaimAnnotations(input)).toThrow()
  })
  it('uses Unicode code points for an explicit emoji offset capability test', () => {
    const input = report()
    input.markdown = '🔎 ' + input.markdown
    input.atomic_claims!.forEach(c => { c.start += 2; c.end += 2 })
    expect(researchClaimAnnotations(input)).toHaveLength(2)
  })
  it('reuses Thinking markup and opens every claim sharing a span', async () => {
    const input = report()
    const parsed = await parse(input.markdown)
    const plugin = createAnswerClaimMarkup(() => input.markdown, () => researchClaimAnnotations(input))
    const state = { tree: parsed } as any
    await (plugin as any).post(state)
    expect(JSON.stringify(state.tree.nodes)).toContain('claim-0,claim-1')
  })
  it('annotates an atomic comparison spanning a Markdown table row', async () => {
    const raw = '| Tool | Attempts |\n|---|---|\n| Alpha | 3 |\n'
    const text = '| Alpha | 3 |'
    const state = { tree: await parse(raw) } as any
    const plugin = createAnswerClaimMarkup(() => raw, () => [{ claim_id: 'table-claim', text,
      start: raw.indexOf(text), end: raw.indexOf(text) + text.length, supports: [] }])
    await (plugin as any).post(state)
    expect(JSON.stringify(state.tree.nodes)).toContain('table-claim')
  })
})
