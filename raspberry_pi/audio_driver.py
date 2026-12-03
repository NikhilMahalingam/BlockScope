"""USB capture and bounded asynchronous recognition dispatch; no audio files."""
import logging
import math
import queue
import time
from datetime import datetime, timezone

import numpy as np
from scipy.signal import resample_poly

import config as c


def offer_latest(q, item):
    try:
        q.put_nowait(item)
    except queue.Full:
        try:
            q.get_nowait()
        except queue.Empty:
            pass
        q.put_nowait(item)  # single producer
        logging.warning('Audio inference backlog: dropped oldest pending window')


def model_window(samples, rate):
    if rate != c.AUDIO_MODEL_RATE:
        g = math.gcd(rate, c.AUDIO_MODEL_RATE)
        samples = resample_poly(samples, c.AUDIO_MODEL_RATE // g, rate // g)
    target = round(c.AUDIO_WINDOW_SECONDS * c.AUDIO_MODEL_RATE)
    # Native 44.1 kHz rounding can add one sample after resampling.
    if len(samples) < target:
        samples = np.pad(samples, (0, target-len(samples)))
    return np.clip(samples[:target], -1, 1).astype(np.float32)


def choose_format(sd, device):
    info = sd.query_devices(device, 'input')
    default_rate = round(info['default_samplerate'])
    for rate in dict.fromkeys((c.AUDIO_MODEL_RATE, default_rate, 48000, 44100)):
        for channels in range(1, min(2, info['max_input_channels']) + 1):
            try:
                sd.check_input_settings(device=device, samplerate=rate,
                                        channels=channels, dtype='float32')
                return rate, channels
            except (ValueError, sd.PortAudioError):
                continue
    raise RuntimeError(f'No supported audio format for {info["name"]}')


def capture_worker(stop, pending, device=None, mock=False):
    """Read every hop, keeping a rolling window at capture rate."""
    seq = 0
    while not stop.is_set():
        seq += 1  # mark reconnect as a discontinuity
        try:
            if mock:
                rate, channels = 48000, 1
                stream = None
            else:
                import sounddevice as sd
                rate, channels = choose_format(sd, device)
                stream = sd.InputStream(device=device, samplerate=rate,
                                        channels=channels, dtype='float32')
            logging.info('Audio capture: %d Hz, %d channel(s)%s', rate, channels,
                         ' (synthetic)' if mock else '')
            hop = round(rate * c.AUDIO_HOP_SECONDS)
            size = round(rate * c.AUDIO_WINDOW_SECONDS)
            previous = np.empty(0, dtype=np.float32)
            offset = 0
            try:
                if stream is not None:
                    stream.start()
                while not stop.is_set():
                    if mock:
                        if stop.wait(hop / rate):
                            break
                        block = (0.05 * np.sin(2*np.pi*1000*(np.arange(hop)+offset)/rate)).astype(np.float32)
                        offset += hop
                        overflow = False
                    else:
                        block, overflow = stream.read(hop)
                        block = block.mean(axis=1, dtype=np.float32)
                    if overflow:
                        logging.warning('Audio input overflow: resetting window')
                        previous = np.empty(0, dtype=np.float32)
                        seq += 1
                        continue
                    previous = np.concatenate((previous, block))[-size:]
                    if len(previous) == size:
                        stamp = datetime.now(timezone.utc).isoformat()
                        seq += 1
                        offer_latest(pending, (previous.copy(), rate, stamp, time.monotonic(), seq))
            finally:
                if stream is not None:
                    stream.close()
        except Exception as exc:
            logging.warning('Audio capture failed: %s', exc)
        stop.wait(2)


def inference_worker(stop, pending, publish, handler, classifier=None, detector=None, event_handler=None):
    """Resample and call user/model handler outside capture and I2C threads."""
    def dispatch(transitions):
        for event in transitions:
            try:
                event_handler(event)
            except Exception:
                logging.exception('Event handler failed')

    while not stop.is_set():
        try:
            samples, rate, stamp, captured_at, seq = pending.get(timeout=.2)
        except queue.Empty:
            if (detector is not None and detector.last_t is not None
                    and time.monotonic() - detector.last_t > c.AUDIO_STALE_SECONDS):
                dispatch(detector.expire())
            continue
        try:
            waveform = model_window(samples, rate)
            rms = float(np.sqrt(np.mean(waveform**2)))
            reading = dict(timestamp=stamp, capture_sample_rate_hz=rate,
                           sample_rate_hz=c.AUDIO_MODEL_RATE,
                           sample_count=len(waveform), window_s=len(waveform)/c.AUDIO_MODEL_RATE,
                           rms_dbfs=20*math.log10(max(rms, 1e-8)),
                           peak=float(np.max(np.abs(waveform))))
            if classifier is not None:
                scores = classifier(waveform)
                reading['predictions'] = [{'label': k, 'score': v} for k,v in sorted(scores.items(), key=lambda kv: kv[1], reverse=True)[:5]]
                if detector is not None:
                    transitions = detector.update(scores, captured_at, stamp, seq)
                    reading['active_events'] = detector.active()
                    reading['event_transitions'] = transitions
                    dispatch(transitions)
            result = handler(waveform, c.AUDIO_MODEL_RATE, stamp)
            if result is not None:
                reading['handler_result'] = result  # must be JSON serializable
            publish(reading, captured_at)
        except Exception:
            logging.exception('Audio processing failed')
    if detector is not None:
        dispatch(detector.expire('shutdown'))
