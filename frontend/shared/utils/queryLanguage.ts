export const SELECTION_MARKER = 'User-selected phrase (not source evidence):'

const LINE_BREAK_CHARS = new Set(['\n', '\r', '\v', '\f', '\u0085', '\u2028', '\u2029'])
const WHITESPACE_CHARS = new Set([
  ...LINE_BREAK_CHARS,
  ' ', '\t', '\u00a0', '\u1680', '\u202f', '\u205f', '\u3000', '\ufeff',
  '\u2000', '\u2001', '\u2002', '\u2003', '\u2004', '\u2005', '\u2006', '\u2007', '\u2008', '\u2009', '\u200a',
])

const ASYMMETRIC_OPENERS = new Set(['“', '‘', '「', '『', '《'])
const ASYMMETRIC_CLOSE_TO_OPEN: Record<string, string> = {
  '”': '“',
  '’': '‘',
  '」': '「',
  '』': '『',
  '》': '《',
}

const CLAUSE_BOUNDARY_CHARS = new Set([...'，。！？；：,.!?;:—–([（【/|'])
const QUOTE_OPEN_PREDECESSORS = new Set([...'([{（【:：,，;；=/-—–\'"“‘「『《'])

const WS = '[ \\t\\r\\n\\v\\f\\u0085\\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000\\ufeff]'

const EXPLICIT_DIRECTIVE_RE = new RegExp(
  '(?:'
  + `(?:请|請|麻烦|麻煩|务必|務必)${WS}{0,4}(?:用|使用|以|改用)${WS}{0,4}(?<v1>简体|簡體|繁体|繁體|正体|正體)?(?<l1>中文|汉语|漢語|英文|英语|英語)(?:来|來)?(?:回答|作答|回复|回覆|解释|解釋|总结|總結|说明|說明|输出|輸出)?`
  + `|改用${WS}{0,4}(?<v2>简体|簡體|繁体|繁體|正体|正體)?(?<l2>中文|汉语|漢語|英文|英语|英語)(?:来|來)?(?:回答|作答|回复|回覆|解释|解釋|总结|總結|说明|說明|输出|輸出)?`
  + `|(?:用|使用|以)${WS}{0,4}(?<v3>简体|簡體|繁体|繁體|正体|正體)?(?<l3>中文|汉语|漢語|英文|英语|英語)(?:来|來)?(?:回答|作答|回复|回覆|解释|解釋|总结|總結|说明|說明|输出|輸出)`
  + `|(?<v4>简体|簡體|繁体|繁體|正体|正體)?(?<l4>中文|汉语|漢語|英文|英语|英語)(?:回答|作答|回复|回覆|输出|輸出)`
  + `|(?:please|kindly)${WS}{1,8}(?:answer|reply|respond|write|explain|summarize)${WS}{1,8}in${WS}{1,8}(?:(?<v5>simplified|traditional)${WS}{1,8})?(?<l5>chinese|english)`
  + `|(?:(?:could|can|would|will)${WS}{1,8}you${WS}{1,8}(?:(?:please|kindly)${WS}{1,8})?)?(?:answer|reply|respond|write|explain|summarize)${WS}{1,8}in${WS}{1,8}(?:(?<v6>simplified|traditional)${WS}{1,8})?(?<l6>chinese|english)`
  + `|in${WS}{1,8}(?:(?<v7>simplified|traditional)${WS}{1,8})?(?<l7>chinese|english)${WS}{0,4},?${WS}{0,4}please`
  + ')',
  'gi',
)

const CJK_RE = /[\u3400-\u9fff]/
const KANA_OR_HANGUL_RE = /[\u3040-\u30ff\uac00-\ud7af]/
const ASCII_LETTER_RE = /[A-Za-z]/
const NON_LATIN_SCRIPT_RE = /[\u0400-\u06ff\u0900-\u0fff\uac00-\ud7af\u3040-\u30ff]/
const TRADITIONAL_VARIANT_RE = /^(?:繁体|繁體|正体|正體|traditional)$/i

function isLineBreak(ch: string): boolean {
  return LINE_BREAK_CHARS.has(ch)
}

function isWhitespace(ch: string): boolean {
  return WHITESPACE_CHARS.has(ch)
}

export function trimQuestionWhitespace(text: string): string {
  let start = 0
  let end = text.length
  while (start < end && isWhitespace(text[start]!)) start += 1
  while (end > start && isWhitespace(text[end - 1]!)) end -= 1
  return text.slice(start, end)
}

function isAsciiLetter(ch: string): boolean {
  return (ch >= 'A' && ch <= 'Z') || (ch >= 'a' && ch <= 'z')
}

function isAsciiAlnum(ch: string): boolean {
  return isAsciiLetter(ch) || (ch >= '0' && ch <= '9')
}

function isAsciiWord(ch: string): boolean {
  return isAsciiAlnum(ch) || ch === '_'
}

function isQuoteOpenContext(text: string, index: number): boolean {
  if (index === 0) return true
  const prev = text[index - 1]!
  return isWhitespace(prev) || QUOTE_OPEN_PREDECESSORS.has(prev)
}

export function coreQuestionText(query: string): string {
  const text = String(query || '')
  if (text.startsWith(SELECTION_MARKER)) {
    const selected = trimQuestionWhitespace(text.slice(SELECTION_MARKER.length))
    return selected || text
  }
  const nlIdx = text.indexOf('\n' + SELECTION_MARKER)
  if (nlIdx < 0) return text
  const prefixEnd = nlIdx > 0 && text[nlIdx - 1] === '\r' ? nlIdx - 1 : nlIdx
  const prefix = trimQuestionWhitespace(text.slice(0, prefixEnd))
  if (prefix) return prefix
  const selected = trimQuestionWhitespace(text.slice(nlIdx + 1 + SELECTION_MARKER.length))
  return selected || text
}

function inlineCodeSpans(text: string, start: number, end: number): Array<[number, number]> {
  const runs = Array.from(text.slice(start, end).matchAll(/\x60+/g))
  const nextEndByLength = new Map<number, number>()
  const closingEnds = new Map<number, number>()
  for (let i = runs.length - 1; i >= 0; i -= 1) {
    const run = runs[i]!
    const length = run[0].length
    const close = nextEndByLength.get(length)
    if (close !== undefined) closingEnds.set(run.index, close)
    nextEndByLength.set(length, run.index + length)
  }

  const spans: Array<[number, number]> = []
  let coveredUntil = 0
  for (const run of runs) {
    const close = closingEnds.get(run.index)
    if (run.index >= coveredUntil && close !== undefined) {
      spans.push([start + run.index, start + close])
      coveredUntil = close
    }
  }
  return spans
}

function markdownCodeSpans(text: string): Array<[number, number]> {
  const spans: Array<[number, number]> = []
  let cursor = 0
  let fence: { start: number; marker: string } | undefined
  for (const line of text.matchAll(/(?<![^\r\n]) {0,3}(\x60{3,}|~{3,})([^\r\n]*)/g)) {
    const marker = line[1]!
    const suffix = line[2]!
    if (!fence) {
      if (marker[0] === '\x60' && suffix.includes('\x60')) continue
      for (const span of inlineCodeSpans(text, cursor, line.index)) spans.push(span)
      fence = { start: line.index, marker }
    } else if (marker[0] === fence.marker[0] && marker.length >= fence.marker.length && /^[ \t]*$/.test(suffix)) {
      cursor = line.index + line[0].length
      spans.push([fence.start, cursor])
      fence = undefined
    }
  }
  if (fence) {
    spans.push([fence.start, text.length])
  } else {
    for (const span of inlineCodeSpans(text, cursor, text.length)) spans.push(span)
  }
  return spans
}

export function stripQuotesAndCode(text: string): string {
  const n = text.length
  if (n === 0) return text

  const stack: Array<[string, number]> = []
  const counts: Record<string, number> = { '"': 0, "'": 0 }
  for (const opener of ASYMMETRIC_OPENERS) counts[opener] = 0
  const codeSpans = markdownCodeSpans(text)
  const spans = [...codeSpans]

  const push = (kind: string, pos: number) => {
    stack.push([kind, pos])
    counts[kind] = (counts[kind] ?? 0) + 1
  }

  const popTo = (kind: string, endPos: number) => {
    while (stack.length > 0) {
      const [topKind, topPos] = stack.pop()!
      counts[topKind] = (counts[topKind] ?? 1) - 1
      if (topKind === kind) {
        spans.push([topPos, endPos])
        return
      }
    }
  }

  let i = 0
  let codeIndex = 0
  while (i < n) {
    const code = codeSpans[codeIndex]
    if (code && i >= code[0]) {
      i = Math.max(i, code[1])
      codeIndex += 1
      continue
    }
    const ch = text[i]!
    if (ch === '\\' && i + 1 < n && stack.length > 0) {
      const topKind = stack[stack.length - 1]![0]
      if (topKind === '"' || topKind === "'") {
        i += 2
        continue
      }
    }

    if (ASYMMETRIC_OPENERS.has(ch)) {
      if (ch !== '‘' || i === 0 || !isAsciiAlnum(text[i - 1]!)) {
        push(ch, i)
      }
      i += 1
      continue
    }

    const expectedOpen = ASYMMETRIC_CLOSE_TO_OPEN[ch]
    if (expectedOpen !== undefined) {
      if (ch === '’' && i + 1 < n && isAsciiLetter(text[i + 1]!)) {
        i += 1
        continue
      }
      if ((counts[expectedOpen] ?? 0) > 0) {
        popTo(expectedOpen, i + 1)
      }
      i += 1
      continue
    }

    if (ch === '"') {
      if (stack.length > 0 && stack[stack.length - 1]![0] === '"') {
        popTo('"', i + 1)
      } else if (
        (counts['"'] ?? 0) > 0
        && !(isQuoteOpenContext(text, i) && i + 1 < n && !isWhitespace(text[i + 1]!))
      ) {
        popTo('"', i + 1)
      } else {
        push('"', i)
      }
      i += 1
      continue
    }

    if (ch === "'") {
      const canClose = i + 1 === n || !isAsciiLetter(text[i + 1]!)
      const canOpen = i === 0 || !isAsciiAlnum(text[i - 1]!)
      if (canClose && stack.length > 0 && stack[stack.length - 1]![0] === "'") {
        popTo("'", i + 1)
      } else if (
        canClose
        && (counts["'"] ?? 0) > 0
        && !(canOpen && isQuoteOpenContext(text, i) && i + 1 < n && !isWhitespace(text[i + 1]!))
      ) {
        popTo("'", i + 1)
      } else if (canOpen) {
        push("'", i)
      }
      i += 1
      continue
    }

    i += 1
  }

  if (spans.length === 0) return text

  const diff = new Int32Array(n + 1)
  for (const [start, end] of spans) {
    diff[start]! += 1
    diff[end]! -= 1
  }

  const out: string[] = []
  let depth = 0
  let inMasked = false
  for (let idx = 0; idx < n; idx += 1) {
    depth += diff[idx]!
    if (depth > 0) {
      if (!inMasked) {
        out.push(' ')
        inMasked = true
      }
    } else {
      inMasked = false
      out.push(text[idx]!)
    }
  }
  return out.join('')
}

function scanExplicitDirective(unquoted: string): { lang: 'zh' | 'en'; variant?: 'zh-Hans' | 'zh-Hant' } | undefined {
  const n = unquoted.length
  let scanPos = 0
  let lastNonWsIdx = -1
  let lastNonWsChar = ''
  let hadLineBreakSinceLast = false

  let latestEnd = -1
  let latestResult: { lang: 'zh' | 'en'; variant?: 'zh-Hans' | 'zh-Hant' } | undefined

  const re = new RegExp(EXPLICIT_DIRECTIVE_RE.source, EXPLICIT_DIRECTIVE_RE.flags)
  for (const match of unquoted.matchAll(re)) {
    const start = match.index ?? 0
    const end = start + match[0].length
    while (scanPos < start) {
      const ch = unquoted[scanPos]!
      if (isWhitespace(ch)) {
        if (isLineBreak(ch)) hadLineBreakSinceLast = true
      } else {
        lastNonWsIdx = scanPos
        lastNonWsChar = ch
        hadLineBreakSinceLast = false
      }
      scanPos += 1
    }

    const isClauseBoundary =
      lastNonWsIdx === -1
      || hadLineBreakSinceLast
      || CLAUSE_BOUNDARY_CHARS.has(lastNonWsChar)
      || (
        lastNonWsChar === '-'
        && (
          lastNonWsIdx === 0
          || isWhitespace(unquoted[lastNonWsIdx - 1]!)
          || unquoted[lastNonWsIdx - 1] === '-'
          || !isAsciiWord(unquoted[lastNonWsIdx - 1]!)
        )
      )
    const precededByWs = start > 0 && isWhitespace(unquoted[start - 1]!)

    const groups = match.groups || {}
    let branchIdx = 0
    let langToken = ''
    let variantToken: string | undefined
    for (let idx = 1; idx <= 7; idx += 1) {
      const tok = groups[`l${idx}`]
      if (tok !== undefined) {
        branchIdx = idx
        langToken = tok
        variantToken = groups[`v${idx}`]
        break
      }
    }

    let valid: boolean
    if (branchIdx <= 4) {
      valid = isClauseBoundary || precededByWs
    } else {
      const asciiBounded = (start === 0 || !isAsciiWord(unquoted[start - 1]!))
        && (end === n || !isAsciiWord(unquoted[end]!))
      valid = branchIdx === 5 ? asciiBounded : (asciiBounded && isClauseBoundary)
    }

    if (!valid) continue

    const lowerLang = langToken.toLowerCase()
    const resolved: { lang: 'zh' | 'en'; variant?: 'zh-Hans' | 'zh-Hant' } =
      lowerLang === 'english' || lowerLang === '英文' || lowerLang === '英语' || lowerLang === '英語'
        ? { lang: 'en' }
        : { lang: 'zh', variant: variantToken && TRADITIONAL_VARIANT_RE.test(variantToken) ? 'zh-Hant' : 'zh-Hans' }

    if (end >= latestEnd) {
      latestEnd = end
      latestResult = resolved
    }
  }
  return latestResult
}

export function explicitLanguagePreference(text: string): 'zh' | 'en' | undefined {
  return scanExplicitDirective(stripQuotesAndCode(text))?.lang
}

function hasAnyScript(text: string): boolean {
  return KANA_OR_HANGUL_RE.test(text)
    || CJK_RE.test(text)
    || ASCII_LETTER_RE.test(text)
    || NON_LATIN_SCRIPT_RE.test(text)
}

export function prefersChineseFailureMessage(query?: string): boolean {
  if (!query) return false
  const core = coreQuestionText(query)
  const unquoted = stripQuotesAndCode(core)
  const explicit = scanExplicitDirective(unquoted)
  if (explicit) return explicit.lang === 'zh'
  const scriptSource = hasAnyScript(unquoted) ? unquoted : core
  if (KANA_OR_HANGUL_RE.test(scriptSource)) return false
  return CJK_RE.test(scriptSource)
}

export type PublicMessageLanguage = 'zh' | 'en'

export function publicMessageLanguage(query?: string): PublicMessageLanguage {
  return prefersChineseFailureMessage(query) ? 'zh' : 'en'
}

export function publicChatRequestLanguage(body: unknown): PublicMessageLanguage {
  if (typeof body !== 'string') return 'en'
  try {
    const parsed = JSON.parse(body) as {
      messages?: Array<{ parts?: Array<{ type?: string; text?: unknown }> }>
      selectedText?: unknown
    }
    const messages = Array.isArray(parsed?.messages) ? parsed.messages : []
    const parts = messages[messages.length - 1]?.parts
    const text = Array.isArray(parts) ? parts.filter(part => part?.type === 'text')
      .map(part => String(part.text || '')).join('') : ''
    return publicMessageLanguage(trimQuestionWhitespace(text) ? text : typeof parsed?.selectedText === 'string' ? parsed.selectedText : '')
  } catch {
    return 'en'
  }
}

export function publicNoRelevantContextMessage(query?: string): string {
  return publicNoRelevantContextMessageForLanguage(publicMessageLanguage(query))
}

export function publicNoRelevantContextMessageForLanguage(language: PublicMessageLanguage): string {
  return language === 'zh'
    ? '当前可访问的知识库中没有足够证据回答该问题，请补充信息或细化问题后重试。'
    : 'The accessible knowledge base does not contain enough evidence to answer this question. Add more information or refine your question.'
}

export function publicRuntimeFailureMessage(
  kind: 'failed' | 'result_unavailable' | 'unverified',
  language: PublicMessageLanguage,
): string {
  const zh = language === 'zh'
  if (kind === 'result_unavailable') {
    return zh
      ? '回答结果不可用或其引用来源已无法访问。'
      : 'The result is unavailable or its sources are no longer accessible.'
  }
  if (kind === 'unverified') {
    return zh
      ? '未能生成可发布的回答，请稍后重试。'
      : 'No verified answer could be released. Please try again.'
  }
  return zh
    ? '问题未能完成处理，请打开已保存的任务查看状态或稍后重试。'
    : 'The question could not be completed. Open the saved task to review its status.'
}
