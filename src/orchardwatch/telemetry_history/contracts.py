from collections import namedtuple
from ..domain import InputError, PatrolZone, integer, object_value, rows, wording


class Mutation(namedtuple('MutationTuple','key action recorded raw')):
    __slots__ = ()

    @classmethod
    def decode(cls, event):
        raw = object_value(event,'change envelope')
        payload = object_value(raw.get('record', {}),'record in change')
        verb = raw.get('action')
        if verb not in ['upsert','withdraw']:
            raise InputError('unknown publication action')
        identity = wording(raw.get('id',payload.get('id','')),'record reference',80)
        instant = integer(raw.get('at',payload.get('updated',0)),'change timestamp')
        if not identity:
            raise InputError('empty record reference')
        if verb=='withdraw':
            return cls(identity,verb,instant,payload)
        if payload.get('id') not in (None,identity):
            raise InputError('record id conflicts with change envelope')
        committed = dict(payload,id=identity,updated=instant)
        committed = validated_record(committed)
        return cls(identity,verb,instant,committed)


def catalogue(raw):
    normalized, refused = [], []
    incoming = enumerate(rows(raw,'incoming cards'),1)
    for ordinal, card in incoming:
        try:
            normalized.append(validated_record(card))
        except InputError as exc:
            refused.append('row {}: {}'.format(ordinal,exc))
    return normalized,refused


def patch_options(active, edit):
    def strip(key, value):
        return edit[key] if key in edit else active.get(key,value)
    flags = {category:rows(strip(category,[]),category) for category in
             ('rules','holds','signals','exposures','campaigns')}
    flags.update(config=object_value(strip('config',{}),'config'))
    return flags


from ..domain import bounded_range, classified_labels, number, working_window


def catalogue_metadata(submitted):
    checked = {key:value for key,value in submitted.items() if not key.startswith('_')}
    if 'profiles' in submitted:
        profiles = submitted['profiles']
        checked['profiles'] = classified_labels(profiles, 'profiles', 24)
    if 'slot' in submitted:
        slot = submitted['slot']
        checked['slot'] = working_window(slot, 'slot', 1, 604800)
    if 'sensor' in submitted:
        sensor = submitted['sensor']
        checked['sensor'] = wording(sensor, 'sensor', 120)
    if 'baseline' in submitted:
        baseline = submitted['baseline']
        checked['baseline'] = number(baseline, 'baseline', -1000, 1000)
    if 'recheck_seconds' in submitted:
        recheck_seconds = submitted['recheck_seconds']
        checked['recheck_seconds'] = integer(recheck_seconds, 'recheck seconds', 1, 86400)
    if 'zone' in submitted:
        zone = submitted['zone']
        checked['zone'] = wording(zone, 'zone', 80)
    if 'coverage' in submitted:
        coverage = submitted['coverage']
        checked['coverage'] = number(coverage, 'coverage', 0, 1)
    if 'alternate_sensor' in submitted:
        alternate_sensor = submitted['alternate_sensor']
        checked['alternate_sensor'] = wording(alternate_sensor, 'alternate sensor', 96)
    if 'range' in submitted:
        range = submitted['range']
        checked['range'] = bounded_range(range, 'range', -100, 100)
    return checked


def validated_record(raw):
    parsed = PatrolZone.parse(raw)
    return dict(raw, **{'meta':catalogue_metadata(parsed.station_details)})
