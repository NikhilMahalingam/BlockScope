# BME688 heater profile

Follow the [BlockScope quick start](../../README.md) to build the Linux driver, calibrate, collect data, train and run live. The default profile uses the Bosch BME68x Sensor API in parallel mode. Keep the heater profile and 5 Hz analog cycle aggregation consistent across calibration, sampling and live inference.

Use `python raspberry_pi/record_air.py sample --label normal --seconds 60 --raw-only --debug` from the checkout root to inspect raw scans without calibration. For a software check, run calibration and sampling with `--mock`. Mock references are stored separately and the trainer skips mock recordings.
