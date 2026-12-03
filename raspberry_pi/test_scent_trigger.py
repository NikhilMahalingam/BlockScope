import unittest
from unittest.mock import Mock, patch

from air_calibration import AirCalibration
import handlers
from scent_model import ScentTrigger


class ScentTriggerTests(unittest.TestCase):
    def setUp(self):
        self.model = Mock(period_s=1, **{'predict.return_value': {'label': 'smoke'}})
        self.trigger = ScentTrigger(self.model)
        self.calibration = AirCalibration(samples=1, half_life_s=300, period_s=1)
        self.time = 0
        self.step()

    def step(self, gas=400000., *, gap=1):
        readings = {
            'nh3': {'rs_over_rl': 100.},
            'mq135': {'rs_over_rl': 40.},
            'bme688': {'gas_resistance_ohm': gas, 'temperature_c': 20.,
                       'humidity_pct': 40., 'pressure_hpa': 1000.},
        }
        self.time += gap
        self.calibration.update(readings, self.time)
        return self.trigger.update(readings, self.time)

    def test_classifies_once_per_excursion_and_rearms(self):
        for _ in range(4):
            self.assertIsNone(self.step(280000))
        self.model.predict.assert_not_called()
        event = self.step(280000)
        self.assertEqual(event['trigger_sensor'], 'bme688')
        self.assertEqual(event['label'], 'smoke')
        for _ in range(10):
            self.assertIsNone(self.step(280000))
        self.model.predict.assert_called_once()
        for _ in range(3):
            self.assertIsNone(self.step())
        for _ in range(4):
            self.assertIsNone(self.step(520000))
        second = self.step(520000)
        self.assertNotEqual(second['event_id'], event['event_id'])
        self.assertEqual(self.model.predict.call_count, 2)

    def test_ignores_a_single_spike_and_slow_drift(self):
        self.assertIsNone(self.step(280000))
        for _ in range(3):
            self.assertIsNone(self.step())
        for gas in range(400000, 298000, -2000):
            self.assertIsNone(self.step(gas))
        self.model.predict.assert_not_called()

    def test_measurement_gap_discards_partial_feature_window(self):
        for _ in range(4):
            self.assertIsNone(self.step(280000))
        self.assertIsNone(self.step(gap=5, gas=280000))
        for _ in range(3):
            self.assertIsNone(self.step(280000))
        self.model.predict.assert_not_called()
        self.assertEqual(self.step(280000)['label'], 'smoke')


class AlertTests(unittest.TestCase):
    def test_acoustic_alert_is_emitted_only_on_detection(self):
        event = dict(event='siren', event_id='one', timestamp='time')
        with patch.object(handlers, 'emit') as emit:
            handlers.report_event(dict(event, phase='detected'), synthetic=True)
            handlers.report_event(dict(event, phase='ended'), synthetic=True)
        reports = [call.args[0] for call in emit.call_args_list]
        self.assertEqual([row['type'] for row in reports], ['acoustic_event', 'alert', 'acoustic_event'])
        self.assertEqual(reports[1]['event_id'], event['event_id'])
        self.assertTrue(reports[1]['synthetic'])
