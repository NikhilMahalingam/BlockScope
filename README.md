# BlockScope

BlockScope is a multisensor environmental and acoustic monitoring node for Raspberry Pi 5. An air worker evaluates complete BME688 heater cycles alongside SEN0567 and MQ-135 readings, while an audio worker evaluates USB microphone windows with YAMNet. Both run locally and can send alerts through the same Firestore queue. The quick start uses Raspberry Pi OS 64-bit.

## 1. Download and install

Wire the sensors using the [wiring table](#wiring-power-off-before-connecting). Leave the MQ-135 powered until its readings stabilize before collecting data, especially for a new sensor.

Run these commands on the Pi. If you downloaded the repository ZIP, extract it and enter the extracted folder in place of the clone and `cd` commands.

```bash
sudo apt update
sudo apt install -y git build-essential i2c-tools python3-venv python3-lgpio libportaudio2
sudo raspi-config nonint do_i2c 0
git clone --recurse-submodules https://github.com/NikhilMahalingam/BlockScope.git
cd BlockScope
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
python -m pip install -r requirements.txt -r raspberry_pi/requirements.txt
bash raspberry_pi/blockscope_bme688_upgrade/build_bme688.sh
i2cdetect -y 1
```

Look for the ADS1115 at `48` and the BME688 at `76` or `77`. If the BME688 appears at `77`, set `BME_ADDRESS = 0x77` in `raspberry_pi/config.py`. The OLED is optional and usually appears at `3c`. If I2C is missing after enabling it, reboot, return to the checkout and reactivate the environment. The build fetches the Bosch sensor source if it is absent, so it also works from a ZIP with internet access.

Run the remaining commands from the checkout root with `.venv` active. Each new shell needs `source .venv/bin/activate`. Add `--no-oled` to the acquisition commands to skip OLED access.

If you already use a Pi virtual environment, activate that environment by its actual path. Run `python -c "import sys; print(sys.prefix)"` to see which environment is active. If Blinka installs an updated `gpiod` during startup and asks you to restart Python, rerun the monitor in the same environment.

For air-only operation, install just the root `requirements.txt` and use `--no-audio --no-camera` in step 5.

## 2. Calibrate once in normal air

Place the device in representative normal air and stop any other program using its sensors.

```bash
python raspberry_pi/record_air.py calibrate --seconds 600 --warmup-seconds 300
```

The recorder warms up for five minutes, then waits up to ten minutes for ten stable complete profiles. It saves references to `~/.config/blockscope/profile_calibration.json` on success. Use the same hardware, heater profile and calibration for recording and live prediction.

## 3. Record labeled sessions

Place the device in each labeled environment before starting its command. Allow the sensor response to settle or recover between environments.

```bash
python raspberry_pi/record_air.py sample --label normal --seconds 300
python raspberry_pi/record_air.py sample --label garbage --seconds 300
```

Each run takes three minutes of warmup plus five minutes of recording and saves a new JSONL file in `~/blockscope-profile-recordings/`. Run each command in at least **two independent sessions per class** for evaluation. Aim for five or more, collected at different times in the conditions you expect in use. Keep fresh sessions outside the training directory for a final replay check.

## 4. Train a model

```bash
python BlockScope_retrain/train_scent.py "$HOME/blockscope-profile-recordings" --output "$HOME/blockscope-profile-model.json"
```

The trainer prints its scan and session counts, leave-one-session-out balanced accuracy, and a confusion matrix. Check how often normal air was misclassified. Classes with only one session block validated export. Collect another independent session or train from a directory containing only the classes you have enough data for.

To replay a recording, replace the example filename with a real JSONL path. For an independent check, choose a recording you kept out of training.

```bash
python BlockScope_retrain/profile_scent_model.py "$HOME/blockscope-profile-model.json" "$HOME/heldout/normal-example.jsonl"
```

Each line gives the recorded label in `actual`, the predicted `label`, and the SVM decision scores.

## 5. Run live on the Pi

```bash
python raspberry_pi/main.py --list-audio
python -u raspberry_pi/main.py --profile-model "$HOME/blockscope-profile-model.json" --yamnet --audio-device 1 --no-camera
```

Replace `1` with the USB microphone input index. Audio classification can start while the air sensors warm up. The air worker prints an environmental snapshot and prediction per complete heater cycle. Two consecutive cycles classified as the same configured alert scent open an event. Two consecutive cycles classified as normal or another non-alert scent clear the event. A different alert scent confirmed over two cycles replaces the active event. Both workers emit local alerts. Add `--firestore-project YOUR_PROJECT` after configuring credentials to store both alert types in Firestore.

Add `--no-live-data` to hide the continuous audio and air readings in the terminal. Startup, warmup, event transitions, alerts, warnings, and errors still print.

Press Ctrl+C to stop. A timed `main.py --seconds` run includes air warmup. The profile-only command `python raspberry_pi/record_air.py run --model "$HOME/blockscope-profile-model.json"` is also available for inspecting individual predictions. Treat predictions as experimental.

## Wiring (power OFF before connecting)

![alt text](Documentation/AIoT_schematic.png)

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
| BME688                  | Other SPI pins   | Unconnected; check I2C address (0x76 or 0x77)                   |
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

![alt text](<Documentation/ADC wiring.png>)

MQ135 divider: AO ---- 10k ----+---- A1; from + connect 15k to GND. Optional 100 nF capacitor from A1 to GND. Use 1% resistors; nominal divider ratio 0.6, 5 V -> 3 V. Never connect 5 V to ADC inputs or Pi GPIO. Divider may load the analog output if the module has high output impedance; measure the actual output under load, and use a unity-gain buffer if needed. Verify module pin labels and voltages with a multimeter before connecting. Do not assume clone board pin order. The ADC PGA range is not the permitted pin voltage range. Keep all inputs 0–3.3 V.

## Live ticket website

Use the [dashboard setup](dashboard/README.md) to stream Firestore alerts into a ticket queue, let staff update ticket status, and optionally have the AI draft incident reports and suggested responses.

## Optional audio, camera and cloud setup

`raspberry_pi/main.py` also supports legacy fixed-heater monitoring through `--scent-model` and its separate calibration. Stop live profile acquisition before starting any other process that reads the air sensors.

```bash
sudo apt install -y libportaudio2 alsa-utils v4l-utils
python -m pip install -r raspberry_pi/requirements.txt
python raspberry_pi/main.py --list-audio
python raspberry_pi/main.py --audio-only --yamnet --audio-device 2  # use your USB input index
```

See the [dashboard README](dashboard/README.md) for the dashboard.

### YAMNet

The commands below are run from the checkout root. The selected input index must match the output of `--list-audio`.

If pip reports a `grpcio` dependency conflict on 64-bit Raspberry Pi OS, resolve the audio packages from PyPI using binary wheels. This command skips configured package mirrors for this install.

```sh
PIP_CONFIG_FILE=/dev/null python -m pip --isolated install \
  --index-url https://pypi.org/simple --only-binary=:all: \
  numpy scipy sounddevice tensorflow tensorflow-hub 'setuptools<82'
```

TensorFlow Hub downloads [Google's YAMNet SavedModel](https://www.kaggle.com/models/google/yamnet/TensorFlow2/yamnet/1) on first startup and caches it locally. Inference runs locally in the processing worker. The event detector receives all 521 scores. Every processed window emits an `audio_reading` with the five highest scores and any active events. The full runner also includes the most recent microphone reading in the periodic `environmental_snapshot`. Use `handle_audio` in `handlers.py` for additional processing and return a JSON-serializable result to include in the microphone reading.

## Event detection

```sh
python -m unittest discover -s raspberry_pi -p 'test_*.py'
python raspberry_pi/main.py --mock-events --audio-only --seconds 15
python -u raspberry_pi/main.py --audio-only --yamnet --audio-device 1 | grep --line-buffered '"type": "acoustic_event".*"phase": "detected"'
```

`--audio-only` skips the environmental sensors and OLED. It starts the camera only with `--alert-photos`. `--mock-events` uses scripted scores and synthetic audio. `--mock --audio-only --yamnet` runs the pretrained model on a synthetic tone to check the inference pipeline without a microphone.

The last command filters the output to detected acoustic events. Try a recording of a siren, a car horn or thunder at normal listening volume. To inspect the model's predictions when a sound is missed, remove the pipe and look for `audio_reading` records.

| Sound group          | Event names                                                         |
| -------------------- | ------------------------------------------------------------------- |
| Voices and breathing | `yelling`, `screaming`, `crying`, `gasping_or_wheezing`, `coughing` |
| Alarms and traffic   | `siren`, `fire_alarm`, `car_alarm`, `vehicle_horn`, `skidding`      |
| Weather and fire     | `thunder`, `fire`                                                   |
| Impacts and bursts   | `crash`, `glass_breaking`, `fireworks`, `gunshot`, `explosion`      |

Baby cries, sobbing and wailing share one crying event. Coughing requires sustained evidence. Car, truck and train horns share one horn event. Glass breaking can be recognized from shattering or from glass and breaking scored together in the same window. Thunder requires three seconds of low scores before the episode closes. Treat all categories as sound descriptions. A fire sound or a cough alone cannot establish an emergency.

Each episode emits a JSON `acoustic_event` with `phase: detected`, a local `alert`, and then an `ended` record with the same `event_id`. Edit `RULES` in `event_config.py` to choose which sounds produce events. A transient can trigger on the first window that reaches its threshold. A sustained sound needs consecutive high-scoring windows spanning its configured persistence. The default release requires scores to stay below their release thresholds for 0.96 s.

When gunfire and explosion both reach their start thresholds, the higher score selects the event label. That event stays open until both scores have cleared, so later windows cannot open a second event for the same burst. `Cap gun` alone does not trigger a gunfire event. Other categories can be active concurrently. Siren variants share an event and a report can include the highest-scoring eligible subtype.

Dropped windows reset pending detections. Active events keep their IDs when the next processed window still overlaps the previous one. A larger discontinuity or more than 2 s without audio can end an active event early. Inference runs locally and event records are marked `unverified`. The microphone can pick up sounds from recordings as well as sounds in the environment. Use labeled recordings and everyday background examples to tune the thresholds. Event reports are intended for human review.

## Store alerts in Firestore

The `block-scope` Google Cloud project uses the default Firestore Standard database in Native mode in `nam5`. The Pi creates one document in `events/{event_id}` for each real alert. The first successful write creates the collection. Both sound and scent events use the same schema.

| Field                         | Value                                                                           |
| ----------------------------- | ------------------------------------------------------------------------------- |
| `event_id`, `device_id`       | Episode ID and stable Pi identifier                                             |
| `sensor_id`, `location`       | Detector ID, e.g. `pi_001:acoustic` or `pi_001:scent`, and the optional installation label supplied with `--location` |
| `source`, `label`             | `acoustic` or `scent`, plus the detected label                                  |
| `detected_at`, `stored_at`    | Firestore timestamps from the Pi and the database server                        |
| `status`                      | Initially `unverified`                                                          |
| `evidence`                    | Sound model scores, profile SVM decision scores, or legacy scent distance |
| `photo`                       | Optional capture timestamp, dimensions, size, and photo document path           |
| `schema_version`, `synthetic` | Format version and whether the alert came from a mock run                       |

Use `detected_at` to sort an event list. `stored_at` can be later when the Pi reconnects. The uploader stores pending alerts in SQLite under `~/.local/state/blockscope/` and retries in a background thread, including after restart. Using the alert ID as the document ID makes a repeated upload safe. Raw audio, sensor snapshots and mock alerts stay out of the cloud collection.

After syncing this code, activate the Pi's Python environment and install the Firestore client. For a development run, use Application Default Credentials from the Google Cloud CLI on the Pi. Sign in with an account that has Firestore write access in `block-scope`. [Google Cloud ADC sign-in](https://docs.cloud.google.com/sdk/gcloud/reference/auth/application-default/login)

```sh
python -m pip install google-cloud-firestore
gcloud auth application-default login --no-launch-browser --project=block-scope
```

For unattended deployment, configure a dedicated device identity with the Firestore document-create permission. The server client uses IAM. If using a service account JSON file, keep it outside the repository and point `GOOGLE_APPLICATION_CREDENTIALS` at the protected file. [Firestore IAM permissions](https://docs.cloud.google.com/firestore/native/docs/security/iam)

Start with sound only:

```sh
python -u raspberry_pi/main.py --audio-only --yamnet --audio-device 1 --firestore-project block-scope --device-id pi_001
```

For both sources, use the command in step 5 and add `--firestore-project block-scope --device-id pi_001`. Check the `events` collection in the Cloud Console after the first alert.

Use the [React alert dashboard](dashboard/README.md) to view and filter those alerts from your laptop.

To test synthetic uploads, point `FIRESTORE_EMULATOR_HOST` at a running Firestore emulator, use its project ID in `--firestore-project`, and run with `--audio-only --mock-events --seconds 10`. Emulator uploads use a separate local queue. [Connect to the Firestore Emulator](https://firebase.google.com/docs/emulator-suite/connect_firestore)

### Attach camera photos to alerts

For the USB camera, run both detectors from the repository root. Replace the project, model path, device ID and example location with the values for your deployment.

```sh
python -u raspberry_pi/main.py --yamnet --audio-device 1 \
  --profile-model "$HOME/blockscope-profile-model.json" \
  --firestore-project block-scope --device-id AIoTPi5 \
  --location "Engineering lab, west door" --alert-photos
```

Add `--alert-photos` to save one JPEG for each real sound or scent alert. To test with sound and a ribbon-connected Raspberry Pi Camera Module, install Picamera2 and run this in the Pi's activated environment:

```sh
sudo apt install -y python3-picamera2 --no-install-recommends
python -u raspberry_pi/main.py --audio-only --yamnet --audio-device 1 --camera-backend picamera2 --alert-photos --firestore-project block-scope --device-id pi_001
```

Picamera2 must be visible in the Pi's virtual environment. The Raspberry Pi OS package is available to a virtual environment created with `--system-site-packages`. For a USB webcam, omit `--camera-backend picamera2` and pass `--camera-device` if the camera uses a different index or device path. To enable both alert sources with the compatible legacy scent model and calibration, replace `--audio-only` with `--scent-model "$HOME/scent-model.json"`.

When an alert is raised, the runner uses the newest frame from the previous two seconds. JPEGs are capped at 256 KiB. If the camera is unavailable, the Pi still stores the alert. The event's `photo` field points to `events/{event_id}/photos/snapshot`, which stores the JPEG as Firestore bytes. In the Firestore console, open the event document, choose its `photos` subcollection, and open `snapshot`. If Wi-Fi drops, the alert and photo retry together from the local queue.
