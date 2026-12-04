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

Ctrl+C stops acquisition. Missing ADC or BME at startup is a fatal wiring/configuration error. Runtime sensor read errors appear as `read_error` in the environmental snapshot. Use `--period` to set the environmental sampling interval and `--baseline-samples` to set the number of valid startup readings used for each sensor's median baseline. Gas readings report raw ADC counts, voltage, and baseline-relative response when ready. The OLED is optional and camera capture retries failures. Camera shutdown is best effort if its OS driver blocks. The camera handler receives frames in memory.

## Calibrate the air sensors

Start each session in air that represents the usual background for that location. Allow the sensors to warm up first. After moving the Pi or after a major change in conditions, stop the process and start it again in representative air. Each run builds fresh references in memory. The live runner and recorder use the same calibration.

```sh
python main.py --no-audio --no-camera
```

Wait for `Air calibration tracking` before introducing a scent. Each sensor starts with a sliding window of 30 consecutive valid samples. Its gas readings must stay within 15% of the median, and the first and second half medians must agree within 5%. An unstable sensor keeps sampling while the others can report their results. The BME688 uses the same accepted window for temperature, relative humidity, pressure and gas resistance.

Each snapshot includes `air_calibration.state`. The `sensors` list identifies channels waiting for calibration, holding updates or reporting errors.

| State | Meaning |
| --- | --- |
| `collecting_baseline` | At least one sensor still needs a stable window. |
| `tracking` | All references follow slow changes. By default, a steady shift within the allowed range moves the baseline halfway in five minutes of continuous sampling. |
| `held` | A gas channel differs from its reference by more than 15%. All references pause while readings continue. Tracking resumes when all return within range. |
| `invalid_reading` | A missing or invalid sample pauses adaptation. Check individual sensor statuses. |
| `fixed` | Startup calibration succeeded and automatic updates are disabled. |

Raw readings are preserved. A gas response of 1 means the current value matches the local reference. BME688 `delta_temperature_c`, `delta_humidity_pct` and `delta_pressure_hpa` report current minus baseline in °C, percentage points and hPa. The corresponding `baseline_*` fields store the references. These features describe local conditions. They do not establish a physical correction for weather or a gas concentration.

Use `--baseline-half-life 0` to freeze the initial references during controlled scent tests. Small sustained changes can otherwise blend into the background. Use `--baseline-samples` to change the startup window. The stability and hold thresholds in `config.py` are experimental. An odor already present throughout calibration will be part of the reference.

## Record an air baseline

Run this on the Pi in its Python environment after the gas sensors have stabilized. Record in representative background air, before introducing a test scent.

```sh
python record_air_baseline.py --seconds 300
```

The script samples the NH3-sensitive sensor, MQ-135, and BME688 once per second by default. It writes one JSON line per snapshot to a new file under `~/blockscope-recordings/` and prints the path. Use `--output` to choose a new file or Ctrl+C to end the session early. Each row keeps the sensor readings, timestamps, and status fields and adds a label (default `normal`), a session ID, and `all_sensors_ready`. The latter becomes true when all three sensors have valid readings and their startup baselines are ready. Keep each session together when splitting training data. `--mock` produces explicitly synthetic rows for testing.

The recorder uses the air sensors only, so it can run while the audio-only runner loads YAMNet. Stop any full runner that is already polling the air sensors before starting the recorder. For normal training examples, select ready rows in the `tracking` or `fixed` state and review the session for unexpected odors. A held row can still have valid readings.

## Train and run the scent classifier

Start an independent recording in background air for each scent. When the recorder prints `Baseline ready`, introduce the sample. The recorder waits 15 seconds before applying the label. Adjust `--exposure-delay` for the sensor response, and keep the sample present while labeled rows are recorded. Scent recordings use a fixed local reference by default. Use the same sampling period across sessions.

```sh
python "$HOME/BlockScope/raspberry_pi/record_air_baseline.py" --label garbage --seconds 300
```

Sampling starts as soon as the script runs. The file includes calibration and settling readings with a `null` label so training can skip them. From another Python script, call `record_air_session("garbage", seconds=300)` from `record_air_baseline` to get the file path and sample counts. Use `--label trash` to match the current alert label for garbage.

Collect multiple independent sessions for `normal` and for each scent label, across different days and conditions. Place the resulting JSONL files under the training data directory without joining sessions. Run the trainer on the Pi or on a laptop with the same code and copy the resulting JSON to the Pi. The trainer needs `normal` and at least one scent, skips mock rows, and replays calibration for older recordings. It reports results on one held-out session per label when every label has at least two sessions, then fits the export on all available sessions.

```sh
python "$HOME/BlockScope/raspberry_pi/train_scent.py" "$HOME/BlockScope/data/air" --output "$HOME/scent-model.json"
python -u "$HOME/BlockScope/raspberry_pi/main.py" --no-audio --no-camera --scent-model "$HOME/scent-model.json"
```

The runner starts a scent episode when any gas channel reaches 15% deviation from its local reference and the deviation has increased by 12 percentage points within the last three samples. Five consecutive elevated readings supply the features for one prediction, which appears as `scent` in the environmental snapshot. The detector rearms after three samples with all gas channels within 7.5% of baseline. These starting thresholds are in `config.py`.

The model uses median gas responses on a log scale and median temperature, humidity and pressure offsets. It compares these six features to one centroid per label, with less weight on weather. It reports `unknown` when the nearest centroid is too far away or the closest two are too similar. The distance measures similarity in the model's feature space. The JSON contains feature scales, class centers and distance thresholds. For fixed-reference live tests, pass `--baseline-half-life 0`.

### Local alerts

An episode produces one JSON `alert` when its scent prediction matches a label in `CONCERNING_SCENTS` in `config.py`. The list includes `smoke`, `fuel`, `ammonia` and `trash`. Use `smoke` as the training label for smoke or burning odors. Each detected acoustic episode also produces one alert with the same event ID as its `acoustic_event`. Both alert types go to stdout and include the source, label, timestamp, event ID, and whether the input was synthetic.

To view both types after training a scent model, run:

```sh
python -u "$HOME/BlockScope/raspberry_pi/main.py" --no-camera --yamnet --audio-device 1 --scent-model "$HOME/scent-model.json" | grep --line-buffered '"type": "alert"'
```

## Store alerts in Firestore

The `block-scope` Google Cloud project uses the default Firestore Standard database in Native mode in `nam5`. The Pi creates one document in `events/{event_id}` for each real alert. The first successful write creates the collection. Both sound and scent events use the same schema.

| Field | Value |
| --- | --- |
| `event_id`, `device_id` | Episode ID and stable Pi identifier |
| `source`, `label` | `acoustic` or `scent`, plus the detected label |
| `detected_at`, `stored_at` | Firestore timestamps from the Pi and the database server |
| `status` | Initially `unverified` |
| `evidence` | Sound model label and score, or scent distance, window size, and trigger sensor |
| `photo` | Optional capture timestamp, dimensions, size, and photo document path |
| `schema_version`, `synthetic` | Format version and whether the alert came from a mock run |

Use `detected_at` to sort an event list. `stored_at` can be later when the Pi reconnects. The uploader stores pending alerts in SQLite under `~/.local/state/blockscope/` and retries in a background thread, including after restart. Using the alert ID as the document ID makes a repeated upload safe. Raw audio, sensor snapshots and mock alerts stay out of the cloud collection.

After syncing this code, activate the Pi's Python environment and install the Firestore client. For a development run, use Application Default Credentials from the Google Cloud CLI on the Pi. Sign in with an account that has Firestore write access in `block-scope`. [Google Cloud ADC sign-in](https://docs.cloud.google.com/sdk/gcloud/reference/auth/application-default/login)

```sh
python -m pip install google-cloud-firestore
gcloud auth application-default login --no-launch-browser --project=block-scope
```

For unattended deployment, configure a dedicated device identity with the Firestore document-create permission. The server client uses IAM. If using a service account JSON file, keep it outside the repository and point `GOOGLE_APPLICATION_CREDENTIALS` at the protected file. [Firestore IAM permissions](https://docs.cloud.google.com/firestore/native/docs/security/iam)

Start with sound only:

```sh
python -u "$HOME/BlockScope/raspberry_pi/main.py" --audio-only --yamnet --audio-device 1 --firestore-project block-scope --device-id pi_001
```

For both sources, replace `--audio-only` with `--no-camera --scent-model "$HOME/scent-model.json"`. Check the `events` collection in the Cloud Console after the first alert.

Use the [React alert dashboard](../dashboard/README.md) to view and filter those alerts from your laptop.

To test synthetic uploads, point `FIRESTORE_EMULATOR_HOST` at a running Firestore emulator, use its project ID in `--firestore-project`, and run with `--audio-only --mock-events --seconds 10`. Emulator uploads use a separate local queue. [Connect to the Firestore Emulator](https://firebase.google.com/docs/emulator-suite/connect_firestore)

### Attach camera photos to alerts

Add `--alert-photos` to save one JPEG for each real sound or scent alert. To test with sound and a ribbon-connected Raspberry Pi Camera Module, install Picamera2 and run this in the Pi's activated environment:

```sh
sudo apt install -y python3-picamera2 --no-install-recommends
python -u "$HOME/BlockScope/raspberry_pi/main.py" --audio-only --yamnet --audio-device 1 --camera-backend picamera2 --alert-photos --firestore-project block-scope --device-id pi_001
```

Picamera2 must be visible in the Pi's virtual environment. The Raspberry Pi OS package is available to a virtual environment created with `--system-site-packages`. For a USB webcam, omit `--camera-backend picamera2` and pass `--camera-device` if the camera uses a different index or device path. To enable both alert sources, replace `--audio-only` with `--scent-model "$HOME/scent-model.json"`.

When an alert is raised, the runner uses the newest frame from the previous two seconds. JPEGs are capped at 256 KiB. If the camera is unavailable, the Pi still stores the alert. The event's `photo` field points to `events/{event_id}/photos/snapshot`, which stores the JPEG as Firestore bytes. In the Firestore console, open the event document, choose its `photos` subcollection, and open `snapshot`. If Wi-Fi drops, the alert and photo retry together from the local queue.

## Code layout

- `config.py`: addresses, channels, divider and target rates.
- `air_calibration.py` computes local references and relative readings for the air sensors.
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

On a 64-bit OS with compatible [TensorFlow wheels](https://www.tensorflow.org/install/pip), run these commands from `raspberry_pi/` in your Python environment. TensorFlow Hub 0.16.1 uses `pkg_resources`, which [Setuptools removed in version 82](https://setuptools.pypa.io/en/stable/deprecated/pkg_resources.html).

```sh
python -m pip install numpy scipy sounddevice tensorflow tensorflow-hub "setuptools<82"
python main.py --list-audio
python main.py --audio-only --audio-device 2 --yamnet  # replace 2 with your USB input index
```

If pip reports a `grpcio` dependency conflict on 64-bit Raspberry Pi OS, resolve the audio packages from PyPI using binary wheels. This command skips configured package mirrors for this install.

```sh
PIP_CONFIG_FILE=/dev/null python -m pip --isolated install \
  --index-url https://pypi.org/simple --only-binary=:all: \
  numpy scipy sounddevice tensorflow tensorflow-hub 'setuptools<82'
```

TensorFlow Hub downloads [Google's YAMNet SavedModel](https://www.kaggle.com/models/google/yamnet/TensorFlow2/yamnet/1) on first startup and caches it locally. Inference runs locally in the processing worker. The event detector receives all 521 scores. Every processed window emits an `audio_reading` with the five highest scores and any active events. The full runner also includes the most recent microphone reading in the periodic `environmental_snapshot`. Use `handle_audio` in `handlers.py` for additional processing and return a JSON-serializable result to include in the microphone reading.

## Event detection

```sh
python -m unittest -v test_events test_yamnet
python main.py --mock-events --audio-only --seconds 15
python -u main.py --audio-only --yamnet --audio-device 1 | grep --line-buffered '"type": "acoustic_event".*"phase": "detected"'
```

`--audio-only` skips the environmental sensors and OLED. It starts the camera only with `--alert-photos`. `--mock-events` uses scripted scores and synthetic audio. `--mock --audio-only --yamnet` runs the pretrained model on a synthetic tone to check the inference pipeline without a microphone.

The second command prints one line when each event starts. Try a recording of a siren, a car horn or thunder at normal listening volume. To inspect the model's predictions when a sound is missed, remove the pipe and look for `audio_reading` records.

| Sound group | Event names |
| --- | --- |
| Voices and breathing | `yelling`, `screaming`, `crying`, `gasping_or_wheezing`, `coughing` |
| Alarms and traffic | `siren`, `fire_alarm`, `car_alarm`, `vehicle_horn`, `skidding` |
| Weather and fire | `thunder`, `fire` |
| Impacts and bursts | `crash`, `glass_breaking`, `fireworks`, `gunshot`, `explosion` |

Baby cries, sobbing and wailing share one crying event. Coughing requires sustained evidence. Car, truck and train horns share one horn event. Glass breaking can be recognized from shattering or from glass and breaking scored together in the same window. Thunder requires three seconds of low scores before the episode closes. Treat all categories as sound descriptions. A fire sound or a cough alone cannot establish an emergency.

Each episode emits a JSON `acoustic_event` with `phase: detected`, a local `alert`, and then an `ended` record with the same `event_id`. Edit `RULES` in `event_config.py` to choose which sounds produce events. A transient can trigger on the first window that reaches its threshold. A sustained sound needs consecutive high-scoring windows spanning its configured persistence. The default release requires scores to stay below their release thresholds for 0.96 s.

When gunfire and explosion both reach their start thresholds, the higher score selects the event label. That event stays open until both scores have cleared, so later windows cannot open a second event for the same burst. `Cap gun` alone does not trigger a gunfire event. Other categories can be active concurrently. Siren variants share an event and a report can include the highest-scoring eligible subtype.

Dropped windows reset pending detections. Active events keep their IDs when the next processed window still overlaps the previous one. A larger discontinuity or more than 2 s without audio can end an active event early. Inference runs locally and event records are marked `unverified`. The microphone can pick up sounds from recordings as well as sounds in the environment. Use labeled recordings and everyday background examples to tune the thresholds. Event reports are intended for human review.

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
