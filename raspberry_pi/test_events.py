import unittest
from event_detector import EventDetector
from event_config import WATCHED_LABELS
from audio_driver import model_window
import numpy as np

class EventTests(unittest.TestCase):
    def setUp(self):
        self.d = EventDetector()
        self.seq = 0
        self.t = 0.
    def step(self, overrides=None, skip=0):
        self.seq += 1+skip
        self.t += .48*(1+skip)
        scores = dict.fromkeys(WATCHED_LABELS, .02)
        scores.update(overrides or {})
        return self.d.update(scores, self.t, str(self.t), self.seq)
    def test_transient_dedup_and_rearm(self):
        hi = {'Gunshot, gunfire':.91}
        first = self.step(hi)[0]
        self.assertEqual(first['phase'], 'detected')
        self.assertEqual(self.step(hi), [])
        self.assertEqual(self.step(), [])
        self.assertEqual(self.step(), [])
        end = self.step()[0]
        self.assertEqual(end['event_id'], first['event_id'])
        self.assertEqual(end['phase'], 'ended')
        self.assertNotEqual(self.step(hi)[0]['event_id'], first['event_id'])
    def test_playback_scores_create_one_impulse_episode(self):
        windows = [
            {'Cap gun': .5834, 'Gunshot, gunfire': .4172, 'Explosion': .2886},
            {'Cap gun': .9456, 'Gunshot, gunfire': .9022, 'Explosion': .8022},
            {'Gunshot, gunfire': .7546, 'Explosion': .7027},
            {'Gunshot, gunfire': .4808, 'Explosion': .5372},
            {'Gunshot, gunfire': .05, 'Explosion': .92},
        ]
        transitions = [event for scores in windows for event in self.step(scores)]
        self.assertEqual([(event['event'], event['phase']) for event in transitions],
                         [('gunshot', 'detected')])
        self.assert_ends_after_quiet(transitions[0])
        next_burst = self.step({'Explosion': .9})
        self.assertEqual(next_burst[0]['event'], 'explosion')
        self.assertNotEqual(next_burst[0]['event_id'], transitions[0]['event_id'])
    def assert_ends_after_quiet(self, detected):
        self.assertEqual(self.step(), [])
        self.assertEqual(self.step(), [])
        ended = self.step()
        self.assertEqual([(event['event_id'], event['phase']) for event in ended],
                         [(detected['event_id'], 'ended')])
        self.assertEqual(self.d.active(), [])
    def test_dropped_hop_with_overlapping_audio_keeps_event_id(self):
        first = self.step({'Gunshot, gunfire': .91})[0]
        self.assertEqual(self.step({'Gunshot, gunfire': .92, 'Explosion': .93}, skip=1), [])
        self.assert_ends_after_quiet(first)
    def test_siren_persistence_subtype(self):
        hi = {'Siren':.58,'Police car (siren)':.51}
        for _ in range(2):
            self.assertEqual(self.step(hi), [])
        event = self.step(hi)[0]
        self.assertEqual(event['event'], 'siren')
        self.assertEqual(event['possible_subtype'], 'Police car (siren)')
        self.assertAlmostEqual(event['evidence_span_s'], .96)
        self.assertEqual(self.step(hi), [])
    def test_gap_resets_candidate(self):
        hi = {'Siren':.9}
        for _ in range(2): self.assertEqual(self.step(hi), [])
        self.assertEqual(self.step(hi, skip=1), [])
        self.assertEqual(self.step(hi), [])
        self.assertEqual(self.step(hi)[0]['event'], 'siren')
    def test_low_score_resets_candidate(self):
        for _ in range(2): self.assertEqual(self.step({'Siren':.9}), [])
        self.assertEqual(self.step({'Siren':.39}), [])
        for _ in range(2): self.assertEqual(self.step({'Siren':.9}), [])
        self.assertEqual(self.step({'Siren':.9})[0]['event'], 'siren')
    def test_concurrent(self):
        for _ in range(2): self.step({'Siren':.9})
        events = self.step({'Siren':.9, 'Gunshot, gunfire':.95})
        self.assertEqual({e['event'] for e in events}, {'siren','gunshot'})
    def test_gap_closes_active(self):
        self.step({'Explosion':.9})
        ended = self.step(skip=2)[0]
        self.assertEqual(ended['end_reason'],'capture_or_inference_gap')
    def test_expiration(self):
        e = self.step({'Shatter':.9})[0]
        end = self.d.expire()[0]
        self.assertEqual(end['event_id'],e['event_id'])
        self.assertEqual(self.d.active(),[])
    def test_unknown_subtype(self):
        for _ in range(2): self.step({'Siren':.9})
        e=self.step({'Siren':.9})[0]
        self.assertIsNone(e['possible_subtype'])
    def test_environmental_episodes(self):
        for name, labels, windows in [
            ('fire_alarm', ('Fire alarm', 'Smoke detector, smoke alarm'), 2),
            ('crying', ('Crying, sobbing', 'Baby cry, infant cry', 'Wail, moan'), 3),
            ('gasping_or_wheezing', ('Gasp', 'Wheeze'), 2),
            ('coughing', ('Cough',), 3),
            ('fire', ('Fire',), 2),
            ('vehicle_horn', ('Train horn', 'Air horn, truck horn'), 1),
        ]:
            with self.subTest(name=name):
                transitions = []
                for i in range(6):
                    transitions.extend(self.step({labels[i % len(labels)]: .60}))
                    self.assertEqual(len(transitions), int(i + 1 >= windows))
                self.assertEqual(transitions[0]['event'], name)
                self.assertEqual(transitions[0]['phase'], 'detected')
                self.assert_ends_after_quiet(transitions[0])
    def test_thunder_groups_separated_peaks(self):
        first = self.step({'Thunderstorm': .57})[0]
        self.assertEqual(first['event'], 'thunder')
        for _ in range(5):
            self.assertEqual(self.step(), [])
        self.assertEqual(self.step({'Thunder': .77}), [])
        for _ in range(7):
            self.assertEqual(self.step(), [])
        end = self.step()[0]
        self.assertEqual(end['phase'], 'ended')
        self.assertEqual(end['event_id'], first['event_id'])
        self.assertNotEqual(self.step({'Thunder': .80})[0]['event_id'], first['event_id'])
    def test_glass_needs_same_window_or_shatter(self):
        self.assertEqual(self.step({'Glass': .98}), [])
        self.assertEqual(self.step({'Breaking': .87}), [])
        event = self.step({'Glass': .47, 'Breaking': .56, 'Shatter': .20})[0]
        self.assertEqual(event['event'], 'glass_breaking')
        self.assertEqual(event['model_score'], .47)
        self.assertEqual(self.step({'Shatter': .83}), [])
        self.assert_ends_after_quiet(event)
    def test_background_and_single_cough(self):
        background = {'Speech': .94, 'Alarm clock': .82, 'Alarm': .90, 'Crackle': .87}
        self.assertEqual(self.step({'Cough': .85}), [])
        for _ in range(5):
            self.assertEqual(self.step(background), [])
    def test_resample(self):
        for rate in (16000,44100,48000):
            a = model_window(np.zeros(round(rate*.975),dtype=np.float32),rate)
            self.assertEqual(a.shape,(15600,))
            self.assertEqual(a.dtype,np.float32)
    def test_below_threshold(self):
        self.assertEqual(self.step({'Gunshot, gunfire':.79}),[])

if __name__ == '__main__': unittest.main()
