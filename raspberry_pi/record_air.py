"""Calibrate BlockScope independently, or record labeled environmental data."""
import argparse
import json
import logging
import math
import re
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from socket import gethostname
from types import SimpleNamespace
from uuid import uuid4

import config as c
from air_calibration import (AirCalibration, GAS_KEYS, DEFAULT_CALIBRATION_FILE,
                             load_calibration, save_calibration)
from main import acquisition


@dataclass(frozen=True)
class Recording:
    path: Path
    snapshot_count: int
    labeled_ready_count: int


def calibration_path(path=None, *, mock=False):
    if path is not None:
        return Path(path).expanduser().resolve()
    return (DEFAULT_CALIBRATION_FILE.with_name('air_calibration.mock.json')
            if mock else DEFAULT_CALIBRATION_FILE)


def _validate_run(seconds, period):
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError('Duration must be finite and positive.')
    if not math.isfinite(period) or period <= 0:
        raise ValueError('Sampling period must be finite and positive.')


def _settings(mock, period):
    return SimpleNamespace(mock=mock, period=period, no_oled=True, cloud=False)


def calibrate_air(*, seconds=300, period=c.GAS_PERIOD,
                  baseline_samples=c.BASELINE_SAMPLES, calibration_file=None, mock=False):
    """Collect stable reference readings; save only on complete success."""
    _validate_run(seconds, period)
    if not isinstance(baseline_samples, int) or baseline_samples < 1:
        raise ValueError('Baseline samples must be a positive integer.')
    path = calibration_path(calibration_file, mock=mock)
    calibration = AirCalibration(baseline_samples, 0., period, collect_only=True)
    stop = threading.Event()
    completed = False

    def check(snapshot):
        nonlocal completed
        if all(snapshot[name]['status'] == 'ready' for name in GAS_KEYS):
            completed = True
            stop.set()

    print(f'Calibrating in reference air; need {baseline_samples} stable samples per sensor.', flush=True)
    print(f'Calibration will stop when ready (maximum {seconds:g}s).', flush=True)
    timer = threading.Timer(seconds, stop.set)
    timer.start()
    try:
        acquisition(stop, _settings(mock, period), lambda: None,
                    record_snapshot=check, calibration=calibration)
    except KeyboardInterrupt:
        raise RuntimeError('Calibration interrupted; previous calibration unchanged.') from None
    finally:
        timer.cancel()
    if not completed:
        missing = ', '.join(name for name in GAS_KEYS if name not in calibration.references)
        raise RuntimeError(f'Calibration timed out before all sensors stabilized ({missing or "invalid readings"}); previous calibration unchanged.')
    result = save_calibration(path, calibration.references, samples=baseline_samples,
                              period_s=period, mock=mock)
    print(f'Saved calibration {result["calibration_id"]} to {path}', flush=True)
    print(json.dumps(result['references'], indent=2), flush=True)
    return path


def record_air_session(label: str, *, seconds: float = 300, period: float = c.GAS_PERIOD,
                       output: str | Path | None = None, calibration_file=None,
                       raw_only: bool = False, mock: bool = False) -> Recording:
    """Label every snapshot immediately; never establish or update a baseline."""
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]*', label) or label == 'unknown':
        raise ValueError('Label must use lowercase letters, numbers, underscores or hyphens. Unknown is reserved.')
    _validate_run(seconds, period)
    if raw_only and calibration_file is not None:
        raise ValueError('--raw-only cannot be combined with --calibration-file.')
    calibration = None
    payload = None
    if not raw_only:
        reference_path = calibration_path(calibration_file, mock=mock)