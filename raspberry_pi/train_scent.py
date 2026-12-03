"""Train a local scent model from sessions saved by record_air_baseline.py."""
import argparse
from collections import defaultdict
from datetime import datetime
import json
import math
from pathlib import Path
from statistics import fmean

from air_calibration import AirCalibration
import config as c
from scent_model import ScentModel, ScentWindow, distance, number


MIN_SCALES = (.01, .01, .01, .25, 1., .5)


def load_session(path):
    label = session_id = period = replay = window = None
    vectors = []
    with path.open(encoding='utf-8-sig') as source:
        for line in source:
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get('type') != 'environmental_snapshot' or row.get('synthetic'):
                continue
            if session_id is None:
                session_id = row['session_id']
                period = row.get('period_s', c.GAS_PERIOD)
                if not session_id or not number(period) or period <= 0:
                    raise ValueError('missing session ID or invalid sampling period')
                window = ScentWindow(period)
                if 'air_calibration' not in row:
                    replay = AirCalibration(row.get('baseline_samples', c.BASELINE_SAMPLES),
                                            c.BASELINE_HALF_LIFE_S, period)
            if row['session_id'] != session_id or row.get('period_s', c.GAS_PERIOD) != period:
                raise ValueError('each file must contain one session at one sampling period')
            now = datetime.fromisoformat(row['timestamp']).timestamp()
            if replay is not None:
                replay.update(row, now)
            row_label = row.get('label')
            if row_label is None:
                window = ScentWindow(period)
                continue
            if not isinstance(row_label, str) or not row_label.strip() or row_label == 'unknown':
                raise ValueError('invalid label or reserved label unknown')
            if label is not None and label != row_label:
                raise ValueError('each session must contain one scent label')
            label = row_label
            features = window.update(row, now)
            if features is not None:
                vectors.append(features)
    return session_id, period, label, vectors


def fit(groups, period):
    # Each session contributes equally to its scent's centroid.
    centers = {}
    for label, sessions in groups.items():
        session_means = [tuple(map(fmean, zip(*session))) for session in sessions]
        centers[label] = tuple(map(fmean, zip(*session_means)))
    scales = []
    for column, floor in enumerate(MIN_SCALES):
        variances = []
        for label, sessions in groups.items():
            mean = centers[label][column]
            variances.append(fmean(fmean((row[column] - mean) ** 2 for row in session)
                                   for session in sessions))
        scales.append(max(floor, math.sqrt(fmean(variances))))
    profiles = {}
    for label, sessions in groups.items():
        center = centers[label]
        distances = sorted(distance(row, center, scales) for session in sessions for row in session)
        percentile = distances[math.ceil(.95 * len(distances)) - 1]
        profiles[label] = dict(center=center, radius=max(1., 1.25 * percentile))
    return ScentModel(period, tuple(scales), profiles)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('data', type=Path, help='Directory of labeled JSONL sessions')
    parser.add_argument('--output', type=Path, required=True, help='Path to a new model JSON file')
    args = parser.parse_args()
    groups = defaultdict(list)
    seen = set()
    period = None
    for path in sorted(args.data.expanduser().rglob('*.jsonl')):
        try:
            session_id, session_period, label, vectors = load_session(path)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            parser.exit(1, f'{path}: {exc}\n')
        if not vectors:
            continue
        if session_id in seen:
            parser.exit(1, f'{path}: duplicate session ID {session_id}\n')
        seen.add(session_id)
        if period is not None and period != session_period:
            parser.exit(1, f'{path}: all recordings must use the same --period\n')
        period = session_period
        groups[label].append(vectors)

    for label, sessions in groups.items():
        print(f'{label}: {len(sessions)} sessions, {sum(map(len, sessions))} complete windows', flush=True)
    if 'normal' not in groups or len(groups) < 2:
        parser.exit(1, 'Training needs ready data labeled normal and at least one other scent.\n')
    if all(len(sessions) >= 2 for sessions in groups.values()):
        validation = fit({label: sessions[:-1] for label, sessions in groups.items()}, period)
        for label, sessions in groups.items():
            predicted = [validation.predict(row)['label'] for row in sessions[-1]]
            print(f'Held-out {label}: {predicted.count(label)}/{len(predicted)} correct, '
                  f'{predicted.count("unknown")} unknown')
    else:
        print('Holdout needs at least two independent sessions per label.')

    output = args.output.expanduser()
    try:
        model_json = fit(groups, period).to_json()
        with output.open('x', encoding='utf-8') as target:
            target.write(model_json + '\n')
    except OSError as exc:
        parser.exit(1, f'Could not save model: {exc}\n')
    print(f'Saved scent model to {output.resolve()}')


if __name__ == '__main__':
    main()
