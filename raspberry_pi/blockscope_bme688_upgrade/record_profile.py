"""Separate calibration and recording for the BME688 native heater profile."""
import argparse
from collections import deque
from contextlib import ExitStack
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
from socket import gethostname
from statistics import median
import tempfile
import time
from uuid import uuid4

from bme688_profile import BME688Profile, ScanAssembler, PROFILE, valid

ROOT = Path.home() / '.config' / 'blockscope'
DATA = Path.home() / 'blockscope-profile-recordings'
WEATHER = ('temperature_c', 'humidity_pct', 'pressure_hpa')

def stamp():
    return datetime.now(timezone.utc).isoformat()

def vector(scan, analog):
    return [r['gas_resistance_ohm'] for r in scan] + [analog[k]['rs_over_rl'] for k in ('nh3','mq135')] + [median(r[k] for r in scan) for k in WEATHER]

def stable(rows):
    if not rows:
        return False
    if any(not math.isfinite(v) for row in rows for v in row):
        return False
    for col in list(zip(*rows))[:12]:
        if any(v <= 0 for v in col):
            return False
        center = median(col)
        half = len(col)//2
        if any(abs(v/center-1) > .15 for v in col):
            return False
        if half and abs(median(col[-half:])/median(col[:half])-1) > .05:
            return False
    return True

def write_reference(path, rows, mock):
    ref = dict(schema_version=1, profile=PROFILE, device_id=gethostname(), synthetic=mock,
               calibration_id=uuid4().hex, calibrated_at=stamp(), scans=len(rows),
               reference=[median(col) for col in zip(*rows)])
    path.parent.mkdir(parents=True, exist_ok=True)
    if mock and path.exists() and json.loads(path.read_text()).get('synthetic') is not True:
        raise ValueError('Refusing to overwrite real calibration with mock data.')
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as f:
            tmp=Path(f.name)
            json.dump(ref,f,indent=2,allow_nan=False)
            f.write('\n'); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if tmp: tmp.unlink(missing_ok=True)
    return ref

def load_reference(path, mock):
    data=json.loads(path.read_text())
    if (data.get('schema_version') != 1 or data.get('profile') != PROFILE or
            data.get('device_id') != gethostname() or data.get('synthetic') is not mock):
        raise ValueError('Calibration does not match this device, profile, or mock mode.')
    r=data['reference']
    if len(r)!=15 or any(not math.isfinite(v) for v in r) or any(v<=0 for v in r[:12]):
        raise ValueError('Invalid reference values.')
    return data

def features(values, ref):
    return [math.log(b/v) for v,b in zip(values[:12],ref[:12])] + [v-b for v,b in zip(values[12:],ref[12:])]

class WarmupGate:
    """Use a single monotonic clock for warmup and the subsequent run."""
    def __init__(self, seconds, warmup_seconds):
        self.warmup_seconds = warmup_seconds
        self.start = time.monotonic()
        self.ready_at = self.start + warmup_seconds
        self.deadline = self.ready_at + seconds
        self.ready = warmup_seconds == 0
        self.next_report = self.start + 15
        if not self.ready:
            print(f'Warming up BME688 for {warmup_seconds:g}s; scans will not be saved.', flush=True)
        else:
            print('Warmup skipped; starting acquisition.', flush=True)

    def update(self, now, assembler):
        if not self.ready and now >= self.ready_at:
            # Never save a scan that began during warmup. Keep the native
            # measurement-index continuity but wait for a fresh heater step 0.
            assembler.rows.clear()
            self.ready = True
            print('Warmup complete. Starting acquisition; waiting for a fresh complete scan.', flush=True)
        elif not self.ready and now >= self.next_report:
            print(f'Warmup: {max(0, math.ceil(self.ready_at-now))}s remaining', flush=True)
            self.next_report = now + 15
        return self.ready


def mock_scans(seconds, warmup_seconds=0):
    idx=0; assembler=ScanAssembler(); gate=WarmupGate(seconds, warmup_seconds)
    while time.monotonic() < gate.deadline:
        ready=gate.update(time.monotonic(), assembler)
        step=idx%10
        row=dict(step=step,meas_index=idx%256,status=0xB0,temperature_c=22.,humidity_pct=40.,pressure_hpa=1015.,gas_resistance_ohm=20000.+step*1000,received_at=stamp())
        scan=assembler.push(row); idx+=1
        if scan and ready:
            yield scan, {'nh3':{'rs_over_rl':4.,'voltage_v':.66},'mq135':{'rs_over_rl':5.,'voltage_v':.833}}
        time.sleep(.01)

def hardware_scans(seconds, no_oled, debug=False, warmup_seconds=0):
    import board
    import config as c
    from adafruit_ads1x15.ads1115 import ADS1115
    from adafruit_ads1x15.analog_in import AnalogIn
    from main import gas_reading, NH3_VCC, NH3_RL, MQ135_VCC, MQ135_RL, MQ_DIVIDER
    from drivers import Display
    with ExitStack() as stack:
        i2c=board.I2C(); stack.callback(i2c.deinit)
        adc=ADS1115(i2c,address=c.ADC_ADDRESS,gain=c.ADC_GAIN,data_rate=c.ADC_DATA_RATE)
        channels={k:AnalogIn(adc,p) for k,p in [('nh3',c.NH3_CHANNEL),('mq135',c.MQ_CHANNEL)]}
        load=MQ135_RL
        if load is not None: load=1/(1/load+1/(c.MQ_R_TOP+c.MQ_R_BOTTOM))
        def read_analog():
            result={}
            for k,ch in channels.items():
                raw=int(ch.value); v=float(ch.convert_to_voltage(raw))
                result[k]=gas_reading(raw,v,NH3_VCC if k=='nh3' else MQ135_VCC,1. if k=='nh3' else MQ_DIVIDER,NH3_RL if k=='nh3' else load)
            return result
        display=None
        if not no_oled:
            try:
                display=Display(i2c); stack.callback(display.close)
            except Exception as e: print(f'OLED unavailable: {e}',flush=True)
        sensor=BME688Profile(c.BME_ADDRESS); stack.callback(sensor.close)
        assembler=ScanAssembler(); gate=WarmupGate(seconds, warmup_seconds)
        start=gate.start; next_analog=next_display=start
        analog={}; last_bme={}; last_good=start
        seen = set()
        polls = fields = valid_fields = complete = rejected_analog = 0
        next_report = start + 5
        while time.monotonic() < gate.deadline:
            now=time.monotonic()
            ready=gate.update(now, assembler)
            if now>=next_analog:
                analog=read_analog(); next_analog=now+1
            polls += 1
            for row in sensor.poll():
                fields += 1
                good = valid(row)
                if good: last_bme=row; last_good=now
                # Log each recently unseen measurement, including invalid ones.
                key = (row['meas_index'], row['step'])
                if debug and key not in seen:
                    if len(seen) >= 128: seen.clear()
                    seen.add(key)
                    status = row['status']
                    print(f"BME step={row['step']} index={row['meas_index']} status=0x{status:02X} "
                          f"new={bool(status & 0x80)} gas_valid={bool(status & 0x20)} "
                          f"heater_stable={bool(status & 0x10)} R={row['gas_resistance_ohm']:.1f} "
                          f"accepted={good}", flush=True)
                    if good: valid_fields += 1
                before = len(assembler.rows)
                previous = assembler.last_index
                scan=assembler.push(row)
                if debug and before and not scan and not assembler.rows:
                    print(f"Partial scan dropped: previous_index={previous}, incoming_index={row['meas_index']}, step={row['step']}", flush=True)
                if scan:
                    complete += 1
                    if all(analog.get(k,{}).get('rs_over_rl') is not None and analog[k]['rs_over_rl']>0 for k in ('nh3','mq135')):
                        if ready:
                            yield scan, analog.copy()
                    else:
                        rejected_analog += 1
                        if debug: print(f"Complete BME scan rejected by analog validation: {analog}", flush=True)
            if debug and now >= next_report:
                print(f"DEBUG polls={polls} fields={fields} valid_unique={valid_fields} complete_bme={complete} analog_rejects={rejected_analog} "
                      f"partial_steps={len(assembler.rows)} NH3={analog.get('nh3')} MQ={analog.get('mq135')}", flush=True)
                next_report = now + 5
            if now-last_good>30: raise RuntimeError('No valid BME688 heater readings for 30 seconds; check wiring/profile.')
            if display and now>=next_display:
                # Direct display makes it independent of old field names in Display.update.
                d=display.oled
                def fmt(v,s): return '--' if v is None else format(v,s)
                try:
                    d.fill(0)
                    d.text('NH3:'+fmt(analog.get('nh3',{}).get('voltage_v'),'.2f')+' MQ:'+fmt(analog.get('mq135',{}).get('voltage_v'),'.2f'),0,0,1)
                    d.text('Step:'+str(last_bme.get('step','--'))+' R:'+fmt(last_bme.get('gas_resistance_ohm'),'.0f'),0,8,1)
                    d.text('T:'+fmt(last_bme.get('temperature_c'),'.1f')+' H:'+fmt(last_bme.get('humidity_pct'),'.0f'),0,16,1)
                    if ready:
                        d.text('P:'+fmt(last_bme.get('pressure_hpa'),'.1f')+' hPa',0,24,1)
                    else:
                        d.text(f'Warmup: {max(0, math.ceil(gate.ready_at-now))}s',0,24,1)
                    d.show()
                except Exception as e:
                    print(f'OLED disabled after error: {e}',flush=True); display=None
                next_display=now+.5
            time.sleep(.05)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=['calibrate','sample'])
    p.add_argument('--seconds',type=float,default=300,help='Acquisition duration after warmup (default 300; calibration stops early when stable)')
    p.add_argument('--warmup-seconds',type=float,default=None,help='Discard initial heater scans for this duration (default 180 on hardware, 0 in mock mode)')
    p.add_argument('--scans',type=int,default=10,help='Stable complete scans for calibration')
    p.add_argument('--label'); p.add_argument('--mock',action='store_true')
    p.add_argument('--no-oled',action='store_true'); p.add_argument('--raw-only',action='store_true')
    p.add_argument('--debug',action='store_true',help='Print native step status, scan rejection and analog diagnostics')
    p.add_argument('--output',type=Path); p.add_argument('--calibration-file',type=Path)
    a=p.parse_args()
    if a.warmup_seconds is None:
        a.warmup_seconds = 0 if a.mock else 180
    if not math.isfinite(a.warmup_seconds) or a.warmup_seconds<0:
        p.error('Warmup duration must be finite and nonnegative.')
    if not math.isfinite(a.seconds) or a.seconds<=0 or a.scans<1: p.error('Positive duration and scan count required.')
    if a.mode=='sample' and (not a.label or not re.fullmatch(r'[a-z0-9][a-z0-9_-]*',a.label) or a.label=='unknown'): p.error('Valid --label required.')
    if a.mode=='calibrate' and (a.raw_only or a.output or a.label): p.error('Label, output and raw-only are sampling options.')
    if a.raw_only and a.calibration_file: p.error('Raw-only cannot use a calibration file.')
    path=a.calibration_file or ROOT/('profile_calibration.mock.json' if a.mock else 'profile_calibration.json')
    path=path.expanduser()
    try:
        ref=load_reference(path,a.mock) if a.mode=='sample' and not a.raw_only else None
        generator=(mock_scans(a.seconds,a.warmup_seconds) if a.mock else
                   hardware_scans(a.seconds,a.no_oled,a.debug,a.warmup_seconds))
        with ExitStack() as stack:
            stack.callback(generator.close)
            if a.mode=='calibrate':
                rows=deque(maxlen=a.scans)
                print(f'Calibrating {a.scans} complete stable heater scans in reference air after warmup (maximum {a.seconds:g}s after warmup).',flush=True)
                for scan, analog in generator:
                    rows.append(vector(scan,analog)); print(f'Collected {len(rows)}/{a.scans} scans',flush=True)
                    if len(rows)==a.scans and stable(rows):
                        result=write_reference(path,rows,a.mock)
                        print(f'Saved {result["calibration_id"]} to {path}',flush=True); return 0
                raise RuntimeError('Calibration timed out; previous reference unchanged.')
            sid=uuid4().hex
            output=(a.output or DATA/f'{"mock-" if a.mock else ""}{a.label}-{sid[:12]}.jsonl').expanduser()
            output.parent.mkdir(parents=True,exist_ok=True)
            f=stack.enter_context(output.open('x',encoding='utf-8',buffering=1))
            print(f'Recording {a.label} to {output}; first complete valid scan after warmup will be labeled.',flush=True)
            n=0
            try:
                for scan,analog in generator:
                    v=vector(scan,analog); n+=1
                    row=dict(type='bme688_profile_scan',timestamp=stamp(),session_id=sid,scan_number=n,warmup_s=a.warmup_seconds,device_id=gethostname(),synthetic=a.mock,label=a.label,profile=PROFILE,steps=scan,analog=analog,raw_vector=v,calibration_id=ref['calibration_id'] if ref else None,features=features(v,ref['reference']) if ref else None)
                    f.write(json.dumps(row,allow_nan=False)+'\n')
                    print(f'Scan {n}: '+', '.join(f'{x/1000:.1f}' for x in v[:10])+' kOhm',flush=True)
            except KeyboardInterrupt: pass
            print(f'Saved {n} complete scans to {output}',flush=True); return int(n==0)
    except KeyboardInterrupt:
        print('Calibration interrupted; previous reference unchanged.'); return 130
    except (OSError,RuntimeError,ValueError,KeyError,ImportError) as e:
        p.exit(1,f'Failed: {e}\n')

if __name__=='__main__':
    raise SystemExit(main())
