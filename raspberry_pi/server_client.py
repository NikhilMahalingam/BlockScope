

def handle_server_response(response):
    """TODO: validate response and handle explicitly supported server actions.

    Runs on the networking thread. Do not execute arbitrary server commands.
    """
    pass


class ServerClient:
    def __init__(self, base_url=SERVER_URL, device_id=DEVICE_ID, token=API_TOKEN,
                 response_handler=handle_server_response):
        self.url = base_url.rstrip("/") + ENDPOINT
        self.device_id = device_id
        self.token = token
        self.response_handler = response_handler
        self.enabled = bool(base_url) and ".example" not in base_url
        self._pending = queue.Queue(maxsize=QUEUE_SIZE)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._worker = None
        self._warned = False

    def send_nh3(self, reading):
        return self.send_json("nh3", reading)

    def send_mq135(self, reading):
        return self.send_json("mq135", reading)

    def send_bme688(self, reading):
        return self.send_json("bme688", reading)

    def send_json(self, sensor, reading):
        """Queue a JSON reading; returns True if queued, NOT if delivered."""
        if sensor not in ("nh3", "mq135", "bme688"):
            raise ValueError(f"Unknown environmental sensor: {sensor}")
        values = dict(reading)
        timestamp = values.pop("timestamp", None) or utc_timestamp()
        payload = {
            "type": "environmental_reading",
            "device_id": self.device_id,
            "reading_id": str(uuid4()),
            "timestamp": timestamp,
            "sensor": sensor,
            "readings": values,
        }
        # Serialize now so a later change to the caller's dict cannot alter data.
        body = json.dumps(payload, allow_nan=False).encode("utf-8")
        with self._lock:
            if not self.enabled:
                if not self._warned:
                    log.warning("Cloud upload disabled: set AIOT_SERVER_URL or edit SERVER_URL")
                    self._warned = True
                return False
            if self._stop.is_set():
                return False
            if self._worker is None:
                self._worker = threading.Thread(target=self._run, name="telemetry", daemon=True)
                self._worker.start()
            try:
                self._pending.put_nowait(body)
            except queue.Full:
                # Real-time telemetry: prefer recent data over stale backlog.
                try:
                    self._pending.get_nowait()
                    self._pending.task_done()
                except queue.Empty:
                    pass
                self._pending.put_nowait(body)
                log.warning("Telemetry queue full; dropped oldest pending reading")
        return True

    def _run(self):
        while not self._stop.is_set() or not self._pending.empty():
            try:
                body = self._pending.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                headers = {"Content-Type": "application/json", "Accept": "application/json"}
                if self.token:
                    headers["Authorization"] = f"Bearer {self.token}"
                request = Request(self.url, data=body, headers=headers, method="POST")
                with urlopen(request, timeout=HTTP_TIMEOUT) as response:
                    raw = response.read(65537)
                    if len(raw) > 65536:
                        raise ValueError("Server response exceeds 64 KiB")
                    if raw:
                        self.response_handler(json.loads(raw))
            except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
                log.warning("Telemetry POST/response failed: %s", exc)
            except Exception:
                log.exception("Telemetry worker/response handler failed")
            finally:
                self._pending.task_done()

    def close(self, timeout=2.0):
        """Best-effort shutdown; unfinished queued readings may be lost."""
        with self._lock:
            self._stop.set()
            worker = self._worker
        if worker is not None:
            worker.join(timeout=timeout)


# Shared client, started only when the first reading is queued.
client = ServerClient()
atexit.register(client.close)


def send_nh3(reading):
    return client.send_nh3(reading)


def send_mq135(reading):
    return client.send_mq135(reading)


def send_bme688(reading):
    return client.send_bme688(reading)


if __name__ == "__main__":
    # Send one illustrative sample per sensor (not actual hardware readings).
    logging.basicConfig(level=logging.INFO)
    if not client.enabled:
        print("Set AIOT_SERVER_URL to your server URL before running this test.")