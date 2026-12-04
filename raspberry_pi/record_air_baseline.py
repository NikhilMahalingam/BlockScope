"""Save a labeled session from BlockScope's air sensors as JSON Lines."""

import argparse
import json
import logging
import math
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from socket import gethostname
from types import SimpleNamespace
from uuid import uuid4

import config as c
from air_calibration import GAS_KEYS, add_calibration_args
from main import acquisition


@dataclass(frozen=True)
class Recording:
    path: Path
    snapshot_count: int
    labeled_ready_count: int


def record_air_session(label: str, *, seconds: float = 300, period: float = c.GAS_PERIOD,
                       baseline_samples: int = c.BASELINE_SAMPLES,
                       baseline_half_life: float | None = None, exposure_delay: float = 15,
                       output: str | Path | None = None, mock: bool = False) -> Recording:
    """Sample immediately and save one training session in the recorder's JSONL format.

    For scent labels, start in background air and introduce the sample at the
    calibration prompt. The warmup and exposure delay are part of seconds.
    """
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]*', label) or label == 'unknown':
        raise ValueError('Label must use lowercase letters, numbers, underscores or hyphens. Unknown is reserved.')
    if not math.isfinite(exposure_delay) or exposure_delay < 0:
        raise ValueError('Exposure delay must be finite and nonnegative.')
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError('Duration must be finite and positive.')
    if not math.isfinite(period) or period <= 0:
        raise ValueError('Sampling period must be finite and positive.')
    if not isinstance(baseline_samples, int) or baseline_samples < 1:
        raise ValueError('Baseline samples must be a positive integer.')
    if baseline_half_life is None:
        baseline_half_life = c.BASELINE_HALF_LIFE_S if label == 'normal' else 0.
    if not math.isfinite(baseline_half_life) or baseline_half_life < 0:
        raise ValueError('Baseline half-life must be finite and nonnegative.')

    session_id = uuid4().hex
    started_at = datetime.now(timezone.utc)
    mode_prefix = 'mock-' if mock else ''
    if output is None:
        path = (Path.home() / 'blockscope-recordings' /
                f'{mode_prefix}{label}-{started_at:%Y%m%dT%H%M%SZ}-{session_id[:8]}.jsonl')
    else:
        path = Path(output).expanduser().resolve()
    metadata = dict(session_id=session_id, device_id=gethostname(),
                    synthetic=mock, period_s=period, baseline_samples=baseline_samples)
    settings = SimpleNamespace(mock=mock, period=period, baseline_samples=baseline_samples,
                               baseline_half_life=baseline_half_life, no_oled=True, cloud=False)

    stop = threading.Event()
    samples = ready_samples = 0
    exposure_at = None
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8', buffering=1, newline='\n') as file:
        print(f'Recording {mode_prefix}{label} session to {path}', flush=True)

        def record(snapshot):
            nonlocal samples, ready_samples, exposure_at
            ready = all(snapshot[sensor]['status'] == 'ready' for sensor in GAS_KEYS)
            row_label = label
            if label != 'normal':
                now = time.monotonic()
                if exposure_at is None:
                    row_label = None
                    if ready:
                        exposure_at = now + exposure_delay
                        print(f'Baseline ready. Introduce {label} now. '
                              f'Exposure delay is {exposure_delay:g}s.', flush=True)
                elif now < exposure_at:
                    row_label = None
                elif ready and ready_samples == 0:
                    print(f'Labeling readings as {label}.', flush=True)
            row = dict(snapshot, **metadata, label=row_label, all_sensors_ready=ready)
            file.write(json.dumps(row, allow_nan=False) + '\n')
            samples += 1
            ready_samples += ready and row_label is not None

        timer = threading.Timer(seconds, stop.set)
        timer.start()
        try:
            acquisition(stop, settings, lambda: None, record_snapshot=record)
        except KeyboardInterrupt:
            print('Recording stopped.', flush=True)
        finally:
            timer.cancel()
    return Recording(path=path, snapshot_count=samples, labeled_ready_count=ready_samples)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=f'By default, normal sessions track the baseline with a {c.BASELINE_HALF_LIFE_S:g}s '
               'half-life and other labels use a fixed reference.',
    )
    parser.add_argument('--seconds', type=float, default=300,
                        help='Total run time including baseline collection (default 300)')
    parser.add_argument('--period', type=float, default=c.GAS_PERIOD,
                        help='Seconds between samples (default %(default)s)')
    add_calibration_args(parser)
    parser.add_argument('--label', default='normal', help='Scent label, such as normal or garbage')
    parser.add_argument('--exposure-delay', type=float, default=15,
                        help='Seconds after calibration before a scent label starts (default %(default)s)')
    parser.add_argument('--output', type=Path, help='Path to a new JSONL file')
    parser.add_argument('--mock', action='store_true', help='Use and mark synthetic measurements')
    parser.set_defaults(baseline_half_life=None)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    try:
        result = record_air_session(**vars(args))
    except ValueError as exc:
        parser.error(str(exc))
    except FileExistsError as exc:
        parser.exit(1, f'Output already exists: {exc.filename}. Choose a new path.\n')
    except (ImportError, OSError, RuntimeError) as exc:
        parser.exit(1, f'Recording failed: {exc}\n')

    print(f'Saved {result.snapshot_count} snapshots '
          f'({result.labeled_ready_count} labeled and ready) to {result.path}')
    if not result.labeled_ready_count:
        logging.warning('The recording contains no labeled snapshots with all gas baselines ready.')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
