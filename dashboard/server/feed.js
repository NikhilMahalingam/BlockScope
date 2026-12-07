import { FieldValue, Firestore } from '@google-cloud/firestore';
import { GoogleAuth } from 'google-auth-library';
import process from 'node:process';
import { demoAlerts } from './demo.js';
import { draftReport, readReport } from './reports.js';
import { createSmsNotifier } from './sms.js';

export const LIMIT = 100;
export const ticketStatuses = ['open', 'in_review', 'resolved'];

function isoTimestamp(value) {
  const date = value?.toDate?.();
  return date instanceof Date && Number.isFinite(date.getTime()) ? date.toISOString() : null;
}

export function toAlert(document) {
  const data = document.data();
  const evidence = {};
  for (const key of ['model', 'model_label', 'possible_subtype', 'model_score', 'distance',
    'trigger_sensor', 'window_samples', 'margin_gap']) {
    const value = data.evidence?.[key];
    if (typeof value === 'string') evidence[key] = value.slice(0, 256);
    else if (Number.isFinite(value)) evidence[key] = value;
  }
  const scores = Object.entries(data.evidence?.scores ?? {})
    .filter(([label, score]) => /^[a-z0-9_-]{1,60}$/.test(label) && Number.isFinite(score));
  if (scores.length) evidence.scores = Object.fromEntries(scores.slice(0, 15));
  const string = (key, fallback) => typeof data[key] === 'string' ? data[key].slice(0, 256) : fallback;
  const smsState = data.sms_notification?.state;
  return {
    id: document.id,
    source: string('source', 'unknown'),
    label: string('label', 'unknown'),
    device_id: string('device_id', 'unknown'),
    sensor_id: string('sensor_id', null),
    location: string('location', null),
    status: string('status', 'unverified'),
    detected_at: isoTimestamp(data.detected_at),
    stored_at: isoTimestamp(data.stored_at),
    synthetic: data.synthetic === true,
    evidence,
    ticket_status: ticketStatuses.includes(data.ticket_status) ? data.ticket_status : 'open',
    ticket_version: Number.isSafeInteger(data.ticket_version) ? data.ticket_version : 0,
    report: readReport(data.report),
    hasPhoto: data.photo?.content_type === 'image/jpeg',
    ...(['submitting', 'submitted', 'failed', 'unknown'].includes(smsState) && { smsState }),
  };
}

export function createFeed({ projectId, demo, reportConfig, smsConfig }) {
  const listeners = new Set();
  const subscribe = (listener) => {
    listeners.add(listener);
    return () => listeners.delete(listener);
  };
  function publish() {
    for (const listener of listeners) listener();
  }
  const initial = { mode: demo ? 'demo' : 'firestore', state: 'connecting',
    reportsEnabled: Boolean(reportConfig) && !demo, updatedAt: null, limit: LIMIT, alerts: [] };
  if (demo) {
    const alerts = demoAlerts().map((alert) => ({
      ...alert, ticket_status: 'open', ticket_version: 0,
      report: alert.report ?? {
        summary: `The demo ${alert.source} classifier flagged ${alert.label.replaceAll('_', ' ')}.`,
        verification: 'Review the sensor evidence and confirm the source through normal site channels.',
        suggested_response: '',
      },
    }));
    return {
      read: () => ({ ...initial, state: 'ready', updatedAt: new Date().toISOString(), alerts }),
      subscribe,
      updateTicket: (id, expected, status) => {
        const ticket = alerts.find((alert) => alert.id === id);
        if (!ticket) return 404;
        if (ticket.ticket_status !== expected) return ticketResult(409, ticket);
        ticket.ticket_status = status;
        ticket.ticket_version += 1;
        publish();
        return ticketResult(200, ticket);
      },
      close: async () => {},
    };
  }

  const db = new Firestore({ projectId });
  const events = db.collection('events');
  const query = events.orderBy('stored_at', 'desc').limit(LIMIT);
  let current = initial;
  let unsubscribe;
  let retry;
  let closed = false;
  const shutdown = new AbortController();
  const sms = smsConfig && !process.env.FIRESTORE_EMULATOR_HOST
    ? createSmsNotifier({ db, config: smsConfig, signal: shutdown.signal })
    : null;
  const retryAfter = new Map();
  let reportTask;
  let reportTimer;

  function queueReport() {
    if (!reportConfig || closed || reportTask || current.state !== 'ready') return;
    clearTimeout(reportTimer);
    const now = Date.now();
    const pending = current.alerts.filter((item) => !item.report && !item.synthetic);
    const pendingIds = new Set(pending.map(({ id }) => id));
    for (const id of retryAfter.keys()) if (!pendingIds.has(id)) retryAfter.delete(id);
    const alert = pending.find(({ id }) => (retryAfter.get(id) ?? 0) <= now);
    if (!alert) {
      if (pending.length) reportTimer = setTimeout(queueReport, 60_000);
      return;
    }
    reportTask = (async () => {
      const report = await draftReport(alert, { ...reportConfig, signal: shutdown.signal });
      await db.runTransaction(async (transaction) => {
        const ref = events.doc(alert.id);
        const snapshot = await transaction.get(ref);
        if (snapshot.exists && !readReport(snapshot.get('report'))) {
          transaction.update(ref, { report, report_created_at: FieldValue.serverTimestamp() });
        }
      });
    })().catch((error) => {
      if (!closed) console.error('Report generation:', alert.id, error.message);
    }).finally(() => {
      // Allow the Firestore listener time to deliver the write before reconsidering this ID.
      retryAfter.set(alert.id, Date.now() + 60_000);
      reportTask = undefined;
      queueReport();
    });
  }

  function retryWatch(error, hint) {
    if (closed) return;
    console.error('Firestore listener:', error.message, hint ?? '');
    current = { ...current, state: 'error', hint };
    publish();
    retry = setTimeout(watch, 15_000);
  }

  async function watch() {
    if (closed) return;
    if (!process.env.FIRESTORE_EMULATOR_HOST) {
      try {
        await new GoogleAuth({ projectId }).getClient();
      } catch (error) {
        retryWatch(error, 'Set up Google Application Default Credentials on the dashboard host. For local development, run gcloud auth application-default login.');
        return;
      }
    }
    if (closed) return;
    unsubscribe = query.onSnapshot((snapshot) => {
      current = {
        ...initial, state: 'ready', updatedAt: new Date().toISOString(),
        alerts: snapshot.docs.map(toAlert),
      };
      publish();
      queueReport();
      sms?.observe(snapshot);
    }, (error) => retryWatch(error, `Check Firestore project ${projectId} with npm run check:firestore on the dashboard host.`));
  }

  watch();
  return {
    read: () => current,
    async readPhoto(id) {
      const snapshot = await events.doc(id).collection('photos').doc('snapshot').get();
      const jpeg = snapshot.get('jpeg');
      return snapshot.get('content_type') === 'image/jpeg' && Buffer.isBuffer(jpeg) ? jpeg : null;
    },
    subscribe,
    updateTicket: (id, expected, status) => current.state !== 'ready' ? 503 : db.runTransaction(async (transaction) => {
      const ref = events.doc(id);
      const doc = await transaction.get(ref);
      if (!doc.exists) return 404;
      const ticket = toAlert(doc);
      if (ticket.ticket_status !== expected) return ticketResult(409, ticket);
      ticket.ticket_status = status;
      ticket.ticket_version += 1;
      transaction.update(ref, {
        ticket_status: status, ticket_version: ticket.ticket_version,
        ticket_updated_at: FieldValue.serverTimestamp(),
      });
      return ticketResult(200, ticket);
    }),
    close: async () => {
      closed = true;
      shutdown.abort();
      clearTimeout(retry);
      clearTimeout(reportTimer);
      unsubscribe?.();
      await Promise.all([reportTask, sms?.drain()]);
      await db.terminate();
    },
  };
}

function ticketResult(code, { id, ticket_status, ticket_version }) {
  return { code, ticket: { id, ticket_status, ticket_version } };
}
