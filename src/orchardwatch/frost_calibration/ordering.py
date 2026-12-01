from dataclasses import replace
from ..domain import InputError, number, string_set
from .contracts import Selection, sigmoid


def read_features(record, config):
    station_details = record.station_details
    source = 'stable-baseline'
    raw = station_details.get('baseline', config.get('baseline', .4))
    if 'signal' in station_details and station_details.get('signal_compatible', True):
        raw = station_details['signal']
        source = f'schema-{station_details["signal_schema"]}'
    low = number(config.get('supported_min', -10), 'calibration lower')
    high = number(config.get('supported_max', 10), 'calibration upper', low)
    value = number(raw, 'observed signal')
    if not low <= value <= high:
        raise InputError('unseen signal range')
    pivot = number(config.get('pivot', 0), 'calibration intercept')
    temperature = number(config.get('temperature', 1), 'temperature', .001, 1000)
    return sigmoid((value-pivot)/temperature), source


def choose(query, offers, source, tune, config):
    floor = number(config.get('probability_floor', .15), 'probability floor', 0, 1)
    scored = []
    exclusions = {'out-of-domain':0,'below-confidence':0}
    for hit in offers:
        try:
            estimated, origin = read_features(hit.record, config)
        except InputError:
            exclusions['out-of-domain'] += 1
            continue
        if estimated < floor:
            exclusions['below-confidence'] += 1
            continue
        recall, recent = tune.values(hit, query)
        weight = .67*estimated + .23*recall/(1+recall) + .1*recent
        signals = hit.readings_basis | {'calibrated_probability':round(estimated, 6),'feature_source':origin}
        scored.append(replace(hit, score=weight, readings_basis=signals))
    if not scored:
        return Selection.absent('no-reliable-feature', exclusions=exclusions)
    ordering = sorted(scored,key=lambda option:(-option.score, option.record.key))
    return Selection(tuple(ordering[:query.limit]), {'exclusions':exclusions})


def decision_metrics(query, selected, tuning):
    sources = {}
    confidence = []
    for item in selected.nominated_zones:
        origin = item.readings_basis['feature_source']
        probability = item.readings_basis['calibrated_probability']
        confidence.append(probability)
        sources[origin] = sources.get(origin,0)+1
    count = len(confidence)
    return {'source_counts':sources,'average_confidence':round(sum(confidence)/count,6) if count else None,
            'confidence_range':[min(confidence),max(confidence)] if count else [],
            'fallback_used':sources.get('stable-baseline',0)>0}




def final_policy(query, chosen):
    from collections import Counter
    from dataclasses import replace
    from math import sqrt

    routing = Counter()
    calibrated = []
    samples = []
    for forecast in chosen.nominated_zones:
        plot = forecast.record.station_details
        risk = forecast.readings_basis.get('calibrated_probability',0)
        source = forecast.readings_basis.get('feature_source','')
        latest = plot.get('signal_at') if source!='stable-baseline' else None
        duration = plot.get('recheck_seconds',900)
        expiry = min(query.at+duration,forecast.record.until)
        coverage = plot.get('coverage',1)
        uncertainty = sqrt(max(0,risk*(1-risk))) * (1+(1-coverage))
        routing['field' if latest is None else 'sensor'] += 1
        samples.append(expiry)
        review = {'exposure_time':latest,'review_before':expiry,
                  'coverage_weight':round(coverage,3),'uncertainty':round(uncertainty,6)}
        calibrated.append(replace(forecast,readings_basis=forecast.readings_basis | {'field_review':review}))
    return replace(chosen,nominated_zones=tuple(calibrated),risk_summary=chosen.risk_summary | {
        'reading_requirements':dict(routing),'next_zone_deadline':min(samples,default=None)})
