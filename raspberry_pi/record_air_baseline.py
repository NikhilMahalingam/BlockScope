"""Save a labeled session from BlockScope's air sensors as JSON Lines."""

import argparse
import json
import logging
import math
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from socket import gethostname
from uuid import uuid4

import config as c
from air_calibration import add_calibration_args, validate_calibration_args
from main import acquisition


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
    parser.add_argument('--label', default='normal', help='Scent label, such as normal or coffee')
    parser.add_argument('--exposure-delay', type=float, default=15,
                        help='Seconds after calibration before a non-normal label starts (default %(default)s)')
    parser.add_argument('--output', type=Path, help='Path to a new JSONL file')
    parser.add_argument('--mock', action='store_true', help='Use and mark synthetic measurements')
    parser.set_defaults(no_oled=True, cloud=False, baseline_half_life=None)
    args = parser.parse_args()
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]*', args.label) or args.label == 'unknown':
        parser.error('--label must use lowercase letters, numbers, underscores or hyphens. Unknown is reserved.')
    if args.baseline_half_life is None:
        args.baseline_half_life = c.BASELINE_HALF_LIFE_S if args.label == 'normal' else 0.
    if not math.isfinite(args.exposure_delay) or args.exposure_delay < 0:
        parser.error('--exposure-delay must be finite and nonnegative')
    if not math.isfinite(args.seconds) or args.seconds <= 0:
        parser.error('--seconds must be finite and positive')
    validate_calibration_args(parser, args)
    if not math.isfinite(args.period) or args.period <= 0:
        parser.error('--period must be finite and positive')
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')

    session_id = uuid4().hex
    started_at = datetime.now(timezone.utc)
    mode_prefix = 'mock-' if args.mock else ''
    output = (Path.home() / 'blockscope-recordings' /
              f'{mode_prefix}{args.label}-{started_at:%Y%m%dT%H%M%SZ}-{session_id[:8]}.jsonl')
    if args.output is not None:
        output = args.output.expanduser().resolve()
    metadata = dict(session_id=session_id, device_id=gethostname(),
                    synthetic=args.mock, period_s=args.period, baseline_samples=args.baseline_samples)

    stop = threading.Event()
    samples = ready_samples = 0
    exposure_at = None
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open('x', encoding='utf-8', buffering=1, newline='\n') as file:
            print(f'Recording {mode_prefix}{args.label} session to {output}', flush=True)

            def record(snapshot):
                nonlocal samples, ready_samples, exposure_at
                ready = all(snapshot[sensor]['status'] == 'ready' for sensor in ('nh3', 'mq135', 'bme688'))
                label = args.label
                if args.label != 'normal':
                    now = time.monotonic()
                    if ready and exposure_at is None:
                        exposure_at = now + args.exposure_delay
                        print(f'Baseline ready. Introduce {args.label} now. '
                              f'Labeling starts in {args.exposure_delay:g}s.', flush=True)
                    if exposure_at is None or now < exposure_at:
                        label = None
                row = dict(snapshot, **metadata, label=label, all_sensors_ready=ready)
                file.write(json.dumps(row, allow_nan=False) + '\n')
                samples += 1
                ready_samples += ready and label is not None

            timer = threading.Timer(args.seconds, stop.set)
            timer.start()
            try:
                acquisition(stop, args, lambda: None, record_snapshot=record)
            except KeyboardInterrupt:
                print('Recording stopped.', flush=True)
            finally:
                timer.cancel()
    except FileExistsError:
        parser.exit(1, f'Output already exists: {output}. Choose a new path.\n')
    except (ImportError, OSError, RuntimeError) as exc:
        parser.exit(1, f'Recording failed: {exc}\n')

    print(f'Saved {samples} snapshots ({ready_samples} labeled and ready) to {output}')
    if not ready_samples:
        logging.warning('The recording contains no labeled snapshots with all gas baselines ready.')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
