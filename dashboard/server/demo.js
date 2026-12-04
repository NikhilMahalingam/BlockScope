export function demoAlerts(now = Date.now()) {
  const samples = [
    [4, 'acoustic', 'siren', 'pi_001', { model: 'yamnet', model_label: 'Siren', model_score: .89 }],
    [18, 'scent', 'smoke', 'pi_002', { model: 'nearest_centroid', distance: .38, trigger_sensor: 'bme688', window_samples: 5 }],
    [43, 'acoustic', 'glass_breaking', 'pi_001', { model: 'yamnet', model_label: 'Shatter', model_score: .81 }],
    [72, 'scent', 'trash', 'pi_002', { model: 'nearest_centroid', distance: .57, trigger_sensor: 'mq135', window_samples: 5 }],
    [119, 'acoustic', 'fire_alarm', 'pi_001', { model: 'yamnet', model_label: 'Fire alarm', model_score: .84 }],
    [175, 'acoustic', 'crash', 'pi_003', { model: 'yamnet', model_label: 'Smash, crash', model_score: .76 }],
    [398, 'scent', 'fuel', 'pi_003', { model: 'nearest_centroid', distance: .42, trigger_sensor: 'nh3', window_samples: 5 }],
    [1720, 'acoustic', 'thunder', 'pi_002', { model: 'yamnet', model_label: 'Thunder', model_score: .79 }],
  ];

  return samples.map(([minutesAgo, source, label, device, evidence], index) => {
    const detected = now - minutesAgo * 60_000;
    return {
      id: `demo-${String(index + 1).padStart(4, '0')}`,
      source, label, device_id: device, evidence,
      detected_at: new Date(detected).toISOString(),
      stored_at: new Date(detected + 1200).toISOString(),
      status: 'unverified',
      synthetic: true,
    };
  });
}
