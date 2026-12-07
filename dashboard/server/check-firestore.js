import process from 'node:process';
import { Firestore, setLogFunction } from '@google-cloud/firestore';
import { GoogleAuth } from 'google-auth-library';

const projectId = process.env.FIRESTORE_PROJECT_ID || 'block-scope';
const database = '(default)';
console.log(`Checking ${projectId} / ${database} / events`);

async function check() {
  if (!process.env.FIRESTORE_EMULATOR_HOST) {
    const auth = new GoogleAuth({ projectId, scopes: ['https://www.googleapis.com/auth/datastore'] });
    const client = await auth.getClient();
    if (client.quotaProjectId) console.log(`Credential quota project: ${client.quotaProjectId}`);
    await client.request({
      method: 'POST',
      url: `https://firestore.googleapis.com/v1/projects/${encodeURIComponent(projectId)}/databases/${database}/documents:runQuery`,
      data: { structuredQuery: {
        from: [{ collectionId: 'events' }],
        select: { fields: [{ fieldPath: '__name__' }] },
        orderBy: [{ field: { fieldPath: 'stored_at' }, direction: 'DESCENDING' }],
        limit: 1,
      } },
      timeout: 10_000, retry: false, responseType: 'json',
    });
    console.log('Google credentials and HTTPS events query succeeded.');
  }

  const db = new Firestore({ projectId });
  let lastStreamError;
  setLogFunction((message) => {
    const marker = '[Watch.maybeReopenStream]: Stream ended, re-opening after retryable error:';
    const index = message.indexOf(marker);
    if (index !== -1) lastStreamError = message.slice(index + marker.length).trim().split('\n')[0];
  });
  let unsubscribe;
  let timer;
  try {
    await new Promise((resolve, reject) => {
      timer = setTimeout(() => reject(new Error('Live listener timed out after 20 seconds.')), 20_000);
      unsubscribe = db.collection('events').orderBy('stored_at', 'desc').limit(1)
        .onSnapshot(() => resolve(), reject);
    });
    console.log('Live events listener connected.');
  } finally {
    clearTimeout(timer);
    unsubscribe?.();
    setLogFunction(null);
    if (lastStreamError) console.log(`Last stream retry: ${lastStreamError}`);
    await db.terminate();
  }
}

try {
  await check();
} catch (error) {
  const status = error.response?.status || error.code || '';
  const body = error.response?.data;
  const reason = Array.isArray(body) ? body.find((entry) => entry?.error)?.error : body?.error;
  console.error('Firestore check failed:', status, reason?.message || error.message);
  for (const detail of reason?.details ?? []) {
    if (detail['@type'] === 'type.googleapis.com/google.rpc.ErrorInfo') {
      console.error('Google reason:', detail.reason, detail.metadata?.consumer ?? '');
    }
  }
  process.exitCode = 1;
}
