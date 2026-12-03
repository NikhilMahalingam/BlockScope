"""Check the YAMNet adapter without downloading a model or importing TensorFlow."""
import csv
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from event_config import RULES
from yamnet_model import CLASS_COUNT, Yamnet


class YamnetTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        class_map = Path(directory.name) / 'class_map.csv'
        required_labels = sorted({label for rule in RULES.values() for label in rule.labels})
        self.labels = required_labels + [f'Label {i}' for i in range(len(required_labels), CLASS_COUNT)]
        with class_map.open('w', newline='', encoding='utf-8') as file:
            writer = csv.writer(file)
            writer.writerow(['index', 'display_name'])
            writer.writerows(reversed(list(enumerate(self.labels))))

        self.model = Mock()
        self.model.class_map_path.return_value.numpy.return_value = str(class_map).encode('utf-8')
        fake_hub = SimpleNamespace(load=Mock(return_value=self.model))
        with patch.dict(sys.modules, tensorflow_hub=fake_hub):
            self.classifier = Yamnet()

    def test_returns_every_class_in_model_order(self):
        frame_scores = np.linspace(0, 1, CLASS_COUNT, dtype=np.float32)
        self.model.return_value = (np.stack([frame_scores, frame_scores / 2]), None, None)

        result = self.classifier(np.zeros(23280))

        self.assertEqual(list(result), self.labels)
        np.testing.assert_allclose(list(result.values()), frame_scores * .75)
        self.assertEqual(self.model.call_args.args[0].dtype, np.float32)

    def test_rejects_invalid_waveforms_before_inference(self):
        for waveform in ([], [[0, 0]], [float('nan')], [1.5]):
            with self.subTest(waveform=waveform), self.assertRaises(ValueError):
                self.classifier(waveform)
        self.model.assert_not_called()

    def test_rejects_model_output_with_wrong_class_count(self):
        self.model.return_value = (np.zeros((1, CLASS_COUNT - 1)), None, None)

        with self.assertRaisesRegex(ValueError, 'Unexpected YAMNet output shape'):
            self.classifier(np.zeros(15600))
