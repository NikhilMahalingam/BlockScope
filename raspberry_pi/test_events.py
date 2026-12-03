import unittest
from event_detector import EventDetector
from event_config import RULES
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
        scores = dict.fromkeys((x for r in RULES.values() for x in r.labels), .02)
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
        hi = {'Siren':.9,'Police car (siren)':.8}
        for _ in range(5):
            self.assertEqual(self.step(hi), [])
        event = self.step(hi)[0]
        self.assertEqual(event['event'], 'siren')
        self.assertEqual(event['possible_subtype'], 'Police car (siren)')
        self.assertAlmostEqual(event['evidence_span_s'], 2.4)
        self.assertEqual(self.step(hi), [])
    def test_gap_resets_candidate(self):
        hi = {'Siren':.9}
        for _ in range(5): self.step(hi)
        self.assertEqual(self.step(hi, skip=1), [])
        for _ in range(4): self.assertEqual(self.step(hi), [])
        self.assertEqual(self.step(hi)[0]['event'], 'siren')
    def test_low_score_resets_candidate(self):
        for _ in range(4): self.step({'Siren':.9})
        self.step({'Siren':.64})
        for _ in range(5): self.assertEqual(self.step({'Siren':.9}), [])
    def test_concurrent(self):
        for _ in range(5): self.step({'Siren':.9})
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
        for _ in range(5): self.step({'Siren':.9})
        e=self.step({'Siren':.9})[0]
        self.assertIsNone(e['possible_subtype'])
    def test_resample(self):
        for rate in (16000,44100,48000):
            a = model_window(np.zeros(round(rate*.975),dtype=np.float32),rate)
            self.assertEqual(a.shape,(15600,))
            self.assertEqual(a.dtype,np.float32)
    def test_below_threshold(self):
        self.assertEqual(self.step({'Gunshot, gunfire':.79}),[])

if __name__ == '__main__': unittest.main()
