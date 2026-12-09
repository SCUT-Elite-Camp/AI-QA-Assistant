"""Position-bound chapter delivery and deterministic, non-rewriting assembly."""
from __future__ import annotations

import hashlib
import re
from pydantic import ValidationError

from agent.schemas.research import AtomicSupport, ResearchAtomicClaim
from .team_contracts import ChapterPackage


def identifier(prefix, *parts):
    return prefix + '-' + hashlib.sha256('\0'.join(map(str, parts)).encode()).hexdigest()[:32]


class ClaimBindingError(ValueError):
    def __init__(self, code, index, field, hint):
        super().__init__(code)
        self.feedback = {"code": code, "claim_index": index, "field": field, "hint": hint}


def chapter_feedback(exc):
    if isinstance(exc, ClaimBindingError):
        return exc.feedback
    if isinstance(exc, ValidationError):
        return {"code": "research_chapter_fields_invalid",
                "fields": [{"path": list(error["loc"]), "type": error["type"]}
                           for error in exc.errors(include_input=False, include_context=False, include_url=False)]}
    code = str(exc)
    return {"code": code if re.fullmatch(r"research_[a-z_]+", code) else "research_chapter_invalid",
            "hint": "Check all required chapter fields and use the provided evidence IDs."}


def bind_claims(raw_claims, markdown, evidence, *, namespace):
    claims = []
    seen = set()
    if not isinstance(raw_claims, list):
        raise ValueError('research_claim_fields_invalid')
    paragraphs = list(re.finditer(r"(?ms)^\S.*?(?=\n[ \t]*\n|\Z)", markdown))
    for index, raw in enumerate(raw_claims, 1):
        def invalid(code, field, hint):
            return ClaimBindingError(code, index, field, hint)
        allowed = {'claim_id', 'text', 'statement', 'start', 'end', 'kind', 'conditions', 'reasoning_basis', 'finding_ids', 'supports', 'paragraph_index'}
        if not isinstance(raw, dict) or set(raw) - allowed:
            raise ValueError('research_claim_fields_invalid')
        text = raw.get('text', '')
        start = raw.get('start')
        if 'paragraph_index' in raw:
            number = raw['paragraph_index']
            if (type(number) is not int or not 1 <= number <= len(paragraphs)
                    or any(field in raw for field in ('text', 'start', 'end'))):
                raise invalid('research_claim_paragraph_invalid', 'paragraph_index',
                              f'Use one paragraph number from 1 to {len(paragraphs)} without text/start/end.')
            paragraph = paragraphs[number - 1]
            text = paragraph.group().rstrip()
            start = paragraph.start()
        if not isinstance(text, str):
            raise invalid('research_claim_fields_invalid', 'text', 'Use an exact Markdown string.')
        if start is None:
            count = markdown.count(text) if text else 0
            if count != 1:
                raise invalid('research_claim_anchor_ambiguous', 'text',
                              f'Found {count} exact matches. Replace text/start/end with the 1-based paragraph_index of the exact Markdown paragraph.')
            start = markdown.index(text)
        end = raw.get('end', start + len(text) if type(start) is int else None)
        if (type(start) is not int or type(end) is not int or start < 0 or end <= start
                or markdown[start:end] != text):
            raise invalid('research_claim_position_invalid', 'start/end', 'Use exact Unicode offsets or paragraph_index.')
        key = raw.get('claim_id')
        if not isinstance(key, str) or not key.strip() or key in seen:
            raise ValueError('research_claim_id_invalid')
        seen.add(key)
        supports = []
        raw_supports = raw.get('supports', [])
        if not isinstance(raw_supports, list):
            raise invalid('research_claim_support_invalid', 'supports', 'Use a JSON array of evidence_id and quote pairs.')
        for support in raw_supports:
            if isinstance(support, dict) and {'doc_id', 'locator'} <= support.keys():
                ref = support.get('evidence_id')
                original = evidence.get(ref) if isinstance(ref, str) else None
                if original is None or support['doc_id'] != original.doc_id or support['locator'] != original.locator:
                    raise invalid('research_claim_support_invalid', 'supports', 'Use metadata from the verified evidence ID.')
                support = {k: v for k, v in support.items() if k not in {'doc_id', 'locator'}}
            if not isinstance(support, dict) or set(support) not in (
                {'evidence_id', 'quote'}, {'evidence_id', 'start_line', 'end_line'}
            ):
                raise invalid('research_claim_support_invalid', 'supports',
                              'Each support is either {evidence_id,start_line,end_line} or {evidence_id,quote}. '
                              'If all four keys are present, remove quote and retain the line coordinates.')
            evidence_id = support['evidence_id']
            original = evidence.get(evidence_id) if isinstance(evidence_id, str) else None
            quote = support.get('quote')
            if original is not None and 'start_line' in support:
                first, last = support['start_line'], support['end_line']
                lines = original.excerpt.split('\n')
                if type(first) is int and type(last) is int and 1 <= first <= last <= len(lines):
                    quote = '\n'.join(lines[first - 1:last])
                    if not quote.strip():
                        error = invalid('research_claim_blank_support', 'supports',
                                        'Those lines are blank. Choose nonblank original lines or reuse a verified claim.')
                        error.feedback.update(evidence_id=evidence_id, start_line=first, end_line=last)
                        raise error
            if original is None or not isinstance(quote, str) or not quote.strip() or quote not in original.excerpt:
                error = invalid('research_claim_quote_invalid', 'supports',
                                'Use evidence_id with start_line and end_line from the numbered excerpt. '
                                'Omit quote when using line coordinates.')
                if original is not None and isinstance(quote, str) and quote.strip():
                    # A whitespace-only match provides a repair hint, never an accepted quote.
                    pattern = r'\s+'.join(re.escape(word) for word in quote.split())
                    matches = list(re.finditer(pattern, original.excerpt))
                    if len(matches) == 1:
                        start, end = matches[0].span()
                        error.feedback['suggested_support'] = {
                            'evidence_id': evidence_id,
                            'start_line': original.excerpt.count('\n', 0, start) + 1,
                            'end_line': original.excerpt.count('\n', 0, end) + 1,
                        }
                raise error
            supports.append(AtomicSupport(evidence_id=original.evidence_id, doc_id=original.doc_id,
                document_version=original.document_version, content_hash=original.content_hash,
                locator=original.locator, quote=quote))
        kind = raw.get('kind', 'direct')
        if raw.get('finding_ids'):
            raise invalid('research_unknown_finding_lineage', 'finding_ids', 'Omit finding_ids or send an empty array.')
        if not supports and kind != 'unconfirmed':
            raise invalid('research_claim_original_required', 'supports', 'Direct and inference claims require an evidence_id and a verbatim quote.')
        if kind in {'inference', 'unconfirmed'} and not str(raw.get('reasoning_basis', '')).strip():
            raise ValueError('research_claim_basis_required')
        statement = raw.get('statement')
        if not isinstance(statement, str) or not statement.strip():
            error = invalid('research_claim_statement_required', 'statement',
                            'Supply one nonempty atomic statement supported by this block and its evidence.')
            if 'paragraph_index' in raw:
                error.feedback['block_index'] = raw['paragraph_index']
            raise error
        try:
            claim = ResearchAtomicClaim(claim_id=identifier('atomic', namespace, key), text=text,
                statement=statement.strip(), start=start, end=end, kind=kind,
                conditions=raw.get('conditions', ''), reasoning_basis=raw.get('reasoning_basis', ''),
                finding_ids=raw.get('finding_ids', []), supports=supports)
        except ValidationError as exc:
            error = invalid('research_claim_fields_invalid', 'claim', 'Correct the listed claim fields.')
            error.feedback['fields'] = chapter_feedback(exc)['fields']
            if 'paragraph_index' in raw:
                error.feedback['block_index'] = raw['paragraph_index']
            raise error from exc
        claim.origin_id = namespace
        claims.append(claim)
    return claims


def expand_chapter_blocks(raw):
    if 'markdown' in raw or 'claims' in raw or not isinstance(raw['blocks'], list) or not raw['blocks']:
        raise ValueError('research_chapter_blocks_invalid')
    paragraphs, claims, errors = [], [], []
    metadata = {}
    for field in ('uncertainties', 'leads'):
        values = raw.get(field, [])
        if not isinstance(values, list):
            errors.append({'field': field, 'hint': f'Use an array for {field}.'})
        metadata[field] = list(values) if isinstance(values, list) else []
    for index, block in enumerate(raw['blocks'], 1):
        if (not isinstance(block, dict) or set(block) - {'text', 'claims', 'uncertainties', 'leads'}
                or not isinstance(block.get('text'), str) or not block['text'].strip()
                or not isinstance(block.get('claims', []), list)):
            errors.append({'block_index': index, 'hint': 'Supply text and a claims array.'})
            continue
        for field, values in metadata.items():
            nested = block.get(field, [])
            if not isinstance(nested, list):
                errors.append({'block_index': index, 'field': field, 'hint': f'Use a chapter-level array for {field}.'})
            else:
                values.extend(value for value in nested if value not in values)
        text = block['text'].strip()
        if re.search(r'\n[ \t]*\n', text):
            errors.append({'block_index': index, 'hint': 'Use one paragraph per block.'})
        paragraphs.append(text)
        for claim in block.get('claims', []):
            if not isinstance(claim, dict) or set(claim) & {'text', 'start', 'end', 'paragraph_index', 'finding_ids'}:
                errors.append({'block_index': index, 'hint': 'Omit claim coordinates and finding_ids.'})
                continue
            claims.append({**claim, 'paragraph_index': index})
    if any(not isinstance(item, str) for item in metadata['uncertainties']):
        errors.append({'field': 'uncertainties', 'hint': 'Use an array of strings.'})
    if errors:
        error = ClaimBindingError('research_chapter_blocks_invalid', None, 'blocks',
                                  'Correct the listed block and chapter fields.')
        error.feedback['errors'] = errors
        raise error
    # Preserve the keys of legacy block payloads when a durable call is replayed.
    used_ids = {c['claim_id'] for c in claims if isinstance(c.get('claim_id'), str)}
    for index, claim in enumerate(claims, 1):
        if 'claim_id' not in claim:
            key = f'generated-{index}'
            while key in used_ids:
                key += '-'
            claim['claim_id'] = key
            used_ids.add(key)
    return {**{k: v for k, v in raw.items() if k != 'blocks'},
            **metadata, 'markdown': '\n\n'.join(paragraphs), 'claims': claims}


def bind_chapter(raw, *, research_id, agent_id, task_id, evidence, index=0):
    if not isinstance(raw, dict) or set(raw) - {'title', 'markdown', 'section', 'claims', 'uncertainties', 'leads', 'blocks'}:
        raise ValueError('research_chapter_fields_invalid')
    if 'blocks' in raw:
        raw = expand_chapter_blocks(raw)
    markdown = raw.get('markdown', '')
    if not isinstance(markdown, str) or not markdown.strip() or re.search(r'(?m)^#{1,2}\s', markdown):
        raise ValueError('research_chapter_body_invalid')
    chapter_id = identifier('chapter', agent_id, index, markdown)
    return ChapterPackage(chapter_id=chapter_id, research_id=research_id, agent_id=agent_id, task_id=task_id,
        title=raw.get('title', ''), markdown=markdown, section=raw.get('section', 'analysis'),
        claims=bind_claims(raw.get('claims', []), markdown, evidence, namespace=chapter_id),
        explored_evidence_ids=list(evidence), uncertainties=raw.get('uncertainties', []), leads=raw.get('leads', []))


def assemble(chapters, citations, *, language):
    by_evidence = {eid: c.number for c in citations for eid in c.evidence_ids}
    headings = ({'summary': '结论摘要', 'analysis': '逐项分析', 'limitations': '局限与待确认事项'}
                if language == 'zh-CN' else {'summary': 'Summary', 'analysis': 'Evidence and analysis', 'limitations': 'Limitations and uncertainty'})
    markdown = ''
    all_claims = []
    for section in ['summary', 'analysis', 'limitations']:
        selected = [c for c in chapters if c.section == section]
        if not selected:
            continue
        markdown += ('\n\n' if markdown else '') + '## ' + headings[section] + '\n\n'
        for index, chapter in enumerate(selected):
            if index:
                markdown += '\n\n'
            if section == 'analysis':
                markdown += '### ' + chapter.title.replace('\n', ' ') + '\n\n'
            offset = len(markdown)
            body = chapter.markdown
            # Evidence markers are rewritten only outside bound spans. Facts
            # themselves are never rephrased by assembly.
            additions = {}
            for claim in chapter.claims:
                nums = sorted({by_evidence[s.evidence_id] for s in claim.supports})
                additions.setdefault(claim.end, set()).update(nums)
            cursor = 0
            output = ''
            for end in sorted(additions):
                output += body[cursor:end]
                if additions[end]:
                    output += ' ' + ''.join(f'[{n}]' for n in sorted(additions[end]))
                cursor = end
            output += body[cursor:]
            for claim in chapter.claims:
                shift = sum(len(' ' + ''.join(f'[{n}]' for n in sorted(nums))) for end, nums in additions.items() if nums and end <= claim.start)
                # A citation insertion inside another bound span would change
                # its text. Reject crossing ranges; identical spans are valid.
                if any(claim.start < end < claim.end and nums for end, nums in additions.items()):
                    raise ValueError('research_claim_crossing_spans')
                all_claims.append(claim.model_copy(update={'start': offset + claim.start + shift,
                                                         'end': offset + claim.end + shift}))
            markdown += output
    validate_positions(markdown, all_claims)
    return markdown, all_claims


def validate_positions(markdown, claims):
    if len({c.claim_id for c in claims}) != len(claims):
        raise ValueError('research_claim_ids_duplicate')
    for claim in claims:
        if markdown[claim.start:claim.end] != claim.text:
            raise ValueError('research_claim_position_invalid')


BLOCK_CHAPTER_INSTRUCTIONS = (
    'Submit a chapter with title, section, blocks, uncertainties (array of strings) and optional leads. '
    'Do not return chapter-level markdown or claims. Put each short paragraph and its own atomic factual claims '
    'in a block. The server assigns claim IDs and coordinates. Omit claim_id, paragraph_index, offsets, text and finding_ids within claims. '
    'Example shape: {"title":"Retrieval","section":"analysis","blocks":[{"text":"Retrieval keeps the original query.",'
    '"claims":[{"statement":"Retrieval keeps the original query.",'
    '"supports":[{"evidence_id":"example-id","start_line":5,"end_line":6}]}]}],'
    '"uncertainties":["The ranking policy is unspecified."],"leads":[]}. Replace example values with real ones. '
    'Choose only one support shape: numbered excerpt lines (one-based inclusive) or a short exact quote. '
    'When providing line coordinates, omit quote. Each independent fact needs '
    'its own claim. Allowed kind values are direct, inference and unconfirmed. '
    'Use kind:"unconfirmed" for scoped uncertainty, and include reasoning_basis. '
    'Inference requires both evidence and reasoning_basis. '
    'For a procedural scope note with no factual assertion, claims may be empty. '
    'Put uncertainties and leads on the chapter itself. Each block is one paragraph with no headings, inserted citations, or blank lines. '
    'Optional leads have question, source_ids, reason, expected_gain and method.'
)
