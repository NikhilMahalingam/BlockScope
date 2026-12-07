"""Raspberry Pi environmental telemetry and independent USB audio detection."""
import argparse
import logging
import math
import queue
import re
from socket import gethostname
import sqlite3
import threading
import time
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

import config as c
import handlers as h
from air_calibration import (AirCalibration, add_calibration_args, validate_calibration_args,
                             DEFAULT_CALIBRATION_FILE, load_calibration, raw_status)
from alert_camera import LatestFrame, camera_stream
from drivers import Display, EnvironmentalSensor
from scent_model import ScentModel, ScentTrigger

# Confirm against your actual wiring.
NH3_VCC = 3.3
NH3_RL = 4700.0
MQ135_VCC = 5.0
MQ135_RL = None  # Actual module load resistor (ohms), if known.
MQ_DIVIDER = c.MQ_R_BOTTOM / (c.MQ_R_TOP + c.MQ_R_BOTTOM)
log = logging.getLogger('aiot')


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def safe_call(name, fn, *args):
    try:
        fn(*args)
    except Exception as exc:
        h.handle_error(name, exc)


def finite(value):
    value = float(value)
    return value if math.isfinite(value) else None


def gas_reading(raw, adc_v, supply, divider, load):
    adc_v = finite(adc_v)
    sensor_v = adc_v / divider if adc_v is not None else None
    # Valid for the standard unbuffered resistive sensor/load topology.
    valid = adc_v is not None and 0 < adc_v <= 3.3 and 0 < sensor_v < supply
    k = supply / sensor_v - 1 if valid else None
    return dict(timestamp=timestamp(), raw_adc=raw, adc_voltage_v=adc_v,
                voltage_v=sensor_v, supply_voltage_v=supply,
                rs_over_rl=k, estimated_rs_ohm=k * load if k is not None and load is not None else None)


def bme_reading(values):
    r = finite(values['gas_resistance_ohm'])
    return dict(timestamp=timestamp(),
                temperature_c=finite(values['temperature_c']),
                humidity_pct=finite(values['humidity_pct']),
                pressure_hpa=finite(values['pressure_hpa']),
                gas_resistance_ohm=r)


def camera_worker(stop, backend, device, latest_frame):
    while not stop.is_set():
        try:
            with camera_stream(backend, device) as read_frame:
                next_frame = 0.0
                while not stop.is_set():
                    frame = read_frame()
                    now = time.monotonic()
                    if latest_frame is None and now < next_frame:
                        continue
                    captured_at = timestamp()
                    if latest_frame is not None:
                        latest_frame.publish(frame, captured_at, now)
                    if now >= next_frame:
                        safe_call('camera handler', h.handle_camera, frame, captured_at)
                        next_frame = now + 1 / c.CAMERA_HANDLER_HZ
        except Exception as exc:
            h.handle_error('camera', exc)
        finally:
            if latest_frame is not None:
                latest_frame.clear()
        stop.wait(2)


def start_audio(args, stop, failed, publish, *, alert_sink=None):
    from audio_driver import capture_worker, inference_worker

    pending = queue.Queue(maxsize=c.AUDIO_QUEUE_SIZE)
    device = args.audio_device if args.audio_device is not None else c.AUDIO_DEVICE
    if isinstance(device, str) and device.isdecimal():
        device = int(device)
    mock_audio = args.mock or args.mock_events
    ready = threading.Event()

    def capture():
        while not stop.is_set():
            if ready.wait(.2):
                capture_worker(stop, pending, device, mock_audio)
                return

    def process():
        classifier = detector = None
        if args.yamnet or args.mock_events:
            from event_detector import EventDetector
            from yamnet_model import MockYamnet, Yamnet

            classifier = MockYamnet() if args.mock_events else Yamnet()
            detector = EventDetector(hop_s=c.AUDIO_HOP_SECONDS,
                                     model='mock_yamnet' if args.mock_events else 'yamnet')
        ready.set()
        report = partial(h.report_event, synthetic=mock_audio, alert_sink=alert_sink)
        inference_worker(stop, pending, publish, h.handle_audio, classifier, detector, report)

    def guarded(target):
        try:
            target()
        except Exception:
            log.exception('Audio %s failed', target.__name__)
        finally:
            if not stop.is_set():
                failed.set()
                stop.set()

    workers = [
        threading.Thread(name='audio-processing', target=guarded, args=(process,), daemon=True),
        threading.Thread(name='audio-capture', target=guarded, args=(capture,), daemon=True),
    ]
    for worker in workers:
        worker.start()
    return workers


def acquisition(stop, args, get_audio, *, record_snapshot=None, scent_model=None, alert_sink=None,
                calibration=None, raw_only=False):
    if raw_only and (calibration is not None or scent_model is not None):
        raise ValueError('Raw-only acquisition cannot use calibration or a scent model.')
    if calibration is None and not raw_only:
        calibration = AirCalibration(args.baseline_samples, args.baseline_half_life, args.period)
    scent_trigger = ScentTrigger(scent_model) if scent_model is not None else None
    # An unbuffered MQ-135 output sees the divider in parallel with its load.
    mq_load = MQ135_RL
    if mq_load is not None:
        mq_load = 1 / (1 / mq_load + 1 / (c.MQ_R_TOP + c.MQ_R_BOTTOM))

    i2c = display = cloud = None
    try:
        if args.mock:
            def read_adc(name):
                raw = {'nh3': 5480, 'mq135': 4720}[name]
                return raw, raw * 4.096 / 32768

            def read_bme():
                return dict(temperature_c=22.0, humidity_pct=26.0,
                            pressure_hpa=1019.9, gas_resistance_ohm=24772)
        else:
            import board
            from adafruit_ads1x15.ads1115 import ADS1115
            from adafruit_ads1x15.analog_in import AnalogIn

            i2c = board.I2C()
            adc = ADS1115(i2c, address=c.ADC_ADDRESS, gain=c.ADC_GAIN, data_rate=c.ADC_DATA_RATE)
            channels = {'nh3': AnalogIn(adc, c.NH3_CHANNEL), 'mq135': AnalogIn(adc, c.MQ_CHANNEL)}

            def read_adc(name):
                channel = channels[name]
                raw = int(channel.value)
                return raw, float(channel.convert_to_voltage(raw))

            read_bme = EnvironmentalSensor(i2c).read
            if not args.no_oled:
                try:
                    display = Display(i2c)
                except Exception as exc:
                    h.handle_error('OLED initialization (continuing without display)', exc)

        if args.cloud:
            try:
                import server_client as cloud_client
                cloud = cloud_client
            except Exception:
                log.exception('Cloud telemetry startup failed; environmental sampling continues')

        sources = (
            ('nh3', lambda: gas_reading(*read_adc('nh3'), NH3_VCC, 1.0, NH3_RL), h.handle_nh3),
            ('mq135', lambda: gas_reading(*read_adc('mq135'), MQ135_VCC, MQ_DIVIDER, mq_load), h.handle_mq135),
            ('bme688', lambda: bme_reading(read_bme()), h.handle_bme688),
        )
        readings = {}
        previous_state = None
        next_sample = next_display = time.monotonic()
        while not stop.is_set():
            now = time.monotonic()
            if now >= next_sample:
                next_sample = now + args.period
                for name, read, _ in sources:
                    try:
                        readings[name] = read()
                    except Exception as exc:
                        log.exception('%s read failed', name)
                        readings[name] = dict(timestamp=timestamp(), status='read_error', error=str(exc))
                calibration_info = (raw_status(readings) if raw_only else calibration.update(readings, now))
                if calibration_info != previous_state:
                    sensors = ', '.join(calibration_info['sensors'])
                    log.info('Air calibration %s%s', calibration_info['state'],
                             f' ({sensors})' if sensors else '')
                    previous_state = calibration_info
                for name, _, handle in sources:
                    reading = readings[name]
                    if reading['status'] == 'read_error':
                        continue
                    if record_snapshot is None:
                        safe_call(f'{name} handler', handle, dict(reading))
                    if cloud is not None and reading['status'] != 'invalid_reading':
                        safe_call(f'queue {name} telemetry', getattr(cloud, f'send_{name}'), dict(reading))
                snapshot = dict(type='environmental_snapshot', timestamp=timestamp(),
                                air_calibration=calibration_info, **readings)
                scent = scent_trigger.update(snapshot, now) if scent_trigger is not None else None
                if scent is not None:
                    snapshot['scent'] = scent
                audio = get_audio()
                if audio is not None:
                    snapshot['microphone'] = audio
                if record_snapshot is None:
                    safe_call('sensor fusion handler', h.handle_sensor_fusion, snapshot)
                    if (scent is not None and scent['label'] in c.CONCERNING_SCENTS
                            and scent['label'] not in ('normal', 'unknown')):
                        h.report_alert('scent', scent['label'], scent['event_id'], snapshot['timestamp'],
                                       synthetic=args.mock, alert_sink=alert_sink,
                                       evidence=dict(model='nearest_centroid', distance=scent['distance'],
                                                     window_samples=scent['window_samples'],
                                                     trigger_sensor=scent['trigger_sensor']))
                else:
                    record_snapshot(snapshot)

            now = time.monotonic()
            wake_at = next_sample
            if display is not None:
                if now >= next_display:
                    visible = readings.copy()
                    audio = get_audio()
                    if audio is not None:
                        visible['microphone'] = audio
                    safe_call('OLED update', display.update, visible)
                    next_display = now + c.DISPLAY_PERIOD
                wake_at = min(wake_at, next_display)
            stop.wait(max(0, wake_at - time.monotonic()))
    finally:
        if display is not None:
            safe_call('OLED shutdown', display.close)
        if i2c is not None:
            i2c.deinit()
        if cloud is not None:
            cloud.client.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mock', action='store_true', help='Use synthetic sensor readings and audio')
    parser.add_argument('--no-camera', action='store_true')
    parser.add_argument('--camera-backend', choices=('uvc', 'picamera2'), default='uvc',
                        help='USB webcam (default) or Raspberry Pi ribbon camera')
    parser.add_argument('--camera-device', default=str(c.CAMERA_DEVICE),
                        help='Camera index or a /dev/video path for USB webcams')
    parser.add_argument('--alert-photos', action='store_true',
                        help='Save a JPEG with Firestore alerts, including in audio-only mode')
    parser.add_argument('--no-oled', action='store_true')
    parser.add_argument('--no-live-data', action='store_true',
                        help='Hide routine audio and air readings in the terminal. Warmup, events, and diagnostics still print.')
    parser.add_argument('--seconds', type=float, default=0, help='0 runs continuously')
    parser.add_argument('--period', type=float, default=c.GAS_PERIOD)
    add_calibration_args(parser)
    parser.add_argument('--calibration-file', type=Path,
                        help='Saved air reference JSON (default chosen for the selected model and mock mode)')
    parser.add_argument('--session-calibration', action='store_true', help='Opt into legacy startup/adaptive calibration instead of loading saved references')
    parser.add_argument('--cloud', action='store_true', help='Queue environmental data to server_client')
    parser.add_argument('--firestore-project', help='Store alerts in this Firestore project')
    parser.add_argument('--device-id', default=gethostname(), help='Device identifier stored with Firestore alerts')
    parser.add_argument('--location', type=str.strip,
                        help='Installation location to attach to alerts, e.g. "Engineering lab, west door"')
    air_models = parser.add_mutually_exclusive_group()
    air_models.add_argument('--scent-model', type=Path, help='Legacy fixed-heater scent model JSON')
    air_models.add_argument('--profile-model', type=Path,
                            help='Heater-profile model JSON from BlockScope_retrain/train_scent.py')
    parser.add_argument('--profile-warmup-seconds', type=float,
                        help='Heater-profile warmup time (default 180, or 0 with --mock)')
    audio_mode = parser.add_mutually_exclusive_group()
    audio_mode.add_argument('--audio-only', action='store_true',
                            help='Skip I2C sensors and OLED. Camera runs only with --alert-photos.')
    audio_mode.add_argument('--no-audio', action='store_true', help='Skip USB microphone capture')
    parser.add_argument('--audio-device', help='PortAudio input device index or name')
    parser.add_argument('--list-audio', action='store_true', help='List PortAudio devices and exit')
    model_mode = parser.add_mutually_exclusive_group()
    model_mode.add_argument('--yamnet', action='store_true', help='Run pretrained YAMNet locally')
    model_mode.add_argument('--mock-events', action='store_true', help='Use synthetic audio and scripted scores')
    args = parser.parse_args()
    validate_calibration_args(parser, args)
    if not math.isfinite(args.period) or args.period <= 0:
        parser.error('period must be finite and positive')
    if not math.isfinite(args.seconds) or args.seconds < 0:
        parser.error('seconds must be finite and nonnegative')
    if args.no_audio and (args.yamnet or args.mock_events or args.audio_device is not None):
        parser.error('--no-audio cannot be combined with a device or classifier')
    if args.audio_only and (args.scent_model is not None or args.profile_model is not None):
        parser.error('Air models require environmental sampling')
    if args.profile_model is not None and args.session_calibration:
        parser.error('--profile-model requires a saved profile calibration')
    if args.profile_warmup_seconds is not None and (
            args.profile_model is None or not math.isfinite(args.profile_warmup_seconds)
            or args.profile_warmup_seconds < 0):
        parser.error('--profile-warmup-seconds requires --profile-model and a finite nonnegative value')
    if args.alert_photos and (args.no_camera or args.firestore_project is None):
        parser.error('--alert-photos requires --firestore-project and an enabled camera')
    camera_device = int(args.camera_device) if args.camera_device.isdecimal() else args.camera_device
    if args.camera_backend == 'picamera2' and not isinstance(camera_device, int):
        parser.error('--camera-backend picamera2 requires a numeric camera index')
    if args.firestore_project is not None and not re.fullmatch(r'[a-z][a-z0-9-]*', args.firestore_project):
        parser.error('--firestore-project must be a Google Cloud project ID')
    if not args.device_id.strip():
        parser.error('--device-id cannot be blank')
    if args.location is not None and not 1 <= len(args.location) <= 256:
        parser.error('--location must contain 1 to 256 characters')
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    h.show_live_data = not args.no_live_data
    if args.list_audio:
        import sounddevice as sd
        print(sd.query_devices())
        return 0
    scent_model = None
    if args.scent_model is not None:
        try:
            scent_model = ScentModel.load(args.scent_model.expanduser())
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            parser.error(f'Could not load scent model: {exc}')
        if args.period != scent_model.period_s:
            parser.error(f'Use --period {scent_model.period_s:g} to match the scent model recordings')

    calibration = profile_model = profile_reference = None
    if args.profile_model is not None:
        from blockscope_bme688_upgrade.record_profile import ROOT, load_model, load_reference
        from profile_monitor import monitor_profile

        reference_path = args.calibration_file or ROOT / (
            'profile_calibration.mock.json' if args.mock else 'profile_calibration.json')
        try:
            profile_model = load_model(args.profile_model)
            profile_reference = load_reference(reference_path.expanduser(), args.mock)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            parser.error(f'Cannot load profile model or calibration: {exc}')
        if not args.mock and profile_reference['calibration_id'] not in profile_model.model.get('calibration_ids', []):
            log.warning('This calibration was absent from training; validate predictions with fresh sessions.')
    elif not args.audio_only and not args.session_calibration:
        calibration_path = args.calibration_file or DEFAULT_CALIBRATION_FILE
        if args.mock and args.calibration_file is None:
            calibration_path = calibration_path.with_name('air_calibration.mock.json')
        try:
            calibration = AirCalibration.from_saved(load_calibration(calibration_path, mock=args.mock), args.period)
        except (OSError, ValueError) as exc:
            parser.error(f'Cannot load fixed-heater calibration: {exc}. Run record_air.py --legacy calibrate or use --session-calibration.')

    firestore_alerts = alert_sink = None
    latest_frame = LatestFrame() if args.alert_photos else None

    def queue_alert(alert, evidence):
        photo = None
        if latest_frame is not None and not alert['synthetic']:
            try:
                photo = latest_frame.photo()
                if photo is None:
                    log.info('No camera photo available for event %s', alert['event_id'])
            except Exception as exc:
                h.handle_error(f'camera photo for event {alert["event_id"]}', exc)
        firestore_alerts.enqueue(alert, evidence, photo=photo)

    if args.firestore_project is not None:
        try:
            from firestore_alerts import FirestoreAlerts
            firestore_alerts = FirestoreAlerts(args.firestore_project, args.device_id, location=args.location)
            alert_sink = queue_alert
        except ImportError as exc:
            parser.error(f'Install google-cloud-firestore to enable Firestore: {exc}')
        except (OSError, RuntimeError, sqlite3.Error, ValueError) as exc:
            parser.error(f'Could not initialize the Firestore queue: {exc}')

    stop, audio_stop, audio_failed = threading.Event(), threading.Event(), threading.Event()
    air_failed = threading.Event()
    workers = []
    timer = None
    latest_audio = None

    def stop_run():
        stop.set()
        audio_stop.set()

    def publish_audio(reading, captured_at):
        nonlocal latest_audio
        if args.mock or args.mock_events:
            reading['synthetic'] = True
        reading.pop('event_transitions', None)  # Transitions have a dedicated JSON record.
        latest_audio = captured_at, reading
        h.emit({'type': 'audio_reading', 'timestamp': str(captured_at), 'microphone': reading})

    def get_audio():
        audio = latest_audio
        if audio is not None and time.monotonic() - audio[0] <= c.AUDIO_STALE_SECONDS:
            return dict(audio[1])

    def run_air():
        try:
            if profile_model is not None:
                monitor_profile(stop, args, profile_model, profile_reference, get_audio, alert_sink)
            else:
                acquisition(stop, args, get_audio, scent_model=scent_model, alert_sink=alert_sink,
                            calibration=calibration)
        except Exception:
            log.exception('Air monitoring failed')
            air_failed.set()
        finally:
            stop_run()

    try:
        if not args.mock and not args.no_camera and (not args.audio_only or args.alert_photos):
            camera = threading.Thread(name='camera', target=camera_worker,
                                      args=(stop, args.camera_backend, camera_device, latest_frame), daemon=True)
            camera.start()
            workers.append(camera)
        if not args.no_audio:
            try:
                workers.extend(start_audio(args, audio_stop, audio_failed, publish_audio, alert_sink=alert_sink))
            except Exception:
                log.exception('Audio startup failed')
                audio_failed.set()
                audio_stop.set()
        if args.seconds > 0:
            timer = threading.Timer(args.seconds, stop_run)
            timer.start()
        if args.audio_only:
            audio_stop.wait()
        else:
            air = threading.Thread(name='air-monitor', target=run_air, daemon=True)
            air.start()
            workers.append(air)
            stop.wait()
    except KeyboardInterrupt:
        log.info('Stopping')
    finally:
        stop_run()
        if timer is not None:
            timer.cancel()
        for worker in workers:
            worker.join(timeout=3)
            if worker.is_alive():
                log.warning('%s did not stop within 3 seconds', worker.name)
        if firestore_alerts is not None:
            firestore_alerts.close()
    return int(air_failed.is_set() or (args.audio_only and audio_failed.is_set()))


if __name__ == '__main__':
    raise SystemExit(main())
