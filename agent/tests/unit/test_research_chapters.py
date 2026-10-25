"""Atomic propositions need explicit anchors, not punctuation-derived claims."""
from types import SimpleNamespace
import pytest
from deep_research.chapters import bind_chapter, assemble, validate_positions
from deep_research.team_contracts import report_digest
from agent.schemas.research import ResearchCitation, ResearchReport


def original():
    return SimpleNamespace(evidence_id='e1', doc_id='d1', document_version='2', content_hash='hash-1234',
        locator='d1_chunk_0', excerpt='Retries are supported. Retry at most three times. Success is not guaranteed.')


def package():
    text = 'The tool retries, makes three attempts, and guarantees success.'
    return {'title': 'Retry behavior', 'markdown': text, 'claims': [
        {'claim_id': 'retry', 'text': text, 'statement': 'Retries are supported.', 'supports': [{'evidence_id': 'e1', 'quote': 'Retries are supported.'}]},
        {'claim_id': 'count', 'text': text, 'statement': 'There are three attempts.', 'supports': [{'evidence_id': 'e1', 'quote': 'Retry at most three times.'}]},
        {'claim_id': 'success', 'text': text, 'statement': 'Success is guaranteed.', 'supports': [{'evidence_id': 'e1', 'quote': 'Success is not guaranteed.'}]},
    ]}


def bind(raw):
    return bind_chapter(raw, research_id='r1', agent_id='a1', task_id='t1', evidence={'e1': original()})


def test_one_sentence_can_have_three_atomic_propositions_with_distinct_ids():
    chapter = bind(package())
    assert len(chapter.claims) == 3 and len({c.claim_id for c in chapter.claims}) == 3
    assert len({(c.start, c.end) for c in chapter.claims}) == 1
    # Binding intentionally does not claim semantic correctness of the third assertion.
    assert 'not guaranteed' in chapter.claims[2].supports[0].quote


def test_chapter_does_not_accept_model_reported_consumption():
    raw = package()
    raw['actual_tokens'] = 0
    with pytest.raises(ValueError, match='fields_invalid'):
        bind(raw)


def test_original_identity_is_runtime_owned_not_model_provided():
    raw = package()
    raw['claims'][0]['supports'][0]['content_hash'] = 'model-hash'
    with pytest.raises(ValueError, match='support_invalid'):
        bind(raw)


@pytest.mark.parametrize('defect', ['quote', 'evidence_id', 'start', 'text'])
def test_fabricated_or_misaligned_claim_cannot_be_delivered(defect):
    raw = package()
    if defect in {'quote', 'evidence_id'}:
        raw['claims'][0]['supports'][0][defect] = 'fabricated'
    elif defect == 'start':
        raw['claims'][0]['start'] = 3
    else:
        raw['claims'][0]['text'] = 'Not in the chapter'
    with pytest.raises(ValueError):
        bind(raw)


def test_assembly_preserves_exact_spans_and_binds_claim_set_into_digest():
    raw = package()
    raw['claims'][0]['supports'].append({'evidence_id': 'e2', 'quote': 'Retries are supported.'})
    second = SimpleNamespace(**{**vars(original()), 'evidence_id': 'e2', 'doc_id': 'd2', 'locator': 'd2_chunk_0'})
    chapter = bind_chapter(raw, research_id='r1', agent_id='a1', task_id='t1', evidence={'e1': original(), 'e2': second})
    citation = ResearchCitation(number=1, evidence_id='e1', evidence_ids=['e1'], doc_id='d1', title='Retry guide',
        document_version='2', locator='d1_chunk_0', excerpt=original().excerpt, content_hash='hash-1234')
    other = citation.model_copy(update={'number': 2, 'evidence_id': 'e2', 'evidence_ids': ['e2'], 'doc_id': 'd2', 'locator': 'd2_chunk_0'})
    body, claims = assemble([chapter], [citation, other], language='en-US')
    validate_positions(body, claims)
    report = ResearchReport(report_id='report-r1', research_id='r1', markdown=body, result_status='complete', atomic_claims=claims)
    assert report_digest(report) != report_digest(report.model_copy(update={'atomic_claims': claims[:1]}))
    assert body.count('[1]') == 1
    assert body.count('[2]') == 1 and len(claims[0].supports) == 2


def test_unconfirmed_result_requires_an_explicit_reasoning_basis():
    raw = package()
    raw['claims'] = [{'claim_id': 'unknown', 'text': raw['markdown'], 'statement': 'The examined scope does not establish success.',
                      'kind': 'unconfirmed', 'supports': []}]
    with pytest.raises(ValueError, match='basis_required'):
        bind(raw)
    raw['claims'][0]['reasoning_basis'] = 'The examined source describes retries, not measured outcomes.'
    assert bind(raw).claims[0].kind == 'unconfirmed'
