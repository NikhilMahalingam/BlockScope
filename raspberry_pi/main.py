"""Continuous sensor acquisition on Raspberry Pi 5. Ctrl+C stops cleanly."""
import argparse
import logging
import queue
import threading
import time
from datetime import datetime, timezone
import config as c
import handlers as h
from drivers import AnalogSensors, EnvironmentalSensor, Display


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def safe_call(name, fn, *args):
    try:
        fn(*args)
    except Exception as exc:
        h.handle_error(name, exc)


class MockAnalog:
    def read_nh3(self):
        return {'voltage_v': 1.1}
    def read_mq135(self):
        return {'adc_voltage_v': 1.2, 'estimated_module_voltage_v': 2.0}


class MockBME:
    def read(self):
        return {'temperature_c': 23.0, 'humidity_pct': 42.0,
                'pressure_hpa': 1013.0, 'gas_resistance_ohm': 45000.0}


def camera_worker(stop):
    import cv2
    while not stop.is_set():
        cap = None
        try:
            cap = cv2.VideoCapture(c.CAMERA_DEVICE, cv2.CAP_V4L2)
            if not cap.isOpened():
                raise RuntimeError('Cannot open UVC camera')
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, c.CAMERA_WIDTH)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, c.CAMERA_HEIGHT)
            cap.set(cv2.CAP_PROP_FPS, c.CAMERA_FPS)
            next_frame = 0.0
            while not stop.is_set():
                ok, frame = cap.read()
                if not ok:
                    raise RuntimeError('Camera frame capture failed')
                now = time.monotonic()
                if now >= next_frame:
                    safe_call('camera handler', h.handle_camera, frame, timestamp())
                    next_frame = now + 1 / c.CAMERA_HANDLER_HZ
        except Exception as exc:
            h.handle_error('camera', exc)
        finally:
            if cap is not None:
                cap.release()
        stop.wait(2)


def acquisition(stop, mock=False, no_oled=False, get_audio=None):
    i2c = None
    if not mock:
        import board
        i2c = board.I2C()
    analog = MockAnalog() if mock else AnalogSensors(i2c)
    bme = MockBME() if mock else EnvironmentalSensor(i2c)
    display = None
    if not mock and not no_oled:
        try:
            display = Display(i2c)
        except Exception as exc:
            h.handle_error('OLED initialization (continuing without display)', exc)
    tasks = [
        ('nh3', c.GAS_PERIOD, analog.read_nh3, h.handle_nh3),
        ('mq135', c.GAS_PERIOD, analog.read_mq135, h.handle_mq135),
        ('bme688', c.BME_PERIOD, bme.read, h.handle_bme688),
    ]
    due = {name: 0.0 for name, *_ in tasks}
    latest = {}
    next_display = 0.0
    next_fusion = 0.0
    try:
        while not stop.is_set():
            for name, period, read, callback in tasks:
                now = time.monotonic()
                if now < due[name]:
                    continue
                try:
                    result = {'timestamp': timestamp(), **read()}
                    latest[name] = result
                    safe_call(name + ' handler', callback, dict(result))
                except Exception as exc:
                    latest.pop(name, None)  # never silently keep a failed reading
                    h.handle_error(name, exc)
                # Skip missed deadlines instead of building a backlog.
                due[name] = max(now + period, time.monotonic())
            now = time.monotonic()
            display_due = display is not None and now >= next_display
            fusion_due = now >= next_fusion
            if display_due or fusion_due:
                snapshot = latest.copy()
                audio = get_audio() if get_audio is not None else None
                if audio is not None:
                    snapshot['microphone'] = audio
                if display_due:
                    safe_call('OLED update', display.update, snapshot)
                    next_display = now + c.DISPLAY_PERIOD
                if fusion_due:
                    safe_call('sensor fusion handler', h.handle_sensor_fusion,
                              {key: dict(value) for key, value in snapshot.items()})
                    next_fusion = now + 1.0
            stop.wait(.005)
    finally:
        if display is not None:
            safe_call('OLED shutdown', display.close)
        if i2c is not None:
            i2c.deinit()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mock', action='store_true', help='Synthetic gas, environment and microphone; no camera/OLED')
    parser.add_argument('--no-camera', action='store_true')
    parser.add_argument('--no-oled', action='store_true')
    audio_mode = parser.add_mutually_exclusive_group()
    audio_mode.add_argument('--audio-only', action='store_true', help='Skip I2C sensors, OLED and camera')
    audio_mode.add_argument('--no-audio', action='store_true', help='Skip USB microphone capture')
    parser.add_argument('--audio-device', help='PortAudio input device index or name')
    parser.add_argument('--list-audio', action='store_true', help='List PortAudio devices and exit')
    model_mode = parser.add_mutually_exclusive_group()
    model_mode.add_argument('--yamnet', action='store_true', help='Run pretrained YAMNet locally')
    model_mode.add_argument('--mock-events', action='store_true', help='Use synthetic audio and scripted scores')
    parser.add_argument('--seconds', type=float, default=0, help='Optional finite run duration for testing')
    args = parser.parse_args()
    if args.no_audio and (args.yamnet or args.mock_events or args.audio_device is not None):
        parser.error('--no-audio cannot be combined with a device or classifier')
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')

    mock_audio = args.mock or args.mock_events
    if args.list_audio or (not args.no_audio and not mock_audio):
        try:
            import sounddevice as sd
        except (ImportError, OSError) as exc:
            parser.exit(1, f'Audio capture requires sounddevice and PortAudio: {exc}\n')
        if args.list_audio:
            print(sd.query_devices())
            return

    stop = threading.Event()
    workers = []
    timer = None
    latest_audio = None

    def publish_audio(reading, captured_at):
        nonlocal latest_audio
        if mock_audio:
            reading['synthetic'] = True
        if args.audio_only:
            h.handle_sensor_fusion({'microphone': reading})
        else:
            latest_audio = captured_at, reading

    def get_audio():
        audio = latest_audio
        if audio is not None and time.monotonic() - audio[0] <= c.AUDIO_STALE_SECONDS:
            return audio[1]

    try:
        if not args.no_audio:
            from audio_driver import capture_worker, inference_worker

            classifier = detector = None
            if args.yamnet or args.mock_events:
                from event_detector import EventDetector
                from yamnet_model import MockYamnet, Yamnet

                try:
                    classifier = MockYamnet() if args.mock_events else Yamnet()
                except (OSError, RuntimeError, ValueError) as exc:
                    parser.exit(1, f'YAMNet initialization failed: {exc}\n')
                detector = EventDetector(hop_s=c.AUDIO_HOP_SECONDS,
                                         model='mock_yamnet' if args.mock_events else 'yamnet')
            device = args.audio_device if args.audio_device is not None else c.AUDIO_DEVICE
            if isinstance(device, str) and device.isdecimal():
                device = int(device)
            pending = queue.Queue(maxsize=c.AUDIO_QUEUE_SIZE)
            workers.extend([
                threading.Thread(name='Audio processing', target=inference_worker,
                                 args=(stop, pending, publish_audio, h.handle_audio,
                                       classifier, detector, h.report_event), daemon=True),
                threading.Thread(name='Audio capture', target=capture_worker,
                                 args=(stop, pending, device, mock_audio), daemon=True),
            ])
        if not args.audio_only and not args.mock and not args.no_camera:
            import cv2  # fail early if missing
            workers.append(threading.Thread(name='Camera driver', target=camera_worker,
                                            args=(stop,), daemon=True))
        for worker in workers:
            worker.start()
        if args.seconds > 0:
            timer = threading.Timer(args.seconds, stop.set)
            timer.start()
        if args.audio_only:
            stop.wait()
        else:
            acquisition(stop, args.mock, args.no_oled, get_audio)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        if timer:
            timer.cancel()
        for worker in workers:
            if worker.ident is not None:
                worker.join(timeout=3)
                if worker.is_alive():
                    logging.warning('%s did not stop within 3 seconds', worker.name)


if __name__ == '__main__':
    main()
