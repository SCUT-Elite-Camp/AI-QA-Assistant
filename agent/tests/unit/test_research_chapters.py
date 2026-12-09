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


def test_paragraph_anchor_resolves_exact_text_and_preserves_source_binding():
    raw = package()
    raw['markdown'] = 'Scope.\n\nThe tool retries **at most three times**.'
    for claim in raw['claims']:
        claim.pop('text')
        claim['paragraph_index'] = 2
    result = bind(raw)
    assert all(c.text == 'The tool retries **at most three times**.' for c in result.claims)
    assert all(raw['markdown'][c.start:c.end] == c.text for c in result.claims)
    raw['claims'][0]['supports'][0]['quote'] = 'invented'
    with pytest.raises(ValueError, match='research_claim_quote_invalid'):
        bind(raw)

@pytest.mark.parametrize('start,end,valid', [(2, 3, True), (2, 5, False), (True, 2, False), (3, 2, False)])
def test_cross_line_quote_is_sliced_verbatim(start, end, valid):
    source = original()
    source.excerpt = 'Header\nRetries are supported\n  only under this policy.\nFooter'
    raw = package()
    raw['claims'] = raw['claims'][:1]
    raw['claims'][0]['supports'] = [{'evidence_id': 'e1', 'start_line': start, 'end_line': end}]

    def deliver():
        return bind_chapter(raw, research_id='r1', agent_id='a1', task_id='t1', evidence={'e1': source})

    if valid:
        assert deliver().claims[0].supports[0].quote == 'Retries are supported\n  only under this policy.'
    else:
        with pytest.raises(ValueError, match='research_claim_quote_invalid'):
            deliver()

def test_reflowed_quote_gets_exact_line_hint_but_requires_resubmission():
    from deep_research.chapters import ClaimBindingError

    source = original()
    source.excerpt = 'Heading\nRetries are\n  supported.'
    raw = package()
    raw['claims'] = raw['claims'][:1]
    support = raw['claims'][0]['supports']
    support[0]['quote'] = 'Retries are supported.'

    def deliver():
        return bind_chapter(raw, research_id='r1', agent_id='a1', task_id='t1', evidence={'e1': source})

    with pytest.raises(ClaimBindingError, match='research_claim_quote_invalid') as rejected:
        deliver()
    support[0] = rejected.value.feedback['suggested_support']
    assert support[0] == {'evidence_id': 'e1', 'start_line': 2, 'end_line': 3}
    assert deliver().claims[0].supports[0].quote == 'Retries are\n  supported.'

def test_block_chapter_binds_two_passages_without_model_coordinates():
    raw = package()
    claims = raw.pop('claims')[:2]
    raw.pop('markdown')
    for claim in claims:
        claim.pop('text')
    raw['blocks'] = [{'text': 'Retries are supported.', 'claims': [claims[0]]},
                     {'text': 'The tool caps retries at three.', 'claims': [claims[1]]}]
    chapter = bind(raw)
    assert [c.text for c in chapter.claims] == [block['text'] for block in raw['blocks']]
    validate_positions(chapter.markdown, chapter.claims)


def test_block_chapter_reports_multiple_shape_defects():
    from deep_research.chapters import ClaimBindingError

    with pytest.raises(ClaimBindingError) as rejected:
        bind({'title': 'Retry', 'uncertainties': [{'question': 'How many?'}],
              'blocks': [{'text': 'First.', 'claims': [{'paragraph_index': 2}]},
                         {'text': 'Second.', 'claims': [{'finding_ids': ['e1']}]}]})
    assert [e.get('block_index') for e in rejected.value.feedback['errors']] == [1, 2, None]

def test_echoed_locator_cannot_replace_the_verified_source_location():
    raw = package()
    raw['claims'][0]['supports'][0].update(doc_id='d1', locator='line:80-99')
    with pytest.raises(ValueError, match='research_claim_support_invalid'):
        bind(raw)

def test_blank_line_cannot_support_claim_and_line_numbers_do_not_shift():
    from deep_research.chapters import ClaimBindingError

    source = original()
    source.excerpt = 'Retries are supported.\n\nRetry at most three times.'
    raw = package()
    claim = raw['claims'][0]
    raw['claims'] = [claim]
    claim['supports'] = [{'evidence_id': 'e1', 'start_line': 2, 'end_line': 2}]
    with pytest.raises(ClaimBindingError, match='research_claim_blank_support') as rejected:
        bind_chapter(raw, research_id='r1', agent_id='a1', task_id='t1', evidence={'e1': source})
    assert rejected.value.feedback['start_line'] == rejected.value.feedback['end_line'] == 2
    claim['supports'][0].update(start_line=3, end_line=3)
    chapter = bind_chapter(raw, research_id='r1', agent_id='a1', task_id='t1', evidence={'e1': source})
    assert chapter.claims[0].supports[0].quote == 'Retry at most three times.'


def test_known_chapter_fields_inside_blocks_are_lifted_without_changing_body():
    note = 'The source does not specify hard limits.'
    chapter = bind({'title': 'Scope', 'section': 'limitations', 'uncertainties': [note],
                    'blocks': [{'text': 'Scope of this report.', 'claims': [], 'uncertainties': [note], 'leads': []}]})
    assert chapter.markdown == 'Scope of this report.'
    assert chapter.uncertainties == [note]

def test_block_claim_ids_are_assigned_by_program_and_stable():
    raw = package()
    claims = raw.pop('claims')[:2]
    raw.pop('markdown')
    for claim in claims:
        claim.pop('text')
        claim.pop('claim_id')
    raw['blocks'] = [{'text': 'The tool supports retries with a three-retry cap.', 'claims': claims}]
    first = bind(raw)
    second = bind(raw)
    assert [c.claim_id for c in first.claims] == [c.claim_id for c in second.claims]
    assert len({c.claim_id for c in first.claims}) == 2

def test_block_claim_ids_preserve_old_keys_without_colliding_with_generated_keys():
    from deep_research.chapters import expand_chapter_blocks

    expanded = expand_chapter_blocks({'blocks': [{'text': 'Two statements.',
        'claims': [{}, {'claim_id': 'generated-1'}]}]})
    assert [c['claim_id'] for c in expanded['claims']] == ['generated-1-', 'generated-1']
