from copy import deepcopy
from orchardwatch.domain import OrchardKeeper, is_visible
from orchardwatch.follow_up.contracts import (AMBIGUOUS_REASON, ANCHOR_NOT_VISIBLE_REASON,
                                              NOT_FOUND_REASON, parse_anchor)
from orchardwatch.follow_up.service import resolve_followup, constrain, anchor_for
from orchardwatch.frost_brief.service import prepare
from tests.runtime_data import CaseData


def plot(key, label, roles=(), aliases=(), begin=9600, until=21600, updated=9950):
    return {
        'id': key, 'label': label, 'group': 'shed', 'text': label, 'tags': [],
        'roles': list(roles), 'begin': begin, 'until': until, 'updated': updated,
        'meta': {'sensor': f'S-{key}', 'zone': 'north', 'aliases': list(aliases)},
    }


def session_request(text, turn, session='night-frost', context=None):
    return {'text': text, 'session': session, 'turn': turn,
            'context': context or {'zone': 'north'}, 'limit': 4}


class FollowUpFixture(CaseData):
    def setUp(self):
        super().setUp()
        self.north_a = plot('north-shed-a', '北棚（西坡）', aliases=('老北棚',))
        self.north_b = plot('north-shed-b', '北棚（东沟）')
        self.south = plot('south-shed-1', '南棚（坝口）')

    def frame_with(self, records, roles_config=None):
        state = deepcopy(self.frame.data)
        state['records'] = list(records)
        return self.with_state(**state)

    def query_for(self, request, frame=None, actor=None, hint=''):
        return prepare(request, actor or self.actor, frame or self.frame,
                       self.demo['clock'], hint=hint)

    def eligible_keys(self, frame, query):
        from orchardwatch.telemetry_history.service import resolve
        from orchardwatch.sensor_fit.service import filter_records
        source = resolve(frame, query)
        admitted, _ = filter_records(query, source, frame)
        return admitted


class TestAmbiguousName(FollowUpFixture):
    def test_duplicate_name_forces_a_clarifying_question(self):
        frame = self.frame_with([self.north_a, self.north_b, self.south])
        query = self.query_for(session_request('再看看北棚', 1), frame)
        eligible = self.eligible_keys(frame, query)
        decision = resolve_followup(query, eligible)
        self.assertTrue(decision.manual_review)
        self.assertEqual(decision.reason, AMBIGUOUS_REASON)
        self.assertEqual(set(decision.candidates), {'north-shed-a', 'north-shed-b'})

    def test_clarifying_reply_pins_one_plot(self):
        frame = self.frame_with([self.north_a, self.north_b, self.south])
        first = self.query_for(session_request('再看看北棚', 1), frame)
        eligible = self.eligible_keys(frame, first)
        pending = resolve_followup(first, eligible)
        hint = anchor_for(pending)
        reply = self.query_for(session_request('西坡那个北棚', 2), frame, hint=hint)
        decided = resolve_followup(reply, eligible, hint)
        self.assertTrue(decided.confirmed)
        self.assertEqual(decided.anchor, 'north-shed-a')

    def test_unique_name_confirms_without_asking(self):
        frame = self.frame_with([self.north_b, self.south])
        query = self.query_for(session_request('北棚', 1), frame)
        eligible = self.eligible_keys(frame, query)
        decision = resolve_followup(query, eligible)
        self.assertTrue(decision.confirmed)
        self.assertEqual(decision.anchor, 'north-shed-b')

    def test_unknown_name_is_a_manual_review_not_a_guess(self):
        frame = self.frame_with([self.south])
        query = self.query_for(session_request('北棚', 1), frame)
        eligible = self.eligible_keys(frame, query)
        decision = resolve_followup(query, eligible)
        self.assertTrue(decision.manual_review)
        self.assertEqual(decision.reason, NOT_FOUND_REASON)


class TestRenamedPlot(FollowUpFixture):
    def test_former_name_still_points_to_the_same_plot(self):
        renamed_a = plot('north-shed-a', '西坡温控棚', aliases=('北棚', '老北棚'))
        renamed_b = plot('north-shed-b', '东沟冷风坞', aliases=('东沟棚',))
        frame = self.frame_with([renamed_a, renamed_b, self.south])
        query = self.query_for(session_request('再看看北棚', 1), frame)
        eligible = self.eligible_keys(frame, query)
        decision = resolve_followup(query, eligible)
        self.assertTrue(decision.confirmed)
        self.assertEqual(decision.anchor, 'north-shed-a')
        self.assertTrue(decision.matched_alias)

    def test_renamed_plot_retry_keeps_confirmed_identity(self):
        renamed_a = plot('north-shed-a', '西坡温控棚', aliases=('北棚',))
        renamed_b = plot('north-shed-b', '东沟冷风坞', aliases=('东沟棚',))
        frame = self.frame_with([renamed_a, renamed_b])
        first = self.query_for(session_request('北棚', 1), frame)
        eligible = self.eligible_keys(frame, first)
        confirmed = resolve_followup(first, eligible)
        hint = anchor_for(confirmed)
        self.assertEqual(parse_anchor(hint)[0], 'confirmed')
        # A later turn arrives after a fresh receipt; the anchor still wins.
        later = self.query_for(session_request('北棚', 2), frame, hint=hint)
        again = resolve_followup(later, eligible, hint)
        self.assertEqual(again.anchor, 'north-shed-a')


class TestVisibility(FollowUpFixture):
    def test_role_change_hides_plot_from_followup_candidates(self):
        restricted = plot('north-shed-a', '北棚（西坡）', roles=('ridge-team',))
        frame = self.frame_with([restricted, self.north_b])
        query = self.query_for(session_request('北棚', 1), frame)
        eligible = self.eligible_keys(frame, query)
        self.assertNotIn('north-shed-a', {r.key for r in eligible})
        decision = resolve_followup(query, eligible)
        self.assertTrue(decision.confirmed)
        self.assertEqual(decision.anchor, 'north-shed-b')

    def test_confirmed_plot_losing_visibility_blocks_continuation(self):
        visible_a = plot('north-shed-a', '北棚（西坡）')
        frame = self.frame_with([visible_a, self.north_b])
        first = self.query_for(session_request('西坡北棚', 1), frame)
        eligible = self.eligible_keys(frame, first)
        confirmed = resolve_followup(first, eligible)
        hint = anchor_for(confirmed)
        # Role scope changes: the anchored plot is filtered out upstream.
        hidden_a = plot('north-shed-a', '北棚（西坡）', roles=('ridge-team',))
        hidden_frame = self.frame_with([hidden_a, self.north_b])
        scoped = OrchardKeeper('orchard-desk', frozenset({'different-role'}), True)
        next_query = self.query_for(session_request('西坡北棚', 2), hidden_frame,
                                    actor=scoped, hint=hint)
        next_eligible = self.eligible_keys(hidden_frame, next_query)
        self.assertNotIn('north-shed-a', {r.key for r in next_eligible})
        blocked = resolve_followup(next_query, next_eligible, hint)
        self.assertTrue(blocked.manual_review)
        self.assertEqual(blocked.reason, ANCHOR_NOT_VISIBLE_REASON)
        self.assertFalse(any(offer.record.key == 'north-shed-a'
                             for offer in constrain(blocked, ())))


class TestRetryStability(FollowUpFixture):
    def test_same_turn_retry_cannot_switch_confirmed_plot(self):
        frame = self.frame_with([self.north_a, self.north_b])
        first = self.query_for(session_request('西坡北棚', 1), frame)
        eligible = self.eligible_keys(frame, first)
        confirmed = resolve_followup(first, eligible)
        hint = anchor_for(confirmed)
        # Re-send at the same turn number with wording matching the other shed.
        retry = self.query_for(session_request('东沟北棚', 1), frame, hint=hint)
        outcome = resolve_followup(retry, eligible, hint)
        self.assertTrue(outcome.confirmed)
        self.assertEqual(outcome.anchor, 'north-shed-a')

    def test_constrain_keeps_only_the_confirmed_plot_offers(self):
        frame = self.frame_with([self.north_a, self.north_b])
        query = self.query_for(session_request('西坡北棚', 1), frame)
        from orchardwatch.telemetry_history.service import resolve
        from orchardwatch.sensor_fit.service import filter_records
        from orchardwatch.patrol_intervals.service import retrieve
        source = resolve(frame, query)
        admitted, _ = filter_records(query, source, frame)
        offers = retrieve(query, source, admitted, frame)
        confirmed = resolve_followup(query, admitted)
        narrowed = constrain(confirmed, offers)
        self.assertTrue(narrowed)
        self.assertEqual({offer.record.key for offer in narrowed}, {'north-shed-a'})

    def test_standalone_request_has_no_follow_up(self):
        frame = self.frame_with([self.north_a])
        query = self.query_for({'text': '北棚', 'context': {'zone': 'north'}}, frame)
        self.assertIsNone(resolve_followup(query, self.eligible_keys(frame, query)))


class TestSessionPipeline(FollowUpFixture):
    def _desk(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from orchardwatch.engine import OrchardDesk
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        desk = OrchardDesk(Path(scratch.name) / 'session.sqlite',
                           lambda: self.demo['clock'])
        desk.seed(self.demo)
        return desk

    def _publish_plots(self, desk, records, expected_cursor=1, effective=11000):
        desk.publish({'expected_cursor': expected_cursor, 'effective': effective,
                      'patch': {'records': list(records)}})

    def test_full_dialogue_asks_then_pins_the_plot(self):
        desk = self._desk()
        self._publish_plots(desk, [self.north_a, self.north_b, self.south])
        first = desk.decide(session_request('再看看北棚', 1), self.actor)
        self.assertEqual(first['status'], 'manual-review')
        self.assertEqual(first['reason'], AMBIGUOUS_REASON)
        self.assertEqual({c['id'] for c in first['details']['candidates']},
                         {'north-shed-a', 'north-shed-b'})
        second = desk.decide(session_request('西坡那个北棚', 2), self.actor)
        self.assertEqual([item['id'] for item in second['items']], ['north-shed-a'])

    def test_retry_within_same_turn_keeps_the_confirmed_plot(self):
        desk = self._desk()
        self._publish_plots(desk, [self.north_a, self.north_b])
        first = desk.decide(session_request('西坡北棚', 1), self.actor)
        self.assertEqual([item['id'] for item in first['items']], ['north-shed-a'])
        # A new receipt/text pointing at the other shed cannot move the anchor.
        retry = desk.decide(session_request('东沟北棚', 1), self.actor)
        self.assertEqual([item['id'] for item in retry['items']], ['north-shed-a'])

    def test_role_change_after_publication_blocks_the_anchored_plot(self):
        desk = self._desk()
        self._publish_plots(desk, [self.north_a, self.north_b])
        desk.decide(session_request('西坡北棚', 1), self.actor)
        hidden_a = plot('north-shed-a', '北棚（西坡）', roles=('ridge-team',))
        self._publish_plots(desk, [hidden_a, self.north_b], expected_cursor=2, effective=11500)
        scoped = OrchardKeeper('orchard-desk', frozenset({'other-team'}), True)
        blocked = desk.decide(session_request('西坡北棚', 2), scoped)
        self.assertEqual(blocked['status'], 'manual-review')
        self.assertEqual(blocked['reason'], ANCHOR_NOT_VISIBLE_REASON)
        self.assertEqual(blocked['items'], [])

    def test_renamed_plot_is_reached_through_its_old_name(self):
        desk = self._desk()
        renamed_a = plot('north-shed-a', '西坡温控棚', aliases=('北棚', '老北棚'))
        renamed_b = plot('north-shed-b', '东沟冷风坞', aliases=('东沟棚',))
        self._publish_plots(desk, [renamed_a, renamed_b])
        receipt = desk.decide(session_request('再看看北棚', 1), self.actor)
        self.assertEqual([item['id'] for item in receipt['items']], ['north-shed-a'])

    def test_skipped_turn_does_not_resurrect_a_stale_anchor(self):
        desk = self._desk()
        self._publish_plots(desk, [self.north_a, self.north_b])
        desk.decide(session_request('西坡北棚', 1), self.actor)
        # Turn 3 without a turn-2 reply: the stored anchor must not be applied.
        jumped = desk.decide(session_request('北棚', 3), self.actor)
        self.assertEqual(jumped['status'], 'manual-review')
        self.assertEqual(jumped['reason'], AMBIGUOUS_REASON)

    def test_inspect_exposes_follow_up_diagnostics(self):
        desk = self._desk()
        self._publish_plots(desk, [self.north_a, self.north_b])
        desk.decide(session_request('西坡北棚', 1), self.actor)
        diagnostics = desk.diagnostics(session_request('西坡北棚', 2), self.actor)
        self.assertEqual(diagnostics['follow_up']['continuation'], 'confirmed')
        self.assertEqual(diagnostics['follow_up']['plot'], 'north-shed-a')

