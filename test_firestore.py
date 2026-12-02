
from google.cloud import firestore

db = firestore.Client(
    project="block-scope"
)

device_ref = db.collection("devices").document("pi_001")

device_ref.set({
    "name": "Urban Sensor 01",
    "status": "online",
    "last_seen": firestore.SERVER_TIMESTAMP
}, merge=True)

device = device_ref.get()

print("Firestore connection successful!")
print(device.to_dict())
