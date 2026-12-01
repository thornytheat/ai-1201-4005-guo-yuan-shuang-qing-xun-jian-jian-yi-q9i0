from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from orchardwatch.domain import OrchardKeeper, TelemetryView, SensorEdition, canonical
from orchardwatch.engine import OrchardDesk, fixture_at, sample_actor
from orchardwatch.frost_brief.service import prepare
from orchardwatch.telemetry_history.service import resolve
from orchardwatch.patrol_intervals.service import retrieve
from orchardwatch.sensor_fit.service import filter_records
from orchardwatch.frost_calibration.service import rank


class CaseData(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = Path(__file__).resolve().parents[1] / 'sample_data' / 'orchard_zones.json'
        cls.demo = fixture_at(fixture)

    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.path = Path(scratch.name) / 'ops.sqlite'
        self.desk = OrchardDesk(self.path, lambda:self.demo['clock'])
        self.desk.seed(self.demo)
        self.actor = sample_actor(self.demo)
        self.request = deepcopy(self.demo['request'])
        self.frame, _ = self.desk.store.frame(self.demo['clock'])
        self.query = prepare(self.request,self.actor,self.frame,self.demo['clock'])
        self.source = resolve(self.frame,self.query)
        self.admitted, self.denials = filter_records(self.query,self.source,self.frame)
        self.offers = retrieve(self.query,self.source,self.admitted,self.frame)
        self.choice = rank(self.query,self.offers,self.source,self.frame)

    def with_state(self, **settings):
        original = self.frame
        state = deepcopy(original.data)
        state.update(settings)
        return TelemetryView(SensorEdition(original.station_revision.cursor,original.station_revision.generation,original.station_revision.digest),state)

    def public_json(self, value):
        return canonical(value)
