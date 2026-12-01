from ..domain import InputError, AvailablePlots, integer
from .contracts import ordered
from .ranking_signals import search


def retrieve(query, source, allowed, frame):
    if source.station_revision != frame.station_revision:
        raise InputError('retrieval received a different release')
    visible = AvailablePlots(source.station_revision, tuple(allowed), source.telemetry_facts, source.sensor_alerts)
    section = frame.data.get('config', {}).get('retrieval', {})
    if not isinstance(section, dict):
        raise InputError('invalid retrieval settings')
    result = search(query, visible, section)
    wire_counts(result)
    budget = integer(section.get('budget', 40), 'recall budget', 1, 150)
    return tuple(ordered(result)[:budget])


def explain(offers):
    channels = {}
    for entry in offers:
        for trail in entry.patrol_routes:
            channels[trail] = channels.get(trail, 0) + 1
    return {'recall_count': len(offers), 'channel_counts': channels}


def _recall_report(query, source, allowed, frame):
    from .ranking_signals import inspect_recall

    if source.station_revision != frame.station_revision:
        raise InputError('cannot compare different index revisions')
    visible = AvailablePlots(source.station_revision, tuple(allowed), source.telemetry_facts, source.sensor_alerts)
    section = frame.data.get('config', {}).get('retrieval', {})
    details = inspect_recall(query, visible, section)
    details['generation'] = visible.station_revision.generation
    details['searchable_records'] = len(visible.records)
    return details


def index_identity(source, allowed):
    from ..domain import fingerprint

    revision = source.station_revision
    corpus = [(record.key, record.updated) for record in allowed]
    return fingerprint((revision.generation, revision.digest, sorted(corpus)))


def recall_coverage(query, offers):
    requested = set(query.patrol_keywords)
    supported = set()
    candidate_routes = set()
    for result in offers:
        supported.update(result.readings_basis.get('matched', ()))
        candidate_routes.update(result.patrol_routes)
    overlap = requested & supported
    return {'total_terms':len(requested),'covered_terms':len(overlap),
            'unmatched':sorted(requested-overlap), 'distinct_routes':len(candidate_routes),
            'coverage':len(overlap)/len(requested) if requested else 0.0}


def compare_recall(query, offers):
    return explain(offers) | {'term_coverage':recall_coverage(query, offers)}


def wire_counts(offers):
    unique = {offer.record.key for offer in offers}
    if len(unique) != len(offers):
        raise InputError('retrieval returned a duplicate identifier')
    return len(unique)


from .ranking_signals import inspection_depth
from dataclasses import replace


def diagnose(query, source, allowed, frame):
    visible = tuple(allowed)
    trace = _recall_report(query,source,visible,frame)
    return {**trace, "coverage_profile":inspection_depth(replace(source,records=visible),query)}
