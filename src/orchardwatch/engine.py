from dataclasses import dataclass
from pathlib import Path
from time import time
import json

from .domain import OrchardKeeper, InputError, RevisionConflict, fingerprint, integer, object_value, rows
from .ledger import InspectionJournal
from .frost_brief import service as intake
from .telemetry_history import service as sources
from .patrol_intervals import service as recall
from .sensor_fit import service as gate
from .frost_calibration import service as order
from .patrol_orders import service as dispatch
from .follow_up import service as continuation
from .follow_up.contracts import (AMBIGUOUS_REASON, ANCHOR_NOT_VISIBLE_REASON,
                                  NOT_FOUND_REASON)


@dataclass
class SearchSession:
    requirements: dict
    point: int
    snapshot: object
    normalized: object
    collection: object
    eligible: tuple
    exclusions: dict
    shortlist: tuple
    partition: str
    follow_up: object = None

    @classmethod
    def begin(cls, desk, ticket, principal, now, frame_pair=None):
        inquiry = object_value(ticket,'search ticket')
        point = integer(inquiry.get('at',now),'as-of time')
        if point != now and not principal.operator:
            raise InputError('only operators can replay a historical or future view')
        view, latest = frame_pair if frame_pair is not None else desk.frame(point)
        # The partition isolates dialogues per actor identity. It deliberately
        # excludes the current role set so a permission change between turns
        # does not sever the continuation; visibility is re-checked against the
        # current view by the source and safety stages below.
        partition = fingerprint([principal.key, principal.operator])
        prompt = ''
        session, ordinal = inquiry.get('session'),inquiry.get('turn')
        if isinstance(session,str) and type(ordinal) is int and ordinal>0:
            # The predecessor anchor may sit on an older cursor: publications and
            # role changes between turns must not silently drop the continuation.
            # Visibility is still re-enforced against the current view below.
            prompt = desk.contextual_hint(principal.key,session.strip(),ordinal,latest,partition)
        fitted = intake.preflight(inquiry,principal,view,now,prompt)
        register = sources.resolve(view,fitted)
        eligible, excluded = gate.filter_records(fitted,register,view)
        follow_up = continuation.resolve_followup(fitted, eligible, prompt)
        similar = recall.retrieve(fitted,register,eligible,view)
        similar = continuation.constrain(follow_up, similar)
        return cls(inquiry,point,view,fitted,register,eligible,excluded,similar,partition,follow_up)

    def results(self):
        return order.rank(self.normalized,self.shortlist,self.collection,self.snapshot)

    def document(self, storage, principal):
        traced = recall.compare_recall(self.normalized,self.shortlist)
        traced.update(index_digest=recall.index_identity(self.collection,self.eligible))
        if self.follow_up is not None and self.follow_up.manual_review:
            output, next_hint = self._clarification_receipt(traced), continuation.anchor_for(self.follow_up)
        else:
            output,next_hint = dispatch.finalize(self.normalized,self.results(),self.collection,self.snapshot,traced,self.exclusions)
            next_hint = continuation.anchor_for(self.follow_up) if self.follow_up is not None else next_hint
        ticket_id = dispatch.receipt_identity(self.requirements,self.normalized,self.snapshot.station_revision)
        checkpoint = dispatch.seal_receipt(output,ticket_id)
        dialogue = self.normalized.session
        followup = (dialogue,self.normalized.turn,self.partition,next_hint) if dialogue else None
        return storage.record(principal.key,ticket_id,self.snapshot.station_revision,checkpoint,followup)

    def _clarification_receipt(self, traced):
        point = self.snapshot.station_revision
        index = {record.key: record for record in self.eligible}
        candidates = [{'id': key, 'label': index[key].label}
                      for key in self.follow_up.candidates if key in index]
        return {'status': 'manual-review', 'items': (), 'checks': (self.follow_up.reason,),
                'details': {'follow_up': continuation.followup_diagnostics(self.follow_up, self.eligible),
                            'candidates': candidates},
                'cursor': point.cursor, 'generation': point.generation,
                'edition_digest': point.digest, 'notes': self.normalized.intake_alerts,
                'exclusions': self.exclusions, 'retrieval': traced,
                'ordering': self.results().risk_summary, 'reason': self.follow_up.reason,
                'source_quarantine_count': len(self.collection.sensor_alerts),
                'operational_checks': {}, 'shift_readiness': {}}

    def inspect(self, principal):
        operational = gate.inspect_gate(self.normalized,self.collection,self.snapshot)
        operational.update(active_withdrawals=gate.hold_overview(self.snapshot,self.point),
                           totals=gate.exclusion_counts(self.collection,self.eligible,self.exclusions))
        return dict(intake=intake.inspect(self.requirements,principal,self.snapshot,self.point),
                    source=sources.inventory(self.snapshot,self.normalized),gate=operational,
                    recall=recall.diagnose(self.normalized,self.collection,self.eligible,self.snapshot),
                    ranking=order.explain_order(self.shortlist,self.results(),self.normalized.limit),
                    follow_up=continuation.followup_diagnostics(self.follow_up,self.eligible),
                    released_cursor=self.snapshot.station_revision.cursor)


class OrchardDesk:
    def __init__(self, path, clock=None):
        self.store = InspectionJournal(path)
        self.clock = clock or (lambda:int(time()))

    def publish(self, packet):
        amendment = object_value(packet,'release request')
        cursor = integer(amendment.get('expected_cursor'),'expected_cursor')
        date = integer(amendment.get('effective',self.clock()),'effective')
        def document(previous):
            return sources.assemble(previous,amendment.get('patch'),date)
        updated = self.store.publish(cursor,date,document)
        return dict(cursor=updated.station_revision.cursor,generation=updated.station_revision.generation,digest=updated.station_revision.digest,
                    quarantined=sources.quarantine_summary(updated))

    def rollback(self, packet):
        roll = object_value(packet,'restoration request')
        restore = self.store.rollback(roll.get('expected_cursor'),roll.get('effective',self.clock()),roll.get('generation'))
        return dict(cursor=restore.station_revision.cursor,generation=restore.station_revision.generation,digest=restore.station_revision.digest)

    def seed(self, sample):
        lead = self.store.status()
        if lead['cursor']:
            return lead
        try:
            self.publish(dict(expected_cursor=0,effective=sample['effective'],patch=sample['initial']))
        except RevisionConflict:
            lead = self.store.status()
            if lead['cursor'] == 0:
                raise
        return self.store.status()

    def decide(self, request, principal):
        opened = SearchSession.begin(self.store,request,principal,self.clock())
        return opened.document(self.store,principal)

    def diagnostics(self, request, principal):
        if not principal.operator:
            raise InputError('operator authorization required')
        return SearchSession.begin(self.store,request,principal,self.clock()).inspect(principal)

    def batch(self, tickets, principal):
        independent = [object_value(packet,'independent ticket') for packet in rows(tickets,'batch requests',30)]
        if any(item.get('session') for item in independent):
            raise InputError('batch is only for standalone tickets')
        current = self.clock()
        points = {integer(ticket.get('at',current),'at') for ticket in independent}
        readviews = {point:self.store.frame(point) for point in points}
        if len({head for _,head in readviews.values()}) > 1:
            raise RevisionConflict('batch interrupted by a publication')
        active = [SearchSession.begin(self.store,ticket,principal,current,readviews[ticket.get('at',current)]) for ticket in independent]
        receipts = [session.document(self.store,principal) for session in active]
        return dict(results=receipts,reconciliation=dispatch.replay_summary(receipts))


def fixture_at(source):
    with Path(source).open(encoding='utf-8') as file:
        return object_value(json.load(file),'sample work package')


def sample_actor(fixture):
    return OrchardKeeper(key=fixture['actor'],roles=frozenset(fixture['roles']),operator=True)
