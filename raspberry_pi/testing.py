#!/usr/bin/env python3
"""Independent component diagnostics for AIoT v3. Run beside config.py.

Examples: python testing.py; python testing.py nh3; python testing.py mic --audio-device 2
All output is local. --mock uses synthetic values, not hardware or recognition.
"""
import argparse
import logging
import queue
import threading
import time
from contextlib import contextmanager
from datetime import datetime

import config as c

TESTS = ('nh3', 'mq135', 'bme688', 'adc', 'mic', 'camera', 'oled', 'i2c')


def emit(message):
    print(f'[{datetime.now().strftime("%H:%M:%S")}] {message}', flush=True)


def loop(args, fn, period=None):
    period = args.interval if args.interval is not None else period
    start = time.monotonic()
    while not args.seconds or time.monotonic() - start < args.seconds:
        before = time.monotonic()
        fn()
        delay = max(0, period - (time.monotonic() - before))
        if args.seconds:
            delay = min(delay, max(0, args.seconds - (time.monotonic() - start)))
        time.sleep(delay)


@contextmanager
def bus():
    import board
    i2c = board.I2C()
    try:
        yield i2c
    finally:
        i2c.deinit()


def raw_voltage(channel):
    # Convert the SAME ADC reading, rather than acquiring a second sample.
    raw = int(channel.value)
    return raw, float(channel.convert_to_voltage(raw))


def analog_test(args):
    pins = {'nh3': [c.NH3_CHANNEL], 'mq135': [c.MQ_CHANNEL],
            'adc': args.channels if args.channels is not None else [c.NH3_CHANNEL, c.MQ_CHANNEL]}[args.component]
    def report(pin, raw, volts):
        message = f'AIN{pin}: raw={raw:6d} counts | ADC={volts:.5f} V ({volts*1000:.2f} mV)'
        if args.component == 'mq135':
            module = volts * (c.MQ_R_TOP + c.MQ_R_BOTTOM) / c.MQ_R_BOTTOM
            message += f' | MQ-135 AO ≈ {module:.4f} V ({module*1000:.1f} mV)'
        if volts < -0.02 or volts > 3.3:
            message += ' | WARNING: check input range/wiring immediately'
        emit(message)
    if args.component in ('nh3', 'mq135'):
        print('Gas concentration in ppm: unavailable without calibration. Allow sensor to stabilize.', flush=True)
    if args.component == 'adc':
        print('Only test connected channels or a channel tied to GND; floating inputs are meaningless.', flush=True)
    if args.mock:
        def read():
            for pin in pins:
                voltage = {0: 1.1, 1: 1.2, 2: 0., 3: 0.}.get(pin, 0.)
                full_scale = {2/3: 6.144, 1: 4.096, 2: 2.048, 4: 1.024, 8: .512, 16: .256}[c.ADC_GAIN]
                raw = min(32767, round(voltage * 32768 / full_scale))
                report(pin, raw, raw * full_scale / 32768)
        loop(args, read, 1.)
        return
    from adafruit_ads1x15.ads1115 import ADS1115
    from adafruit_ads1x15.analog_in import AnalogIn
    with bus() as i2c:
        adc = ADS1115(i2c, address=c.ADC_ADDRESS, gain=c.ADC_GAIN, data_rate=c.ADC_DATA_RATE)
        channels = {pin: AnalogIn(adc, pin) for pin in pins}
        def read():
            for pin, channel in channels.items():
                report(pin, *raw_voltage(channel))
        loop(args, read, 1.)


def bme_test(args):
    def report(t, h, p, r, raw):
        raw_text = ' | '.join(f'{k}={v if v is not None else "unavailable"}' for k,v in raw.items())
        emit('BME688 raw: ' + raw_text)
        print(f'  Temperature: {t:.2f} °C / {t*9/5+32:.2f} °F | Humidity: {h:.2f} %RH\n'
              f'  Pressure: {p:.2f} hPa / {p*100:.0f} Pa | Gas: {r:.0f} Ω / {r/1000:.2f} kΩ', flush=True)
    print('Raw fields use optional Adafruit driver internals; unavailable if the library changes.', flush=True)
    if args.mock:
        loop(args, lambda: report(23.,42.,1013.,45000.,dict(temp_adc=500000,humidity_adc=28000,pressure_adc=400000,gas_adc=600,gas_range=8)), 2.)
        return
    from drivers import EnvironmentalSensor
    with bus() as i2c:
        device = EnvironmentalSensor(i2c)
        s = device.sensor
        def read():
            values = device.read()
            raw = {name: getattr(s, attr, None) for name, attr in (
                ('temp_adc','_adc_temp'), ('humidity_adc','_adc_hum'),
                ('pressure_adc','_adc_pres'), ('gas_adc','_adc_gas'), ('gas_range','_gas_range'))}
            report(values['temperature_c'], values['humidity_pct'], values['pressure_hpa'], values['gas_resistance_ohm'], raw)
        loop(args, read, 2.)


def microphone_test(args):
    from audio_driver import capture_worker, inference_worker
    from yamnet_model import Yamnet, MockYamnet
    model = MockYamnet() if args.mock else Yamnet()
    device = args.audio_device if args.audio_device is not None else c.AUDIO_DEVICE
    if isinstance(device, str) and device.isdecimal():
        device = int(device)
    stop = threading.Event()
    pending = queue.Queue(maxsize=c.AUDIO_QUEUE_SIZE)
    def publish(reading, captured_at):
        predictions = reading.get('predictions', [])[:args.top]
        if predictions:
            emit(' | '.join(f'{p["label"]}: {p["score"]:.3f}' for p in predictions))
    workers = [threading.Thread(target=capture_worker, args=(stop,pending,device,args.mock), daemon=True),
               threading.Thread(target=inference_worker, args=(stop,pending,publish,lambda *_: None,model), daemon=True)]
    try:
        for worker in workers:
            worker.start()
        start = time.monotonic()
        while not stop.wait(.1):
            if args.seconds and time.monotonic()-start >= args.seconds:
                break
            if any(not w.is_alive() for w in workers):
                raise RuntimeError('Audio worker stopped unexpectedly')
    finally:
        stop.set()
        for worker in workers:
            if worker.ident is not None:
                worker.join(timeout=3)
                if worker.is_alive():
                    logging.warning('Audio worker did not stop within three seconds')


def camera_test(args):
    if args.mock:
        loop(args, lambda: emit('Camera 640x480 | measured FPS=10.0 | mean pixel BGR=(80,100,120) [synthetic]'), 1.)
        return
    import cv2
    device = args.camera_device if args.camera_device is not None else c.CAMERA_DEVICE
    if isinstance(device, str) and device.isdecimal():
        device = int(device)
    cap = cv2.VideoCapture(device, cv2.CAP_V4L2)
    try:
        if not cap.isOpened():
            raise RuntimeError(f'Cannot open camera {device}')
        cap.set(cv2.CAP_PROP_FRAME_WIDTH,c.CAMERA_WIDTH)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT,c.CAMERA_HEIGHT)
        cap.set(cv2.CAP_PROP_FPS,c.CAMERA_FPS)
        period = args.interval or 1.
        start = last = time.monotonic()
        count = 0
        while not args.seconds or time.monotonic()-start < args.seconds:
            ok, frame = cap.read()
            if not ok:
                raise RuntimeError('Camera frame capture failed')
            count += 1
            now = time.monotonic()
            if now-last >= period:
                h,w = frame.shape[:2]
                bgr = tuple(round(x,1) for x in cv2.mean(frame)[:3])
                emit(f'Camera {w}x{h} | measured FPS={count/(now-last):.2f} | mean pixel BGR={bgr} (0–255)')
                count, last = 0, now
            if args.preview:
                cv2.imshow('AIoT camera test (q to quit)',frame)
                if cv2.waitKey(1) & 0xff == ord('q'):
                    break
    finally:
        cap.release()
        if args.preview:
            cv2.destroyAllWindows()


def oled_test(args):
    patterns = ('all on', 'all off', 'checkerboard', 'text and border')
    index = 0
    def draw(d=None):
        nonlocal index
        pattern = patterns[index % len(patterns)]
        if d is not None:
            d.fill(0)
            if pattern == 'all on':
                d.fill(1)
            elif pattern == 'checkerboard':
                for y in range(0,32,4):
                    for x in range(0,128,4):
                        if (x//4+y//4)%2 == 0:
                            d.fill_rect(x,y,4,4,1)
            elif pattern == 'text and border':
                d.rect(0,0,128,32,1)
                d.text('AIoT OLED OK',10,6,1)
                d.text('128 x 32',28,18,1)
            d.show()
        emit(f'OLED pattern: {pattern} — verify visually')
        index += 1
    if args.mock:
        loop(args, draw, 2.)
        return
    from drivers import Display
    with bus() as i2c:
        display = Display(i2c)
        try:
            loop(args, lambda: draw(display.oled), 2.)
        finally:
            display.close()


def i2c_test(args):
    expected = {c.ADC_ADDRESS:'ADS1115',c.BME_ADDRESS:'BME688',c.OLED_ADDRESS:'OLED'}
    def show(addresses):
        emit('I2C: ' + (', '.join(f'0x{x:02X} ({expected.get(x,"other")})' for x in addresses) or 'no devices'))
        print('  Not found at configured address: ' + (', '.join(f'{v} (0x{k:02X})' for k,v in expected.items() if k not in addresses) or 'none'), flush=True)
    if args.mock:
        loop(args,lambda: show(sorted(expected)),2.)
        return
    with bus() as i2c:
        def scan():
            deadline = time.monotonic()+2
            while not i2c.try_lock():
                if time.monotonic() >= deadline:
                    raise RuntimeError('Could not lock I2C bus')
                time.sleep(.01)
            try:
                addresses = i2c.scan()
            finally:
                i2c.unlock()
            show(addresses)
        loop(args,scan,2.)


def main():
    p = argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('component',nargs='?',choices=TESTS)
    p.add_argument('--mock',action='store_true',help='Synthetic test only')
    p.add_argument('--seconds',type=float,default=0,help='0 = run until Ctrl+C')
    p.add_argument('--interval',type=float,help='Report interval for non-audio tests in seconds')
    p.add_argument('--channels',type=int,nargs='+',choices=range(4),help='ADC channels (default A0/A1 per config)')
    p.add_argument('--audio-device',help='PortAudio input device index or name')
    p.add_argument('--list-audio',action='store_true')
    p.add_argument('--top',type=int,choices=range(1,6),default=1,help='Print top N audio labels per window')
    p.add_argument('--camera-device',help='Video device index or /dev/videoX path')
    p.add_argument('--preview',action='store_true',help='Show camera video in a desktop window')
    args=p.parse_args()
    if args.seconds < 0 or (args.interval is not None and args.interval <= 0):
        p.error('seconds must be nonnegative and interval positive')
    logging.basicConfig(level=logging.INFO,format='%(levelname)s: %(message)s')
    try:
        if args.list_audio:
            import sounddevice as sd
            print(sd.query_devices())
            return 0
        if not args.component:
            print('AIoT component tests')
            for i,name in enumerate(TESTS,1):
                print(f'  {i}. {name}')
            choice=input('Select a component (number or name): ').strip().lower()
            if choice.isdecimal() and 1 <= int(choice) <= len(TESTS):
                choice=TESTS[int(choice)-1]
            if choice not in TESTS:
                p.error('Unknown component')
            args.component=choice
        if args.mock:
            print('MOCK MODE — synthetic readings/classifications only.',flush=True)
        dispatch = {'nh3':analog_test,'mq135':analog_test,'adc':analog_test,'bme688':bme_test,
                    'mic':microphone_test,'camera':camera_test,'oled':oled_test,'i2c':i2c_test}
        dispatch[args.component](args)
    except KeyboardInterrupt:
        print('\nTest stopped.',flush=True)
    except (Exception, EOFError) as exc:
        print(f'Test failed: {type(exc).__name__}: {exc}',flush=True)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
