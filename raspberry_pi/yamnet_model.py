"""Local TF Hub YAMNet; all 521 scores, never just top-k."""
import csv
import numpy as np
from event_config import RULES

class Yamnet:
    def __init__(self):
        import tensorflow_hub as hub
        self.model = hub.load('https://tfhub.dev/google/yamnet/1')
        path = self.model.class_map_path().numpy().decode('utf-8')
        with open(path, newline='', encoding='utf-8') as f:
            rows = sorted(csv.DictReader(f), key=lambda r: int(r['index']))
        self.labels = [row['display_name'] for row in rows]
        if len(self.labels) != 521 or [int(r['index']) for r in rows] != list(range(521)):
            raise ValueError('Unexpected YAMNet class map')
        missing = {label for rule in RULES.values() for label in rule.labels} - set(self.labels)
        if missing:
            raise ValueError(f'Missing target labels: {missing}')

    def __call__(self, waveform):
        if waveform.shape != (15600,):
            raise ValueError(f'Expected 15600 samples, got {waveform.shape}')
        scores, _, _ = self.model(waveform)
        scores = np.asarray(scores)
        if scores.shape != (1, 521):
            raise ValueError(f'Unexpected YAMNet output shape {scores.shape}')
        return dict(zip(self.labels, map(float, scores[0])))

class MockYamnet:
    """Synthetic scores only; no actual sound recognition. Repeatable demo."""
    def __init__(self):
        self.n = 0
        self.labels = sorted({x for r in RULES.values() for x in r.labels})
    def __call__(self, waveform):
        i = self.n % 30
        self.n += 1
        scores = dict.fromkeys(self.labels, .02)
        if i in (2,3):
            scores['Gunshot, gunfire'] = .92
        if 7 <= i <= 14:
            scores['Siren'] = .89
            scores['Police car (siren)'] = .75
        if 10 <= i <= 13:
            scores['Yell'] = .84
        if i == 19:
            scores['Smash, crash'] = .83
        return scores
