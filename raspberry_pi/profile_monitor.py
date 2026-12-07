"""Live heater-profile snapshots and debounced scent events."""
from contextlib import closing
from uuid import uuid4

import config as c
import handlers as h
from blockscope_bme688_upgrade.record_profile import (
    WEATHER, features, hardware_scans, mock_scans, stamp, vector,
)


class ProfileEvents:
    """Require two matching complete cycles for an event or a change of state."""

    def __init__(self):
        self.candidate = None
        self.count = 0
        self.active = None
        self.event_id = None

    def update(self, label):
        if label not in c.PROFILE_ALERT_SCENTS:
            label = None
        if label != self.candidate:
            self.candidate = label
            self.count = 0
        self.count += 1
        if self.count != 2 or label == self.active:
            return
        if self.active is not None:
            yield 'ended', self.active, self.event_id
        self.active = label
        self.event_id = str(uuid4()) if label is not None else None
        if self.active is not None:
            yield 'detected', self.active, self.event_id


def monitor_profile(stop, args, model, reference, get_audio, alert_sink):
    warmup = args.profile_warmup_seconds
    if warmup is None:
        warmup = 0 if args.mock else 180
    scans = (mock_scans(float('inf'), warmup, stop=stop) if args.mock else
             hardware_scans(float('inf'), args.no_oled, warmup_seconds=warmup, stop=stop))
    events = ProfileEvents()
    cloud = None
    if args.cloud:
        import server_client as cloud
    try:
        with closing(scans):
            for scan, analog in scans:
                if stop.is_set():
                    break
                now = stamp()
                values = vector(scan, analog)
                prediction = model.predict(features(values, reference['reference']))
                readings = {
                    name: {key: channel[key] for key in ('voltage_v', 'rs_over_rl', 'valid_samples')}
                    for name, channel in analog.items()
                }
                readings['bme688'] = dict(zip(WEATHER, values[12:]),
                                          gas_profile_ohm=values[:10])
                snapshot = dict(type='environmental_snapshot', timestamp=now,
                                calibration_id=reference['calibration_id'],
                                synthetic=args.mock, scent=prediction, **readings)
                audio = get_audio()
                if audio is not None:
                    snapshot['microphone'] = audio
                h.handle_sensor_fusion(snapshot)
                if cloud is not None:
                    for name, reading in readings.items():
                        cloud.client.send_json(name, dict(reading, timestamp=now))
                for phase, label, event_id in events.update(prediction['label']):
                    h.emit(dict(type='scent_event', phase=phase, label=label, event_id=event_id,
                                timestamp=now, synthetic=args.mock))
                    if phase == 'detected':
                        h.report_alert('scent', label, event_id, now, synthetic=args.mock,
                                       alert_sink=alert_sink,
                                       evidence=dict(model='heater_profile_svm',
                                                     scores=prediction['scores'],
                                                     margin_gap=prediction['margin_gap']))
    finally:
        if cloud is not None:
            cloud.client.close()
