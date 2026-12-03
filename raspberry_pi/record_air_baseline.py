"""Save a labeled session from BlockScope's air sensors as JSON Lines."""

import argparse
import json
import logging
import math
import threading
from datetime import datetime, timezone
from pathlib import Path
from socket import gethostname
from uuid import uuid4

import config as c
from main import acquisition


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds', type=float, default=300,
                        help='Total run time including baseline collection (default 300)')
    parser.add_argument('--period', type=float, default=c.GAS_PERIOD,
                        help='Seconds between samples (default %(default)s)')
    parser.add_argument('--baseline-samples', type=int, default=c.BASELINE_SAMPLES,
                        help='Valid readings per sensor for its startup baseline (default %(default)s)')
    parser.add_argument('--output', type=Path, help='Path to a new JSONL file')
    parser.add_argument('--mock', action='store_true', help='Use and mark synthetic measurements')
    parser.set_defaults(no_oled=True, cloud=False)
    args = parser.parse_args()
    if not math.isfinite(args.seconds) or args.seconds <= 0:
        parser.error('--seconds must be finite and positive')
    if not math.isfinite(args.period) or args.period <= 0 or args.baseline_samples < 1:
        parser.error('--period and --baseline-samples must be positive, with a finite period')
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')

    session_id = uuid4().hex
    started_at = datetime.now(timezone.utc)
    mode_prefix = 'mock-' if args.mock else ''
    output = (Path.home() / 'blockscope-recordings' /
              f'{mode_prefix}normal-{started_at:%Y%m%dT%H%M%SZ}-{session_id[:8]}.jsonl')
    if args.output is not None:
        output = args.output.expanduser().resolve()
    metadata = dict(label='normal', session_id=session_id, device_id=gethostname(),
                    synthetic=args.mock, period_s=args.period, baseline_samples=args.baseline_samples)

    stop = threading.Event()
    samples = ready_samples = 0
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open('x', encoding='utf-8', buffering=1, newline='\n') as file:
            print(f'Recording {mode_prefix}normal air to {output}', flush=True)

            def record(snapshot):
                nonlocal samples, ready_samples
                ready = all(snapshot[sensor]['status'] == 'ready' for sensor in ('nh3', 'mq135', 'bme688'))
                row = dict(snapshot, **metadata, all_sensors_ready=ready)
                file.write(json.dumps(row, allow_nan=False) + '\n')
                samples += 1
                ready_samples += ready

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

    print(f'Saved {samples} snapshots ({ready_samples} with all gas baselines ready) to {output}')
    if not ready_samples:
        logging.warning('The recording contains no snapshots with all gas baselines ready.')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
