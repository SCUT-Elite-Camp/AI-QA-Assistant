import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import {
  ChatAnswerFailure,
  classifyAgentFailure,
  classifyModelFailure,
  prefersChineseFailureMessage,
  publicChatFailure,
  publicNoRelevantContextMessage,
} from '../server/utils/chatFailure'
import { coreQuestionText, explicitLanguagePreference } from '../shared/utils/queryLanguage'

describe('safe answer failures', () => {
  it('offers the knowledge base toggle for a Fast grounding failure', () => {
    const groundedFast = classifyAgentFailure('quality_validation_failed', true)
    expect(publicChatFailure(groundedFast).message).toContain('turn off Knowledge base retrieval')
    expect(publicChatFailure(classifyAgentFailure('quality_validation_failed')).message).not.toContain('turn off')
  })
  it('reports claim binding failures without mislabeling them as access failures', () => {
    const failure = publicChatFailure(classifyAgentFailure('quality_validation_failed'))
    expect(failure.status).toBe('quality_validation_failed')
    expect(failure.message).toContain('cited source excerpts')
    expect(failure.message).not.toContain('identity')
    expect(publicChatFailure(classifyAgentFailure('llm_error')).status).toBe('model_unavailable')
    expect(publicChatFailure(new ChatAnswerFailure('answer_timeout')).status).toBe('answer_timeout')
    expect(classifyAgentFailure('private source body')).toBeUndefined()
    expect(classifyAgentFailure('forbidden')).toBeUndefined()
  })
  it('distinguishes daily quota, short limits and unavailable models', () => {
    expect(classifyModelFailure('LLM API 429 free-models-per-day')?.code).toBe('model_daily_quota')
    expect(classifyModelFailure('LLM API 429')?.code).toBe('model_rate_limit')
    expect(classifyModelFailure('LLM API 503')?.code).toBe('model_unavailable')
  })
  it('keeps source errors fail closed and never forwards raw provider details', () => {
    expect(classifyModelFailure('Confluence read returned 429')).toBeUndefined()
    expect(publicChatFailure(new Error('private source body')).message).not.toContain('private source body')
    expect(publicChatFailure(classifyModelFailure('LLM API 503 secret-provider-details')).message).not.toContain('secret-provider-details')
  })
  it('[Language/Unicode capability regression test — Issue #73] localizes public failure messages when the active query is Chinese and respects explicit overrides', () => {
    const zhFailure = publicChatFailure(classifyAgentFailure('quality_validation_failed'), '为什么没有通过核验？')
    expect(zhFailure.status).toBe('quality_validation_failed')
    expect(zhFailure.message).toContain('核验')
    const selectionZh = publicChatFailure(new ChatAnswerFailure('answer_timeout'), '这个字段怎么理解？\nUser-selected phrase (not source evidence): vector_score')
    expect(selectionZh.message).toContain('超时')
    const explicitEn = publicChatFailure(classifyAgentFailure('retrieval_error'), '为什么失败？Answer in English.')
    expect(explicitEn.message).toContain('document search service is unavailable')
    expect(publicChatFailure(classifyAgentFailure('retrieval_error'), '为什么文档是用英文写的？').message).toContain('不可用')
    expect(publicChatFailure(classifyAgentFailure('retrieval_error'), 'Why did the model reply in Chinese?').message).toContain('document search service is unavailable')
  })

  it('[Language/Unicode capability regression test — Issue #73] matches Python shared language matrix, nested quotes, NEL, and O(N) latency', () => {
    const cases = JSON.parse(
      readFileSync(resolve(__dirname, 'fixtures/language_cases.json'), 'utf-8'),
    ) as Array<{ query: string; lang: 'zh' | 'en' | 'match'; explicit: 'zh' | 'en' | null }>

    for (const c of cases) {
      expect(prefersChineseFailureMessage(c.query), `query=${JSON.stringify(c.query)}`).toBe(c.lang === 'zh')
      expect(explicitLanguagePreference(coreQuestionText(c.query)) ?? null, `explicit=${JSON.stringify(c.query)}`).toBe(c.explicit)
    }

    // Public no_relevant_context localization
    expect(publicNoRelevantContextMessage('第一季度现金流是多少？')).toContain('没有足够证据')
    expect(publicNoRelevantContextMessage('What is Q1 cash flow?')).toContain('does not contain enough evidence')

    // O(N) latency on 16,000-char worst-case inputs
    for (const worstCase of [
      'a' + ' '.repeat(15998) + 'b',
      '"'.repeat(16000),
      '“'.repeat(8000) + '”'.repeat(8000),
      '"'.repeat(8000) + '”'.repeat(8000),
      '请' + ' '.repeat(15998),
    ]) {
      const started = performance.now()
      prefersChineseFailureMessage(worstCase)
      expect(performance.now() - started).toBeLessThan(200)
    }
  })
})
