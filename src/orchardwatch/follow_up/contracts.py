import json
import re
from dataclasses import dataclass
from ..domain import InputError, object_value, terms, wording


# Turn 1 of a session has no predecessor receipt, so it never carries a hint.
FIRST_TURN = 1

# Reasons carried by manual-review receipts while the dialogue stays unresolved.
AMBIGUOUS_REASON = 'plot-name-ambiguous'
NOT_FOUND_REASON = 'plot-name-unmatched'
ANCHOR_NOT_VISIBLE_REASON = 'anchored-plot-no-longer-visible'

# Marker kept inside a pending anchor so the next turn can tell a clarification
# question apart from a plot that has already been confirmed.
PENDING_MARK = 'pending'
CONFIRMED_MARK = 'confirmed'

_PARENTHETICAL = re.compile(r'[（(]([^（）()]+)[）)]')


@dataclass(frozen=True)
class FollowUp:
    mode: str
    anchor: str
    reason: str = ''
    candidates: tuple[str, ...] = ()
    matched_alias: bool = False

    @property
    def confirmed(self):
        return self.mode == 'confirmed'

    @property
    def manual_review(self):
        return self.mode == 'manual-review'

    @classmethod
    def open(cls, reason, candidates=()):
        return cls('manual-review', '', reason, tuple(candidates))

    @classmethod
    def confirmed_plot(cls, key, matched_alias=False):
        return cls('confirmed', key, '', (), matched_alias)

    @classmethod
    def blocked(cls, anchor, reason):
        return cls('manual-review', anchor, reason)


def _subsequence(needle, haystack):
    """True when all needle terms appear in order inside the spoken query."""
    cursor = 0
    for piece in needle:
        try:
            cursor = haystack.index(piece, cursor) + 1
        except ValueError:
            return False
    return True


def name_parts(name):
    """Split a display name into (core name, disambiguator) term sequences.

    Text inside parentheses is treated as a disambiguator: the spoken query may
    omit it (北棚 for 北棚（西坡）), and supplying it (西坡北棚) narrows the hit.
    """
    disambiguator = []
    for section in _PARENTHETICAL.findall(name):
        disambiguator.extend(terms(section))
    core_text = _PARENTHETICAL.sub(' ', name)
    return terms(core_text), tuple(disambiguator)


def _surface_match(surface, spoken):
    """Broad name match: core name present, and no contradicting disambiguator."""
    core, disambiguator = name_parts(surface)
    if not core or not _subsequence(core, spoken):
        return False
    if not disambiguator:
        return True
    supplied = [part for part in disambiguator if part in spoken]
    if not supplied:
        return True
    return len(supplied) == len(disambiguator)


def match_name(query_terms, record):
    """Return (matched, via_alias).

    The core name must appear, in order, in the spoken query. A parenthetical
    disambiguator only has to be present when the speaker actually supplied it,
    so 北棚 matches both 北棚（西坡） and 北棚（东沟） — the source of the
    ambiguity — while 西坡北棚 narrows to the western plot.
    """
    spoken = tuple(query_terms)
    if not spoken:
        return False, False
    if _surface_match(record.label, spoken):
        return True, False
    aliases = record.station_details.get('aliases', [])
    if isinstance(aliases, list):
        for alias in aliases:
            if isinstance(alias, str) and _surface_match(alias, spoken):
                return True, True
    return False, False


def name_terms(record):
    """Searchable name surface: current label plus any published former names."""
    merged = list(terms(record.label))
    aliases = record.station_details.get('aliases', [])
    if isinstance(aliases, list):
        for alias in aliases:
            if isinstance(alias, str):
                merged.extend(terms(alias))
    return tuple(dict.fromkeys(merged))


def parse_anchor(hint):
    """Decode a predecessor receipt's anchor; empty input means no predecessor."""
    if not hint:
        return None
    try:
        payload = object_value(json.loads(hint), 'conversation anchor')
    except (ValueError, TypeError) as exc:
        raise InputError('invalid conversation anchor') from exc
    marker = wording(payload.get('state', ''), 'anchor state', 20)
    key = wording(payload.get('plot', ''), 'anchored plot', 80)
    if marker not in (PENDING_MARK, CONFIRMED_MARK) or not key:
        raise InputError('invalid conversation anchor')
    raw_candidates = payload.get('candidates', [])
    if not isinstance(raw_candidates, list):
        raise InputError('invalid conversation anchor')
    candidates = tuple(sorted({wording(item, 'anchor candidate', 80)
                               for item in raw_candidates} - {''}))
    return marker, key, candidates


def build_anchor(state, key, candidates=()):
    return json.dumps({'state': state, 'plot': key,
                       'candidates': sorted(set(candidates))},
                      ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def pending_anchor(candidates):
    keys = tuple(sorted(set(candidates)))
    if not keys:
        raise InputError('ambiguous name needs candidate plots')
    return build_anchor(PENDING_MARK, PENDING_MARK, keys)


def confirmed_anchor(key):
    return build_anchor(CONFIRMED_MARK, wording(key, 'plot key', 80))
