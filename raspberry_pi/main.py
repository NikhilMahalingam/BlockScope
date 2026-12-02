"""Continuous sensor acquisition on Raspberry Pi 5. Ctrl+C stops cleanly."""
import argparse
import logging
import math
import threading
import time
from datetime import datetime, timezone
import config as c
import handlers as h
from drivers import AnalogSensors, EnvironmentalSensor, Display, microphone_features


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
    def read_microphone(self):
        time.sleep(c.MIC_WINDOW)
        return microphone_features([1.65 + .02 * math.sin(i / 3) for i in range(60)], c.MIC_WINDOW)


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


def acquisition(stop, mock=False, no_oled=False):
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
        ('microphone', c.MIC_PERIOD, analog.read_microphone, h.handle_microphone),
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
            if display is not None and now >= next_display:
                safe_call('OLED update', display.update, latest)
                next_display = now + c.DISPLAY_PERIOD
            if now >= next_fusion:
                snapshot = {key: dict(value) for key, value in latest.items()}
                safe_call('sensor fusion handler', h.handle_sensor_fusion, snapshot)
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
    parser.add_argument('--seconds', type=float, default=0, help='Optional finite run duration for testing')
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    stop = threading.Event()
    camera = None
    timer = None
    try:
        if args.seconds > 0:
            timer = threading.Timer(args.seconds, stop.set)
            timer.start()
        if not args.mock and not args.no_camera:
            import cv2  # fail early if missing
            camera = threading.Thread(target=camera_worker, args=(stop,), daemon=True)
            camera.start()
        acquisition(stop, args.mock, args.no_oled)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        if timer:
            timer.cancel()
        if camera:
            camera.join(timeout=3)
            if camera.is_alive():
                logging.warning('Camera driver did not stop within 3 seconds')


if __name__ == '__main__':
    main()
