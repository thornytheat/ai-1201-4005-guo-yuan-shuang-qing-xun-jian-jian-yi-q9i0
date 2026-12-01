from collections import Counter
from dataclasses import replace
from ..domain import InputError
from .contracts import Admission, HoldIndex
from .restrictions import allowed, explain_constraints, extra_gate


class SafetyDesk:
    def __init__(self, query, release):
        self.query = query
        self.restrictions = HoldIndex.parse(release.data.get('holds',[]))
        self.tuning = release.data.get('config',{})

    def screen(self, candidate):
        if self.restrictions.blocked(candidate,self.query):
            return Admission.deny(candidate.key,'active-withdrawal')
        try:
            constraint = extra_gate(self.query.patrol_settings,candidate.station_details)
            return Admission.deny(candidate.key,constraint) if constraint else allowed(candidate,self.query,self.tuning)
        except InputError:
            return Admission.deny(candidate.key,'invalid-operational-metadata')

    def evaluate(self, corpus):
        remaining = []
        faults = [reason for item in corpus for reason in self.load(item,remaining)]
        if self.restrictions.invalid:
            faults.extend(['invalid-restriction']*self.restrictions.invalid)
        return tuple(remaining),dict(Counter(faults))

    def load(self, item, output):
        readings_basis = self.screen(item)
        if readings_basis.allowed:
            output.append(replace(item,station_details=item.station_details | readings_basis.enrichment))
        return readings_basis.diagnostics


def filter_records(query, source, frame):
    if source.station_revision != frame.station_revision:
        raise InputError('safety policy points to a different release')
    return SafetyDesk(query,frame).evaluate(source.records)


def inspect_gate(query, source, frame):
    approved, rejected = filter_records(query,source,frame)
    return {'seen':len(source.records),'admitted':len(approved),'limits':explain_constraints(query,approved),
            'reason_counts':rejected}


def exclusion_counts(source, admitted, reasons):
    possible = len(source.records)
    approved = len(admitted)
    missing = possible-approved
    if missing < 0:
        raise InputError('approval exceeds evaluated set')
    return {'eligible_fraction':approved/possible if possible else None,'excluded':missing,
            'admitted':approved,'diagnostics':reasons}


def hold_overview(frame, point):
    rules = HoldIndex.parse(frame.data.get('holds',[]))
    live = [hold for rows in (*rules.records.values(),rules.all_records) for hold in rows if hold.start<=point<hold.end]
    return {'current':len(live),'global':sum(hold.key=='*' for hold in live),
            'reason_counts':dict(Counter(hold.reason for hold in live)), 'next_expiry':min((hold.end for hold in live),default=None)}
