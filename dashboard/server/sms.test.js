import assert from 'node:assert/strict';
import test from 'node:test';
import { createSmsNotifier, readSmsConfig } from './sms.js';

const env = {
  BLOCKSCOPE_SMS_ENABLED: '1',
  TWILIO_ACCOUNT_SID: `AC${'0'.repeat(32)}`,
  TWILIO_API_KEY_SID: `SK${'0'.repeat(32)}`,
  TWILIO_API_KEY_SECRET: 'fixture-key',
  TWILIO_FROM_NUMBER: '+12025550101',
  TWILIO_TO_NUMBER: '+12025550102',
};

function fixture() {
  const db = {
    runTransaction: (fn) => fn({
      get: (ref) => ({ data: ref.data }),
      update: (ref, change) => Object.assign(ref.data(), change),
    }),
  };
  return createSmsNotifier({
    db, config: readSmsConfig(env), signal: new AbortController().signal, startedAt: 1000,
  });
}

function event(id, changes = {}) {
  const data = { label: 'fire_alarm', source: 'acoustic', device_id: 'pi_001',
    synthetic: false, stored_at: { toMillis: () => 2000 }, ...changes };
  const ref = { id, data: () => data, update: async (fields) => {
    for (const [key, value] of Object.entries(fields)) data.sms_notification[key.split('.')[1]] = value;
  } };
  return { id, ref, data: ref.data };
}

const batch = (...changes) => ({
  docChanges: () => changes.map(([type, doc]) => ({ type, doc })),
});

test('SMS requires explicit opt-in and is disabled for the emulator', () => {
  assert.equal(readSmsConfig({}), null);
  assert.equal(readSmsConfig({ ...env, FIRESTORE_EMULATOR_HOST: 'localhost:8080' }), null);
  assert.throws(() => readSmsConfig({ ...env, TWILIO_API_KEY_SECRET: '' }), /TWILIO_API_KEY_SECRET/);
  assert.throws(() => readSmsConfig({ ...env, TWILIO_TO_NUMBER: '123' }), /TWILIO_TO_NUMBER/);
});

test('texts a new live alert once and skips history, mock events and edits', async (t) => {
  const sid = `SM${'1'.repeat(32)}`;
  const sender = t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, `https://api.twilio.com/2010-04-01/Accounts/${env.TWILIO_ACCOUNT_SID}/Messages.json`);
    assert.equal(options.method, 'POST');
    assert.equal(options.headers['Content-Type'], 'application/x-www-form-urlencoded');
    assert.equal(Buffer.from(options.headers.Authorization.slice(6), 'base64').toString(),
      `${env.TWILIO_API_KEY_SID}:${env.TWILIO_API_KEY_SECRET}`);
    assert.equal(options.body.get('From'), env.TWILIO_FROM_NUMBER);
    assert.equal(options.body.get('To'), env.TWILIO_TO_NUMBER);
    assert.match(options.body.get('Body'), /possible fire alarm \(sound\).*pi_001.*Unverified/);
    assert.match(options.body.toString(), /To=%2B/);
    return Response.json({ sid }, { status: 201 });
  });
  const alert = event('new');
  const notifier = fixture();
  notifier.observe(batch(
    ['added', alert],
    ['added', event('old', { stored_at: { toMillis: () => 999 } })],
    ['added', event('sample', { synthetic: true })],
    ['modified', event('edit')],
  ));
  await notifier.drain();
  const anotherInstance = fixture();
  anotherInstance.observe(batch(['added', alert]));
  notifier.observe(batch(['added', alert]));
  await Promise.all([notifier.drain(), anotherInstance.drain()]);
  assert.equal(sender.mock.callCount(), 1);
  assert.equal(alert.data().sms_notification.state, 'submitted');
  assert.equal(alert.data().sms_notification.message_sid, sid);
});

test('an ambiguous Twilio response is recorded without a repeat send', async (t) => {
  const sender = t.mock.method(globalThis, 'fetch', async () => { throw new TypeError('connection lost'); });
  t.mock.method(console, 'warn', () => {});
  const alert = event('scent', { label: 'garbage', source: 'scent' });
  const notifier = fixture();
  notifier.observe(batch(['added', alert], ['added', alert]));
  await notifier.drain();
  assert.equal(sender.mock.callCount(), 1);
  assert.equal(alert.data().sms_notification.state, 'unknown');
});
