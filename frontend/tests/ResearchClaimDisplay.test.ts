// @vitest-environment jsdom
import { mount } from '@vue/test-utils'
import { h, Suspense } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import ResearchReport from '../src/components/research/ResearchReport.vue'

vi.mock('../src/components/chat/ModalDocumentViewer.vue', () => ({ default: {
  props: ['open', 'doc'], template: '<div v-if="open" data-reader>{{ doc?.anchor_excerpt }}</div>',
} }))

function render() {
  const markdown = '## Summary\n\nAlpha is ready.[1][2]\n\n## Evidence and analysis\n\nScope.\n\n## Limitations and uncertainty\n\nLimited scope.'
  const text = 'Alpha is ready.'
  const citations = ['Alpha readiness was recorded.', 'Readiness depends on current permission.'].map((quote, i) => ({
    number: i + 1, evidence_id: 'e' + i, evidence_ids: ['e' + i], doc_id: 'd' + i,
    title: 'Access source ' + i, document_version: '1', content_hash: 'hash-' + i,
    locator: 'd' + i + '_chunk_0', excerpt: quote,
  }))
  const atomic_claims = citations.map((c, i) => ({ claim_id: 'claim-' + i, text, statement: i ? 'Readiness is conditional.' : text,
    start: markdown.indexOf(text), end: markdown.indexOf(text) + text.length, kind: i ? 'inference' : 'direct',
    conditions: i ? 'Current permission' : '', reasoning_basis: i ? 'Condition stated in the original.' : '', finding_ids: [],
    supports: [{ evidence_id: c.evidence_id, doc_id: c.doc_id, document_version: c.document_version,
      content_hash: c.content_hash, locator: c.locator, quote: c.excerpt }] }))
  atomic_claims[0]!.supports.push({ ...atomic_claims[1]!.supports[0]! })
  const report = { report_id: 'report-1', research_id: 'research-1', markdown, citations, atomic_claims,
    result_status: 'complete', conflicts: [], limitations: [], claim_ids: [], evidence_ids: [], revision: 1, review_status: 'passed' }
  return mount({ render: () => h(Suspense, {}, { default: () => h(ResearchReport, {
    job: { research_id: 'research-1', status: 'completed' } as any, report: report as any,
  }) }) }, { global: { stubs: {
    UModal: { props: ['open'], template: '<div v-if="open" role="dialog"><slot name="body" /></div>' },
    UButton: { props: ['label'], template: '<button>{{ label }}<slot /></button>' }, UBadge: true, UIcon: true,
    ResearchMessageActions: true, ResearchSources: true,
  } } })
}

describe('Research claim interaction', () => {
  it('opens all propositions on a shared fragment and routes the exact quote to the existing Reader', async () => {
    const wrapper = render()
    await vi.waitFor(() => expect(wrapper.find('span.answer-claim').exists()).toBe(true))
    await wrapper.get('span.answer-claim').trigger('click')
    const modal = wrapper.get('[role="dialog"]')
    expect(modal.text()).toContain('Direct evidence · reviewed')
    expect(modal.text()).toContain('Inference · reviewed')
    expect(modal.text()).toContain('Current permission')
    expect(modal.findAll('blockquote').map(b => b.text())).toEqual([
      'Alpha readiness was recorded.', 'Readiness depends on current permission.', 'Readiness depends on current permission.',
    ])
    await modal.findAll('button')[1]!.trigger('click')
    expect(wrapper.get('[data-reader]').text()).toBe('Readiness depends on current permission.')
    wrapper.unmount()
  })
})
