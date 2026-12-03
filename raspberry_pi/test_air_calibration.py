import json
import unittest

from air_calibration import AirCalibration, GAS_KEYS
from main import bme_reading, gas_reading


def sample(nh3=100., mq=40., gas=400000., temp=20., humidity=45., pressure=1010.):
    return dict(nh3=dict(rs_over_rl=nh3), mq135=dict(rs_over_rl=mq),
                bme688=dict(gas_resistance_ohm=gas, temperature_c=temp,
                            humidity_pct=humidity, pressure_hpa=pressure))


class AirCalibrationTests(unittest.TestCase):
    def test_startup_waits_for_warmup_then_uses_local_medians(self):
        cal = AirCalibration(4, 300, 1)
        for i, gas in enumerate([100000, 200000, 300000, 400000, 401000, 402000, 403000]):
            row = sample(gas=gas, temp=-5 + i / 10)
            info = cal.update(row, i)
            if i < 6:
                self.assertEqual(info['state'], 'collecting_baseline')
                self.assertIsNone(row['bme688']['gas_response'])
            if i == 3:
                self.assertEqual(info['sensors'], ['bme688'])
                self.assertEqual(row['nh3']['status'], 'ready')
        self.assertEqual(info['state'], 'tracking')
        self.assertEqual(row['bme688']['baseline_gas_resistance_ohm'], 401500)
        self.assertAlmostEqual(row['bme688']['baseline_temperature_c'], -4.55)

    def test_half_life_is_independent_of_sample_rate(self):
        for period in (1, 5):
            cal = AirCalibration(1, 10, period)
            cal.update(sample(), 0)
            for i in range(period, 11, period):
                row = sample(110, 36, 440000, 22, 49, 1008)
                self.assertEqual(cal.update(row, i)['state'], 'tracking')
            for name, initial in zip(GAS_KEYS, (100, 40, 400000)):
                key = GAS_KEYS[name]
                value = row[name][key]
                expected = (initial + value) / 2
                self.assertAlmostEqual(row[name]['baseline_' + key], expected)
                self.assertAlmostEqual(row[name]['gas_response'], expected / value)
            bme = row['bme688']
            self.assertEqual(bme['temperature_c'], 22)
            self.assertAlmostEqual(bme['delta_temperature_c'], 1)
            self.assertAlmostEqual(bme['delta_humidity_pct'], 2)
            self.assertAlmostEqual(bme['delta_pressure_hpa'], -1)

    def test_excursion_freezes_all_references_and_recovers(self):
        for name, key in GAS_KEYS.items():
            with self.subTest(name=name):
                cal = AirCalibration(1, 1, 1)
                cal.update(sample(), 0)
                for i in range(1, 11):
                    row = sample(temp=23, mq=42)
                    row[name][key] *= .5
                    info = cal.update(row, i)
                    self.assertEqual(info['state'], 'held')
                    self.assertEqual(info['sensors'], [name])
                    self.assertEqual(row['mq135']['baseline_rs_over_rl'], 40)
                    self.assertEqual(row['bme688']['baseline_temperature_c'], 20)
                    self.assertGreater(row[name]['resistance_decrease_pct'], 40)
                self.assertEqual(cal.update(sample(), 11)['state'], 'tracking')
                row = sample(temp=22)
                cal.update(row, 12)
                self.assertEqual(row['bme688']['baseline_temperature_c'], 21)

    def test_invalid_and_missing_samples_do_not_corrupt_references(self):
        cal = AirCalibration(1, 1, 1)
        cal.update(sample(), 0)
        row = sample(mq=42, humidity=101)
        row['nh3'] = {'status': 'read_error', 'error': 'ADC unavailable'}
        info = cal.update(row, 1)
        self.assertEqual(info['state'], 'invalid_reading')
        self.assertEqual(row['nh3']['status'], 'read_error')
        self.assertEqual(row['mq135']['baseline_rs_over_rl'], 40)
        self.assertIsNone(row['bme688']['delta_humidity_pct'])
        row = sample(mq=42)
        cal.update(row, 100)
        self.assertEqual(row['mq135']['baseline_rs_over_rl'], 40)
        row['nh3'] = gas_reading(0, float('nan'), 3.3, 1, 4700)
        row['bme688'] = bme_reading(sample(temp=float('inf'))['bme688'])
        self.assertEqual(cal.update(row, 101)['sensors'], ['nh3', 'bme688'])
        json.dumps(row, allow_nan=False)

    def test_fixed_mode_and_fresh_location(self):
        cal = AirCalibration(1, 0, 1)
        cal.update(sample(), 0)
        row = sample(nh3=90, temp=28)
        self.assertEqual(cal.update(row, 999)['state'], 'fixed')
        self.assertAlmostEqual(row['nh3']['resistance_decrease_pct'], 10)
        self.assertEqual(row['bme688']['delta_temperature_c'], 8)
        AirCalibration(1, 300, 1).update(row, 0)
        self.assertEqual(row['nh3']['gas_response'], 1)
        self.assertEqual(row['bme688']['delta_temperature_c'], 0)
