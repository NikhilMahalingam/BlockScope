from contextlib import closing
from datetime import timezone
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from alert_camera import AlertPhoto

try:
    from firestore_alerts import Conflict, FirestoreAlerts, firestore
except ImportError:
    FirestoreAlerts = None


@unittest.skipIf(FirestoreAlerts is None, 'google-cloud-firestore is optional')
class FirestoreAlertTests(unittest.TestCase):
    def setUp(self):
        state = TemporaryDirectory()
        self.addCleanup(state.cleanup)
        self.state_dir = Path(state.name)
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('FIRESTORE_EMULATOR_HOST', None)
        self.alert = dict(type='alert', source='acoustic', label='siren', event_id='episode-1',
                          timestamp='2026-12-03T22:00:00+00:00', synthetic=False,
                          status='unverified')

    def store(self, location=None):
        return FirestoreAlerts('block-scope', 'pi_001', location=location, state_dir=self.state_dir)

    def pending_count(self, store):
        with closing(sqlite3.connect(store.path)) as db:
            return db.execute('SELECT COUNT(*) FROM pending').fetchone()[0]

    @patch('firestore_alerts.firestore.Client')
    def test_retry_after_restart_preserves_one_document(self, make_client):
        offline = Mock()
        offline.collection.return_value.document.return_value.create.side_effect = TimeoutError
        online = Mock()
        already_sent = online.collection.return_value.document.return_value
        already_sent.create.side_effect = Conflict('already exists')
        make_client.side_effect = [offline, online]

        store = self.store()
        try:
            store.enqueue(self.alert, {'model_score': .8})
            store.enqueue(self.alert, {'model_score': .9})
        finally:
            store.close()
        self.assertEqual(self.pending_count(store), 1)

        resumed = self.store()
        resumed.close()
        self.assertEqual(self.pending_count(resumed), 0)
        online.collection.assert_called_once_with('events')
        online.collection.return_value.document.assert_called_once_with('episode-1')
        already_sent.create.assert_called_once()
        document = already_sent.create.call_args.args[0]
        self.assertEqual(document['evidence'], {'model_score': .8})
        self.assertEqual(document['device_id'], 'pi_001')
        self.assertEqual(document['sensor_id'], 'pi_001:acoustic')
        self.assertNotIn('location', document)
        self.assertEqual(document['detected_at'].tzinfo, timezone.utc)
        self.assertIs(document['stored_at'], firestore.SERVER_TIMESTAMP)

    @patch('firestore_alerts.firestore.Client')
    def test_synthetic_events_are_filtered_out_of_cloud(self, make_client):
        store = self.store()
        try:
            store.enqueue(dict(self.alert, synthetic=True), {})
        finally:
            store.close()
        self.assertEqual(self.pending_count(store), 0)
        make_client.assert_not_called()

    @patch('firestore_alerts.firestore.Client')
    def test_emulator_can_receive_synthetic_scent_events(self, make_client):
        os.environ['FIRESTORE_EMULATOR_HOST'] = '127.0.0.1:8080'
        store = self.store()
        try:
            store.enqueue(dict(self.alert, source='scent', label='smoke', synthetic=True),
                          {'distance': .45, 'trigger_sensor': 'bme688'})
        finally:
            store.close()
        reference = make_client.return_value.collection.return_value.document.return_value
        reference.create.assert_called_once()
        document = reference.create.call_args.args[0]
        self.assertEqual(document['source'], 'scent')
        self.assertEqual(document['sensor_id'], 'pi_001:scent')
        self.assertTrue(document['synthetic'])
        self.assertEqual(self.pending_count(store), 0)

    @patch('firestore_alerts.firestore.Client')
    def test_photo_and_event_travel_together_after_restart(self, make_client):
        offline, online = Mock(), Mock()
        offline.batch.return_value.commit.side_effect = TimeoutError('offline')
        make_client.side_effect = [offline, online]
        jpeg = b'\xff\xd8fixture\xff\xd9'
        photo = AlertPhoto(self.alert['timestamp'], 640, 480, jpeg)
        store = self.store('West lab')
        try:
            store.enqueue(self.alert, {}, photo=photo)
        finally:
            store.close()
        self.assertEqual(self.pending_count(store), 1)

        resumed = self.store('East lab')
        resumed.close()
        self.assertEqual(self.pending_count(resumed), 0)
        batch = online.batch.return_value
        batch.commit.assert_called_once()
        event_ref = online.collection.return_value.document.return_value
        photo_ref = event_ref.collection.return_value.document.return_value
        event_ref.collection.assert_called_once_with('photos')
        event_ref.collection.return_value.document.assert_called_once_with('snapshot')
        (written_event, event), (written_photo, image) = [
            call.args for call in batch.create.call_args_list
        ]
        self.assertIs(written_event, event_ref)
        self.assertIs(written_photo, photo_ref)
        self.assertEqual(event['location'], 'West lab')
        self.assertEqual(event['sensor_id'], 'pi_001:acoustic')
        self.assertEqual(event['photo']['document_path'], 'events/episode-1/photos/snapshot')
        self.assertEqual(event['photo']['captured_at'].tzinfo, timezone.utc)
        self.assertNotIn('_queued_jpeg', event)
        self.assertEqual(image, {'jpeg': jpeg, 'content_type': 'image/jpeg'})
