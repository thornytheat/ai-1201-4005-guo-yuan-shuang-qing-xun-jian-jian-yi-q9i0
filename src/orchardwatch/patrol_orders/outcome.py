from dataclasses import dataclass
from ..domain import InputError, number, wording
from .contracts import Instruction, identifier, integral


@dataclass(frozen=True)
class PatrolCard:
    sensor: str
    action: str
    cycle: int
    confidence: float
    features: str

    @classmethod
    def from_hit(cls, hit, point):
        plot = hit.record
        sensor = identifier(plot, 'sensor')
        confidence = number(hit.readings_basis['calibrated_probability'],'patrol confidence',0,1)
        source = wording(hit.readings_basis['feature_source'],'feature source',80)
        period = integral(plot,'recheck_seconds',900,1,86400)
        if not sensor:
            raise InputError('missing sensor location')
        action = 'verify-with-handheld' if source == 'stable-baseline' else 'inspect-patrol-zone'
        return cls(sensor,action,point+period,confidence,source)


def issue(query, selection):
    good = []
    threshold = number(query.patrol_settings.get('priority_confidence', .7), 'priority confidence',0,1)
    for hit in selection.nominated_zones:
        try:
            inspection = PatrolCard.from_hit(hit, query.at)
        except (InputError, KeyError):
            continue
        if inspection.cycle > hit.record.until:
            inspection = PatrolCard(inspection.sensor,inspection.action,hit.record.until,inspection.confidence,inspection.features)
        good.append({'id':hit.record.key,'sensor':inspection.sensor,'instruction':inspection.action,
                     'reading_deadline':hit.record.until,
                     'recheck_at':inspection.cycle,'confidence':inspection.confidence,
                     'source':inspection.features,'priority':inspection.confidence >= threshold})
    if not good:
        return Instruction.manual('request-orchard-station-readings', selection_cause=selection.cause)
    headline = 'verify-sensor-baseline' if all(item['source']=='stable-baseline' for item in good) else 'dispatch-orchard-patrol'
    return Instruction(headline, tuple(good), ('record-independent-temperature',),
                       details={'requires_manual_reading':sum(item['instruction']=='verify-with-handheld' for item in good)})


def checks_for(instruction):
    from collections import Counter

    queue = {}
    costs = Counter()
    for check in instruction.items:
        name = check['sensor']
        next_point = check['recheck_at']
        queue[name] = min(queue.get(name,next_point),next_point)
        costs.update([check['instruction']])
    return {'earliest_recheck':min(queue.values(),default=None),'checks_by_instruction':dict(costs),
            'priority_stations':sorted({item['sensor'] for item in instruction.items if item['priority']})}




def ops_check(brief, items):
    visited = set()
    by_round = []
    verified_sources = set()
    for task in sorted(items,key=lambda item:(item['recheck_at'],-item['confidence'],item['sensor'])):
        source = task['source']
        verified_sources.add(source)
        if task['sensor'] in visited:
            continue
        visited.add(task['sensor'])
        by_round.append({'at':task['recheck_at'],'location':task['sensor'],
                         'reading_required':source=='stable-baseline','severity':3 if task['priority'] else 1})
    return {'next_inspections':by_round,'used_feature_schemas':sorted(verified_sources),
            'manual_measurement_count':sum(order['reading_required'] for order in by_round)}
