"""Compare full heater fingerprints against one heater step with session-held-out CV."""
import argparse
import json
from pathlib import Path
from collections import defaultdict
import numpy as np
from sklearn.metrics import classification_report, confusion_matrix, balanced_accuracy_score
from sklearn.model_selection import LeaveOneGroupOut
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC
from bme688_profile import PROFILE
from record_profile import ANALOG_AGGREGATION

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('directory',type=Path)
    args=p.parse_args()
    X=[]; y=[]; groups=[]; session_labels={}; skipped_legacy=0
    for path in sorted(args.directory.expanduser().glob('*.jsonl')):
        with path.open() as f:
            for line in f:
                r=json.loads(line)
                if r.get('synthetic') or r.get('type')!='bme688_profile_scan' or r.get('profile')!=PROFILE or r.get('features') is None: continue
                if r.get('analog_aggregation') != ANALOG_AGGREGATION:
                    skipped_legacy += 1
                    continue
                v=r['features']; label=r['label']; group=r['session_id']
                if len(v)!=15 or not np.isfinite(v).all(): continue
                if group in session_labels and session_labels[group]!=label: raise ValueError('Session has multiple labels.')
                session_labels[group]=label
                X.append(v); y.append(label); groups.append(group)
    print(f'Skipped {skipped_legacy} calibrated rows with older analog aggregation.')
    counts=defaultdict(int)
    for label in session_labels.values(): counts[label]+=1
    if len(counts)<2 or min(counts.values())<2: p.error('Need at least two independent calibrated sessions per class; five or more recommended.')
    print('Sessions per class:',dict(counts))
    X=np.asarray(X); y=np.asarray(y); groups=np.asarray(groups)
    labels=sorted(counts)
    for name, cols in [('One heater step + analog + weather',[0,10,11,12,13,14]),('All heater steps + analog + weather',list(range(15)))]:
        prediction=np.empty(len(y),dtype=y.dtype)
        for train,test in LeaveOneGroupOut().split(X,y,groups):
            model=make_pipeline(StandardScaler(),SVC(C=1,kernel='rbf',class_weight='balanced'))
            model.fit(X[train][:,cols],y[train]); prediction[test]=model.predict(X[test][:,cols])
        weights=np.array([1/np.count_nonzero(groups==g) for g in groups])
        print('\n'+name)
        print('Session-weighted balanced accuracy:',round(balanced_accuracy_score(y,prediction,sample_weight=weights),3))
        print('Scan-level confusion matrix (labels:',labels,')\n',confusion_matrix(y,prediction,labels=labels))
        print(classification_report(y,prediction,labels=labels,zero_division=0))
if __name__=='__main__': main()
