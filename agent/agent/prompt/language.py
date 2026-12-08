"""Deterministic query-language resolution and per-turn prompt alignment (zero LLM cost)."""

from __future__ import annotations

import re

SELECTION_MARKER = "User-selected phrase (not source evidence):"

_LINE_BREAK_CHARS = frozenset(("\n", "\r", "\v", "\f", "\u0085", "\u2028", "\u2029"))
_WHITESPACE_CHARS = _LINE_BREAK_CHARS | frozenset(
    (" ", "\t", "\u00a0", "\u1680", "\u202f", "\u205f", "\u3000", "\ufeff")
) | frozenset(chr(cp) for cp in range(0x2000, 0x200B))

_ASYMMETRIC_OPENERS = frozenset(("“", "‘", "「", "『", "《"))
_ASYMMETRIC_CLOSE_TO_OPEN = {
    "”": "“",
    "’": "‘",
    "」": "「",
    "』": "『",
    "》": "《",
}

_CLAUSE_BOUNDARY_CHARS = frozenset("，。！？；：,.!?;:—–([（【/|")
_QUOTE_OPEN_PREDECESSORS = frozenset("([{（【:：,，;；=/-—–'\"“‘「『《")

_WS = r"[ \t\r\n\v\f\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]"
_FENCE_LINE_RE = re.compile(r"(?<![^\r\n]) {0,3}(\x60{3,}|~{3,})([^\r\n]*)")
_BACKTICK_RUN_RE = re.compile(r"\x60+")

_EXPLICIT_DIRECTIVE_RE = re.compile(
    r"(?:"
    rf"(?:请|請|麻烦|麻煩|务必|務必){_WS}{{0,4}}(?:用|使用|以|改用){_WS}{{0,4}}(?P<v1>简体|簡體|繁体|繁體|正体|正體)?(?P<l1>中文|汉语|漢語|英文|英语|英語)(?:来|來)?(?:回答|作答|回复|回覆|解释|解釋|总结|總結|说明|說明|输出|輸出)?"
    rf"|改用{_WS}{{0,4}}(?P<v2>简体|簡體|繁体|繁體|正体|正體)?(?P<l2>中文|汉语|漢語|英文|英语|英語)(?:来|來)?(?:回答|作答|回复|回覆|解释|解釋|总结|總結|说明|說明|输出|輸出)?"
    rf"|(?:用|使用|以){_WS}{{0,4}}(?P<v3>简体|簡體|繁体|繁體|正体|正體)?(?P<l3>中文|汉语|漢語|英文|英语|英語)(?:来|來)?(?:回答|作答|回复|回覆|解释|解釋|总结|總結|说明|說明|输出|輸出)"
    rf"|(?P<v4>简体|簡體|繁体|繁體|正体|正體)?(?P<l4>中文|汉语|漢語|英文|英语|英語)(?:回答|作答|回复|回覆|输出|輸出)"
    rf"|(?:please|kindly){_WS}{{1,8}}(?:answer|reply|respond|write|explain|summarize){_WS}{{1,8}}in{_WS}{{1,8}}(?:(?P<v5>simplified|traditional){_WS}{{1,8}})?(?P<l5>chinese|english)"
    rf"|(?:(?:could|can|would|will){_WS}{{1,8}}you{_WS}{{1,8}}(?:(?:please|kindly){_WS}{{1,8}})?)?(?:answer|reply|respond|write|explain|summarize){_WS}{{1,8}}in{_WS}{{1,8}}(?:(?P<v6>simplified|traditional){_WS}{{1,8}})?(?P<l6>chinese|english)"
    rf"|in{_WS}{{1,8}}(?:(?P<v7>simplified|traditional){_WS}{{1,8}})?(?P<l7>chinese|english){_WS}{{0,4}},?{_WS}{{0,4}}please"
    r")",
    re.IGNORECASE,
)

_CJK_RE = re.compile(r"[\u3400-\u9fff]")
_KANA_OR_HANGUL_RE = re.compile(r"[\u3040-\u30ff\uac00-\ud7af]")
_ASCII_LETTER_RE = re.compile(r"[A-Za-z]")
_NON_LATIN_SCRIPT_RE = re.compile(r"[\u0400-\u06ff\u0900-\u0fff\uac00-\ud7af\u3040-\u30ff]")
_TRADITIONAL_VARIANT_RE = re.compile(r"^(?:繁体|繁體|正体|正體|traditional)$", re.IGNORECASE)


def _is_line_break(ch: str) -> bool:
    return ch in _LINE_BREAK_CHARS


def _is_whitespace(ch: str) -> bool:
    return ch in _WHITESPACE_CHARS


def _strip_ws(text: str) -> str:
    start = 0
    end = len(text)
    while start < end and _is_whitespace(text[start]):
        start += 1
    while end > start and _is_whitespace(text[end - 1]):
        end -= 1
    return text[start:end]


def _is_ascii_letter(ch: str) -> bool:
    return ("A" <= ch <= "Z") or ("a" <= ch <= "z")


def _is_ascii_alnum(ch: str) -> bool:
    return _is_ascii_letter(ch) or ("0" <= ch <= "9")


def _is_ascii_word(ch: str) -> bool:
    return _is_ascii_alnum(ch) or ch == "_"


def _is_quote_open_context(text: str, index: int) -> bool:
    if index == 0:
        return True
    prev = text[index - 1]
    return _is_whitespace(prev) or prev in _QUOTE_OPEN_PREDECESSORS


def core_question_text(query: str) -> str:
    """Strip selection-exploration suffix in O(N) so English snippets do not hijack Chinese questions."""
    text = str(query or "")
    if text.startswith(SELECTION_MARKER):
        selected = _strip_ws(text[len(SELECTION_MARKER) :])
        return selected or text
    nl_idx = text.find("\n" + SELECTION_MARKER)
    if nl_idx < 0:
        return text
    prefix_end = nl_idx - 1 if nl_idx > 0 and text[nl_idx - 1] == "\r" else nl_idx
    prefix = _strip_ws(text[:prefix_end])
    if prefix:
        return prefix
    selected = _strip_ws(text[nl_idx + 1 + len(SELECTION_MARKER) :])
    return selected or text


def _inline_code_spans(text: str, start: int, end: int) -> list[tuple[int, int]]:
    runs = list(_BACKTICK_RUN_RE.finditer(text, start, end))
    next_end_by_length: dict[int, int] = {}
    closing_ends: dict[int, int] = {}
    for run in reversed(runs):
        length = run.end() - run.start()
        if length in next_end_by_length:
            closing_ends[run.start()] = next_end_by_length[length]
        next_end_by_length[length] = run.end()

    spans = []
    covered_until = start
    for run in runs:
        close = closing_ends.get(run.start())
        if run.start() >= covered_until and close is not None:
            spans.append((run.start(), close))
            covered_until = close
    return spans


def _markdown_code_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    cursor = 0
    fence: tuple[int, str] | None = None
    for line in _FENCE_LINE_RE.finditer(text):
        marker, suffix = line.groups()
        if fence is None:
            if marker[0] == "\x60" and "\x60" in suffix:
                continue
            spans.extend(_inline_code_spans(text, cursor, line.start()))
            fence = (line.start(), marker)
        elif marker[0] == fence[1][0] and len(marker) >= len(fence[1]) and not suffix.strip(" \t"):
            spans.append((fence[0], line.end()))
            cursor = line.end()
            fence = None
    if fence is None:
        spans.extend(_inline_code_spans(text, cursor, len(text)))
    else:
        spans.append((fence[0], len(text)))
    return spans


def strip_quotes_and_code(text: str) -> str:
    """Mask balanced quotations and Markdown code before checking the question."""
    n = len(text)
    if n == 0:
        return text

    stack: list[tuple[str, int]] = []
    counts: dict[str, int] = {k: 0 for k in (*_ASYMMETRIC_OPENERS, '"', "'")}
    code_spans = _markdown_code_spans(text)
    spans = list(code_spans)

    def push(kind: str, pos: int) -> None:
        stack.append((kind, pos))
        counts[kind] += 1

    def pop_to(kind: str, end_pos: int) -> None:
        while stack:
            top_kind, top_pos = stack.pop()
            counts[top_kind] -= 1
            if top_kind == kind:
                spans.append((top_pos, end_pos))
                return

    i = 0
    code_index = 0
    while i < n:
        if code_index < len(code_spans) and i >= code_spans[code_index][0]:
            i = max(i, code_spans[code_index][1])
            code_index += 1
            continue
        ch = text[i]
        if ch == "\\" and i + 1 < n and stack and stack[-1][0] in ('"', "'"):
            i += 2
            continue

        if ch in _ASYMMETRIC_OPENERS:
            if ch != "‘" or i == 0 or not _is_ascii_alnum(text[i - 1]):
                push(ch, i)
            i += 1
            continue

        expected_open = _ASYMMETRIC_CLOSE_TO_OPEN.get(ch)
        if expected_open is not None:
            if ch == "’" and i + 1 < n and _is_ascii_letter(text[i + 1]):
                i += 1
                continue
            if counts[expected_open] > 0:
                pop_to(expected_open, i + 1)
            i += 1
            continue

        if ch == '"':
            if stack and stack[-1][0] == '"':
                pop_to('"', i + 1)
            elif counts['"'] > 0 and not (_is_quote_open_context(text, i) and i + 1 < n and not _is_whitespace(text[i + 1])):
                pop_to('"', i + 1)
            else:
                push('"', i)
            i += 1
            continue

        if ch == "'":
            can_close = i + 1 == n or not _is_ascii_letter(text[i + 1])
            can_open = i == 0 or not _is_ascii_alnum(text[i - 1])
            if can_close and stack and stack[-1][0] == "'":
                pop_to("'", i + 1)
            elif can_close and counts["'"] > 0 and not (
                can_open and _is_quote_open_context(text, i) and i + 1 < n and not _is_whitespace(text[i + 1])
            ):
                pop_to("'", i + 1)
            elif can_open:
                push("'", i)
            i += 1
            continue

        i += 1

    if not spans:
        return text

    diff = [0] * (n + 1)
    for start, end in spans:
        diff[start] += 1
        diff[end] -= 1

    out: list[str] = []
    depth = 0
    in_masked = False
    for idx in range(n):
        depth += diff[idx]
        if depth > 0:
            if not in_masked:
                out.append(" ")
                in_masked = True
        else:
            in_masked = False
            out.append(text[idx])
    return "".join(out)


def _scan_explicit_directive(unquoted: str) -> tuple[str, str | None] | None:
    """Scan unquoted text once in O(N) for the latest valid explicit language preference."""
    n = len(unquoted)
    scan_pos = 0
    last_non_ws_idx = -1
    last_non_ws_char = ""
    had_line_break_since_last = False

    latest_end = -1
    latest_result: tuple[str, str | None] | None = None

    for match in _EXPLICIT_DIRECTIVE_RE.finditer(unquoted):
        start, end = match.span()
        while scan_pos < start:
            ch = unquoted[scan_pos]
            if _is_whitespace(ch):
                if _is_line_break(ch):
                    had_line_break_since_last = True
            else:
                last_non_ws_idx = scan_pos
                last_non_ws_char = ch
                had_line_break_since_last = False
            scan_pos += 1

        is_clause_boundary = (
            last_non_ws_idx == -1
            or had_line_break_since_last
            or last_non_ws_char in _CLAUSE_BOUNDARY_CHARS
            or (
                last_non_ws_char == "-"
                and (
                    last_non_ws_idx == 0
                    or _is_whitespace(unquoted[last_non_ws_idx - 1])
                    or unquoted[last_non_ws_idx - 1] == "-"
                    or not _is_ascii_word(unquoted[last_non_ws_idx - 1])
                )
            )
        )
        preceded_by_ws = start > 0 and _is_whitespace(unquoted[start - 1])

        branch_idx = 0
        lang_token = ""
        variant_token: str | None = None
        for idx in range(1, 8):
            tok = match.group(f"l{idx}")
            if tok is not None:
                branch_idx = idx
                lang_token = tok
                variant_token = match.group(f"v{idx}")
                break

        if branch_idx <= 4:
            valid = is_clause_boundary or preceded_by_ws
        else:
            ascii_bounded = (start == 0 or not _is_ascii_word(unquoted[start - 1])) and (
                end == n or not _is_ascii_word(unquoted[end])
            )
            valid = ascii_bounded if branch_idx == 5 else (ascii_bounded and is_clause_boundary)

        if not valid:
            continue

        resolved: tuple[str, str | None]
        if lang_token.lower() in {"english", "英文", "英语", "英語"}:
            resolved = ("en", None)
        else:
            variant = "zh-Hant" if (variant_token and _TRADITIONAL_VARIANT_RE.match(variant_token)) else "zh-Hans"
            resolved = ("zh", variant)

        if end >= latest_end:
            latest_end = end
            latest_result = resolved

    return latest_result


def explicit_language_preference(text: str) -> str | None:
    """Return explicit target language ('zh' or 'en') if specified outside quotes/code; latest wins."""
    found = _scan_explicit_directive(strip_quotes_and_code(text))
    return found[0] if found is not None else None


def _has_any_script(text: str) -> bool:
    return bool(_KANA_OR_HANGUL_RE.search(text) or _CJK_RE.search(text) or _ASCII_LETTER_RE.search(text) or _NON_LATIN_SCRIPT_RE.search(text))


def _resolve_language_and_variant(query: str) -> tuple[str, str | None]:
    core = core_question_text(query)
    unquoted = strip_quotes_and_code(core)
    explicit = _scan_explicit_directive(unquoted)
    if explicit is not None:
        return explicit
    script_source = unquoted if _has_any_script(unquoted) else core
    if _KANA_OR_HANGUL_RE.search(script_source):
        return ("match", None)
    if _CJK_RE.search(script_source):
        return ("zh", "zh-Hans")
    if _ASCII_LETTER_RE.search(script_source) and not _NON_LATIN_SCRIPT_RE.search(script_source):
        return ("en", None)
    return ("match", None)


def resolve_response_language(query: str) -> str:
    """Resolve response language tag: 'zh', 'en', or 'match'."""
    return _resolve_language_and_variant(query)[0]


def resolve_response_language_variant(query: str) -> str | None:
    """Resolve language variant ('zh-Hant' or 'zh-Hans') when target language is 'zh', else None."""
    return _resolve_language_and_variant(query)[1]


def response_language_directive(query: str) -> str:
    """Short per-turn anchor appended near the user question to prevent reference-language drift."""
    lang, variant = _resolve_language_and_variant(query)
    if lang == "zh":
        label = "Traditional Chinese (繁體中文)" if variant == "zh-Hant" else "Simplified Chinese (简体中文)"
        return (
            f"Response language: {label}. Keep code identifiers, "
            "API/field names, status codes, and document/file names in their original form."
        )
    if lang == "en":
        return "Response language: English."
    return "Response language: Match the language of the user's original question."


def system_language_instruction(query: str, *, for_agent: bool = False) -> str:
    """Trusted per-turn language instruction appended after DB-backed system prompt templates."""
    directive = response_language_directive(query)
    if for_agent:
        return (
            f"For any user-facing clarification, {directive} This per-turn language requirement takes "
            "precedence over any default language instruction in the system prompt; search tool queries "
            "may still use document-language keywords when helpful for recall."
        )
    return (
        f"{directive} This per-turn language requirement takes precedence over any default language "
        "instruction in the system prompt or the language of reference excerpts. "
        "Never translate verbatim evidence quotes."
    )


def localized_text(query: str, *, zh: str, en: str) -> str:
    """Select user-facing system message matching the resolved query language."""
    return zh if resolve_response_language(query) == "zh" else en
