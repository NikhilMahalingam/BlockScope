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
    sensor_id: 'pi_001:acoustic', location: 'West lab',
    status: 'unverified',
    evidence: { model_score: .89, model: 'yamnet', waveform: [1, 2], distance: null },
    private_field: 'not part of the alert schema',
  }) };
  assert.deepEqual(toAlert(doc), {
    id: 'event-1', detected_at: '2026-12-04T12:10:00.000Z', stored_at: '2026-12-04T12:10:00.000Z',
    source: 'acoustic', label: 'siren', device_id: 'pi_001', status: 'unverified', synthetic: false,
    sensor_id: 'pi_001:acoustic', location: 'West lab',
    evidence: { model: 'yamnet', model_score: .89 },
    ticket_status: 'open', report: null, hasPhoto: false,
  });
  const legacy = toAlert({ id: 'old-event', data: () => ({ device_id: 'pi_001' }) });
  assert.equal(legacy.sensor_id, null);
  assert.equal(legacy.location, null);
  const texted = toAlert({ id: 'texted', data: () => ({
    sms_notification: { state: 'submitted', message_sid: 'provider-reference' },
  }) });
  assert.equal(texted.smsState, 'submitted');
  assert.equal(texted.sms_notification, undefined);
});

test('demo mode provides a separate, explicitly synthetic feed', async () => {
  const feed = createFeed({ demo: true });
  const snapshot = feed.read();
  assert.equal(snapshot.mode, 'demo');
  assert.equal(snapshot.state, 'ready');
  assert.ok(snapshot.alerts.some((item) => item.source === 'scent'));
  assert.ok(snapshot.alerts.some((item) => item.source === 'acoustic'));
  assert.ok(snapshot.alerts.every((item) => item.synthetic));
  const { id } = snapshot.alerts[0];
  let updates = 0;
  const unsubscribe = feed.subscribe(() => updates++);
  assert.equal(await feed.updateTicket(id, 'open', 'in_review'), 204);
  assert.equal(await feed.updateTicket(id, 'open', 'resolved'), 409);
  assert.equal(feed.read().alerts[0].ticket_status, 'in_review');
  assert.equal(updates, 1);
  unsubscribe();
  await feed.close();
});
