import { Firestore } from '@google-cloud/firestore';
import { demoAlerts } from './demo.js';

export const LIMIT = 100;

function isoTimestamp(value) {
  const date = value?.toDate?.();
  return date instanceof Date && Number.isFinite(date.getTime()) ? date.toISOString() : null;
}

export function toAlert(document) {
  const data = document.data();
  const evidence = {};
  for (const key of ['model', 'model_label', 'possible_subtype', 'model_score', 'distance',
    'trigger_sensor', 'window_samples']) {
    const value = data.evidence?.[key];
    if (typeof value === 'string' || Number.isFinite(value)) evidence[key] = value;
  }
  const string = (key, fallback) => typeof data[key] === 'string' ? data[key] : fallback;
  return {
    id: document.id,
    source: string('source', 'unknown'),
    label: string('label', 'unknown'),
    device_id: string('device_id', 'unknown'),
    status: string('status', 'unverified'),
    detected_at: isoTimestamp(data.detected_at),
    stored_at: isoTimestamp(data.stored_at),
    synthetic: data.synthetic === true,
    evidence,
  };
}

export function createFeed({ projectId, demo }) {
  const initial = { mode: demo ? 'demo' : 'firestore', state: 'connecting',
    updatedAt: null, limit: LIMIT, alerts: [] };
  if (demo) {
    const alerts = demoAlerts();
    return {
      read: () => ({ ...initial, state: 'ready', updatedAt: new Date().toISOString(), alerts }),
      close: async () => {},
    };
  }

  const db = new Firestore({ projectId });
  const query = db.collection('events').orderBy('detected_at', 'desc').limit(LIMIT);
  let current = initial;
  let unsubscribe;
  let retry;
  let closed = false;

  function watch() {
    if (closed) return;
    unsubscribe = query.onSnapshot((snapshot) => {
      current = {
        ...initial, state: 'ready', updatedAt: new Date().toISOString(),
        alerts: snapshot.docs.map(toAlert),
      };
    }, (error) => {
      console.error('Firestore listener:', error.message);
      current = { ...current, state: 'error' };
      retry = setTimeout(watch, 15_000);
    });
  }

  watch();
  return {
    read: () => current,
    close: async () => {
      closed = true;
      clearTimeout(retry);
      unsubscribe?.();
      await db.terminate();
    },
  };
}
