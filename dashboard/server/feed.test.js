import assert from 'node:assert/strict';
import test from 'node:test';
import { Timestamp } from '@google-cloud/firestore';
import { createFeed, toAlert } from './feed.js';

test('the API only exposes the alert schema and serializes Firestore timestamps', () => {
  const stamp = Timestamp.fromDate(new Date('2026-12-04T12:10:00Z'));
  const doc = { id: 'event-1', data: () => ({
    detected_at: stamp,
    stored_at: stamp,
    source: 'acoustic',
    label: 'siren',
    device_id: 'pi_001',
    status: 'unverified',
    evidence: { model_score: .89, model: 'yamnet', waveform: [1, 2], distance: null },
    private_field: 'not part of the alert schema',
  }) };
  assert.deepEqual(toAlert(doc), {
    id: 'event-1', detected_at: '2026-12-04T12:10:00.000Z', stored_at: '2026-12-04T12:10:00.000Z',
    source: 'acoustic', label: 'siren', device_id: 'pi_001', status: 'unverified', synthetic: false,
    evidence: { model: 'yamnet', model_score: .89 },
  });
});

test('demo mode provides a separate, explicitly synthetic feed', async () => {
  const feed = createFeed({ demo: true });
  const snapshot = feed.read();
  assert.equal(snapshot.mode, 'demo');
  assert.equal(snapshot.state, 'ready');
  assert.ok(snapshot.alerts.some((item) => item.source === 'scent'));
  assert.ok(snapshot.alerts.some((item) => item.source === 'acoustic'));
  assert.ok(snapshot.alerts.every((item) => item.synthetic));
  await feed.close();
});
