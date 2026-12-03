import json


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
    pass


def report_event(event):
    print(json.dumps(event), flush=True)


def handle_camera(frame, timestamp):
    # TODO: computer vision inference
    pass


def handle_sensor_fusion(snapshot):
    # TODO: multimodal AI classification
    print(json.dumps(snapshot), flush=True)


def handle_error(source, error):
    # TODO: error reporting
    import logging
    logging.warning("%s: %s", source, error)
