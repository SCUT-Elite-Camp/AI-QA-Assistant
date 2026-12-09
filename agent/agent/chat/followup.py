"""Resolve explicit Fast follow-up references without another model call."""

import re

from agent.memory.coordinator import MemoryView


_DOCUMENT = re.compile(r"\b(?:the )?(?:same|that|this|previous) (?:document|paper|report)\b|(?:同一[篇份]文档|这[篇份]文档|那[篇份]文档)", re.I)
_ENTITY = re.compile(r"\b(?:that|this|the same|the previous) (?:feature|method|strategy|technique|approach)\b|(?:这个|那个|该)(?:功能|方法|策略|技术)", re.I)
_QUOTED = re.compile(r'《([^》]+)》|[`“"]([^`”"]+)[`”"]')
_NAME = re.compile(r"\b[A-Z][a-zA-Z0-9]*(?:(?:[- ][A-Z][a-zA-Z0-9]*){1,5})\b")
_DOC_LABEL = re.compile(r"\b(?:(?:document|paper|report)\s+(?:(?:named|titled)\s+)?|(?:in|from)\s+(?:the\s+)?)$", re.I)


def _anchors(text: str) -> tuple[list[str], list[str]]:
    documents, names = [], []
    for match in _QUOTED.finditer(text):
        name = (match[1] or match[2]).strip()
        if not (2 <= len(name) <= 100) or "\n" in name:
            continue
        prefix = text[max(0, match.start() - 40):match.start()].rstrip()
        if match[1] or _DOC_LABEL.search(prefix + " ") or prefix.endswith(("文档", "报告")):
            documents.append(name)
        else:
            names.append(name)
    unquoted = _QUOTED.sub(" ", text)
    unquoted = re.sub(r"^\s*(?:Explain|Describe|Compare|Summarize|Define)\s+", "", unquoted)
    for match in _NAME.finditer(unquoted):
        name = match[0]
        prefix = unquoted[max(0, match.start() - 40):match.start()]
        if _DOC_LABEL.search(prefix):
            documents.append(name)
        else:
            names.append(name)
    return list(dict.fromkeys(documents)), list(dict.fromkeys(names))


def resolve_followup(query: str, memory: MemoryView) -> tuple[str, str | None]:
    """Use only a clear anchor from the immediately preceding user turn."""
    if len(query) > 500 or not (_DOCUMENT.search(query) or _ENTITY.search(query)):
        return query, None
    if any(_anchors(query)) or re.search(
        r"\b(?:instead|switch to|different document|another document)\b|(?:换成|换一篇|另一篇)",
        query,
        re.I,
    ):
        return query, None

    previous = next((message.content for message in reversed(memory.history) if message.role == "user"), "")
    documents, names = _anchors(previous)
    if _DOCUMENT.search(query) and len(documents) != 1:
        return query, None
    if _ENTITY.search(query) and len(names) != 1:
        return query, None
    resolved = query
    document = None
    if documents and _DOCUMENT.search(query):
        document = documents[0]
        resolved = _DOCUMENT.sub(lambda _: document, resolved)
    if names and _ENTITY.search(query):
        resolved = _ENTITY.sub(lambda _: names[0], resolved)
    return resolved, document


def resolve_followup_query(query: str, memory: MemoryView) -> str:
    return resolve_followup(query, memory)[0]
