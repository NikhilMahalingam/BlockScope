"""Retrain a portable SVM from all compatible labeled BlockScope JSONL sessions."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import os
import tempfile
import numpy as np
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC
from sklearn.model_selection import LeaveOneGroupOut
from sklearn.metrics import confusion_matrix, balanced_accuracy_score
from profile_scent_model import PROFILE, AGGREGATION, FEATURE_NAMES, compatible, valid_features, ProfileScentModel

def load_data(directory):
    rows={}; reasons=Counter(); groups={}; paths=sorted(directory.rglob('*.jsonl'))
    for path in paths:
        with path.open(encoding='utf-8-sig') as f:
            for num,line in enumerate(f,1):
                if not line.strip(): continue
                try: r=json.loads(line)
                except json.JSONDecodeError as e:
                    raise ValueError(f'{path}:{num}: invalid JSON; finish/repair this recording before training') from e
                if not isinstance(r,dict): reasons['not object']+=1; continue
                if r.get('synthetic') is not False: reasons['synthetic or missing synthetic flag']+=1; continue
                if not compatible(r): reasons['incompatible profile or calibration']+=1; continue
                if not valid_features(r.get('features')): reasons['missing/invalid features']+=1; continue
                if not isinstance(r.get('label'),str) or not r['label'].strip(): reasons['unlabeled']+=1; continue
                if not all(r.get(k) for k in ('session_id','device_id','scan_number')): reasons['missing identity']+=1; continue
                label=r['label'].strip().lower(); label={'trash':'garbage'}.get(label,label)
                if label in ('unknown','unlabeled'): reasons['unlabeled']+=1; continue
                group=f"{r['device_id']}:{r['session_id']}"
                if group in groups and groups[group]!=label: raise ValueError(f'Conflicting labels in session {group}')
                groups[group]=label
                key=(group,r['scan_number']); value=(r['features'],label,group,r['calibration_id'],r['device_id'])
                if key in rows:
                    if rows[key]!=value: raise ValueError(f'Conflicting duplicate scan {key}')
                    reasons['duplicate']+=1; continue
                rows[key]=value
    if not rows: raise ValueError(f'No compatible labeled scans in {directory}. Skipped: {dict(reasons)}')
    x,y,g,c,d=zip(*rows.values())
    return np.asarray(x,float),np.asarray(y),np.asarray(g),sorted(set(c)),sorted(set(d)),groups,reasons,len(paths)

def weights(y,g):
    # Equal total weight per class, and equal weight per session within each class.
    scan_counts=Counter(g); class_sessions=Counter(dict(zip(g,y)).values())
    w=np.array([1/(scan_counts[group]*class_sessions[label]) for label,group in zip(y,g)],float)
    return w/w.mean()

def fit(x,y,g,cols,meta):
    w=weights(y,g); scaler=StandardScaler().fit(x[:,cols],sample_weight=w); z=scaler.transform(x[:,cols])
    m={**meta,'format':'blockscope-profile-ovr-rbf-v1','profile':PROFILE,'analog_aggregation':AGGREGATION,
       'columns':cols,'feature_names':[FEATURE_NAMES[i] for i in cols], 'mean':scaler.mean_.tolist(),'scale':scaler.scale_.tolist(),'classifiers':[]}
    classifiers=[]
    for label in sorted(set(y)):
        clf=SVC(C=1.0,kernel='rbf',gamma=1/len(cols)).fit(z,(y==label).astype(int),sample_weight=w)
        classifiers.append(clf)
        m['classifiers'].append({'label':str(label),'gamma':1/len(cols),'intercept':float(clf.intercept_[0]),'dual_coef':clf.dual_coef_[0].tolist(),'support_vectors':clf.support_vectors_.tolist()})
    return m,scaler,classifiers

def scores_predict(x,cols,scaler,classifiers,labels):
    z=scaler.transform(x[:,cols]); scores=np.column_stack([c.decision_function(z) for c in classifiers]); return np.asarray(labels)[scores.argmax(axis=1)],scores

def atomic_json(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,delete=False) as f:
        temp=Path(f.name)
        try: json.dump(data,f,indent=2,allow_nan=False); f.write('\n')
        except Exception: temp.unlink(missing_ok=True); raise
    try: os.replace(temp,path)
    finally: temp.unlink(missing_ok=True)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('directory',type=Path); p.add_argument('--output',type=Path,default=Path('profile_scent_model.json'))
    p.add_argument('--include-weather',action='store_true',help='Use all 15 features instead of 12 gas features; weather can be a confounder.')
    p.add_argument('--allow-unvalidated',action='store_true',help='Export experimental model even if some classes have only one independent session.')
    a=p.parse_args()
    try: x,y,g,c,d,groups,skips,nfiles=load_data(a.directory.expanduser())
    except (ValueError,OSError) as e: p.error(str(e))
    counts=Counter(groups.values()); labels=sorted(counts); cols=list(range(15 if a.include_weather else 12))
    print(f'{nfiles} JSONL files; {len(y)} unique scans; {len(groups)} independent sessions')
    print('Skipped:',dict(skips)); print('Scans per class:',dict(Counter(y.tolist()))); print('Sessions per class:',dict(counts)); print('Calibrations:',len(c),'Devices:',d)
    if len(c)>1 or len(d)>1: print('WARNING: multiple calibrations/devices; check baseline and hardware consistency.')
    if len(labels)<2 or 'normal' not in labels: p.error('Need normal air and at least one other class.')
    evaluation={'available':False,'reason':'Need >=2 independent sessions per class.'}
    if min(counts.values())>=2:
        pred=np.empty(len(y),dtype=y.dtype)
        for tr,te in LeaveOneGroupOut().split(x,y,g):
            _,s,cl=fit(x[tr],y[tr],g[tr],cols,{})
            pred[te],_=scores_predict(x[te],cols,s,cl,labels)
        w=weights(y,g)
        accuracy=float(balanced_accuracy_score(y,pred,sample_weight=w))
        cm=confusion_matrix(y,pred,labels=labels).tolist()
        evaluation={'available':True,'method':'leave-one-session-out','session_weighted_balanced_accuracy':accuracy,'labels':labels,'scan_confusion_matrix':cm}
        print(f'Held-out session balanced accuracy: {accuracy:.1%}'); print('Confusion matrix (actual rows, predicted columns):',labels); print(np.array(cm))
        if min(counts.values())<5: print('WARNING: few sessions; accuracy is preliminary.')
    else:
        print('No independent validation possible. Collect >=2 sessions per class (5+ recommended).')
        if not a.allow_unvalidated: p.error('No model overwritten. Add more sessions or use --allow-unvalidated for bench testing only.')
    meta={'created_at':datetime.now(timezone.utc).isoformat(),'scans':len(y),'sessions_per_class':dict(counts),'calibration_ids':c,'devices':d,'evaluation':evaluation}
    m,s,cl=fit(x,y,g,cols,meta)
    expected,expected_scores=scores_predict(x,cols,s,cl,labels)
    runtime=ProfileScentModel(m); actual=[runtime.predict(v.tolist()) for v in x]
    if not np.allclose(np.array([[r['scores'][label] for label in labels] for r in actual]),expected_scores,rtol=1e-8,atol=1e-8): raise RuntimeError('Portable model score verification failed; no export.')
    if not np.array_equal([r['label'] for r in actual],expected): raise RuntimeError('Portable model prediction verification failed; no export.')
    atomic_json(a.output.expanduser(),m)
    print('Exported:',a.output.resolve()); print('This is a closed-set experimental classifier, not a safety alarm. Margins are not probabilities.')

if __name__=='__main__': main()
