from dataclasses import dataclass, field
from ..domain import integer, wording


@dataclass(frozen=True)
class Instruction:
    status: str
    items: tuple = ()
    checks: tuple = ()
    anchor: str = ''
    details: dict = field(default_factory=dict)

    @classmethod
    def manual(cls, reason, **pending):
        return cls('manual-review',(),(reason,),'',pending)


def integral(card, name, fallback, smallest=0, largest=100000):
    raw = card.station_details[name] if name in card.station_details else fallback
    return integer(raw,name,smallest,largest)


def identifier(card, name, fallback=''):
    return wording(card.station_details.get(name,fallback),name,120)


def percentage(amount, whole):
    if whole == 0:
        return 0.0
    return round(amount/whole,6)


def serialized(output):
    return dict(status=output.status,items=output.items,checks=output.checks,details=output.details)
