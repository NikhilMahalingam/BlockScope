"""Durable local queue for alert documents sent to Firestore."""
from base64 import b64decode, b64encode
from contextlib import closing
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import sqlite3
import threading

from google.api_core.exceptions import Conflict
from google.cloud import firestore

from alert_camera import MAX_JPEG_BYTES

log = logging.getLogger(__name__)
RETRY_SECONDS = 10
WRITE_TIMEOUT_SECONDS = 5


class FirestoreAlerts:
    def __init__(self, project, device_id, *, location=None, state_dir=None):
        self.project = project
        self.device_id = device_id
        self.location = location
        emulator_host = os.environ.get('FIRESTORE_EMULATOR_HOST')
        self.emulator = bool(emulator_host)
        state_dir = state_dir or Path.home() / '.local' / 'state' / 'blockscope'
        state_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        target = 'emulator' if self.emulator else 'cloud'
        self.path = state_dir / f'firestore-{target}-{project}.sqlite3'
        self._lock = threading.Lock()
        self._closing = threading.Event()
        self._wake = threading.Event()
        self._client = None
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        try:
            with self._db:
                self._db.execute('''CREATE TABLE IF NOT EXISTS pending (
                    id INTEGER PRIMARY KEY,
                    event_id TEXT NOT NULL UNIQUE,
                    document TEXT NOT NULL
                )''')
            self._worker = threading.Thread(target=self._run, name='firestore-alerts', daemon=True)
            self._worker.start()
        except Exception:
            self._db.close()
            raise

    def enqueue(self, alert, evidence, *, photo=None):
        if alert['synthetic'] and not self.emulator:
            return
        document = {
            'schema_version': 1,
            'event_id': alert['event_id'],
            'device_id': self.device_id,
            'sensor_id': f'{self.device_id}:{alert["source"]}',
            'source': alert['source'],
            'label': alert['label'],
            'detected_at': alert['timestamp'],
            'status': alert['status'],
            'synthetic': alert['synthetic'],
            'evidence': evidence,
        }
        if self.location is not None:
            document['location'] = self.location
        if photo is not None and 0 < len(photo.jpeg) <= MAX_JPEG_BYTES:
            document['photo'] = {
                'captured_at': photo.captured_at,
                'content_type': 'image/jpeg',
                'width': photo.width,
                'height': photo.height,
                'size_bytes': len(photo.jpeg),
                'document_path': f'events/{alert["event_id"]}/photos/snapshot',
            }
            # Encode bytes for the local JSON outbox. Firestore receives raw bytes.
            document['_queued_jpeg'] = b64encode(photo.jpeg).decode('ascii')
        payload = json.dumps(document, allow_nan=False)
        with self._lock:
            with self._db:
                self._db.execute('INSERT OR IGNORE INTO pending (event_id, document) VALUES (?, ?)',
                                 (document['event_id'], payload))
        self._wake.set()

    def _upload(self, payload):
        if self._client is None:
            self._client = firestore.Client(project=self.project)
        document = json.loads(payload)
        document['detected_at'] = datetime.fromisoformat(document['detected_at'])
        document['stored_at'] = firestore.SERVER_TIMESTAMP
        reference = self._client.collection('events').document(document['event_id'])
        queued_jpeg = document.pop('_queued_jpeg', None)
        try:
            if queued_jpeg is None:
                reference.create(document, retry=None, timeout=WRITE_TIMEOUT_SECONDS)
            else:
                photo = document['photo']
                photo['captured_at'] = datetime.fromisoformat(photo['captured_at'])
                photo_ref = reference.collection('photos').document('snapshot')
                batch = self._client.batch()
                batch.create(reference, document)
                batch.create(photo_ref, {'jpeg': b64decode(queued_jpeg), 'content_type': 'image/jpeg'})
                batch.commit(retry=None, timeout=WRITE_TIMEOUT_SECONDS)
        except Conflict:
            # A previous attempt sent this event, possibly before the Pi lost Wi-Fi.
            pass

    def _run(self):
        try:
            with closing(sqlite3.connect(self.path)) as db:
                while True:
                    self._wake.clear()
                    row = db.execute('SELECT event_id, document FROM pending ORDER BY id LIMIT 1').fetchone()
                    if row is None:
                        if self._closing.is_set():
                            return
                        self._wake.wait()
                        continue
                    event_id, payload = row
                    try:
                        self._upload(payload)
                    except Exception as exc:
                        log.warning('Firestore upload failed. Alert remains queued in %s: %s',
                                    self.path, exc)
                        if self._closing.wait(RETRY_SECONDS):
                            return
                        continue
                    with db:
                        db.execute('DELETE FROM pending WHERE event_id = ?', (event_id,))
                    log.info('Firestore event %s stored', event_id)
        except sqlite3.Error:
            log.exception('Firestore queue worker stopped. Check %s and restart the runner.', self.path)
        finally:
            if self._client is not None:
                self._client.close()

    def close(self):
        with self._lock:
            self._closing.set()
            self._db.close()
        self._wake.set()
        self._worker.join(timeout=WRITE_TIMEOUT_SECONDS + 1)
        if self._worker.is_alive():
            log.info('Pending Firestore alerts will retry the next time the runner starts.')
