import { prefersChineseFailureMessage, publicNoRelevantContextMessage } from '../../shared/utils/queryLanguage'

export { prefersChineseFailureMessage, publicNoRelevantContextMessage }

/** Public failures are selected from a fixed vocabulary; provider bodies stay server-side. */
export class ChatModelFailure extends Error {
  constructor(readonly code: 'model_daily_quota' | 'model_rate_limit' | 'model_unavailable') {
    super(code)
    this.name = 'ChatModelFailure'
  }
}

export function classifyModelFailure(message: unknown): ChatModelFailure | undefined {
  if (typeof message !== 'string' || !/\bLLM\b|free-models-per-(?:day|min)/i.test(message)) return
  if (/free-models-per-day/i.test(message)) return new ChatModelFailure('model_daily_quota')
  if (/\b429\b|free-models-per-min/i.test(message)) return new ChatModelFailure('model_rate_limit')
  return new ChatModelFailure('model_unavailable')
}

/** Only server-issued terminal codes are mapped; source failures stay fail closed. */
export class ChatAnswerFailure extends Error {
  constructor(readonly code: 'quality_validation_failed' | 'retrieval_error' | 'tool_error' | 'agent_limit_reached' | 'unsupported' | 'answer_timeout',
    readonly suggestWithoutKnowledgeBase = false) {
    super(code)
    this.name = 'ChatAnswerFailure'
  }
}

export function classifyAgentFailure(status: unknown, suggestWithoutKnowledgeBase = false): ChatAnswerFailure | ChatModelFailure | undefined {
  if (status === 'llm_error') return new ChatModelFailure('model_unavailable')
  if (status === 'quality_validation_failed' || status === 'retrieval_error' || status === 'tool_error'
    || status === 'agent_limit_reached' || status === 'unsupported') return new ChatAnswerFailure(status, suggestWithoutKnowledgeBase)
}

const ANSWER_FAILURE_MESSAGES: Record<ChatAnswerFailure['code'], { en: string; zh: string }> = {
  quality_validation_failed: {
    en: 'The generated answer could not be verified against the cited source excerpts. No answer was saved. Please refine the question or try again.',
    zh: '生成的回答无法通过所引用原文片段的核验，本次未保存回答。请细化问题或稍后重试。',
  },
  retrieval_error: {
    en: 'The document search service is unavailable. Please try again shortly.',
    zh: '文档检索服务当前不可用，请稍后重试。',
  },
  tool_error: {
    en: 'A required document tool failed. Please try again shortly.',
    zh: '所需的文档工具执行失败，请稍后重试。',
  },
  agent_limit_reached: {
    en: 'The request reached its execution limit. Please narrow the question and try again.',
    zh: '请求已达到执行上限，请缩小问题范围后重试。',
  },
  unsupported: {
    en: 'The configured model cannot process this input. Please choose a supported input or model.',
    zh: '当前配置的模型不支持处理该输入，请更换支持的输入或模型。',
  },
  answer_timeout: {
    en: 'The answer took too long to complete. No answer was saved. Please narrow the question or try again.',
    zh: '生成回答超时，本次未保存回答。请缩小问题范围或稍后重试。',
  },
}

const MODEL_FAILURE_MESSAGES: Record<ChatModelFailure['code'], { en: string; zh: string }> = {
  model_daily_quota: {
    en: 'The model’s daily free quota has been reached. Try again after it resets or use another configured model.',
    zh: '当前模型今日免费额度已用尽，请待额度重置后重试或切换其他模型。',
  },
  model_rate_limit: {
    en: 'The model is receiving too many requests. Please wait a moment and try again.',
    zh: '当前模型请求过于频繁，请稍候再试。',
  },
  model_unavailable: {
    en: 'The model service is unavailable. Please try again shortly.',
    zh: '模型服务当前不可用，请稍后重试。',
  },
}

export function publicChatFailure(error: unknown, query?: string) {
  const lang = prefersChineseFailureMessage(query) ? 'zh' : 'en'
  if (error instanceof ChatAnswerFailure) {
    const hint = error.code === 'quality_validation_failed' && error.suggestWithoutKnowledgeBase
      ? (lang === 'zh' ? ' 如果是通用问题，可以关闭知识库检索后重试。' : ' For a general question, turn off Knowledge base retrieval and try again.')
      : ''
    return { status: error.code, message: ANSWER_FAILURE_MESSAGES[error.code][lang] + hint }
  }
  if (error instanceof ChatModelFailure) {
    return { status: error.code, message: MODEL_FAILURE_MESSAGES[error.code][lang] }
  }
  if (error instanceof Error && error.message === 'agent_unavailable') {
    return {
      status: 'service_unavailable',
      message: lang === 'zh'
        ? '问答服务当前不可用，未释放任何回答，请稍后重试。'
        : 'The answer service is unavailable. No answer is being released. Please try again shortly.',
    }
  }
  return {
    status: 'answer_failed',
    message: lang === 'zh'
      ? '回答未能通过身份、来源权限、版本或持久化安全检查，未释放任何回答，请重试。'
      : 'The answer could not pass identity, source access, version, or persistence checks. No answer is being released. Please retry.',
  }
}
