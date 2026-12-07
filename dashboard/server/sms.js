import process from 'node:process';
import { FieldValue } from '@google-cloud/firestore';

export function readSmsConfig(env = process.env) {
  if (env.BLOCKSCOPE_SMS_ENABLED !== '1' || env.FIRESTORE_EMULATOR_HOST) return null;
  const settings = {
    accountSid: ['TWILIO_ACCOUNT_SID', /^AC[0-9a-f]{32}$/i],
    keySid: ['TWILIO_API_KEY_SID', /^SK[0-9a-f]{32}$/i],
    keySecret: ['TWILIO_API_KEY_SECRET', /^\S+$/],
    from: ['TWILIO_FROM_NUMBER', /^\+[1-9]\d{1,14}$/],
    to: ['TWILIO_TO_NUMBER', /^\+[1-9]\d{1,14}$/],
  };
  return Object.fromEntries(Object.entries(settings).map(([key, [name, pattern]]) => {
    const value = env[name]?.trim() ?? '';
    if (!pattern.test(value)) throw new Error(`Set a valid ${name} to enable BlockScope SMS`);
    return [key, value];
  }));
}

function smsText(alert) {
  const label = alert.label.replaceAll('_', ' ').replace(/[^a-zA-Z0-9 -]/g, '').trim().slice(0, 40);
  const device = typeof alert.device_id === 'string'
    ? alert.device_id.replace(/[^a-zA-Z0-9_-]/g, '').slice(0, 26) : '';
  const type = alert.source === 'scent' ? 'scent' : 'sound';
  return `BlockScope: possible ${label || type} (${type}), device ${device || 'unknown'}. Unverified. Review the dashboard.`;
}

async function sendSms(alert, config) {
  const url = `https://api.twilio.com/2010-04-01/Accounts/${config.accountSid}/Messages.json`;
  const authorization = Buffer.from(`${config.keySid}:${config.keySecret}`).toString('base64');
  const response = await fetch(url, {
    method: 'POST',
    headers: {
      Authorization: `Basic ${authorization}`,
      'Content-Type': 'application/x-www-form-urlencoded',
    },
    body: new URLSearchParams({ To: config.to, From: config.from, Body: smsText(alert) }),
    redirect: 'error',
    signal: AbortSignal.timeout(10_000),
  });
  const receipt = await response.json().catch(() => ({}));
  if (!response.ok) {
    const state = response.status >= 400 && response.status < 500 && response.status !== 408
      ? 'failed' : 'unknown';
    return { state, http_status: response.status,
      ...(Number.isInteger(receipt?.code) && { provider_error: receipt.code }) };
  }
  if (!/^SM[0-9a-f]{32}$/i.test(receipt?.sid ?? '')) return { state: 'unknown' };
  return { state: 'submitted', message_sid: receipt.sid };
}

function eligible(alert, startedAt) {
  return alert.synthetic === false && ['acoustic', 'scent'].includes(alert.source) &&
    typeof alert.label === 'string' && Boolean(alert.label.trim()) &&
    alert.label.trim().toLowerCase() !== 'unknown' && (alert.stored_at?.toMillis?.() ?? 0) >= startedAt;
}

export function createSmsNotifier({ db, config, signal, startedAt = Date.now() }) {
  let task = Promise.resolve();

  async function notify(ref) {
    if (signal.aborted) return;
    const alert = await db.runTransaction(async (transaction) => {
      const data = (await transaction.get(ref)).data();
      if (!data || data.sms_notification || !eligible(data, startedAt)) return null;
      // Claim before the network request. Other workers and snapshot updates skip this alert.
      transaction.update(ref, { sms_notification: { state: 'submitting', attempted_at: FieldValue.serverTimestamp() } });
      return data;
    });
    if (!alert) return;

    let outcome;
    try {
      outcome = await sendSms(alert, config);
    } catch {
      // A lost response may mean Twilio accepted the message. Leave it for manual review.
      outcome = { state: 'unknown' };
    }
    await ref.update({
      'sms_notification.state': outcome.state,
      'sms_notification.finished_at': FieldValue.serverTimestamp(),
      ...(outcome.message_sid && { 'sms_notification.message_sid': outcome.message_sid }),
      ...(outcome.http_status && { 'sms_notification.http_status': outcome.http_status }),
      ...(outcome.provider_error && { 'sms_notification.provider_error': outcome.provider_error }),
    });
    if (outcome.state !== 'submitted') {
      console.warn('Twilio SMS requires review:', ref.id, outcome.state, outcome.http_status ?? '');
    }
  }

  return {
    observe(snapshot) {
      for (const change of snapshot.docChanges()) {
        if (change.type !== 'added' || !eligible(change.doc.data(), startedAt)) continue;
        task = task.then(() => notify(change.doc.ref))
          .catch(() => console.error('Could not record Twilio SMS status:', change.doc.id));
      }
    },
    drain: () => task,
  };
}
