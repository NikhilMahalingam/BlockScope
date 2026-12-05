# BlockScope — native BME688 heater profile experiment

Add these files to `BlockScope-clean/raspberry_pi/`. Keep existing `main.py`, `drivers.py`, `record_air.py`, `air_calibration.py`, and `train_scent.py`. This is a separate profile acquisition and evaluation path; the production scent classifier still uses fixed-temperature data. Stop other sensor acquisition processes before running this program. Existing wiring is unchanged.

## Install on Pi

```sh
cd ~/BlockScope-clean/raspberry_pi
source .venv/bin/activate   # if not already activated; adjust path as needed
sudo apt install -y build-essential git
bash build_bme688.sh
```

The build downloads the official Bosch BSD-licensed Sensor API and compiles a Linux I2C bridge locally. It does not need proprietary BSEC or AI Studio. If the Pi has no internet, clone the Bosch API on another machine and copy its folder to the Pi, then use `BME68X_API_DIR=/path/to/BME68x-Sensor-API bash build_bme688.sh`. Do not commit the built `.so` or downloaded API directory unless you deliberately vendor the API with its license. The source uses Bosch's public parallel-mode example profile: https://github.com/BoschSensortec/BME68x-Sensor-API/blob/master/examples/parallel_mode/parallel_mode.c .

## Test

```sh
python record_profile.py sample --label normal --seconds 60 --raw-only
```

Look for full scans with 10 positive resistance values, and OLED updates. Only complete consecutive scans with the new-data, gas-valid and heater-stable flags are saved. The sensor is polled frequently, the analog channels are refreshed about once per second, and the OLED displays the most recent valid heater step and analog readings. Analog data in a scan is the latest available reading at completion, not a simultaneous measurement of every heater step. If OLED font errors recur, restore `font5x8.bin` in the working directory or run `--no-oled`.

## Calibrate separately

Warm up the sensors in representative clean air and keep the sensor power stable. The BME688 profile itself starts when the program starts. Allow extra time for profile stabilization; the first scan may be transitional. The default calibration requires 10 complete stable scans, checks gas drift and spread, and atomically saves references for each heater step plus the analog channels and weather.

```sh
python record_profile.py calibrate --seconds 600 --scans 10
```

Saved file: `~/.config/blockscope/profile_calibration.json`. The original `air_calibration.json` is untouched. Recalibrate after any heater profile change. This is a relative environmental calibration, not ppm calibration.

## Collect labeled samples

```sh
python record_profile.py sample --label normal --seconds 300
python record_profile.py sample --label trash --seconds 300
# Use only safely available smoke observations or an approved test setup.
python record_profile.py sample --label smoke --seconds 300
```

First complete valid scan is labeled. No automatic calibration or exposure delay. JSONL files go to `~/blockscope-profile-recordings/`. For stable class labels, allow recovery and settling as needed; each process restart restarts the heater profile. Inspect initial scans for startup artifacts. Each scan stores the raw ten-step data, latest analog readings, calibration ID, raw vector and optional calibrated feature vector. Nominal full profile duration is approximately 10.78 seconds; expect around 25–27 complete scans in a 5-minute session if the hardware behaves as expected, potentially fewer due to invalid readings or startup. Do not mix with the old dataset.

## Evaluate before changing production

```sh
python -m pip install scikit-learn
python evaluate_profile.py ~/blockscope-profile-recordings
```

Run on the Pi or copy data to a laptop. Use at least five independent sessions per label initially, varied concentrations and conditions. Evaluator compares one heater step with all ten, holds entire sessions out, scales training features within each fold, reports session-weighted balanced accuracy and scan confusion matrices. It does not export a live model. A single step from the new profile is not identical to the old fixed heater mode; compare against old hardware/model in a controlled experiment separately. For future production, integrate the profile acquisition and new classifier into main.py only after verifying benefit.

## Mock test

```sh
python record_profile.py calibrate --mock --scans 3 --seconds 2
python record_profile.py sample --mock --label normal --seconds 2
```

Mock scans run much faster than hardware, and use a separate calibration file. They test software flow only, not sensing accuracy.

## Limits

Native parallel mode is used, not a forced-mode temperature sweep. This is one example profile, not an optimized smoke/garbage profile or Bosch BSEC virtual outputs. No certified smoke alarm function. Native bridge could not be compiled against the downloaded Bosch source in the authoring environment (network unavailable); compile and test on the Pi. Python mock flow was tested. Hardware, sensor flag behavior, and classification accuracy remain unverified.
