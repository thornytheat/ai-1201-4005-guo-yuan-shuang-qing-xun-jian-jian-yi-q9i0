from .contracts import (AMBIGUOUS_REASON, ANCHOR_NOT_VISIBLE_REASON, CONFIRMED_MARK,
                        FIRST_TURN, NOT_FOUND_REASON, FollowUp,
                        confirmed_anchor, match_name, name_parts, name_terms,
                        parse_anchor, pending_anchor)


def _by_key(records):
    return {record.key: record for record in records}


def _name_matches(query_terms, records):
    """Name matches with sibling-disambiguator exclusion applied globally."""
    spoken = frozenset(query_terms)
    raw = []
    via_alias = False
    for record in records:
        matched, used_alias = match_name(query_terms, record)
        if matched:
            raw.append(record)
            via_alias = via_alias or used_alias
    # If the speaker named a disambiguator, a broad hit whose own disambiguator
    # is absent is a contradiction (西坡北棚 cannot mean the 东沟 plot).
    narrowed = []
    for record in raw:
        _, disambiguator = name_parts(record.label)
        if disambiguator and not frozenset(disambiguator) <= spoken:
            other = any(frozenset(name_parts(other_record.label)[1]) <= spoken
                        for other_record in raw if other_record.key != record.key
                        and name_parts(other_record.label)[1])
            if other:
                continue
        narrowed.append(record)
    hits = narrowed or raw
    return tuple(hits), via_alias


def resolve_followup(query, eligible, hint=''):
    """Decide the continuation for a session turn.

    ``eligible`` is the post-permission, post-restriction view, so a plot that
    the duty role can no longer see can never leak into the result.
    """
    if not query.session or query.turn < FIRST_TURN:
        return None

    terms = tuple(query.patrol_keywords)
    visible = _by_key(eligible)
    anchor = parse_anchor(hint)

    if anchor is None:
        # First turn of the session: the spoken name alone identifies the plot.
        hits, via_alias = _name_matches(terms, eligible)
        if len(hits) == 1:
            plot = hits[0]
            return FollowUp.confirmed_plot(plot.key, via_alias)
        if len(hits) > 1:
            return FollowUp.open(AMBIGUOUS_REASON, tuple(sorted(r.key for r in hits)))
        return FollowUp.open(NOT_FOUND_REASON)

    marker, key, candidates = anchor

    if marker == CONFIRMED_MARK:
        # A retry of the same continuation keeps the plot that was confirmed
        # earlier; a later receipt cannot re-point the dialogue.
        record = visible.get(key)
        if record is None:
            return FollowUp.blocked(confirmed_anchor(key), ANCHOR_NOT_VISIBLE_REASON)
        return FollowUp.confirmed_plot(key)

    # Pending clarification from the previous receipt. Its candidate list was
    # computed under the role's visibility at that time.
    pending = tuple(visible[cand] for cand in candidates if cand in visible)
    if not pending:
        return FollowUp.blocked(pending_anchor(candidates), ANCHOR_NOT_VISIBLE_REASON)

    hits, _ = _name_matches(terms, pending)
    if len(hits) == 1:
        return FollowUp.confirmed_plot(hits[0].key)

    # Re-evaluate the spoken name against everything currently visible in case
    # the night reply uses a renamed label rather than one of the old choices.
    current, via_alias = _name_matches(terms, eligible)
    if len(current) == 1:
        return FollowUp.confirmed_plot(current[0].key, via_alias)
    if len(current) > 1:
        return FollowUp.open(AMBIGUOUS_REASON, tuple(sorted(r.key for r in current)))
    return FollowUp.open(NOT_FOUND_REASON, tuple(sorted(r.key for r in pending)))


def anchor_for(follow_up):
    """Persistent anchor written into the conversation ledger."""
    if follow_up is None:
        return ''
    if follow_up.confirmed:
        return confirmed_anchor(follow_up.anchor)
    if follow_up.reason == ANCHOR_NOT_VISIBLE_REASON:
        return follow_up.anchor
    if follow_up.reason == AMBIGUOUS_REASON:
        return pending_anchor(follow_up.candidates)
    # Unmatched name: keep any pending candidates so a later turn can recover.
    return pending_anchor(follow_up.candidates) if follow_up.candidates else ''


def constrain(follow_up, offers):
    """Restrict retrieved offers to a confirmed plot; identity provenance kept."""
    if follow_up is None or not follow_up.confirmed:
        return offers
    key = follow_up.anchor
    narrowed = tuple(offer for offer in offers if offer.record.key == key)
    return narrowed


def followup_diagnostics(follow_up, eligible):
    if follow_up is None:
        return {'continuation': 'standalone'}
    index = _by_key(eligible)
    payload = {'continuation': follow_up.mode, 'reason': follow_up.reason,
               'matched_alias': follow_up.matched_alias}
    if follow_up.confirmed:
        record = index.get(follow_up.anchor)
        payload['plot'] = follow_up.anchor
        payload['label'] = record.label if record else None
        payload['name_surface'] = list(name_terms(record)) if record else []
    else:
        payload['candidates'] = [
            {'id': record.key, 'label': record.label}
            for record in (index[key] for key in follow_up.candidates if key in index)
        ]
    return payload
