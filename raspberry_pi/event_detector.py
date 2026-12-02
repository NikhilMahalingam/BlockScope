"""Independent temporal state machines; capture-time, not inference-time, evidence."""
from dataclasses import dataclass, field
from uuid import uuid4
import math
from event_config import RULES

@dataclass
class State:
    since: float | None = None
    first_stamp: str | None = None
    low_since: float | None = None
    peaks: dict = field(default_factory=dict)
    event_id: str | None = None

class EventDetector:
    def __init__(self, rules=RULES, hop_s=.48, model='yamnet'):
        self.rules = rules
        self.states = {name: State() for name in rules}
        self.hop_s = hop_s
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
        for rule in self.rules.values():
            for label in rule.labels:
                if label not in scores or not math.isfinite(float(scores[label])) or not 0 <= float(scores[label]) <= 1:
                    raise ValueError(f'Missing/invalid model score: {label}')
        out = []
        gap = self.last_t is not None and (seq != self.last_seq+1 or t <= self.last_t or t-self.last_t > self.hop_s*1.7)
        if gap:
            out.extend(self.expire('capture_or_inference_gap'))
        self.last_t, self.last_seq, self.last_stamp = t, seq, stamp
        for name,rule in self.rules.items():
            s = self.states[name]
            evidence = {label:float(scores[label]) for label in rule.labels}
            score = max(evidence.values())
            if s.event_id is None:
                if score < rule.threshold:
                    self.states[name] = State()
                    continue
                if s.since is None:
                    s.since, s.first_stamp = t, stamp
                for k,v in evidence.items():
                    s.peaks[k] = max(s.peaks.get(k,0.),v)
                if t-s.since+1e-8 >= rule.persistence_s:
                    s.event_id = str(uuid4())
                    out.append(self._report(name,s,'detected',t,stamp))
            else:
                if score < rule.release_threshold:
                    if s.low_since is None:
                        s.low_since = t
                    if t-s.low_since+1e-8 >= rule.release_s:
                        out.append(self._report(name,s,'ended',t,stamp,'score_cleared'))
                        self.states[name] = State()
                else:
                    s.low_since = None
                    for k,v in evidence.items():
                        s.peaks[k] = max(s.peaks.get(k,0.),v)
        return out
