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

  const history = samples.map(([minutesAgo, source, label, device, evidence], index) => {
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
  return [{
    id: 'demo-air-001',
    source: 'scent', label: 'garbage', device_id: 'AIoTPi5',
    sensor_id: 'AIoTPi5:scent', location: 'Engineering lab, west door',
    detected_at: new Date(now - 1200).toISOString(), stored_at: new Date(now).toISOString(),
    status: 'unverified', synthetic: true,
    evidence: { model: 'heater_profile_svm', scores: { garbage: .64, normal: -.31, cigarette: -.82 }, margin_gap: .95 },
    report: {
      summary: 'The air sensor at the west door classified two consecutive heater cycles as garbage. The source of the odor is unconfirmed.',
      verification: 'Check whether staff near the west door noticed an odor and whether a waste pickup recently occurred.',
      suggested_response: 'If staff confirm an overflowing bin, assign the ticket to facilities for pickup. Record what was found before resolving the ticket.',
    },
  }, ...history];
}
