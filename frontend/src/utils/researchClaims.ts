import type { ResearchReport } from '../types/research'
import type { AnswerClaim } from '../../shared/answerClaims'

/** Reuse Thinking markup, while allowing several atomic claims on one span. */
export function researchClaimAnnotations(report: ResearchReport): AnswerClaim[] {
  const chars = Array.from(report.markdown)
  const ids = new Set<string>()
  return (report.atomic_claims ?? []).map(claim => {
    if (!claim.claim_id || ids.has(claim.claim_id) || claim.start < 0 || claim.end <= claim.start
      || chars.slice(claim.start, claim.end).join('') !== claim.text) throw new Error('Invalid Research claim anchor')
    ids.add(claim.claim_id)
    return { claim_id: claim.claim_id, start: claim.start, end: claim.end, text: claim.text,
      supports: claim.supports.map(support => {
        const citation = report.citations.find(c => c.evidence_ids.includes(support.evidence_id)
          && c.doc_id === support.doc_id && c.content_hash === support.content_hash
          && c.document_version === support.document_version && c.locator === support.locator)
        if (!citation || !citation.excerpt.includes(support.quote)) throw new Error('Invalid Research claim support')
        return { citation_id: citation.number, quote: support.quote }
      }) }
  })
}
