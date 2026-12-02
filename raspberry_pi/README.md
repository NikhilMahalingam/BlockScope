# AIoT final project — Raspberry Pi 5

## Wiring (power OFF before connecting)

Use physical pin numbers on the Raspberry Pi header. Power the Pi from a suitable USB-C supply (official 27W recommended). Distribute power and ground with a breadboard or terminal board. Keep all ground returns common; route MQ-135 heater return away from sensitive analog inputs. Keep I2C leads short. Multiple breakout pull-ups are in parallel; if communication is unreliable, check effective pull-up resistance and remove redundant pull-ups as needed.

| Device                  | Device pin       | Connection                                              |
| ----------------------- | ---------------- | ------------------------------------------------------- |
| ADS1115                 | VDD/VCC          | Pi pin 1 (3.3 V)                                        |
| ADS1115                 | GND              | Pi pin 6 (GND)                                          |
| ADS1115                 | SDA              | Pi pin 3 (GPIO2)                                        |
| ADS1115                 | SCL              | Pi pin 5 (GPIO3)                                        |
| ADS1115                 | ADDR             | GND (0x48)                                              |
| ADS1115                 | ALRT/RDY, A2, A3 | Unconnected                                             |
| BME688                  | VIN              | 3.3 V                                                   |
| BME688                  | GND              | GND                                                     |
| BME688                  | SDA/SDI          | Pi pin 3                                                |
| BME688                  | SCL/SCK          | Pi pin 5                                                |
| BME688                  | Other SPI pins   | Unconnected; factory I2C default 0x77                   |
| OLED FeatherWing 128x32 | 3V               | 3.3 V                                                   |
| OLED                    | GND              | GND                                                     |
| OLED                    | SDA              | Pi pin 3                                                |
| OLED                    | SCL              | Pi pin 5                                                |
| OLED                    | Other pins       | Unconnected                                             |
| SEN0567                 | VCC              | 3.3 V                                                   |
| SEN0567                 | GND              | GND                                                     |
| SEN0567                 | A                | ADS1115 A0                                              |
| MQ-135 module           | VCC              | Pi pin 2 (5 V)                                          |
| MQ-135                  | GND              | GND                                                     |
| MQ-135                  | AO               | 10k resistor to ADS1115 A1; 15k resistor from A1 to GND |
| MQ-135                  | DO               | Unconnected (potentially 5 V)                           |
| USB microphone          | USB              | Pi USB port (remove MAX4466 entirely)                   |
| UVC camera              | USB              | Pi USB port                                             |

MQ135 divider: AO ---- 10k ----+---- A1; from + connect 15k to GND. Optional 100 nF capacitor from A1 to GND. Use 1% resistors; nominal divider ratio 0.6, 5 V -> 3 V. Never connect 5 V to ADC inputs or Pi GPIO. Divider may load the analog output if the module has high output impedance; measure the actual output under load, and use a unity-gain buffer if needed. Verify module pin labels and voltages with a multimeter before connecting. Do not assume clone board pin order. The ADC PGA range is not the permitted pin voltage range. Keep all inputs 0–3.3 V.

## Raspberry Pi OS setup

```sh
sudo apt update
sudo apt install -y python3-venv python3-opencv i2c-tools v4l-utils libportaudio2 alsa-utils python3-numpy python3-scipy
sudo raspi-config
# Interface Options -> I2C -> Enable; reboot if prompted.
i2cdetect -y 1
v4l2-ctl --list-devices
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
pip install -r requirements.txt
arecord -l
python main.py --list-audio
python main.py --audio-device 2  # example only: use the actual input index
```

I2C scan should show 3c, 48 and 77 (BME alternative 76 if reconfigured). If BME is 76, change config.py. Camera index 0 may not be correct; use v4l2-ctl and edit CAMERA_DEVICE (prefer a stable /dev/v4l/by-id path if available). If permissions fail, check membership in i2c and video groups. UVC format, resolution and frame rate depend on the camera; the code requests 640x480 at 10 fps and calls the camera handler at up to 2 Hz. Change config.py to request 1920x1080 if needed.

## Run and debug

```sh
python main.py --mock --seconds 5  # synthetic data; requires NumPy and SciPy
python main.py --no-camera       # no camera
python main.py --no-audio        # no microphone
python main.py --no-oled         # no display
python main.py --seconds 10      # finite test
```

Ctrl+C stops acquisition. Missing ADC or BME at startup is a fatal wiring/configuration error. Runtime sensor read errors are reported, and the failed reading is removed from the latest snapshot until a successful read. OLED is optional; camera retries failures. Camera capture can block inside its OS driver; shutdown is best effort for that thread. No camera frames are saved or sent by default.

## Code layout

- `config.py`: addresses, channels, divider and target rates.
- `drivers.py`: I2C hardware driver wrappers
- `audio_driver.py`: USB capture, rolling windows, resampling and separate processing worker.
- `yamnet_model.py`: optional local TensorFlow Hub classifier (not required for normal operation).
- `main.py`: serial I2C scheduling, camera capture thread, mock mode, shutdown.
- `handlers.py`: fill in hooks for each individual sensor, camera frame, sensor fusion, and errors. Default fusion handler prints timestamped JSON to stdout. Camera callback receives a BGR ndarray and UTC timestamp separately, not in the numeric fusion snapshot. Synchronize by timestamp if fusing modalities.
- `event_config.py`: score thresholds and persistence.
- `event_detector.py`: independent temporal state machines.
- `demo_events.jsonl`: synthetic event reports; not real measurements.
- `test_events.py`: automated tests.

Target intervals: gas 1 s, BME 2 s, display 2 s, numeric fusion 1 s, audio windows 0.975 s with 0.48 s hop. The capture worker tries 16 kHz first, then device default, 48 kHz or 44.1 kHz, and can average stereo to mono. The processing worker resamples each overlapping window to 16 kHz with an anti-aliasing filter, computes dBFS and peak, and invokes `handle_audio(waveform, sample_rate, timestamp)`. Waveform is a float32 NumPy array of shape (15600,) in [-1,1]; timestamps are approximate UTC window-end times. Audio and camera workers are independent of I2C. A bounded queue drops the oldest pending audio window if processing falls behind; input overflow resets the rolling window. No raw audio is recorded or transmitted by default. The fusion snapshot includes the latest processed audio features, not raw waveform. dBFS is digital amplitude, not calibrated sound pressure level. Select your USB mic explicitly if the default input is not correct.

## Optional sound classification

The default handler is a placeholder. For a full pretrained model, an optional YAMNet adapter is included. On a compatible 64-bit OS/Python environment with TensorFlow wheels available:

```sh
pip install tensorflow tensorflow-hub
python main.py --audio-device 2 --yamnet  # replace 2 with your input index
```

The model is downloaded on first startup from TensorFlow Hub. The classifier evaluates all 521 scores by exact class label. Top five scores are included in the microphone dictionary for debugging, alongside active events and transitions. Scores are not calibrated probabilities. Inference runs locally in the processing worker. No raw audio is sent to the model host. TensorFlow installation and actual model inference have not been tested on the Pi; compatibility and real-time throughput depend on your OS, Python version, and workload. For a custom model, edit `handle_audio` in handlers.py; return a JSON-serializable dictionary to include its result in the fusion snapshot. Do not block indefinitely in handlers. Use `--no-audio` if troubleshooting other sensors. Mock mode tests the resampling and dispatch using synthetic audio, not actual microphone acquisition or recognition.

## Event detection (v3)

```sh
python -m unittest -v test_events
python main.py --mock-events --audio-only --seconds 12
python main.py --list-audio
python main.py --audio-device 2 --yamnet --audio-only
python main.py --audio-device 2 --yamnet
```

`--audio-only` skips hardware initialization for other sensors. `--mock-events` uses scripted scores (not actual model inference) and synthetic audio. `--yamnet` loads the local model; first download requires connectivity. This version uses the full TensorFlow Hub runtime, not LiteRT. Check compatibility with your 64-bit OS and Python version. No model weights bundled.

Events are emitted as JSON lines to stdout immediately via `handlers.report_event`, independently of the 1 Hz sensor fusion snapshots. Each rule has a start threshold, minimum span between consecutive high-score window ends, release threshold and release time. A transient triggers on the first high score; sustained events need consecutive high-scoring windows spanning the requested interval. For a 2 s rule, six high windows at 0.48 s hop span 2.4 s. Overlapping windows do not count as independent sounds. The state machine reports a single detected transition per episode and rearms after scores stay below the release threshold for 0.96 s. An ended transition uses the same event ID. End records report the elapsed observation span including release delay, not the physical sound duration. Multiple event categories can be active concurrently, including overlapping labels for the same real sound. A siren is grouped with subtype candidates to prevent parent/child duplicate reports. Subtype callbacks run on detection only when a subtype score reaches the siren threshold; this is not a confirmed vehicle identity.

Capture sequence numbers and monotonic timestamps reset persistence on dropped windows, device reconnect or overflow. If the queue stays empty without processed audio for >2 s, active events are closed with `audio_unavailable`. A blocking inference/handler may delay that check; keep handlers fast. The bounded queue may drop old windows if processing is too slow. Inference is local; raw audio is not saved or sent by default. A JSON report is an unverified acoustic classification, not proof of a real emergency. Use human review and corroboration; no automatic emergency dispatch. Start with labeled recordings at safe playback volumes and include everyday negative examples, TV audio, fireworks and doors. Tune thresholds, persistence, and release using representative recordings. A crash sound is not a verified car accident. Yelling alone is not proof of distress. The detector cannot determine whether sound comes from a recording or a real event.

## Measurement caveats

- SEN0567 is qualitative, not calibrated ppm. MQ135 is cross-sensitive and needs burn-in (manufacturer standard preheat >48 h), stable heater supply, and calibration. Do not use as a safety alarm. BME688 reads raw gas resistance, not VOC ppm, and this simple BME680-compatible driver uses a fixed heater profile, not BME688 AI Studio heater scans. Temperature may be biased by nearby heat sources. Keep sensors exposed to ventilation and away from the Pi and MQ heater.
- Power-on validation and actual Raspberry Pi testing are still required. Python syntax, mock scheduler, and 48 kHz to 16 kHz window processing were tested on a development host only.

## Photos

![alt text](image.png)
![alt text](image-1.png)
![alt text](image-2.png)

## References

- https://wiki.dfrobot.com/sen0567/
- https://www.ti.com/product/ADS1115
- https://learn.adafruit.com/adafruit-4-channel-adc-breakouts/python-circuitpython
- https://www.adafruit.com/product/5046
- https://learn.adafruit.com/adafruit-bme680-humidity-temperature-barometic-pressure-voc-gas/python-circuitpython
- https://learn.adafruit.com/adafruit-oled-featherwing/pinouts
- https://www.winsen-sensor.com/manual/mq135.html
- https://python-sounddevice.readthedocs.io/en/latest/api/streams.html
- https://www.tensorflow.org/hub/tutorials/yamnet
- https://www.raspberrypi.com/documentation/computers/raspberry-pi.html
