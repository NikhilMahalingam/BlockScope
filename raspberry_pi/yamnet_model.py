"""Run pretrained YAMNet locally on normalized 16 kHz mono audio."""
import csv

import numpy as np

from event_config import WATCHED_LABELS

YAMNET_HANDLE = 'https://www.kaggle.com/models/google/yamnet/TensorFlow2/yamnet/1'
CLASS_COUNT = 521


class Yamnet:
    def __init__(self, model_handle=YAMNET_HANDLE):
        try:
            import tensorflow_hub as hub
        except ImportError as exc:
            raise RuntimeError(
                f'YAMNet requires TensorFlow and TensorFlow Hub: {exc}. '
                'Run python -m pip install tensorflow tensorflow-hub "setuptools<82".'
            ) from exc

        try:
            self.model = hub.load(model_handle)
        except Exception as exc:
            raise RuntimeError(f'Could not load YAMNet from {model_handle}: {exc}') from exc

        class_map = self.model.class_map_path().numpy().decode('utf-8')
        with open(class_map, newline='', encoding='utf-8') as file:
            rows = sorted(csv.DictReader(file), key=lambda row: int(row['index']))
        self.labels = [row['display_name'] for row in rows]
        if ([int(row['index']) for row in rows] != list(range(CLASS_COUNT))
                or len(set(self.labels)) != CLASS_COUNT):
            raise ValueError('Unexpected YAMNet class map')
        missing = WATCHED_LABELS.difference(self.labels)
        if missing:
            raise ValueError(f'Missing YAMNet labels: {", ".join(sorted(missing))}')

    def __call__(self, waveform):
        waveform = np.asarray(waveform, dtype=np.float32)
        if waveform.ndim != 1 or not waveform.size:
            raise ValueError('YAMNet needs a nonempty mono waveform')
        if not np.isfinite(waveform).all() or np.any(np.abs(waveform) > 1):
            raise ValueError('YAMNet samples must be finite and normalized to [-1, 1]')

        scores, _, _ = self.model(waveform)
        scores = np.asarray(scores)
        if scores.ndim != 2 or not scores.shape[0] or scores.shape[1] != CLASS_COUNT:
            raise ValueError(f'Unexpected YAMNet output shape {scores.shape}')
        return dict(zip(self.labels, map(float, scores.mean(axis=0))))


class MockYamnet:
    """Synthetic scores only; no actual sound recognition. Repeatable demo."""
    def __init__(self):
        self.n = 0
        self.labels = sorted(WATCHED_LABELS)
    def __call__(self, waveform):
        i = self.n % 30
        self.n += 1
        scores = dict.fromkeys(self.labels, .02)
        if i in (2,3):
            scores['Gunshot, gunfire'] = .92
        if 4 <= i <= 6:
            scores['Smoke detector, smoke alarm'] = .62
        if 7 <= i <= 14:
            scores['Siren'] = .89
            scores['Police car (siren)'] = .75
        if 10 <= i <= 13:
            scores['Yell'] = .84
        if 15 <= i <= 18:
            scores['Baby cry, infant cry'] = .72
        if i == 19:
            scores['Smash, crash'] = .83
        if 20 <= i <= 22:
            scores['Thunderstorm'] = .68
        if 24 <= i <= 27:
            scores['Fire'] = .42
        return scores
