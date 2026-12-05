# BlockScope — AIoT final project (Raspberry Pi 5)

BlockScope is a multisensor environmental and acoustic monitoring node. It combines an electronic nose (NH3, MQ-135 and BME688), temperature/humidity/pressure, local YAMNet sound recognition, live OLED readings, and optional camera evidence and Firestore alerts. It is a research prototype, not a certified emergency or gas alarm.

## Quick start

These commands assume the Pi is wired and dependencies are installed. For a fresh installation, see [Raspberry Pi setup](#raspberry-pi-setup). Use the actual repository location and virtual environment on your Pi. The commands below use the current development checkout, `~/BlockScope-clean`.

### 1. Update the repository and activate the virtual environment

```sh
cd ~/BlockScope-clean/raspberry_pi
git pull
source .venv/bin/activate
# If the environment was created at the repository root instead:
# source ../.venv/bin/activate
python record_air.py --help
```

The shell should show `(.venv)`. If you have not built the native BME688 driver yet, run:

```sh
bash blockscope_bme688_upgrade/build_bme688.sh
```

### 2. Calibrate in normal background air

Power on the device and allow the gas sensors to stabilize. Keep the MQ-135 powered during collection; a new or long-stored MQ-135 needs extended conditioning. Place BlockScope in representative normal air, away from unusual odors, then run:

```sh
python record_air.py calibrate --seconds 600 --scans 10 --warmup-seconds 300
```

This warms up the BME688 profile for five minutes, then collects ten stable complete scans. The 600-second timeout begins after warmup. It saves the 15 reference values to `~/.config/blockscope/profile_calibration.json` only on success. Calibration ends early when stable; allow up to 15 minutes in total.

### 3. Collect labeled air samples (optional, for model development)

```sh
python record_air.py --label normal --seconds 300
python record_air.py --label trash --seconds 300
```

Place the device in the appropriate environment before starting each command. Each command includes three minutes of warmup **plus** five minutes of recording. Sampling does not change the saved reference. Stop other processes using the air sensors before collecting data.

### 4. Run continuous event detection (audio + scent + camera)

**Current integration status:** `record_air.py` defaults to the new ten-step BME688 profile recorder. The existing `main.py` continuous event detector still uses the original fixed-temperature BME688 acquisition and six-feature scent model. The new profile evaluator does not export a deployable model. Do not pass the new profile calibration or dataset to the old runner/trainer.

For the existing all-event runner, first establish its separate fixed-temperature calibration in normal air:

```sh
python record_air.py --legacy calibrate --seconds 300
python main.py --list-audio
```

If a compatible six-feature model has already been trained at `~/scent-model.json`, start all supported acoustic and scent event detection, OLED and camera:

```sh
python -u main.py --yamnet --audio-device 1 --scent-model "$HOME/scent-model.json"
```

Replace `1` with the actual USB microphone input index. No `--seconds` means continuous operation; press Ctrl+C to stop. The camera is enabled by default; it does not independently classify visual events. To store alerts and camera evidence in Firestore (after credential setup):

```sh
python -u main.py --yamnet --audio-device 1 \
  --scent-model "$HOME/scent-model.json" \
  --firestore-project block-scope --device-id pi_001 --alert-photos
```

If you do not have a compatible scent model yet, omit `--scent-model` to run acoustic event detection with environmental monitoring (no scent alerts), or run audio-only without any air calibration:

```sh
python -u main.py --audio-only --yamnet --audio-device 1
```

See [Train and evaluate scent classifiers](#train-and-evaluate-scent-classifiers) for the two separate model workflows. Never run the profile recorder and the full event detector simultaneously: both own the same BME688 and I2C devices.

## System overview

![alt text](Documentation/image-1.png)

| Component                   | Role                                                | Output / interface                        |
| --------------------------- | --------------------------------------------------- | ----------------------------------------- |
| Raspberry Pi 5              | Acquisition, local processing, event state machines | Python, Linux                             |
| SEN0567                     | NH3-sensitive gas channel                           | Analog voltage via ADS1115 A0             |
| MQ-135                      | Broad gas sensitivity                               | Analog voltage via divider and ADS1115 A1 |
| BME688                      | Temperature-dependent gas fingerprint and weather   | I2C, ten gas measurements per profile     |
| ADS1115                     | Digitizes analog gas voltages                       | 16-bit delta-sigma ADC, I2C               |
| USB microphone              | Acoustic event recognition                          | PCM audio, YAMNet scores                  |
| USB or Pi camera            | Visual context for alerts                           | Frames / optional JPEG evidence           |
| 128 × 32 OLED               | Live sensor readings and warmup status              | I2C                                       |
| Firestore + React dashboard | Optional alert storage and review                   | Network                                   |

## How the sensors work

### SEN0567 — ammonia-sensitive MEMS gas sensor

The SEN0567 is a small heated semiconductor gas sensor with an analog output and a nominal 4.7 kΩ load resistor ([DFRobot documentation](https://wiki.dfrobot.com/sen0567/)). Exposure to gases changes the sensing resistance. It is more sensitive to ammonia than a general-purpose air-quality sensor, but other gases and environmental conditions can also affect its output. BlockScope powers it from 3.3 V and reads its voltage through ADS1115 A0. A resistance ratio, rather than a gas concentration in ppm, is used for classification.

### MQ-135 — broad air-quality gas sensor

The MQ-135 uses a heated tin-dioxide (SnO₂) sensing layer whose conductivity changes with gas exposure. It is sensitive to several gases, including ammonia, sulfides and smoke-related compounds, but cannot uniquely identify them. It uses a 5 V heater that consumes roughly 0.8–0.95 W under nominal conditions; a hot casing is expected. Keep it ventilated and away from the BME688, plastic, and sensitive wiring. The manufacturer's standard preheat is over 48 hours; allow initial conditioning and stabilization after power interruptions. See the [Winsen manual](https://www.winsen-sensor.com/manual/mq135.html). The three-minute profile warmup does not replace MQ-135 conditioning.

The analog output passes through a 10 kΩ / 15 kΩ divider, reducing a 5 V output to approximately 3 V. Software reconstructs the module output: `V_sensor = V_ADC / 0.6`. For the standard unbuffered resistive sensor circuit:

```text
V_sensor = V_supply * R_L / (R_S + R_L)
R_S / R_L = V_supply / V_sensor - 1
```

This calculation assumes the stated circuit topology and actual supply voltage. The external divider can alter the effective load resistance. `estimated_rs_ohm` is null for MQ-135 until its actual load resistor is known; `rs_over_rl` is still available as a circuit-derived feature. Neither ratio is a calibrated ppm measurement. Raw ADC counts and voltages are retained.

### BME688 — gas fingerprint, temperature, humidity and pressure

The BME688 integrates a metal-oxide gas sensor with an internal microheater, plus temperature, relative humidity and pressure sensing. Its resistance depends on gas composition, heater temperature and prior exposure. A multi-temperature profile offers more discriminating features than one fixed heater measurement. The new recorder uses the [Bosch BME68x Sensor API](https://github.com/BoschSensortec/BME68x-Sensor-API) in parallel mode via a C shared library; it does not require BSEC or AI-Studio. It does not report Bosch BSEC IAQ, eCO2 or bVOC estimates.

The configured profile (`bosch-example-parallel-v1`) has ten steps:

|  Step | Heater target (°C) | Timing multiplier | Nominal duration (s) |
| ----: | -----------------: | ----------------: | -------------------: |
|     0 |                320 |                 5 |                 0.70 |
|     1 |                100 |                 2 |                 0.28 |
|     2 |                100 |                10 |                 1.40 |
|     3 |                100 |                30 |                 4.20 |
|     4 |                200 |                 5 |                 0.70 |
|     5 |                200 |                 5 |                 0.70 |
|     6 |                200 |                 5 |                 0.70 |
|     7 |                320 |                 5 |                 0.70 |
|     8 |                320 |                 5 |                 0.70 |
|     9 |                320 |                 5 |                 0.70 |
| Total |                  — |                77 |                10.78 |

![alt text](<Documentation/bme688_stabilization (1).png>)
![alt text](<Documentation/bme688_resistance_time (1).png>)

The base interval is nominally 140 ms. Actual complete-profile throughput can be lower because of initialization, timing and rejected scans. One Pi test saved 11 complete scans in 180 seconds before warmup support was added (about 16.4 seconds per saved scan over that run); use JSONL timestamps to measure actual intervals. Keep the profile fixed across calibration, training and inference experiments.

Only one **valid, heater-stable gas measurement per step** is stored. Intermediate fields (`0x90`) can contain stale gas resistance and must not be averaged into the valid gas measurements (`0xB0`). The scan assembler tracks measurement-index continuity, handles rollover, and discards incomplete or invalid profiles. Steps at the same temperature remain separate because their timing and prior thermal history differ. The analog channels are read approximately once per second; each saved profile uses the latest valid analog readings and the median weather values across its ten steps.

Temperature is reported in °C, humidity in percent RH and pressure in hPa. Weather readings provide context; they do not directly identify scents. Keep the BME688 away from the Pi CPU and MQ heater to reduce thermal bias.

### ADS1115 — analog-to-digital conversion

The ADS1115 converts both analog gas voltages into digital readings. It uses a programmable-gain amplifier and a delta-sigma converter; acquisition rate and gain are configured in `config.py`. Its 16-bit output does not mean 16 bits of effective sensor accuracy. Supply noise, load resistance, wiring and sensor drift matter. The analog inputs must remain within the 3.3 V-powered ADC's safe range regardless of PGA setting. See [TI ADS1115](https://www.ti.com/product/ADS1115).

### USB microphone — acoustic event detection

The microphone converts pressure variations to digital audio. The capture worker collects overlapping audio windows, resamples to 16 kHz, and runs YAMNet (when enabled). YAMNet returns scores for 521 sound classes; independent temporal rules turn these scores into event episodes. RMS dBFS is a digital level, not calibrated sound pressure level. Raw audio is not stored or uploaded by default. Camera evidence does not validate the sound prediction automatically.

### Camera and OLED

The camera captures frames independently of audio and environmental acquisition. With `--alert-photos`, a recent frame may be stored with a real alert. The OLED provides current readings and a warmup countdown in profile mode. Display updates do not trigger extra sensor samples.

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

![alt text](<Documentation/ADC wiring.png>)

MQ135 divider: AO ---- 10k ----+---- A1; from + connect 15k to GND. Optional 100 nF capacitor from A1 to GND. Use 1% resistors; nominal divider ratio 0.6, 5 V -> 3 V. Never connect 5 V to ADC inputs or Pi GPIO. Divider may load the analog output if the module has high output impedance; measure the actual output under load, and use a unity-gain buffer if needed. Verify module pin labels and voltages with a multimeter before connecting. Do not assume clone board pin order. The ADC PGA range is not the permitted pin voltage range. Keep all inputs 0–3.3 V.

## Raspberry Pi setup

```sh
sudo apt update
sudo apt install -y python3-venv python3-opencv i2c-tools v4l-utils libportaudio2 alsa-utils python3-numpy python3-scipy build-essential git wget
sudo raspi-config
# Interface Options -> I2C -> Enable; reboot if prompted.
i2cdetect -y 1
v4l2-ctl --list-devices
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
bash blockscope_bme688_upgrade/build_bme688.sh
# If the OLED font is missing, run from raspberry_pi/:
# wget -O font5x8.bin https://raw.githubusercontent.com/adafruit/Adafruit_CircuitPython_framebuf/main/examples/font5x8.bin
arecord -l
python main.py --list-audio
python main.py --audio-only --audio-device 2  # example only: use the actual input index
```

I2C scan should show 3c, 48 and 77 (BME alternative 76 if reconfigured). If BME is 76, change config.py. Camera index 0 may not be correct; use v4l2-ctl and edit CAMERA_DEVICE (prefer a stable /dev/v4l/by-id path if available). If permissions fail, check membership in i2c and video groups. UVC format, resolution and frame rate depend on the camera; the code requests 640x480 at 10 fps and calls the camera handler at up to 2 Hz. Change config.py to request 1920x1080 if needed.

For the native build, the script clones Bosch's API into the upgrade directory if needed, compiles the C bridge and creates `libblockscope_bme688.so`. Rebuild on each target architecture. Keep the downloaded API checkout and generated library out of source control unless deliberately vendoring them. Do not move the upgrade scripts away from their expected directory. Run commands from `raspberry_pi/` so the OLED bitmap font can be found. For repeatable builds, record the Bosch API commit used.

## Calibrating in normal air

Warmup, calibration and sampling are distinct operations:

- **Warmup**: keep the heater cycling without saving training examples or changing reference values.
- **Calibration**: determine a new persistent reference for each gas feature and weather field in representative normal air.
- **Sampling**: apply those references unchanged while recording a known environment label.

The default profile recorder runs a 180-second warmup on hardware (zero in mock mode). For calibration, a five-minute warmup is recommended based on the observed startup resistance drift. This is a practical starting point, not a guarantee of stabilization. Extend warmup if readings continue drifting.

```sh
python record_air.py calibrate --seconds 600 --scans 10 --warmup-seconds 300
cat ~/.config/blockscope/profile_calibration.json
```

Calibration uses a sliding window of complete profiles. Each of the 12 gas channels (ten BME steps and two analog ratios) must remain within 15% of its window median, and the median of the first and last halves must agree within 5% using the ratio test in the recorder. The median of all 15 columns becomes the reference. Weather values must be finite but do not undergo the same gas drift test. If the run times out or is interrupted before success, the previous reference is preserved. The file stores a calibration ID, device hostname, timestamp, scan count, heater profile, synthetic flag and reference vector. It is specific to the device and profile.

| Mode                                   | Saved reference                        | Dataset                               |
| -------------------------------------- | -------------------------------------- | ------------------------------------- |
| `record_air.py calibrate`              | Writes profile reference               | None                                  |
| `record_air.py --label ...`            | Reads profile reference; never updates | Complete profiles                     |
| `record_air.py --label ... --raw-only` | No reference required                  | Raw complete profiles                 |
| `record_air.py --legacy calibrate`     | Writes fixed-temperature reference     | None                                  |
| `record_air.py --legacy sample`        | Reads fixed-temperature reference      | Legacy snapshots                      |
| `main.py`                              | Reads fixed-temperature reference      | Live telemetry, not training sessions |
| `main.py --session-calibration`        | Temporary reference in memory          | Live telemetry                        |

Recalibrate when reference conditions change substantially, a sensor is replaced, or long-term drift becomes important. Do not recalibrate in trash or another target odor, because it becomes part of the reference. Record calibration IDs and keep the same reference across related experiments. No hot reload is implemented; restart the relevant process to use a new saved reference.

## Taking samples

### Collect a training session

1. Calibrate in normal air once, then allow the sensors to recover in normal air between exposures.
2. Place BlockScope in the desired environment. Keep it there throughout warmup and recording. Use safely available smoke observations or an approved laboratory setup; never intentionally create hazardous smoke, fuel vapor or toxic ammonia exposure.
3. Start the appropriate labeled recording. The first **fresh complete valid profile after warmup** is labeled immediately. There is no exposure prompt or new environmental baseline.
4. Record the output file path and note location, conditions, odor source and approximate distance. Repeat independent sessions rather than splitting one long recording into nominally independent runs.

```sh
python record_air.py --label normal --seconds 300
python record_air.py --label trash --seconds 300
python record_air.py --label coffee --seconds 300
# For safe, approved smoke observations only:
python record_air.py --label smoke --seconds 300
```

`sample --label ...` is equivalent to the shorthand. Use `trash` for garbage to match the existing alert configuration. Labels use lowercase letters, digits, underscores and hyphens, starting with a letter or digit. `unknown` is reserved.

### Timing and useful options

| Option                    | Meaning / default                                                                                    |
| ------------------------- | ---------------------------------------------------------------------------------------------------- |
| `--seconds 300`           | Recording time after warmup; 300 s by default                                                        |
| `--warmup-seconds 180`    | Hardware startup warmup (default 180 s); mock default 0                                              |
| `--scans 10`              | Number of stable complete profiles for calibration                                                   |
| `--raw-only`              | Record without applying or requiring calibration                                                     |
| `--no-oled`               | Disable OLED on hardware                                                                             |
| `--debug`                 | Print native measurements, flags and scan rejection diagnostics                                      |
| `--mock`                  | Synthetic acquisition; separate mock reference                                                       |
| `--output PATH`           | New JSONL file (sampling only)                                                                       |
| `--calibration-file PATH` | Override reference path; use consistently                                                            |
| `--legacy`                | Original fixed-temperature mode; supports `--period`, `--baseline-samples` instead of profile timing |

For a standard five-minute session the total is approximately eight minutes plus initialization. At the previously observed throughput, five minutes may produce about 18 complete scans, rather than the ideal 27; collect longer (e.g. 600 seconds) if you need more profiles. Use actual saved counts and timestamps. Do not average before saving; the full individual profiles allow later filtering, median/rolling-average comparisons and dynamic feature extraction. As an initial feasibility test aim for 5 independent sessions per label (normal, trash, smoke), then increase to 10–20 if separability is promising. Vary concentration, location, day and environmental conditions; keep separate test sessions.

```sh
python record_air.py --label normal --seconds 60 --raw-only
python record_air.py --label trash --seconds 600 --warmup-seconds 300
python record_air.py --label trash --seconds 300 --output ~/blockscope-profile-recordings/trash-01.jsonl
ls -lht ~/blockscope-profile-recordings/
```

Raw-only files are useful for checking sensor stability but have no calibrated feature vector and are skipped by the current profile evaluator. The recorder refuses to overwrite existing output files. Ctrl+C ends a sample and keeps already recorded rows. A file can be empty if no complete scan is accepted; the process then returns a nonzero status.

### Dataset format and normalization

Profile data is saved under `~/blockscope-profile-recordings/` (one JSON object per complete valid scan). Each row includes `type`, `timestamp`, `session_id`, `scan_number`, `warmup_s`, `device_id`, `synthetic`, `label`, `profile`, `steps`, `analog`, `raw_vector`, `calibration_id`, and `features`. Each `steps` element retains heater index, native measurement index, status, timestamp, resistance and weather. The `analog` object retains ADC counts and voltages, resistance ratios and estimated resistance when available.

The raw vector and calibrated feature vector have the same column order:

| Indices | Raw measurement                    | Calibrated feature                          |
| ------- | ---------------------------------- | ------------------------------------------- |
| 0–9     | BME688 resistance (Ω) at steps 0–9 | `ln(reference/current)` for each step       |
| 10      | NH3 `rs_over_rl`                   | `ln(reference/current)`                     |
| 11      | MQ-135 `rs_over_rl`                | `ln(reference/current)`                     |
| 12      | Median temperature (°C)            | Current minus reference (°C)                |
| 13      | Median RH (%)                      | Current minus reference (percentage points) |
| 14      | Median pressure (hPa)              | Current minus reference (hPa)               |

A gas log-response of zero means the measurement equals its reference. This is environmental normalization, not absolute gas concentration calibration or a validated correction for weather. Raw-only mode writes `features: null` and `calibration_id: null`. Keep profile files separate from old single-step JSONL data.

### OLED

Profile mode displays NH3 and MQ voltages, the most recent valid BME688 step and resistance in ohms, temperature and humidity, and a warmup countdown (pressure replaces it after warmup). Its refresh is approximately 0.5 s in the profile recorder. The legacy runner instead uses `DISPLAY_PERIOD` from `config.py`. Use `--no-oled` to disable either. The latest readings may repeat between new measurements.

## Train and evaluate scent classifiers

### New ten-step profile: research and evaluation

```sh
python -m pip install scikit-learn
python blockscope_bme688_upgrade/evaluate_profile.py ~/blockscope-profile-recordings
```

The evaluator compares a six-feature single-step baseline (step 0 plus the two analog gas channels and weather) with the full 15-feature profile using a standardized RBF SVM. It requires at least two independent calibrated sessions per class and two classes; five or more sessions per class are recommended. It skips synthetic, raw-only and incompatible profile rows. Leave-one-session-out cross-validation prevents scans from the same recording leaking into both training and testing; feature scaling is fitted within each training fold. It reports session-weighted balanced accuracy, scan-level confusion matrices and classification reports. It does **not** export a model for `main.py`.

Inspect which scents are confused, check across different locations/days and concentrations, and compare full profiles with the single-step baseline. Smoke and trash may overlap because gas sensors are cross-sensitive; the profile increases available information, but separation and real-world accuracy must be measured. A particulate sensor would provide complementary evidence if needed (not installed).

### Existing continuous scent detector: fixed-temperature model

Until profile inference is integrated into `main.py`, use the original six-feature workflow for live scent events. Collect a separate fixed-temperature calibration and labeled sessions. The optional `--legacy` mode does not include the new profile warmup gate, so allow the sensor to stabilize beforehand.

```sh
python record_air.py --legacy calibrate --seconds 300
python record_air.py --legacy sample --label normal --seconds 300
python record_air.py --legacy sample --label trash --seconds 300
```

Repeat for each desired class and put only compatible real legacy JSONL recordings into a separate training folder (default recorder output is `~/blockscope-recordings/`). Example if that folder contains only eligible training sessions:

```sh
python train_scent.py "$HOME/blockscope-recordings" --output "$HOME/scent-model.json"
python -u main.py --yamnet --audio-device 1 --scent-model "$HOME/scent-model.json"
```

The existing trainer uses log median gas responses and weather offsets, compares against per-class centroids, and exports a JSON model. It requires normal and at least one scent class. Use matching sample periods in training and deployment (the runner checks the model period). Compatibility of the trainer with the updated legacy saved-reference workflow must still be verified; if training fails, inspect `train_scent.py` assumptions before deployment. Do not use the new profile JSONL files with it.

The existing scent trigger begins an episode on a 15% gas deviation with a 12-percentage-point increase over the last three samples; five consecutive elevated readings supply prediction features. Three samples within 7.5% of baseline rearm the detector. These are initial thresholds from `config.py`. A prediction may be `unknown` if it is too far from the nearest centroid or too ambiguous. A scent already stable at startup might not trigger. The event detector reports suspected odors, not verified chemical identification.

### Legacy reference and adaptive mode

Legacy calibration saves `~/.config/blockscope/air_calibration.json`, with gas ratios/resistance and weather offsets. `gas_response = reference / current`; `resistance_decrease_pct = 100 * (1 - current / reference)`. Weather offsets are current minus reference. `main.py` loads the fixed reference by default. For temporary adaptive references only:

```sh
python main.py --no-audio --no-camera --session-calibration
python main.py --no-audio --no-camera --session-calibration --baseline-half-life 0
```

The legacy `--baseline-samples`, `--baseline-half-life` and `--period` control startup/reference behavior and acquisition time. Temporary adaptive calibration stays in memory. Status values include `collecting_baseline`, `fixed`, `invalid_reading`, `disabled`, `tracking` and `held`. `held` means an excursion has paused adaptation; readings can still be valid. Legacy calibration and recordings are separate from the profile reference and datasets.

## Continuous monitoring and local alerts

An episode produces one JSON `alert` when its scent prediction matches a label in `CONCERNING_SCENTS` in `config.py`. The list includes `smoke`, `fuel`, `ammonia` and `trash`. Use `smoke` as the training label for smoke or burning odors. Each detected acoustic episode also produces one alert with the same event ID as its `acoustic_event`. Both alert types go to stdout and include the source, label, timestamp, event ID, and whether the input was synthetic.

To view both types after training a scent model, run:

```sh
python -u main.py --no-camera --yamnet --audio-device 1 --scent-model "$HOME/scent-model.json" | grep --line-buffered '"type": "alert"'
```

The default full runner requires the legacy saved reference even if scent classification is not enabled. Audio-only operation requires neither environmental calibration nor a scent model. The camera can be disabled with `--no-camera`, and the microphone with `--no-audio`. Use `--seconds 10` for a bounded test instead of continuous operation.

## Install and configure YAMNet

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
| `source`, `label`             | `acoustic` or `scent`, plus the detected label                                  |
| `detected_at`, `stored_at`    | Firestore timestamps from the Pi and the database server                        |
| `status`                      | Initially `unverified`                                                          |
| `evidence`                    | Sound model label and score, or scent distance, window size, and trigger sensor |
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
python -u main.py --audio-only --yamnet --audio-device 1 --firestore-project block-scope --device-id pi_001
```

For both sources (using the legacy fixed-temperature calibration and compatible six-feature model), replace `--audio-only` with `--no-camera --scent-model "$HOME/scent-model.json"`. Check the `events` collection in the Cloud Console after the first alert.

Use the [React alert dashboard](../dashboard/README.md) to view and filter those alerts from your laptop.

To test synthetic uploads, point `FIRESTORE_EMULATOR_HOST` at a running Firestore emulator, use its project ID in `--firestore-project`, and run with `--audio-only --mock-events --seconds 10`. Emulator uploads use a separate local queue. [Connect to the Firestore Emulator](https://firebase.google.com/docs/emulator-suite/connect_firestore)

### Attach camera photos to alerts

Add `--alert-photos` to save one JPEG for each real sound or scent alert. To test with sound and a ribbon-connected Raspberry Pi Camera Module, install Picamera2 and run this in the Pi's activated environment:

```sh
sudo apt install -y python3-picamera2 --no-install-recommends
python -u main.py --audio-only --yamnet --audio-device 1 --camera-backend picamera2 --alert-photos --firestore-project block-scope --device-id pi_001
```

Picamera2 must be visible in the Pi's virtual environment. The Raspberry Pi OS package is available to a virtual environment created with `--system-site-packages`. For a USB webcam, omit `--camera-backend picamera2` and pass `--camera-device` if the camera uses a different index or device path. To enable both alert sources with the compatible legacy scent model and calibration, replace `--audio-only` with `--scent-model "$HOME/scent-model.json"`.

When an alert is raised, the runner uses the newest frame from the previous two seconds. JPEGs are capped at 256 KiB. If the camera is unavailable, the Pi still stores the alert. The event's `photo` field points to `events/{event_id}/photos/snapshot`, which stores the JPEG as Firestore bytes. In the Firestore console, open the event document, choose its `photos` subcollection, and open `snapshot`. If Wi-Fi drops, the alert and photo retry together from the local queue.

## Troubleshooting and tests

### Basic checks

```sh
pwd
which python
python record_air.py --help
python record_air.py calibrate --help
i2cdetect -y 1
python main.py --list-audio
v4l2-ctl --list-devices
```

The unified recorder's calibration help must show `--scans` and `--warmup-seconds`. Run from the `raspberry_pi/` directory, with the virtual environment activated. Check that only one program is using the air sensors at once.

| Symptom                                      | Check / solution                                                                                                                                                                                                        |
| -------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `--scans` or `--warmup-seconds` unrecognized | Old `record_air.py` or old profile recorder. Pull the correct branch and update all three Python files (`record_air.py`, `blockscope_bme688_upgrade/record_profile.py`, `blockscope_bme688_upgrade/bme688_profile.py`). |
| `build_bme688.sh: No such file`              | From `raspberry_pi/`, run `bash blockscope_bme688_upgrade/build_bme688.sh`.                                                                                                                                             |
| Native library missing                       | Rebuild the C driver on the Pi.                                                                                                                                                                                         |
| `font5x8.bin` missing                        | Obtain the Adafruit bitmap font (see setup) and run from `raspberry_pi/`.                                                                                                                                               |
| MQ displays `--` in legacy mode              | Check raw readings and that `drivers.py` uses `mq135.voltage_v` instead of the obsolete `estimated_module_voltage_v` key.                                                                                               |
| Many BME `gas_valid=False` fields            | Expected for dummy conversions; do not use these as valid gas measurements.                                                                                                                                             |
| Zero complete scans                          | Check `--debug`, heater indices, validity, index continuity, corrected scan assembler, and analog validity.                                                                                                             |
| Calibration timeout                          | Verify clean air, stable heater operation, analog supplies, and sensor drift; extend warmup/time rather than loosening thresholds blindly.                                                                              |
| Missing calibration                          | Use the correct mode: profile calibration for profile recorder; `--legacy calibrate` for `main.py`.                                                                                                                     |
| Audio not detected                           | Use `--list-audio` and the correct USB input index; check `arecord -l`.                                                                                                                                                 |
| Low saved scan rate                          | Inspect JSONL timestamps, compare complete scan and rejection counts; retry without verbose debug.                                                                                                                      |
| Git pull does not update recorder            | Check `git remote -v`, `git branch -vv`, `git status`, and the changed files printed by `git pull`; commit and push on the editing computer first.                                                                      |

### Hardware diagnostic runs

```sh
# Short recording after normal warmup; no saved reference needed.
python record_air.py --label normal --seconds 60 --raw-only --debug
# Inspect a saved file (replace with your own filename).
tail -n 1 ~/blockscope-profile-recordings/normal-EXAMPLE.jsonl | python -m json.tool
# Fixed-temperature live monitoring, after legacy calibration.
python main.py --no-audio --no-camera --seconds 10
```

If the OLED fails, retry with `--no-oled` to isolate display errors. Display problems do not necessarily imply failed gas sensing. A successful scan must contain all ten valid heater measurements plus valid NH3 and MQ-135 resistance ratios.

### Test without hardware

```sh
python record_air.py calibrate --mock --scans 3 --seconds 5
python record_air.py --label normal --mock --seconds 2
python main.py --mock --session-calibration --seconds 5
python main.py --mock-events --audio-only --seconds 15
python -m unittest -v test_events test_yamnet
```

Profile mock calibration defaults to `~/.config/blockscope/profile_calibration.mock.json`; legacy mock calibration uses `air_calibration.mock.json`. Mock acquisition is accelerated, not a measurement of the hardware timing. Mock recordings are marked `synthetic`; exclude them from real training. The full runner, legacy recorder and profile recorder must not use the same I2C sensors concurrently; audio-only operation does not access the air sensors.

## Code layout

```text
raspberry_pi/
├── record_air.py                      # Unified user-facing calibration/sample CLI
├── main.py                            # Existing continuous event detector (fixed BME heater)
├── config.py                          # Addresses, thresholds and timing
├── air_calibration.py                 # Legacy calibration and reference persistence
├── drivers.py                         # ADS1115, fixed BME and OLED wrappers
├── train_scent.py                     # Legacy six-feature model training
├── scent_model.py                     # Legacy classifier and scent trigger
├── audio_driver.py                    # USB capture, resampling and inference workers
├── yamnet_model.py                    # Local pretrained audio model
├── event_config.py                    # Event score and duration rules
├── event_detector.py                  # Audio event state machines
├── handlers.py                        # Telemetry, sensor fusion and alert hooks
├── alert_camera.py                    # Camera capture and latest frame
├── firestore_alerts.py                # Durable local queue and alert upload
├── server_client.py                   # Optional environmental telemetry
├── font5x8.bin                        # OLED bitmap font
├── blockscope_bme688_upgrade/
│   ├── bme688_native.c                 # Native Bosch API bridge
│   ├── build_bme688.sh                 # Build the shared library
│   ├── bme688_profile.py               # Native driver and scan assembler
│   ├── record_profile.py               # Warmup, calibration and labeled scans
│   ├── evaluate_profile.py             # Session-held-out SVM evaluation
│   └── libblockscope_bme688.so          # Generated on the Pi
└── test_*.py                          # Automated tests
```

The legacy acquisition loop schedules air readings together at `GAS_PERIOD` (normally 1 s). Profile acquisition polls native BME fields frequently, samples analog channels approximately once per second, and emits training rows only when a complete heater cycle is accepted. OLED refresh is separate. Audio windows are 0.975 s with a 0.48 s hop; the capture worker tries 16 kHz first and falls back to other supported rates, then resamples to 16 kHz with anti-alias filtering. The waveform passed to `handle_audio` is a float32 array of 15,600 samples in [-1, 1]. A bounded processing queue drops old audio windows if inference falls behind; capture overflow resets the rolling window. The microphone and camera workers are independent of the I2C loop. Camera callbacks receive a BGR frame and UTC timestamp separately; numeric snapshots contain the latest processed audio features, not raw audio or image frames.

## Measurement caveats and integration status

- Gas sensors are cross-sensitive; environmental references are not calibration against known gas concentrations. Odor labels indicate the sampling context, not verified chemical composition. Smoke/trash separation must be validated on real independent sessions.
- Warmup is not a guarantee of chemical equilibrium. The MQ-135 needs conditioning and stable heater power, and the BME688 may continue drifting after warmup. Keep the device ventilated and away from heat sources. Do not use as a substitute for certified smoke, CO or gas alarms.
- The Pi has demonstrated complete ten-step BME688 profiles (11 saved scans over a 180-second raw test). Later logs indicate significant startup drift followed by improved stability. This does not validate classification accuracy, all warmup paths, or long-term reliability.
- The upgraded recorder uses native parallel-mode acquisition, but the production event runner still uses fixed-temperature acquisition. Live inference on the 15-feature profile, model export, trigger integration, and end-to-end validation remain future work. Existing acoustic event and Firestore functions are preserved; their complete operation on the latest checkout has not been independently verified for this README.
- Keep real and synthetic data separate, preserve original recordings, and use session-level evaluation. Treat all event labels as unverified until reviewed.

## References

- [Bosch BME688 product information](https://www.bosch-sensortec.com/en/products/environmental-sensors/gas-sensors/bme688)
- [Bosch BME68x Sensor API](https://github.com/BoschSensortec/BME68x-Sensor-API)
- [Adafruit framebuffer font](https://github.com/adafruit/Adafruit_CircuitPython_framebuf/tree/main/examples)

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
