"""Session-local references for the three gas channels and local weather."""
import argparse
import math
from collections import deque
from statistics import median

import config as c


GAS_KEYS = {'nh3': 'rs_over_rl', 'mq135': 'rs_over_rl', 'bme688': 'gas_resistance_ohm'}
WEATHER = ('temperature_c', 'humidity_pct', 'pressure_hpa')


def add_calibration_args(parser: argparse.ArgumentParser):
    parser.add_argument('--baseline-samples', type=int, default=c.BASELINE_SAMPLES,
                        help='Valid readings per startup window (default %(default)s)')
    parser.add_argument('--baseline-half-life', type=float, default=c.BASELINE_HALF_LIFE_S,
                        help='Seconds to track half a background shift, 0 freezes the startup '
                             'baseline')


def validate_calibration_args(parser, args):
    if args.baseline_samples < 1:
        parser.error('--baseline-samples must be positive')
    if not math.isfinite(args.baseline_half_life) or args.baseline_half_life < 0:
        parser.error('--baseline-half-life must be finite and nonnegative')


def valid(name, reading):
    gas = reading.get(GAS_KEYS[name])
    if gas is None or not math.isfinite(gas) or gas <= 0:
        return False
    if name == 'bme688':
        if any(reading.get(k) is None or not math.isfinite(reading[k]) for k in WEATHER):
            return False
        return 0 <= reading['humidity_pct'] <= 100 and reading['pressure_hpa'] > 0
    return True


class AirCalibration:
    def __init__(self, samples, half_life_s, period_s):
        self.windows = {name: deque(maxlen=samples) for name in GAS_KEYS}
        self.references = {}
        self.half_life_s = half_life_s
        self.period_s = period_s
        self.last_tracking = None

    def _collect(self, name, reading):
        window = self.windows[name]
        gas = GAS_KEYS[name]
        keys = (gas, *WEATHER) if name == 'bme688' else (gas,)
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
            elif name not in self.references:
                self._collect(name, row)
                if name not in self.references:
                    waiting.append(name)
            elif abs(row[key] / self.references[name][key] - 1) > c.BASELINE_HOLD_FRACTION:
                excursions.append(name)

        # Keep all references together during an excursion or a missing sample.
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
            # Never give a single reading extra weight after a long outage.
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

        return dict(state=state, sensors=sensors, half_life_s=self.half_life_s)
