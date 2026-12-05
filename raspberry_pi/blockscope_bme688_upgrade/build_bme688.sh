#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
api="${BME68X_API_DIR:-$PWD/BME68x-Sensor-API}"
if [[ ! -f "$api/bme68x.c" ]]; then
  git clone https://github.com/BoschSensortec/BME68x-Sensor-API.git "$api"
fi
cc -std=c11 -O2 -Wall -Wextra -fPIC -shared -I"$api" \
   bme688_native.c "$api/bme68x.c" -o libblockscope_bme688.so
printf 'Built %s\n' "$PWD/libblockscope_bme688.so"
