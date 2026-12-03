"""Independent temporal state machines; capture-time, not inference-time, evidence."""
from dataclasses import dataclass, field
from uuid import uuid4
import math
import config as c
from event_config import IMPULSE_EVENTS, RULES

@dataclass
class State:
    since: float | None = None
    first_stamp: str | None = None
    low_since: float | None = None
    peaks: dict = field(default_factory=dict)
    event_id: str | None = None

class EventDetector:
    def __init__(self, rules=RULES, hop_s=c.AUDIO_HOP_SECONDS, model='yamnet', window_s=c.AUDIO_WINDOW_SECONDS):
        self.rules = rules
        self.states = {name: State() for name in rules}
        self.impulse_events = tuple(name for name in IMPULSE_EVENTS if name in rules)
        self.hop_s = hop_s
        self.window_s = window_s
        self.model = model
        self.last_t = None
        self.last_seq = None
        self.last_stamp = None

    def _report(self, name, state, phase, t, stamp, reason=None):
        peak_label = max(state.peaks, key=state.peaks.get)
        result = dict(event_id=state.event_id, event=name, phase=phase,
                      status='unverified', source='acoustic', model=self.model,
                      timestamp=stamp, first_evidence_timestamp=state.first_stamp,
                      evidence_span_s=round(max(0., t-state.since), 3),
                      model_score=round(state.peaks[peak_label], 5),
                      model_label=peak_label)
        if name == 'siren':
            specific = {k:v for k,v in state.peaks.items() if k in (
                'Police car (siren)', 'Ambulance (siren)', 'Fire engine, fire truck (siren)', 'Civil defense siren')}
            result['possible_subtype'] = max(specific, key=specific.get) if specific and max(specific.values()) >= self.rules[name].threshold else None
        if reason:
            result['end_reason'] = reason
        return result

    def active(self):
        return [name for name,s in self.states.items() if s.event_id is not None]

    def expire(self, reason="audio_unavailable"):
        """Close active events and discard candidates after loss of evidence."""
        out = []
        for name,s in self.states.items():
            if s.event_id:
                out.append(self._report(name,s,"ended",self.last_t,self.last_stamp,reason))
            self.states[name] = State()
        self.last_t = self.last_seq = self.last_stamp = None
        return out

    def update(self, scores, t, stamp, seq):
        """scores maps exact model label to score; t is monotonic capture end.
        Returns transitions only. A sequence discontinuity invalidates persistence.
        """
        evidence = {}
        for name, rule in self.rules.items():
            evidence[name] = {}
            for label in rule.all_labels:
                score = float(scores.get(label, math.nan))
                if not 0 <= score <= 1:
                    raise ValueError(f'Missing/invalid model score: {label}')
                evidence[name][label] = score
            if rule.joint_labels:
                # Only the weakest member of the pair counts toward the rule.
                # Keep its actual YAMNet label and score in the event report.
                pair = {label: evidence[name].pop(label) for label in rule.joint_labels}
                weakest = min(pair, key=pair.get)
                evidence[name][weakest] = pair[weakest]
        rule_scores = {name: max(values.values()) for name, values in evidence.items()}

        out = []
        if self.last_t is not None:
            elapsed = t - self.last_t
            if seq != self.last_seq + 1 or not 0 < elapsed <= self.hop_s * 1.7:
                if seq > self.last_seq and 0 < elapsed < self.window_s:
                    # The same sound can span both windows even if inference missed a hop.
                    for name, state in self.states.items():
                        if state.event_id is None:
                            self.states[name] = State()
                        else:
                            state.low_since = None
                else:
                    out.extend(self.expire('capture_or_inference_gap'))
        self.last_t, self.last_seq, self.last_stamp = t, seq, stamp

        impulse = next((name for name in self.impulse_events if self.states[name].event_id), None)
        if impulse is None:
            impulse = max((name for name in self.impulse_events
                           if rule_scores[name] >= self.rules[name].threshold),
                          key=rule_scores.__getitem__, default=None)
        impulse_cleared = all(rule_scores[name] < self.rules[name].release_threshold
                              for name in self.impulse_events)

        for name, rule in self.rules.items():
            if name in self.impulse_events and name != impulse:
                self.states[name] = State()
                continue
            s = self.states[name]
            score = rule_scores[name]
            if s.event_id is None:
                if score < rule.threshold:
                    self.states[name] = State()
                    continue
                if s.since is None:
                    s.since, s.first_stamp = t, stamp
                for k,v in evidence[name].items():
                    s.peaks[k] = max(s.peaks.get(k,0.),v)
                if t-s.since+1e-8 >= rule.persistence_s:
                    s.event_id = str(uuid4())
                    out.append(self._report(name,s,'detected',t,stamp))
            else:
                cleared = impulse_cleared if name == impulse else score < rule.release_threshold
                if cleared:
                    if s.low_since is None:
                        s.low_since = t
                    if t-s.low_since+1e-8 >= rule.release_s:
                        out.append(self._report(name,s,'ended',t,stamp,'score_cleared'))
                        self.states[name] = State()
                else:
                    s.low_since = None
                    for k,v in evidence[name].items():
                        s.peaks[k] = max(s.peaks.get(k,0.),v)
        return out
