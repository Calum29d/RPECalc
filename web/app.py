"""Minimal Flask web server for RPECalc.

Serves one HTML page and one JSON API endpoint, to show how the phone
dashboard will work: the browser loads the page, then JavaScript on the
page asks the API for data and updates the screen.

Run on the Pi (from the project folder, with the venv active):

    python web/app.py

then open http://rpecalc.local:5000 on any device on the same network.
"""

import socket
import struct
import threading
import time
from pathlib import Path

from flask import Flask, jsonify, render_template

app = Flask(__name__)

STARTED_AT = time.monotonic()


def read_cpu_temperature_c() -> float | None:
    """Pi CPU temperature from Linux's thermal sensor; None on other machines."""
    path = Path("/sys/class/thermal/thermal_zone0/temp")
    try:
        return int(path.read_text()) / 1000  # file stores millidegrees
    except (OSError, ValueError):
        return None


# --- MPU6050 accelerometer/gyro -------------------------------------------
MPU_ADDRESS = 0x68      # I2C address of the MPU6050 (AD0 pin low)
REG_PWR_MGMT_1 = 0x6B   # writing 0 here wakes the chip from sleep
REG_DATA_START = 0x3B   # first of 14 data bytes: accel x/y/z, temp, gyro x/y/z
ACCEL_LSB_PER_G = 16384  # default +/-2 g range
GYRO_LSB_PER_DPS = 131   # default +/-250 deg/s range

_bus = None
_bus_lock = threading.Lock()  # Flask may serve requests on several threads


def read_imu() -> dict:
    """Read one sample from the MPU6050. Raises OSError if it can't be reached."""
    global _bus
    from smbus2 import SMBus  # imported here so the app still starts on a PC

    with _bus_lock:
        if _bus is None:
            _bus = SMBus(1)
            _bus.write_byte_data(MPU_ADDRESS, REG_PWR_MGMT_1, 0)
            time.sleep(0.05)
        raw = _bus.read_i2c_block_data(MPU_ADDRESS, REG_DATA_START, 14)

    # 7 big-endian signed 16-bit numbers
    ax, ay, az, t, gx, gy, gz = struct.unpack(">7h", bytes(raw))
    return {
        "accel_g": [round(v / ACCEL_LSB_PER_G, 3) for v in (ax, ay, az)],
        "gyro_dps": [round(v / GYRO_LSB_PER_DPS, 2) for v in (gx, gy, gz)],
        "temperature_c": round(t / 340 + 36.53, 1),  # formula from the datasheet
    }


@app.route("/")
def index():
    """The dashboard page. Flask fills in templates/index.html and returns it."""
    return render_template("index.html")


@app.route("/api/status")
def status():
    """A JSON endpoint. The page's JavaScript calls this every few seconds."""
    return jsonify(
        hostname=socket.gethostname(),
        server_uptime_s=round(time.monotonic() - STARTED_AT, 1),
        cpu_temperature_c=read_cpu_temperature_c(),
    )


@app.route("/api/imu")
def imu():
    """Latest accelerometer and gyro reading, as JSON."""
    try:
        return jsonify(read_imu())
    except (OSError, ImportError) as err:
        return jsonify(error=f"Can't read MPU6050: {err}"), 503


if __name__ == "__main__":
    # host="0.0.0.0" listens on every network interface, so other devices
    # (your phone, your PC) can connect. The default, 127.0.0.1, would only
    # accept connections from the Pi itself.
    app.run(host="0.0.0.0", port=5000)
