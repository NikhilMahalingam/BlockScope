import json
import threading

_print_lock = threading.Lock()


def emit(record):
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


def report_alert(source, label, event_id, timestamp, *, synthetic):
    emit(dict(type='alert', source=source, label=label, event_id=event_id,
              timestamp=timestamp, status='unverified', synthetic=synthetic))


def report_event(event, *, synthetic=False):
    emit(dict(type='acoustic_event', **event))
    if event['phase'] == 'detected':
        report_alert('acoustic', event['event'], event['event_id'], event['timestamp'],
                     synthetic=synthetic)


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
