"""Environmental telemetry + independent USB audio workers for aiot_events."""
import argparse
import json
import logging
import math
import queue
import statistics
import threading
import time
from datetime import datetime, timezone

# Confirm against your actual wiring.
NH3_VCC = 3.3
NH3_RL = 4700.0
MQ135_VCC = 5.0
MQ135_RL = None  # Actual module load resistor (ohms), if known.
R1, R2 = 10000.0, 15000.0
DIVIDER = R2 / (R1 + R2)
LSB = 4.096 / 32768
ADC_ADDRESS = 0x48
PRINT_LOCK = threading.Lock()
log = logging.getLogger('aiot')


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def emit(record):
    with PRINT_LOCK:
        print(json.dumps(record, allow_nan=False, default=str), flush=True)


def finite(value):
    value = float(value)
    return value if math.isfinite(value) else None


class Baseline:
    def __init__(self, samples):
        self.samples = []
        self.target = samples
        self.reference = None

    def response(self, value):
        if value is None or not math.isfinite(value) or value <= 0:
            return None, None, 'invalid_reading'
        if self.reference is None:
            self.samples.append(value)
            if len(self.samples) < self.target:
                return None, None, 'collecting_baseline'
            self.reference = statistics.median(self.samples)
        ratio = self.reference / value
        return ratio, 100 * (1 - value / self.reference), 'ready'


def gas_reading(raw, supply, divider, load, baseline):
    raw = int(raw)
    adc_v = raw * LSB
    sensor_v = adc_v / divider
    # Valid for the standard unbuffered resistive sensor/load topology.
    valid = 0 < adc_v <= 3.3 and 0 < sensor_v < supply
    k = supply / sensor_v - 1 if valid else None
    response, change, status = baseline.response(k)
    return dict(timestamp=timestamp(), raw_adc=raw, adc_voltage_v=adc_v,
                voltage_v=sensor_v, supply_voltage_v=supply,
                rs_over_rl=k, estimated_rs_ohm=k * load if k is not None and load is not None else None,
                baseline_rs_over_rl=baseline.reference,
                gas_response=response, resistance_decrease_pct=change,
                status=status)


def bme_reading(values, baseline):
    r = finite(values['gas_resistance_ohm'])
    response, change, status = baseline.response(r)
    return dict(timestamp=timestamp(),
                temperature_c=finite(values['temperature_c']),
                humidity_pct=finite(values['humidity_pct']),
                pressure_hpa=finite(values['pressure_hpa']),
                gas_resistance_ohm=r,
                baseline_gas_resistance_ohm=baseline.reference,
                gas_response=response, resistance_decrease_pct=change,
                status=status)


def start_audio(args, stop):
    from audio_driver import capture_worker, inference_worker
    import config as c
    pending = queue.Queue(maxsize=c.AUDIO_QUEUE_SIZE)
    device = args.audio_device if args.audio_device is not None else c.AUDIO_DEVICE
    if isinstance(device, str) and device.isdecimal():
        device = int(device)

    def publish(reading, captured_at):
        try:
            emit({'type': 'audio_reading', 'timestamp': str(captured_at),
                  'microphone': reading})
        except (TypeError, ValueError):
            log.exception('Could not serialize audio reading')

    def handle_audio(waveform, sample_rate, captured_at):
        # Hook for local processing or an explicitly configured stream sink.
        # Raw sound is not transmitted or recorded by this program.
        return {}

    def process():
        classifier = None
        if args.yamnet:
            from yamnet_model import Yamnet, MockYamnet
            classifier = MockYamnet() if args.mock else Yamnet()
        if not stop.is_set():
            inference_worker(stop, pending, publish, handle_audio, classifier)

    def guarded(name, target, *params):
        try:
            target(*params)
            if not stop.is_set():
                log.error('%s stopped unexpectedly; environmental sampling continues', name)
        except Exception:
            log.exception('%s failed; environmental sampling continues', name)
        finally:
            stop.set()

    workers = [threading.Thread(name='audio-capture', target=guarded,
                                args=('Audio capture', capture_worker, stop, pending, device, args.mock), daemon=True),
               threading.Thread(name='audio-processing', target=guarded,
                                args=('Audio processing', process), daemon=True)]
    for worker in workers:
        worker.start()
    return workers


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds', type=float, default=0, help='0 runs continuously')
    parser.add_argument('--period', type=float, default=1.0)
    parser.add_argument('--baseline-samples', type=int, default=30)
    parser.add_argument('--audio-device', default=None)
    parser.add_argument('--no-audio', action='store_true')
    parser.add_argument('--yamnet', action='store_true', help='Enable optional local sound classification')
    parser.add_argument('--cloud', action='store_true', help='Queue environmental data to existing server_client')
    parser.add_argument('--mock', action='store_true')
    parser.add_argument('--list-audio', action='store_true')
    args = parser.parse_args()
    if args.list_audio:
        import sounddevice as sd
        print(sd.query_devices())
        return
    if args.period <= 0 or args.seconds < 0 or args.baseline_samples < 1:
        parser.error('period and baseline samples must be positive; seconds must be nonnegative')
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    baselines = {name: Baseline(args.baseline_samples) for name in ('nh3', 'mq135', 'bme688')}
    # If the MQ-135 AO is unbuffered, the divider loads the module output.
    mq_load = None if MQ135_RL is None else 1 / (1 / MQ135_RL + 1 / (R1 + R2))
    audio_stop = threading.Event()
    workers = []
    i2c = None
    cloud = None
    try:
        if not args.mock:
            import board
            import busio
            from adafruit_ads1x15.ads1115 import ADS1115
            from adafruit_ads1x15.analog_in import AnalogIn
            from drivers import EnvironmentalSensor
            i2c = busio.I2C(board.SCL, board.SDA)
            adc = ADS1115(i2c, address=ADC_ADDRESS, gain=1, data_rate=128)
            nh3 = AnalogIn(adc, 0)
            mq135 = AnalogIn(adc, 1)
            bme = EnvironmentalSensor(i2c)
        if args.cloud:
            import server_client as cloud
        if not args.no_audio:
            try:
                workers = start_audio(args, audio_stop)
            except Exception:
                log.exception('Audio startup failed; environmental sampling continues')
                audio_stop.set()

        start = time.monotonic()
        next_sample = start
        while not args.seconds or time.monotonic() - start < args.seconds:
            readings = {}
            sources = {
                'nh3': lambda: gas_reading(5480 if args.mock else nh3.value, NH3_VCC, 1.0, NH3_RL, baselines['nh3']),
                'mq135': lambda: gas_reading(4720 if args.mock else mq135.value, MQ135_VCC, DIVIDER, mq_load, baselines['mq135']),
                'bme688': lambda: bme_reading({'temperature_c': 22.0, 'humidity_pct': 26.0, 'pressure_hpa': 1019.9, 'gas_resistance_ohm': 24772} if args.mock else bme.read(), baselines['bme688']),
            }
            for name, read in sources.items():
                try:
                    readings[name] = read()
                except Exception as exc:
                    log.exception('%s read failed', name)
                    readings[name] = {'timestamp': timestamp(), 'status': 'read_error', 'error': str(exc)}
            emit({'type': 'environmental_snapshot', 'timestamp': timestamp(), **readings})
            if cloud is not None:
                for name, reading in readings.items():
                    if reading['status'] in ('read_error', 'invalid_reading'):
                        continue
                    try:
                        getattr(cloud, 'send_' + name)(reading)
                    except Exception:
                        log.exception('Could not queue %s telemetry', name)
            next_sample += args.period
            now = time.monotonic()
            if next_sample < now:
                next_sample = now + args.period
            delay = next_sample - now
            if args.seconds:
                delay = min(delay, max(0, start + args.seconds - now))
            time.sleep(delay)
    except KeyboardInterrupt:
        log.info('Stopping')
    finally:
        audio_stop.set()
        for worker in workers:
            worker.join(timeout=3)
        if i2c is not None:
            i2c.deinit()
        if cloud is not None:
            cloud.client.close()


if __name__ == '__main__':
    main()
