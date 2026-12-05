"""Gas-channel and weather references, with explicit persistent calibration."""
import argparse
import json
import math
import os
import tempfile
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from socket import gethostname
from statistics import median
from uuid import uuid4

import config as c

GAS_KEYS = {'nh3': 'rs_over_rl', 'mq135': 'rs_over_rl', 'bme688': 'gas_resistance_ohm'}
WEATHER = ('temperature_c', 'humidity_pct', 'pressure_hpa')
DEFAULT_CALIBRATION_FILE = Path.home() / '.config' / 'blockscope' / 'air_calibration.json'
SCHEMA_VERSION = 1


def add_calibration_args(parser: argparse.ArgumentParser):
    parser.add_argument('--baseline-samples', type=int, default=c.BASELINE_SAMPLES,
                        help='Valid readings per startup window (default %(default)s)')
    parser.add_argument('--baseline-half-life', type=float, default=c.BASELINE_HALF_LIFE_S,
                        help='Seconds to track half a background shift, 0 freezes the startup baseline')


def validate_calibration_args(parser, args):
    if args.baseline_samples < 1:
        parser.error('--baseline-samples must be positive')
    if not math.isfinite(args.baseline_half_life) or args.baseline_half_life < 0:
        parser.error('--baseline-half-life must be finite and nonnegative')


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def valid(name, reading):
    gas = reading.get(GAS_KEYS[name])
    if not _finite(gas) or gas <= 0:
        return False
    if name == 'bme688':
        if any(not _finite(reading.get(k)) for k in WEATHER):
            return False
        return 0 <= reading['humidity_pct'] <= 100 and reading['pressure_hpa'] > 0
    return True


def _keys(name):
    return (GAS_KEYS[name], *WEATHER) if name == 'bme688' else (GAS_KEYS[name],)


def _check_references(references):
    if not isinstance(references, dict) or set(references) != set(GAS_KEYS):
        raise ValueError('Calibration must contain references for all three gas sensors.')
    for name, row in references.items():
        if not isinstance(row, dict) or set(row) != set(_keys(name)) or not valid(name, row):
            raise ValueError(f'Invalid saved reference for {name}.')
    return {name: dict(row) for name, row in references.items()}


def save_calibration(path, references, *, samples, period_s, mock=False):
    """Atomically replace the previous calibration only after a complete new one."""
    references = _check_references(references)
    if not isinstance(samples, int) or samples < 1 or not _finite(period_s) or period_s <= 0:
        raise ValueError('Invalid calibration sampling settings.')
    path = Path(path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(schema_version=SCHEMA_VERSION, calibration_id=uuid4().hex,
                   device_id=gethostname(), synthetic=bool(mock),
                   calibrated_at=datetime.now(timezone.utc).isoformat(),
                   baseline_samples=samples, period_s=period_s, references=references)
    # Mock runs must not overwrite a real calibration, even with an explicit path.
    if mock and path.exists():
        with path.open(encoding='utf-8') as f:
            previous = json.load(f)
            if not isinstance(previous, dict) or previous.get('synthetic') is not True:
                raise ValueError('Refusing to overwrite a real calibration with mock data.')
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix=f'.{path.name}.', delete=False) as f:
            tmp = Path(f.name)
            json.dump(payload, f, indent=2, allow_nan=False)
            f.write('\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
    return payload


def load_calibration(path, *, mock=False):
    path = Path(path).expanduser().resolve()
    with path.open(encoding='utf-8') as f:
        payload = json.load(f)
    if not isinstance(payload, dict) or payload.get('schema_version') != SCHEMA_VERSION:
        raise ValueError('Unsupported calibration file format.')
    if payload.get('device_id') != gethostname():
        raise ValueError('Calibration belongs to a different device. Recalibrate on this device.')
    if payload.get('synthetic') is not bool(mock):
        raise ValueError('Mock and real calibrations cannot be mixed.')
    for field in ('calibration_id', 'calibrated_at'):
        if not isinstance(payload.get(field), str) or not payload[field]:
            raise ValueError(f'Missing calibration metadata: {field}')
    samples, period = payload.get('baseline_samples'), payload.get('period_s')
    if type(samples) is not int or samples < 1 or not _finite(period) or period <= 0:
        raise ValueError('Invalid calibration sampling metadata.')
    payload['references'] = _check_references(payload.get('references'))
    return payload


def raw_status(readings):
    """Validate raw readings without collecting or applying a reference."""
    invalid = []
    for name in GAS_KEYS:
        row = readings[name]
        if row.get('status') == 'read_error':
            invalid.append(name)
        elif valid(name, row):
            row['status'] = 'ready'
        else:
            row['status'] = 'invalid_reading'
            invalid.append(name)
    return dict(state='disabled', sensors=invalid, half_life_s=None, calibration_id=None)


class AirCalibration:
    def __init__(self, samples, half_life_s, period_s, *, collect_only=False):
        self.windows = {name: deque(maxlen=samples) for name in GAS_KEYS}
        self.references = {}
        self.half_life_s = half_life_s
        self.period_s = period_s
        self.last_tracking = None
        self.collect_only = collect_only
        self.calibration_id = None
        self.calibrated_at = None

    @classmethod
    def from_saved(cls, payload, period_s):
        # A loaded calibration is always frozen, never silently adapted.
        obj = cls(1, 0., period_s)
        obj.references = _check_references(payload['references'])
        obj.calibration_id = payload['calibration_id']
        obj.calibrated_at = payload['calibrated_at']
        return obj

    def _collect(self, name, reading):
        window = self.windows[name]
        gas = GAS_KEYS[name]
        keys = _keys(name)
        window.append({key: reading[key] for key in keys})
        if len(window) < window.maxlen:
            return
        values = [row[gas] for row in window]
        half = len(values) // 2
        # Slide past heater startup and spikes before accepting a reference.
        if half and abs(median(values[-half:]) / median(values[:half]) - 1) > c.BASELINE_MAX_DRIFT:
            return
        center = median(values)
        if any(abs(v / center - 1) > c.BASELINE_HOLD_FRACTION for v in values):
            return
        self.references[name] = {key: median(row[key] for row in window) for key in keys}
        window.clear()

    def update(self, readings, now):
        """Annotate a complete sampling cycle before any handler receives it."""
        invalid, waiting, excursions = [], [], []
        for name, key in GAS_KEYS.items():
            row = readings[name]
            if row.get('status') == 'read_error' or not valid(name, row):
                invalid.append(name)
                self.windows[name].clear()
                if self.collect_only:
                    self.references.pop(name, None)
                continue
            # During explicit calibration, discard a candidate that has drifted
            # before the other sensors have finished their startup windows.
            if (self.collect_only and name in self.references and
                    abs(row[key] / self.references[name][key] - 1) > c.BASELINE_HOLD_FRACTION):
                self.references.pop(name)
                self.windows[name].clear()
            if name not in self.references:
                self._collect(name, row)
                if name not in self.references:
                    waiting.append(name)
            elif abs(row[key] / self.references[name][key] - 1) > c.BASELINE_HOLD_FRACTION:
                excursions.append(name)

        if invalid:
            state, sensors = 'invalid_reading', invalid
        elif waiting:
            state, sensors = 'collecting_baseline', waiting
        elif not self.half_life_s:
            state, sensors = 'fixed', []
        elif excursions:
            state, sensors = 'held', excursions
        else:
            state, sensors = 'tracking', []

        if state == 'tracking' and self.last_tracking is not None:
            elapsed = min(self.period_s, max(0., now - self.last_tracking))
            weight = -math.expm1(-math.log(2) * elapsed / self.half_life_s)
            for name, reference in self.references.items():
                for key, old in reference.items():
                    reference[key] = old + weight * (readings[name][key] - old)
        self.last_tracking = now if state == 'tracking' else None

        for name, key in GAS_KEYS.items():
            row = readings[name]
            if row.get('status') == 'read_error':
                continue
            reference = self.references.get(name, {})
            base = reference.get(key)
            ready = name not in invalid and base is not None
            row['status'] = ('invalid_reading' if name in invalid else
                             'ready' if ready else 'collecting_baseline')
            row['baseline_' + key] = base
            row['gas_response'] = base / row[key] if ready else None
            row['resistance_decrease_pct'] = 100 * (1 - row[key] / base) if ready else None
            if name == 'bme688':
                for field in WEATHER:
                    row['baseline_' + field] = reference.get(field)
                    row['delta_' + field] = row[field] - reference[field] if ready else None

        info = dict(state=state, sensors=sensors, half_life_s=self.half_life_s)
        if self.calibration_id is not None:
            info.update(calibration_id=self.calibration_id, calibrated_at=self.calibrated_at)
        return info
