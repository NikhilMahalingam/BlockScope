"""Pure-Python inference for BlockScope's calibrated heater-profile SVM."""
import json
import math
from pathlib import Path

PROFILE = {'id': 'bosch-example-parallel-v1',
           'temperature_c': [320,100,100,100,200,200,200,320,320,320],
           'duration_multipliers': [5,2,10,30,5,5,5,5,5,5],
           'nominal_base_ms': 140}
AGGREGATION = 'cycle-median-5hz-v1'
FEATURE_NAMES = [f'bme688_step_{i}' for i in range(10)] + ['nh3','mq135','temperature','humidity','pressure']

def compatible(row):
    return (row.get('type') == 'bme688_profile_scan' and row.get('schema_version') == 2
            and row.get('profile') == PROFILE and row.get('analog_aggregation') == AGGREGATION
            and row.get('analog_target_hz') == 5 and bool(row.get('calibration_id')))

def valid_features(values):
    return isinstance(values, (list,tuple)) and len(values)==15 and all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) for v in values)

class ProfileScentModel:
    def __init__(self, model):
        self.model = model
        if model.get('format') != 'blockscope-profile-ovr-rbf-v1' or model.get('profile') != PROFILE or model.get('analog_aggregation') != AGGREGATION:
            raise ValueError('Incompatible model format or heater profile.')

    @classmethod
    def load(cls, path):
        return cls(json.loads(Path(path).expanduser().read_text(encoding='utf-8')))

    def predict(self, features):
        """Accept all 15 calibrated features in recorder order. Scores are margins, NOT probabilities."""
        if not valid_features(features):
            raise ValueError('Expected 15 finite calibrated features.')
        m=self.model
        z=[(features[i]-a)/b for i,a,b in zip(m['columns'],m['mean'],m['scale'])]
        scores={}
        for clf in m['classifiers']:
            scores[clf['label']] = clf['intercept'] + sum(
                alpha*math.exp(-clf['gamma']*sum((a-b)**2 for a,b in zip(z,sv)))
                for alpha,sv in zip(clf['dual_coef'],clf['support_vectors']))
        ranked=sorted(scores,key=lambda label:(-scores[label],label))
        return {'label': ranked[0], 'scores': scores, 'margin_gap': scores[ranked[0]]-scores[ranked[1]],
                'heldout_evaluated': bool(m['evaluation'].get('available'))}

    def predict_record(self, row):
        if not compatible(row):
            raise ValueError('Record does not match the trained feature schema.')
        return self.predict(row.get('features'))

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(description='Replay recorded scans with the exported model (no third-party dependencies).')
    p.add_argument('model'); p.add_argument('recording',type=Path)
    a=p.parse_args(); model=ProfileScentModel.load(a.model)
    for line in a.recording.read_text(encoding='utf-8').splitlines():
        if not line.strip(): continue
        row=json.loads(line)
        result=model.predict_record(row)
        print(json.dumps({'scan':row.get('scan_number'),'actual':row.get('label'),**result}))
