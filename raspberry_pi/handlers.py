import json
import threading

_print_lock = threading.Lock()
show_live_data = True


def emit(record):
    if not show_live_data and record.get('type') in ('audio_reading', 'environmental_snapshot'):
        return
    with _print_lock:
        print(json.dumps(record, allow_nan=False), flush=True)


def handle_nh3(reading):
    # TODO: ammonia-sensitive feature extraction
    pass


def handle_mq135(reading):
    # TODO: gas pattern classification
    pass


def handle_bme688(reading):
    # TODO: environmental compensation
    pass


def handle_audio(waveform, sample_rate, timestamp):
    # Optional processing after the classifier and event detector.
    return {}


def report_alert(source, label, event_id, timestamp, *, synthetic, alert_sink=None, evidence=None):
    alert = dict(type='alert', source=source, label=label, event_id=event_id,
                 timestamp=timestamp, status='unverified', synthetic=synthetic)
    emit(alert)
    if alert_sink is not None:
        try:
            alert_sink(alert, evidence or {})
        except Exception as exc:
            handle_error(f'queue Firestore alert {event_id}', exc)


def report_event(event, *, synthetic=False, alert_sink=None):
    emit(dict(type='acoustic_event', **event))
    if event['phase'] == 'detected':
        evidence_fields = ('model', 'model_label', 'model_score', 'possible_subtype')
        evidence = {field: event[field] for field in evidence_fields if event.get(field) is not None}
        report_alert('acoustic', event['event'], event['event_id'], event['timestamp'],
                     synthetic=synthetic, alert_sink=alert_sink, evidence=evidence)


def handle_camera(frame, timestamp):
    # TODO: computer vision inference
    pass


def handle_sensor_fusion(snapshot):
    # TODO: multimodal AI classification
    emit(snapshot)


def handle_error(source, error):
    # TODO: error reporting
    import logging
    logging.warning("%s: %s", source, error)
