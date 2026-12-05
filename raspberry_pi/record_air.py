"""BlockScope air recorder: native BME688 profiling by default; --legacy for fixed-temperature mode."""
import argparse
import json
import logging
import math
import re
import threading
import sys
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


def _settings(mock, period, no_oled=False):
    return SimpleNamespace(mock=mock, period=period, no_oled=no_oled, cloud=False)


def calibrate_air(*, seconds=300, period=c.GAS_PERIOD,
                  baseline_samples=c.BASELINE_SAMPLES, calibration_file=None, mock=False,
                  no_oled=False):
    """Legacy API: collect stable fixed-temperature reference readings."""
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
        acquisition(stop, _settings(mock, period, no_oled), lambda: None,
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
                       raw_only: bool = False, mock: bool = False,
                       no_oled: bool = False) -> Recording:
    """Legacy API: record fixed-temperature snapshots without recalibration."""
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]*', label) or label == 'unknown':
        raise ValueError('Label must use lowercase letters, numbers, underscores or hyphens. Unknown is reserved.')
    _validate_run(seconds, period)
    if raw_only and calibration_file is not None:
        raise ValueError('--raw-only cannot be combined with --calibration-file.')
    calibration = None
    payload = None
    if not raw_only:
        reference_path = calibration_path(calibration_file, mock=mock)
        try:
            payload = load_calibration(reference_path, mock=mock)
        except FileNotFoundError as exc:
            raise ValueError(f'No saved calibration at {reference_path}. Run calibrate first or use --raw-only.') from exc
        calibration = AirCalibration.from_saved(payload, period)

    session_id = uuid4().hex
    started_at = datetime.now(timezone.utc)
    mode_prefix = 'mock-' if mock else ''
    if output is None:
        path = (Path.home() / 'blockscope-recordings' /
                f'{mode_prefix}{label}-{started_at:%Y%m%dT%H%M%SZ}-{session_id[:8]}.jsonl')
    else:
        path = Path(output).expanduser().resolve()
    metadata = dict(session_id=session_id, device_id=gethostname(), synthetic=mock,
                    period_s=period, baseline_samples=payload['baseline_samples'] if payload else None,
                    calibration_id=payload['calibration_id'] if payload else None,
                    calibration_mode='fixed' if payload else 'raw')
    stop = threading.Event()
    samples = ready_samples = 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8', buffering=1, newline='\n') as file:
        print(f'Recording {mode_prefix}{label} session to {path}', flush=True)
        print('Labeling immediately; calibration will not change.', flush=True)

        def record(snapshot):
            nonlocal samples, ready_samples
            ready = all(snapshot[sensor]['status'] == 'ready' for sensor in GAS_KEYS)
            row = dict(snapshot, **metadata, label=label, all_sensors_ready=ready)
            file.write(json.dumps(row, allow_nan=False) + '\n')
            samples += 1
            ready_samples += int(ready)

        timer = threading.Timer(seconds, stop.set)
        timer.start()
        try:
            acquisition(stop, _settings(mock, period, no_oled), lambda: None,
                        record_snapshot=record, calibration=calibration, raw_only=raw_only)
        except KeyboardInterrupt:
            print('Recording stopped.', flush=True)
        finally:
            timer.cancel()
    return Recording(path=path, snapshot_count=samples, labeled_ready_count=ready_samples)


def _common(parser):
    parser.add_argument('--seconds', type=float, default=300,
                        help='Maximum run time in seconds (default %(default)s)')
    parser.add_argument('--period', type=float, default=c.GAS_PERIOD,
                        help='Seconds between samples (default %(default)s)')
    parser.add_argument('--calibration-file', type=Path, help='Path to reference JSON (default: ~/.config/blockscope/air_calibration.json)')
    parser.add_argument('--mock', action='store_true', help='Use synthetic readings and a separate default reference file')
    parser.add_argument('--no-oled', action='store_true',
                        help='Disable live OLED readings (enabled by default on hardware)')


def legacy_main():
    parser = argparse.ArgumentParser(description="Legacy fixed-temperature air recording (separate calibration and dataset).")
    modes = parser.add_subparsers(dest='mode', required=True)
    calibrate = modes.add_parser('calibrate', help='Measure reference air and replace saved calibration')
    _common(calibrate)
    calibrate.add_argument('--baseline-samples', type=int, default=c.BASELINE_SAMPLES,
                           help='Stable valid readings per sensor (default %(default)s)')
    sample = modes.add_parser('sample', help='Record an immediately labeled session without recalibration')
    _common(sample)
    sample.add_argument('--label', required=True, help='Scent label, such as normal or garbage')
    sample.add_argument('--output', type=Path, help='Path to a new JSONL file')
    sample.add_argument('--raw-only', action='store_true', help='Record raw data without loading any calibration')
    args = vars(parser.parse_args())
    mode = args.pop('mode')
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    try:
        if mode == 'calibrate':
            calibrate_air(**args)
            return 0
        result = record_air_session(**args)
    except ValueError as exc:
        parser.error(str(exc))
    except FileExistsError as exc:
        parser.exit(1, f'Output already exists: {exc.filename}. Choose a new path.\n')
    except (ImportError, OSError, RuntimeError) as exc:
        parser.exit(1, f'{mode.capitalize()} failed: {exc}\n')
    print(f'Saved {result.snapshot_count} snapshots '
          f'({result.labeled_ready_count} labeled and ready) to {result.path}')
    if not result.labeled_ready_count:
        logging.warning('The recording contains no labeled snapshots with all gas sensors ready.')
        return 1
    return 0


def main(argv=None):
    """Single CLI entry point. Reuse the tested profile recorder, not both sensors' drivers."""
    args = list(sys.argv[1:] if argv is None else argv)
    legacy = '--legacy' in args
    if legacy:
        args.remove('--legacy')
    # Allow both `sample --label ...` and the original `--label ...` shorthand.
    if (args and args[0] not in ('sample', 'calibrate') and
            any(arg == '--label' or arg.startswith('--label=') for arg in args)):
        args.insert(0, 'sample')
    if not args:
        args = ['--help']
    previous_argv = sys.argv
    sys.argv = [str(Path(__file__).resolve()), *args]
    try:
        if legacy:
            return legacy_main()
        if any(arg.split('=', 1)[0] in ('--period', '--baseline-samples') for arg in args):
            print('Profile mode uses complete heater cycles; use --scans for calibration. '
                  'Use --legacy if you need --period or --baseline-samples.', file=sys.stderr)
            return 2
        profile_dir = Path(__file__).resolve().parent / 'blockscope_bme688_upgrade'
        if not (profile_dir / 'record_profile.py').is_file():
            print(f'Missing {profile_dir / "record_profile.py"}. Install the BME688 upgrade, '
                  'or run with --legacy for fixed-temperature recording.', file=sys.stderr)
            return 1
        # Python resolves both the upgrade modules and the parent config/drivers
        # automatically, even when PYTHONPATH is not set.
        sys.path.insert(0, str(profile_dir))
        try:
            import record_profile
            if not hasattr(record_profile, 'WarmupGate'):
                print('Update blockscope_bme688_upgrade/record_profile.py to the warmup version.',
                      file=sys.stderr)
                return 1
            if '-h' in args or '--help' in args:
                print('Default: BME688 full heater profile. Add --legacy for the old fixed-temperature mode.\n'
                      'Sampling shorthand: record_air.py --label normal --seconds 300.\n', flush=True)
            return record_profile.main()
        except (ImportError, OSError) as exc:
            print(f'Cannot load the BME688 upgrade: {exc}', file=sys.stderr)
            return 1
        finally:
            sys.path.remove(str(profile_dir))
    finally:
        sys.argv = previous_argv


if __name__ == '__main__':
    raise SystemExit(main())
