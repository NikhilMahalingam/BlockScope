# BlockScope alert dashboard

This React dashboard reads the latest 100 documents from `events` in the default Firestore database. Filter by sound or scent, search by label or device, and select an alert to inspect its timestamps, status and model evidence. The feed updates from a single Firestore listener on the server.

## Run with live events

Use Node.js 22.12 or later and install the Google Cloud CLI. Run these commands from the repository root.

```sh
gcloud auth application-default login --project=block-scope
cd dashboard
npm ci
npm run dev
```

Open `http://127.0.0.1:4173`. Sign in to Google Cloud using an account with access to read Firestore, such as **Cloud Datastore Viewer**. The dashboard uses `block-scope` by default. Set `FIRESTORE_PROJECT_ID` to use another project or `PORT` to change the local port.

Firestore credentials stay on the server. The dashboard has a read-only API and listens on loopback. Add authentication and access controls before adapting it for a shared deployment. A failed connection displays an error and keeps any alerts already loaded.

## Preview with demo alerts

From inside the dashboard directory, run `npm run demo`. Demo mode shows labeled synthetic alerts and has no Firestore connection.

## Build and test

```sh
npm test
npm run build
npm start
```

The build is served at the same local address and includes the live Firestore read API. See the [Pi setup guide](../raspberry_pi/README.md#store-alerts-in-firestore) for the event schema and writer setup.
