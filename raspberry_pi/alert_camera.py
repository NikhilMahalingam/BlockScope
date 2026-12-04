"""Camera access and bounded JPEG snapshots for event photos."""
from contextlib import contextmanager
from dataclasses import dataclass
import threading
import time

import config as c


MAX_JPEG_BYTES = 256 * 1024
MAX_FRAME_AGE_S = 2.0
MAX_PHOTO_EDGE = 960


@dataclass(frozen=True)
class AlertPhoto:
    captured_at: str
    width: int
    height: int
    jpeg: bytes


def encode_photo(frame, captured_at):
    import cv2

    height, width = frame.shape[:2]
    if max(width, height) > MAX_PHOTO_EDGE:
        scale = MAX_PHOTO_EDGE / max(width, height)
        width, height = max(1, round(width * scale)), max(1, round(height * scale))
        frame = cv2.resize(frame, (width, height), interpolation=cv2.INTER_AREA)
    for quality in (80, 60, 40):
        ok, encoded = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
        if ok and 0 < encoded.nbytes <= MAX_JPEG_BYTES:
            return AlertPhoto(captured_at, width, height, encoded.tobytes())
    return None


class LatestFrame:
    def __init__(self):
        self._lock = threading.Lock()
        self._latest = None

    def publish(self, frame, captured_at, captured_monotonic):
        entry = (frame.copy(), captured_at, captured_monotonic)
        with self._lock:
            self._latest = entry

    def clear(self):
        with self._lock:
            self._latest = None

    def photo(self):
        with self._lock:
            entry = self._latest
        if entry is None:
            return None
        frame, captured_at, captured_monotonic = entry
        if time.monotonic() - captured_monotonic > MAX_FRAME_AGE_S:
            return None
        return encode_photo(frame, captured_at)


@contextmanager
def camera_stream(backend, device):
    if backend == 'picamera2':
        try:
            from picamera2 import Picamera2
        except ImportError as exc:
            raise RuntimeError('Install python3-picamera2 and use a venv with system packages') from exc

        camera = Picamera2(int(device))
        try:
            # RGB888 is BGR in the array returned by Picamera2, as OpenCV expects.
            settings = camera.create_video_configuration(
                main={'size': (c.CAMERA_WIDTH, c.CAMERA_HEIGHT), 'format': 'RGB888'},
                controls={'FrameRate': c.CAMERA_FPS},
            )
            camera.configure(settings)
            camera.start()
            yield camera.capture_array
        finally:
            camera.close()
        return

    import cv2

    camera = cv2.VideoCapture(device, cv2.CAP_V4L2)
    try:
        if not camera.isOpened():
            raise RuntimeError(f'Cannot open UVC camera {device}')
        camera.set(cv2.CAP_PROP_FRAME_WIDTH, c.CAMERA_WIDTH)
        camera.set(cv2.CAP_PROP_FRAME_HEIGHT, c.CAMERA_HEIGHT)
        camera.set(cv2.CAP_PROP_FPS, c.CAMERA_FPS)

        def read_frame():
            ok, frame = camera.read()
            if not ok:
                raise RuntimeError('Camera frame capture failed')
            return frame

        yield read_frame
    finally:
        camera.release()
