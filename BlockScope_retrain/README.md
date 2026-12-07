# Train the profile model on a laptop

The [main quick start](../README.md) covers installing, recording, training and running on the Pi. To train on Windows instead, copy your calibrated recordings from the Pi into a separate folder and run this from the checkout root. Put the IP of your Pi in place of `PI_IP`.

```powershell
scp -r wes@PI_IP:~/blockscope-profile-recordings .\recordings-from-pi
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r .\BlockScope_retrain\requirements-train.txt
& .\.venv\Scripts\python.exe .\BlockScope_retrain\train_scent.py .\recordings-from-pi --output .\blockscope-profile-model.json
scp .\blockscope-profile-model.json wes@PI_IP:~/blockscope-profile-model.json
```

Then follow [Run live on the Pi](../README.md#5-run-live-on-the-pi) with the original Pi calibration. The export contains the scaler, SVM support vectors, feature schema and evaluation metadata. Live inference needs only the acquisition dependencies on the Pi. The trainer skips mock and uncalibrated data, deduplicates scans, and weights classes and sessions equally within each class. It uses the 12 gas features by default. Use `--include-weather` to include temperature, humidity and pressure, or `--allow-unvalidated` for a bench export when some classes have only one session.
