# BlockScope retrainable profile classifier

Place `train_scent.py` and `profile_scent_model.py` alongside the Windows `visualize_dataset.py` script. Activate your machine-local Python environment and install `numpy` and `scikit-learn` (the existing visualization environment usually has both).

```powershell
& "$HOME\blockscope-venv\Scripts\Activate.ps1"
python -m pip install -r requirements-train.txt
python train_scent.py .\blockscope-profile-recordings
```

This reads every compatible labeled JSONL file recursively, deduplicates scans, balances classes and independent sessions, and writes `profile_scent_model.json` only after successful training. Keep old recordings unless they are invalid. Record with the same 10-step heater profile and 5 Hz cycle-median aggregation; recalibrate in representative normal air as necessary. `trash` and `garbage` are both mapped to `garbage`. Default inputs are 12 gas features; use `--include-weather` to test all 15. Different recording lengths are supported. Old schemas, mock data and uncalibrated rows are skipped with counts.

If you have fewer than two sessions per class, use `--allow-unvalidated` for bench experiments only; no independent accuracy is reported. With two or more per class, evaluation holds out entire sessions; at least five per class is recommended. No score guarantees performance on future data.

```powershell
python train_scent.py .\blockscope-profile-recordings --allow-unvalidated
python profile_scent_model.py .\profile_scent_model.json .\blockscope-profile-recordings\garbage-05a36567ac4b.jsonl
```

Replay on the training set is a functional check, not an accuracy estimate. The JSON model includes the scaler, SVM support vectors, feature schema, training metadata and held-out results when available. No scikit-learn is required for inference on the Pi. Copy both `profile_scent_model.py` and `profile_scent_model.json` to the Pi when ready. A future live integration must supply the same calibrated 15-value vector per complete heater cycle and call `ProfileScentModel.predict(features)`. This does not modify `main.py`; its older fixed-heater model is not compatible with this export. The new classifier is closed-set, always returns a known label and has no calibrated confidence or out-of-distribution rejection. Treat outputs as unverified experimental labels, not safety alerts.
