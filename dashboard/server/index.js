import express from 'express';
import { fileURLToPath } from 'node:url';
import { createFeed } from './feed.js';

const demo = process.argv.includes('--demo');
const development = process.argv.includes('--dev');
const port = Number(process.env.PORT || 4173);
if (!Number.isInteger(port) || port < 1 || port > 65_535) {
  throw new Error('PORT must be between 1 and 65535');
}
const projectId = process.env.FIRESTORE_PROJECT_ID || 'block-scope';
const app = express();
app.disable('x-powered-by');
app.get('/api/alerts', (request, response) => {
  if (![`127.0.0.1:${port}`, `localhost:${port}`].includes(request.headers.host)) {
    response.sendStatus(403);
    return;
  }
  response.set('Cache-Control', 'no-store');
  response.set('Cross-Origin-Resource-Policy', 'same-origin');
  response.json(feed.read());
});

let vite;
if (development) {
  const { createServer } = await import('vite');
  vite = await createServer({ server: { middlewareMode: true }, appType: 'spa' });
  app.use(vite.middlewares);
} else {
  app.use(express.static(fileURLToPath(new URL('../dist/', import.meta.url))));
}

const feed = createFeed({ projectId, demo });
const server = app.listen(port, '127.0.0.1', () => {
  console.log(`BlockScope ${demo ? 'demo' : 'dashboard'} at http://127.0.0.1:${port}`);
});

async function close() {
  server.close();
  await Promise.all([feed.close(), vite?.close()]);
}
process.once('SIGINT', close);
process.once('SIGTERM', close);
