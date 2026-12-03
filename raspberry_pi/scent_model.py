"""Feature extraction and dependency-free inference for the scent classifier."""
from collections import deque
from dataclasses import dataclass
import json
import math
from pathlib import Path
from statistics import median
from uuid import uuid4

from air_calibration import GAS_KEYS, WEATHER
import config as c


FEATURES = tuple(f'log_{name}_gas_response' for name in GAS_KEYS) + WEATHER
WINDOW_SAMPLES = 5
MODEL_VERSION = 1
# Weather gives context without dominating the gas measurements.
WEIGHTS = (1., 1., 1., .25, .25, .25)


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def scent_features(snapshot):
    if any(snapshot.get(name, {}).get('status') != 'ready' for name in GAS_KEYS):
        return None
    gas = [snapshot[name].get('gas_response') for name in GAS_KEYS]
    weather = [snapshot['bme688'].get('delta_' + name) for name in WEATHER]
    if any(not number(value) or value <= 0 for value in gas):
        return None
    if any(not number(value) for value in weather):
        return None
    return (*map(math.log, gas), *weather)


class ScentWindow:
    """Take the median of a short block of consecutive ready samples."""

    def __init__(self, period_s):
        self.period_s = period_s
        self.rows = []
        self.last_time = None

    def update(self, snapshot, now):
        return self.add(scent_features(snapshot), now)

    def add(self, features, now):
        if self.last_time is not None and not 0 < now - self.last_time <= 2 * self.period_s:
            self.rows.clear()
        self.last_time = now
        if features is None:
            self.rows.clear()
            return None
        self.rows.append(features)
        if len(self.rows) == WINDOW_SAMPLES:
            result = tuple(median(column) for column in zip(*self.rows))
            self.rows.clear()
            return result
        return None


class ScentTrigger:
    """Classify once after a sharp change, then wait for gas readings to clear."""

    def __init__(self, model):
        self.model = model
        self.window = ScentWindow(model.period_s)
        self.recent = deque(maxlen=c.SCENT_RISE_SAMPLES)
        self.last_time = None
        self.event_id = None
        self.trigger_sensor = None
        self.classified = False
        self.quiet = 0

    def update(self, snapshot, now):
        features = scent_features(snapshot)
        if features is None or (self.last_time is not None
                                and not 0 < now - self.last_time <= 2 * self.model.period_s):
            self.recent.clear()
            self.quiet = 0
            self.window.add(None, now)
        self.last_time = now
        if features is None:
            return None

        # The sensors can respond in either direction. Use the magnitude of the
        # calibrated resistance change to trigger, and keep the sign for ML.
        deviations = {name: abs(snapshot[name]['resistance_decrease_pct']) for name in GAS_KEYS}
        if self.event_id is None and self.recent:
            previous = self.recent[0]
            for name, value in deviations.items():
                if value >= c.SCENT_TRIGGER_PCT and value - previous[name] >= c.SCENT_RISE_PCT:
                    self.event_id = str(uuid4())
                    self.trigger_sensor = name
                    self.classified = False
                    break
        self.recent.append(deviations)

        if self.event_id is None:
            return None
        if max(deviations.values()) <= c.SCENT_CLEAR_PCT:
            self.quiet += 1
            self.window.add(None, now)
            if self.quiet >= c.SCENT_CLEAR_SAMPLES:
                self.event_id = None
            return None

        self.quiet = 0
        if self.classified:
            return None
        window = self.window.add(features, now)
        if window is None:
            return None
        self.classified = True
        return dict(self.model.predict(window), event_id=self.event_id,
                    trigger_sensor=self.trigger_sensor)


def distance(features, center, scales):
    return math.sqrt(sum(weight * ((value - mean) / scale) ** 2
                         for value, mean, scale, weight in zip(features, center, scales, WEIGHTS)))


@dataclass(frozen=True)
class ScentModel:
    period_s: float
    scales: tuple
    classes: dict

    @classmethod
    def load(cls, path: Path):
        data = json.loads(path.read_text(encoding='utf-8'))
        if data.get('version') != MODEL_VERSION or data.get('features') != list(FEATURES):
            raise ValueError('Unsupported scent model or feature layout. Retrain with this code.')
        period = data['period_s']
        scales = data['scales']
        classes = data['classes']
        if not number(period) or period <= 0 or len(scales) != len(FEATURES):
            raise ValueError('Invalid scent model period or feature scales')
        if any(not number(scale) or scale <= 0 for scale in scales):
            raise ValueError('Invalid scent model feature scales')
        if 'normal' not in classes or len(classes) < 2 or 'unknown' in classes:
            raise ValueError('Expected normal and at least one scent class')
        for profile in classes.values():
            center, radius = profile['center'], profile['radius']
            if (len(center) != len(FEATURES) or not all(map(number, center))
                    or not number(radius) or radius <= 0):
                raise ValueError('Invalid scent model prototype')
        return cls(period, tuple(scales), classes)

    def predict(self, features):
        ranked = sorted((distance(features, profile['center'], self.scales), label)
                        for label, profile in self.classes.items())
        (nearest, label), (runner_up, _) = ranked[:2]
        if nearest > self.classes[label]['radius'] or nearest >= .9 * runner_up:
            label = 'unknown'
        return dict(label=label, distance=round(nearest, 4), window_samples=WINDOW_SAMPLES)

    def to_json(self):
        return json.dumps(dict(version=MODEL_VERSION, features=FEATURES, period_s=self.period_s,
                               scales=self.scales, classes=self.classes), indent=2, allow_nan=False)
