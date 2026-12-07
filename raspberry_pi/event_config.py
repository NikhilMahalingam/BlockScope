"""Initial experimental values. Scores are not calibrated probabilities."""
from dataclasses import dataclass

@dataclass(frozen=True)
class Rule:
    labels: tuple[str, ...]
    threshold: float
    persistence_s: float = 0.0
    release_s: float = 0.96
    release_threshold: float = 0.35
    # Alternative evidence that requires every named class in the same window.
    joint_labels: tuple[str, ...] = ()

    @property
    def all_labels(self):
        return self.labels + self.joint_labels

# YAMNet can assign both labels to the same impulsive sound.
IMPULSE_EVENTS = ('gunshot', 'explosion')

RULES = {
    'gunshot': Rule(('Gunshot, gunfire',), .80),
    'explosion': Rule(('Explosion',), .80),
    'crash': Rule(('Smash, crash',), .50, release_threshold=.20),
    'glass_breaking': Rule(('Shatter',), .45, release_threshold=.20,
                           joint_labels=('Glass', 'Breaking')),
    'fireworks': Rule(('Fireworks', 'Firecracker'), .75),

    # At a 0.48 s hop, 0.4 s needs two consecutive readings and 0.9 s needs three.
    'siren': Rule(('Siren', 'Emergency vehicle', 'Police car (siren)',
                   'Ambulance (siren)', 'Fire engine, fire truck (siren)',
                   'Civil defense siren'), .40, .9, release_threshold=.20),
    'fire_alarm': Rule(('Fire alarm', 'Smoke detector, smoke alarm'), .40, .4, release_threshold=.18),
    'car_alarm': Rule(('Car alarm',), .45, .4, release_threshold=.20),
    'skidding': Rule(('Skidding', 'Tire squeal'), .50, release_threshold=.20),
    'vehicle_horn': Rule(('Vehicle horn, car horn, honking', 'Air horn, truck horn',
                          'Train horn'), .55, release_threshold=.25),

    'yelling': Rule(('Shout', 'Yell', 'Bellow'), .50, .4, release_threshold=.20),
    'screaming': Rule(('Screaming',), .55, release_threshold=.25),
    'crying': Rule(('Crying, sobbing', 'Baby cry, infant cry', 'Wail, moan'),
                   .45, .9, release_threshold=.20),
    'gasping_or_wheezing': Rule(('Gasp', 'Wheeze'), .50, .4, release_threshold=.20),
    'coughing': Rule(('Cough',), .50, .9, release_threshold=.20),

    'fire': Rule(('Fire',), .25, .4, release_threshold=.10),
    # A rumble can briefly fade between peaks.
    'thunder': Rule(('Thunder', 'Thunderstorm'), .50, release_s=3.0, release_threshold=.20),
}

WATCHED_LABELS = frozenset(label for rule in RULES.values() for label in rule.all_labels)

SCENT_RULES = {
    "smoke": {
        "confidence": 0.85,
        "duration_s": 30,
        "release_s": 45,
    },

    "garbage": {
        "confidence": 0.80,
        "duration_s": 60,
        "release_s": 60,
    },

    "ammonia": {
        "confidence": 0.85,
        "duration_s": 30,
        "release_s": 45,
    },
}