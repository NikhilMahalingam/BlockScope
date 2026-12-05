#!/usr/bin/env python3
"""Offline interactive HTML report for BlockScope's aggregated BME688 profile JSONL recordings."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime
from html import escape
import json
from pathlib import Path
import webbrowser

import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from sklearn.decomposition import PCA
from sklearn.preprocessing import StandardScaler

AGGREGATION = 'cycle-median-5hz-v1'
PROFILE = {'id': 'bosch-example-parallel-v1',
           'temperature_c': [320,100,100,100,200,200,200,320,320,320],
           'duration_multipliers': [5,2,10,30,5,5,5,5,5,5], 'nominal_base_ms': 140}
NAMES = [f'Step {i} ({t}°C)' for i,t in enumerate(PROFILE['temperature_c'])] + ['NH3', 'MQ-135', 'Temperature', 'Humidity', 'Pressure']
COLORS = ['#0072B2','#D55E00','#009E73','#CC79A7','#E69F00','#56B4E9','#332288','#882255','#117733','#999933']


def valid_vector(v, positive=False):
    try:
        x = np.asarray(v, dtype=float)
        return x.shape == (15,) and np.isfinite(x).all() and (not positive or (x[:12] > 0).all())
    except (ValueError, TypeError):
        return False


def parse_time(s):
    d = datetime.fromisoformat(s.replace('Z','+00:00'))
    if d.tzinfo is None:
        raise ValueError('timestamp must have timezone')
    return d.timestamp()


def load(directory, include_mock):
    groups = defaultdict(list); skipped = Counter(); files = sorted(directory.rglob('*.jsonl'))
    for path in files:
        try:
            with path.open(encoding='utf-8') as f:
                for line in f:
                    if not line.strip(): continue
                    try:
                        r = json.loads(line)
                        if not isinstance(r, dict): raise ValueError('not an object')
                        if r.get('type') != 'bme688_profile_scan': skipped['other format'] += 1; continue
                        if r.get('synthetic') and not include_mock: skipped['synthetic'] += 1; continue
                        if r.get('profile') != PROFILE: skipped['different heater profile'] += 1; continue
                        if r.get('analog_aggregation') != AGGREGATION: skipped['older analog aggregation'] += 1; continue
                        if not valid_vector(r.get('raw_vector'), positive=True): raise ValueError('invalid raw vector')
                        r['_time'] = parse_time(r['timestamp'])
                        if not r['session_id'] or not r['label']: raise ValueError('missing label/session')
                        r['_path'] = str(path)
                        if not valid_vector(r.get('features')): r['features'] = None
                        groups[str(r['session_id'])].append(r)
                    except (ValueError, TypeError, KeyError, AttributeError, OverflowError): skipped['malformed row'] += 1
        except OSError as e:
            print(f'Cannot read {path}: {e}'); skipped['unreadable file'] += 1
    for sid in list(groups):
        rows = groups[sid]
        # Never merge a session containing different labels, devices or calibration IDs.
        if len({(r['label'],r.get('device_id'),r.get('calibration_id'),bool(r.get('synthetic'))) for r in rows}) != 1:
            skipped['inconsistent session rows'] += len(rows); del groups[sid]; continue
        unique = {}
        for r in rows:
            key = r.get('scan_number', r['timestamp'])
            if key in unique: skipped['duplicate scan'] += 1
            else: unique[key] = r
        groups[sid] = sorted(unique.values(), key=lambda r:r['_time'])
    return dict(sorted(groups.items(), key=lambda x: (x[1][0]['label'],x[1][0]['_time']))), skipped, len(files)


def session_name(sid, rows):
    return f"{rows[0]['label']} | {sid[:10]}" + (' | mock' if rows[0].get('synthetic') else '')


def layout(fig, title, height=420):
    fig.update_layout(title=title, template='plotly_white', height=height, margin=dict(l=65,r=30,t=95,b=65), legend=dict(groupclick='toggleitem'))
    return fig


def session_menu(fig, entries):
    if not entries: return
    buttons = []
    for name, start, end in entries:
        buttons.append(dict(label=name, method='update', args=[{'visible':[start <= i < end for i in range(len(fig.data))]}, {'title.text':name}]))
    for i,tr in enumerate(fig.data): tr.visible = entries[0][1] <= i < entries[0][2]
    fig.update_layout(updatemenus=[dict(buttons=buttons, direction='down', x=0, y=1.16, xanchor='left', yanchor='top')])


def timeline(groups):
    fig = make_subplots(rows=3, cols=1, shared_xaxes=True, vertical_spacing=.075,
                        subplot_titles=('BME688 gas resistance','Analog resistance ratios (cycle medians)','Analog output voltages (individual samples + cycle medians)'))
    entries=[]
    for sid,rows in groups.items():
        start=len(fig.data); t0=rows[0]['_time']; t=[(r['_time']-t0)/60 for r in rows]; x=np.array([r['raw_vector'] for r in rows]); name=session_name(sid,rows)
        for i in range(10):
            fig.add_trace(go.Scatter(x=t,y=x[:,i]/1000,mode='lines+markers',name=NAMES[i],line=dict(color=COLORS[i]),marker=dict(size=4)),row=1,col=1)
        for i,k in enumerate(('nh3','mq135')):
            color=COLORS[i]
            fig.add_trace(go.Scatter(x=t,y=x[:,10+i],mode='lines+markers',name=f'{k.upper()} median ratio',line=dict(color=color)),row=2,col=1)
            tx=[]; vy=[]; mx=[]; my=[]
            for r,minute in zip(rows,t):
                a=r.get('analog',{}).get(k,{})
                if a.get('voltage_v') is not None: mx.append(minute); my.append(a['voltage_v'])
                for s in a.get('samples',[]):
                    try: tx.append((parse_time(s['timestamp'])-t0)/60); vy.append(float(s['voltage_v']))
                    except (KeyError,TypeError,ValueError,AttributeError):
                        if len(tx)>len(vy): tx.pop()
            fig.add_trace(go.Scattergl(x=tx,y=vy,mode='markers',name=f'{k.upper()} individual voltage',marker=dict(size=3,color=color,opacity=.45)),row=3,col=1)
            fig.add_trace(go.Scatter(x=mx,y=my,mode='lines+markers',name=f'{k.upper()} median voltage',line=dict(color=color,width=2)),row=3,col=1)
        entries.append((name,start,len(fig.data)))
    fig.update_yaxes(title_text='Resistance (kΩ)',type='log',row=1,col=1)
    fig.update_yaxes(title_text='Rs/RL',row=2,col=1); fig.update_yaxes(title_text='Voltage (V)',row=3,col=1)
    fig.update_xaxes(title_text='Minutes relative to first completed scan',row=3,col=1)
    layout(fig,entries[0][0],850); session_menu(fig,entries); return fig


def weather(groups):
    fig=make_subplots(rows=3,cols=1,shared_xaxes=True,vertical_spacing=.09,subplot_titles=('Temperature (°C)','Relative humidity (%)','Pressure (hPa)'))
    entries=[]
    for sid,rows in groups.items():
        start=len(fig.data); t=[(r['_time']-rows[0]['_time'])/60 for r in rows]; x=np.asarray([r['raw_vector'] for r in rows])
        for i in range(3): fig.add_trace(go.Scatter(x=t,y=x[:,12+i],mode='lines+markers',name=NAMES[12+i],line=dict(color=COLORS[i])),row=i+1,col=1)
        entries.append((session_name(sid,rows),start,len(fig.data)))
    fig.update_xaxes(title_text='Minutes since first completed scan',row=3,col=1); layout(fig,entries[0][0],650); session_menu(fig,entries); return fig


def fingerprint(groups, colors, calibrated):
    fig=go.Figure(); by_label=defaultdict(list)
    for sid,rows in groups.items():
        vectors=[r['features'] if calibrated else r['raw_vector'] for r in rows if not calibrated or r['features'] is not None]
        if not vectors: continue
        v=np.median(vectors,axis=0)[:10]; label=rows[0]['label']; by_label[label].append(v)
        fig.add_trace(go.Scatter(x=NAMES[:10],y=v if calibrated else v/1000,mode='lines+markers',name=session_name(sid,rows),legendgroup=label,line=dict(color=colors[label],width=1),opacity=.27,showlegend=False,hovertemplate='%{x}<br>%{y:.4g}<extra>'+escape(session_name(sid,rows))+'</extra>'))
    for label,vectors in sorted(by_label.items()):
        m=np.median(vectors,axis=0)
        fig.add_trace(go.Scatter(x=NAMES[:10],y=m if calibrated else m/1000,mode='lines+markers',name=f'{label} ({len(vectors)} sessions)',legendgroup=label,line=dict(color=colors[label],width=4),marker=dict(size=8)))
    if not calibrated: fig.update_yaxes(type='log',title='Resistance (kΩ)')
    else: fig.update_yaxes(title='ln(reference / measured)'); fig.add_hline(y=0,line_dash='dot')
    layout(fig,'Calibrated BME688 scent fingerprints' if calibrated else 'Raw BME688 heater fingerprints',480)
    fig.update_layout(legend=dict(groupclick='togglegroup')); return fig


def pca_plot(groups, colors, calibrated, scans):
    vectors=[]; labels=[]; ids=[]; times=[]
    for sid,rows in groups.items():
        usable=[r for r in rows if not calibrated or r['features'] is not None]
        if not usable: continue
        X=np.asarray([r['features'] if calibrated else r['raw_vector'] for r in usable],dtype=float)
        if not calibrated: X[:,:12]=np.log(X[:,:12])
        if not scans: X=np.median(X,axis=0,keepdims=True)
        vectors.extend(X); labels.extend([rows[0]['label']]*len(X)); ids.extend([sid]*len(X)); times.extend([r['timestamp'] for r in usable] if scans else ['session median'])
    if len(vectors)<2: return None, 'Need at least two usable '+('scans' if scans else 'independent sessions')+' for PCA.'
    X=StandardScaler().fit_transform(vectors)
    if not np.any(np.var(X,axis=0)>1e-15): return None, 'All usable vectors are identical; no PCA separation to show.'
    model=PCA(n_components=2); coords=model.fit_transform(X); y=np.array(labels); sidarr=np.array(ids); ta=np.array(times)
    fig=go.Figure()
    for label in sorted(set(labels)):
        m=y==label
        fig.add_trace(go.Scattergl(x=coords[m,0],y=coords[m,1],mode='markers',name=label,marker=dict(size=7 if scans else 13,color=colors[label],opacity=.55 if scans else .9),customdata=np.column_stack((sidarr[m],ta[m])),hovertemplate='PC1 %{x:.3f}<br>PC2 %{y:.3f}<br>Session %{customdata[0]}<br>%{customdata[1]}<extra>%{fullData.name}</extra>'))
    ev=model.explained_variance_ratio_*100
    fig.update_xaxes(title=f'PC1 ({ev[0]:.1f}% variance)'); fig.update_yaxes(title=f'PC2 ({ev[1]:.1f}% variance)')
    return layout(fig,('Scan-level' if scans else 'Session-level')+' PCA — '+('calibrated' if calibrated else 'log raw')+' features',480), None


def quality(groups):
    fig=go.Figure(); labels=[]; n1=[]; n2=[]; hz1=[]; hz2=[]
    for sid,rows in groups.items():
        labels.append(session_name(sid,rows))
        for k,counts,rates in [('nh3',n1,hz1),('mq135',n2,hz2)]:
            values=[r.get('analog',{}).get(k,{}) for r in rows]; counts.append(float(np.median([a.get('valid_samples',0) for a in values])))
            rates.append(float(np.median([a['valid_samples']/a['window_s'] for a in values if a.get('window_s',0)>0 and a.get('valid_samples') is not None])) if any(a.get('window_s',0)>0 and a.get('valid_samples') is not None for a in values) else None)
    for k,c,h,color in [('NH3',n1,hz1,COLORS[0]),('MQ-135',n2,hz2,COLORS[1])]:
        fig.add_trace(go.Bar(x=labels,y=h,name=k,marker_color=color,customdata=c,hovertemplate='%{x}<br>Median valid rate: %{y:.2f} Hz<br>Median valid samples/cycle: %{customdata:.0f}<extra>%{fullData.name}</extra>'))
    fig.add_hline(y=5,line_dash='dash',annotation_text='5 Hz target'); fig.update_yaxes(title='Median valid samples / window seconds (Hz)'); fig.update_layout(barmode='group'); return layout(fig,'Analog acquisition quality',460)


def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('directory',nargs='?',type=Path,default=Path.home()/'blockscope-profile-recordings'); p.add_argument('--output',type=Path,default=Path('dataset_dashboard.html')); p.add_argument('--include-mock',action='store_true'); p.add_argument('--raw-pca',action='store_true',help='Use log raw gas values and raw weather for PCA even if calibration exists'); p.add_argument('--open',action='store_true',help='Open generated HTML in the default browser'); a=p.parse_args()
    directory=a.directory.expanduser(); groups,skipped,nfiles=load(directory,a.include_mock)
    if not groups: p.error(f'No usable current-format scans in {directory} ({nfiles} JSONL files; skipped {dict(skipped)}). Record with the latest analog aggregation recorder or use --include-mock for synthetic tests.')
    rows=[r for rr in groups.values() for r in rr]; calibrated=sum(r['features'] is not None for r in rows); use_calibrated=bool(calibrated) and not a.raw_pca
    labels=sorted({r['label'] for r in rows}); colors={l:COLORS[i%len(COLORS)] for i,l in enumerate(labels)}
    counts=Counter(r['label'] for r in rows); sessions=Counter(rr[0]['label'] for rr in groups.values()); cals={r.get('calibration_id') for r in rows if r.get('calibration_id')}; devices={r.get('device_id') for r in rows}; notes=[]
    if len(cals)>1 or len(devices)>1: notes.append('Multiple calibration IDs or devices: differences may reflect device or calibration changes, not scent alone.')
    if any(r.get('synthetic') for r in rows): notes.append('Synthetic rows are included; do not use this report to infer real classification performance.')
    if use_calibrated and calibrated<len(rows): notes.append('Raw-only rows appear in raw diagnostics but are excluded from calibrated PCA and fingerprints.')
    if not use_calibrated: notes.append('PCA uses log raw gas values and raw weather; differences can reflect baseline drift or concentration.')
    if min(sessions.values())<2: notes.append('Some labels have only one recording session; apparent clustering may be a session effect.')
    parts=['<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BlockScope dataset explorer</title><style>body{font-family:system-ui,sans-serif;background:#f4f6f8;color:#182533;margin:0}main{max-width:1250px;margin:auto;padding:24px}h1{margin-bottom:0}h2{margin-top:32px}section{background:white;padding:16px;margin:16px 0;border:1px solid #dbe1e7;border-radius:10px}table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:8px;border-bottom:1px solid #ddd}p{line-height:1.5}.muted{color:#526477}.metrics{display:flex;gap:30px;flex-wrap:wrap}.metric{font-size:26px;font-weight:650}code{overflow-wrap:anywhere}</style></head><body><main><h1>BlockScope dataset explorer</h1><p class="muted">Offline report · ten-step BME688 profile · cycle-median analog aggregation</p>']
    parts.append(f'<section><div class="metrics"><div><div class="metric">{len(rows)}</div>Complete scans</div><div><div class="metric">{len(groups)}</div>Independent sessions</div><div><div class="metric">{len(labels)}</div>Labels</div><div><div class="metric">{calibrated}</div>Calibrated scans</div></div><p>Source: <code>{escape(str(directory))}</code> ({nfiles} JSONL files)</p><table><tr><th>Label</th><th>Sessions</th><th>Scans</th></tr>')
    for label in labels: parts.append(f'<tr><td>{escape(label)}</td><td>{sessions[label]}</td><td>{counts[label]}</td></tr>')
    parts.append('</table><p>Skipped: '+escape(str(dict(skipped)))+'</p><p>'+escape(' '.join(notes))+'</p></section>')
    first=True
    def add(fig, description):
        nonlocal first
        parts.append('<section><p>'+escape(description)+'</p>')
        parts.append(fig.to_html(full_html=False,include_plotlyjs=True if first else False,config={'responsive':True,'displaylogo':False})); first=False; parts.append('</section>')
    parts.append('<h2>1 · Compare scents</h2>'); add(fingerprint(groups,colors,False),'Thin lines show session medians; thick lines show the median across sessions of each label. Click a label to toggle its traces.')
    if calibrated: add(fingerprint(groups,colors,True),'Baseline-relative gas features. Zero means the saved reference; positive means a resistance decrease. Raw-only rows are excluded.')
    parts.append('<h2>2 · Check class separability</h2>')
    for scans in (False,True):
        fig,msg=pca_plot(groups,colors,use_calibrated,scans)
        if fig is not None: add(fig,('Each point is an independent session median.' if not scans else 'Each point is one complete scan; points within a session are correlated.')+' PCA is exploratory, not a test of classifier accuracy. All 15 features are standardized before projection.')
        else: parts.append('<section>'+escape(msg)+'</section>')
    parts.append('<h2>3 · Inspect individual recordings</h2>'); add(timeline(groups),'Select a session from the dropdown. Times use the recorded UTC timestamps, not assumed scan intervals. Analog readings preceding the first scan completion can have negative times.'); add(weather(groups),'Select a session to check whether temperature, humidity or pressure changes coincide with gas responses.')
    parts.append('<h2>4 · Sampling quality</h2>'); add(quality(groups),'Actual valid sample counts divided by the host-observed analog window duration. This is a diagnostic estimate, not the hardware ADC conversion rate.')
    parts.append('</main></body></html>'); out=a.output.expanduser().resolve(); out.parent.mkdir(parents=True,exist_ok=True); out.write_text('\n'.join(parts),encoding='utf-8'); print(f'{len(rows)} scans, {len(groups)} sessions, {len(labels)} labels; skipped {dict(skipped)}'); print(f'Saved {out}');
    if a.open: webbrowser.open(out.as_uri())

if __name__=='__main__': main()
