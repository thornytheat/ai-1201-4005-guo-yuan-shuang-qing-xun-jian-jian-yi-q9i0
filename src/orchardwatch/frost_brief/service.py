from dataclasses import replace
from ..domain import InputError, make_query, tokens
from .interpretation import diagnostics, interpret
from .contracts import QueryBudget, operating_context


def prepare(raw, actor, frame, now, hint=''):
    base = make_query(raw, actor, now, context_transform=operating_context)
    spans = tokens(base.text)
    interpretation, enriched = interpret(base, frame, hint)
    QueryBudget.for_search(frame).enforce(base, interpretation, len(spans))
    patrol_settings = dict(enriched)
    patrol_settings['_source_spans'] = [[piece.start, piece.end] for piece in spans]
    return replace(base, patrol_keywords=interpretation.words,
                   intake_alerts=interpretation.intake_alerts, patrol_settings=patrol_settings)


def inspect(raw, actor, frame, now):
    result = prepare(raw, actor, frame, now)
    return {
        'search_terms': result.patrol_keywords,
        'notes': result.intake_alerts,
        'source_spans': result.patrol_settings['_source_spans'],
        'requested_at': result.at,
        'edition_digest': frame.station_revision.digest,
        'interpretation':diagnostics(result, frame),
    }


def preflight(raw, actor, frame, now, hint=''):
    query = prepare(raw, actor, frame, now, hint)
    info = diagnostics(query, frame)
    if not info.get('fits_question_budget', True):
        raise InputError('too many independent questions for one decision')
    return query
