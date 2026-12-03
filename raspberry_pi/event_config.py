"""Initial experimental values. Scores are not calibrated probabilities."""
from dataclasses import dataclass

@dataclass(frozen=True)
class Rule:
    labels: tuple[str, ...]
    threshold: float
    persistence_s: float = 0.0
    release_s: float = 0.96
    release_threshold: float = 0.35

# YAMNet can assign both labels to the same impulsive sound.
IMPULSE_EVENTS = ('gunshot', 'explosion')

RULES = {
    'gunshot': Rule(('Gunshot, gunfire',), .80),
    'explosion': Rule(('Explosion',), .80),
    'crash': Rule(('Smash, crash',), .75),
    'glass_breaking': Rule(('Shatter',), .75),
    'fireworks': Rule(('Fireworks', 'Firecracker'), .75),
    'siren': Rule(('Siren', 'Emergency vehicle', 'Police car (siren)', 'Ambulance (siren)', 'Fire engine, fire truck (siren)', 'Civil defense siren'), .65, 2.0),
    'fire_alarm': Rule(('Fire alarm', 'Smoke detector, smoke alarm'), .65, 2.0),
    'yelling': Rule(('Shout', 'Yell', 'Bellow'), .70, 1.0),
    'screaming': Rule(('Screaming',), .75, .5),
    'car_alarm': Rule(('Car alarm',), .65, 2.0),
    'skidding': Rule(('Skidding', 'Tire squeal'), .70, .5),
    'vehicle_horn': Rule(('Vehicle horn, car horn, honking',), .75),
}
