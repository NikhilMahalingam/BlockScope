import express from 'express';
import process from 'node:process';
import { fileURLToPath } from 'node:url';
import { createFeed, ticketStatuses } from './feed.js';
import { readSmsConfig } from './sms.js';

const demo = process.argv.includes('--demo');
const development = process.argv.includes('--dev');
const port = Number(process.env.PORT || 4173);
if (!Number.isInteger(port) || port < 1 || port > 65_535) {
  throw new Error('PORT must be between 1 and 65535');
}
const projectId = process.env.FIRESTORE_PROJECT_ID || 'block-scope';
const allowedOrigins = new Set([`http://127.0.0.1:${port}`, `http://localhost:${port}`]);
if (process.env.DASHBOARD_ORIGIN) {
  const origin = new URL(process.env.DASHBOARD_ORIGIN);
  if (origin.protocol !== 'https:') throw new Error('DASHBOARD_ORIGIN must use HTTPS');
  allowedOrigins.add(origin.origin);
}
const allowedHosts = new Set([...allowedOrigins].map((value) => new URL(value).host));
const app = express();
app.disable('x-powered-by');
app.use('/api', (request, response, next) => {
  if (!allowedHosts.has(request.headers.host)) {
    response.sendStatus(403);
    return;
  }
  response.set('Cache-Control', 'no-store');
  response.set('Cross-Origin-Resource-Policy', 'same-origin');
  next();
});
app.get('/api/alerts', (_request, response) => {
  response.json(feed.read());
});
app.get('/api/alerts/:id/photo', async (request, response) => {
  const { id } = request.params;
  if (!/^[a-zA-Z0-9_-]{1,128}$/.test(id) || demo) return response.sendStatus(404);
  try {
    const jpeg = await feed.readPhoto(id);
    if (!jpeg) return response.sendStatus(404);
    response.set('X-Content-Type-Options', 'nosniff').type('image/jpeg').send(jpeg);
  } catch (error) {
    console.error('Alert photo:', id, error.message);
    response.sendStatus(503);
  }
});
const streams = new Set();
app.get('/api/alerts/live', (_request, response) => {
  response.set({ 'Content-Type': 'text/event-stream', 'X-Accel-Buffering': 'no' });
  response.flushHeaders();
  const send = () => {
    if (!response.writableNeedDrain) response.write(`data: ${JSON.stringify(feed.read())}\n\n`);
  };
  const unsubscribe = feed.subscribe(send);
  const heartbeat = setInterval(send, 15_000);
  streams.add(response);
  response.on('close', () => {
    unsubscribe();
    clearInterval(heartbeat);
    streams.delete(response);
  });
  send();
});
app.patch('/api/tickets/:id', express.json({ limit: '2kb' }), async (request, response) => {
  const origin = request.get('origin');
  if (!allowedOrigins.has(origin) || new URL(origin).host !== request.headers.host) {
    return response.sendStatus(403);
  }
  const { id } = request.params;
  const { expected, status } = request.body ?? {};
  if (!/^[a-zA-Z0-9_-]{1,128}$/.test(id) ||
      !ticketStatuses.includes(expected) || !ticketStatuses.includes(status)) {
    return response.sendStatus(400);
  }
  try {
    const result = await feed.updateTicket(id, expected, status);
    if (typeof result === 'number') return response.sendStatus(result);
    return response.status(result.code).json(result.ticket);
  } catch (error) {
    console.error('Ticket update:', error.message);
    return response.sendStatus(503);
  }
});

let vite;
if (development) {
  const { createServer } = await import('vite');
  vite = await createServer({ server: { middlewareMode: true }, appType: 'spa' });
  app.use(vite.middlewares);
} else {
  app.use(express.static(fileURLToPath(new URL('../dist/', import.meta.url))));
}

const apiKey = process.env.OPENAI_API_KEY?.trim();
const reportConfig = apiKey
  ? { apiKey, model: process.env.OPENAI_REPORT_MODEL || 'gpt-4.1-mini-2025-04-14' }
  : null;
const smsConfig = demo ? null : readSmsConfig();
const feed = createFeed({ projectId, demo, reportConfig, smsConfig });
const server = app.listen(port, '127.0.0.1', () => {
  console.log(`BlockScope ${demo ? 'demo' : 'dashboard'} at http://127.0.0.1:${port}`);
});

async function close() {
  for (const stream of streams) stream.end();
  server.close();
  await Promise.all([feed.close(), vite?.close()]);
}
process.once('SIGINT', close);
process.once('SIGTERM', close);
