"""Native parallel-mode bridge and complete-scan assembler."""
import ctypes as C
import math
from pathlib import Path
from datetime import datetime, timezone

TEMPERATURES = (320, 100, 100, 100, 200, 200, 200, 320, 320, 320)
MULTIPLIERS = (5, 2, 10, 30, 5, 5, 5, 5, 5, 5)
PROFILE = {'id': 'bosch-example-parallel-v1', 'temperature_c': list(TEMPERATURES),
           'duration_multipliers': list(MULTIPLIERS), 'nominal_base_ms': 140}

class Sample(C.Structure):
    _fields_ = [('status', C.c_uint32), ('step', C.c_uint32), ('index', C.c_uint32),
                ('temperature', C.c_double), ('pressure', C.c_double),
                ('humidity', C.c_double), ('resistance', C.c_double)]

class BME688Profile:
    def __init__(self, address=0x77, bus='/dev/i2c-1'):
        lib = Path(__file__).with_name('libblockscope_bme688.so')
        if not lib.exists():
            raise RuntimeError('Run bash build_bme688.sh first.')
        self.lib = C.CDLL(str(lib))
        self.lib.profile_open.argtypes = [C.c_char_p, C.c_int, C.POINTER(C.c_int)]
        self.lib.profile_open.restype = C.c_void_p
        self.lib.profile_poll.argtypes = [C.c_void_p, C.POINTER(Sample)]
        self.lib.profile_poll.restype = C.c_int
        self.lib.profile_close.argtypes = [C.c_void_p]
        self.lib.profile_close.restype = None
        error = C.c_int()
        self.handle = self.lib.profile_open(bus.encode(), address, C.byref(error))
        if not self.handle:
            raise RuntimeError(f'BME688 init failed ({error.value}); -101 means bus open failed, -102 means wrong gas variant.')

    def poll(self):
        out = (Sample * 3)()
        n = self.lib.profile_poll(self.handle, out)
        if n < 0:
            raise OSError(f'Bosch data read failed ({n})')
        for x in out[:n]:
            yield dict(step=int(x.step), meas_index=int(x.index), status=int(x.status),
                       temperature_c=x.temperature, pressure_hpa=x.pressure,
                       humidity_pct=x.humidity, gas_resistance_ohm=x.resistance,
                       received_at=datetime.now(timezone.utc).isoformat())

    def close(self):
        if self.handle:
            self.lib.profile_close(self.handle)
            self.handle = None


def valid(row):
    return (row['status'] & 0xB0 == 0xB0 and 0 <= row['step'] < 10
            and all(math.isfinite(row[k]) for k in ('temperature_c','humidity_pct','pressure_hpa','gas_resistance_ohm'))
            and row['gas_resistance_ohm'] > 0 and row['pressure_hpa'] > 0
            and 0 <= row['humidity_pct'] <= 100)

class ScanAssembler:
    """Assemble one valid gas measurement per heater step, in order.

    In parallel mode, meas_index advances on every TPHG sub-measurement,
    including dummy gas slots. A dummy is not a failed gas measurement.
    Track continuity across all new fields, not just gas-valid fields.
    """
    def __init__(self):
        self.rows = []
        self.last_index = None

    def push(self, row):
        status = row['status']
        if not status & 0x80:
            return None
        idx = row['meas_index']
        if self.last_index is not None:
            delta = (idx - self.last_index) % 256
            if delta == 0:
                return None
            if delta != 1:
                # Conservative: a missed field might have been a real gas sample.
                self.rows = []
        self.last_index = idx
        step = row['step']
        if not 0 <= step < 10:
            self.rows = []
            return None
        if self.rows and step != len(self.rows):
            # A step was skipped, duplicated, or a new cycle started.
            self.rows = []
        if not status & 0x20:
            # Expected intermediate TPHG field; resistance is not fresh.
            return None
        if not valid(row):
            # Gas-valid but unstable heater or invalid numerical data.
            self.rows = []
            return None
        if step == 0:
            self.rows = [row]
        elif self.rows and step == len(self.rows):
            self.rows.append(row)
        else:
            self.rows = []
        if len(self.rows) == 10:
            scan, self.rows = self.rows, []
            return scan
        return None
