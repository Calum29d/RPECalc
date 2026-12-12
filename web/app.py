"""Flask web server for the RPECalc phone dashboard.

Pages (built from templates/, styled by static/style.css):
    /                  main dashboard: pick a lift, battery, shut down
    /lift/<lift>       record a set (not built yet)
    /history/<lift>    past sets for one lift (not built yet)

JSON API (called by static/app.js and, later, the recording pages):
    /api/battery       charge from the UPS HAT
    /api/shutdown      POST: power the Pi off safely
    /api/sets/start    POST {"lift": ...}: start tracking a set
    /api/sets/stop     POST: stop tracking and save to data/sets/<lift>/
    /api/sets/status   is a set being tracked, or how did the last one end
    /api/status, /api/imu   Pi and sensor readings

Run on the Pi (from the project folder, with the venv active):

    python web/app.py

then open http://rpecalc.local:5000 on any device on the same network.

Demo mode (for designing the page on a PC with no sensor):

    python web/app.py --demo

then open http://localhost:5000. The API returns made-up readings that
imitate sets of squats, and tracked sets are marked "simulated".
"""

import argparse
import math
import random
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

from flask import Flask, abort, jsonify, redirect, render_template, request, url_for

PROJECT_DIR = Path(__file__).resolve().parents[1]
# Let this script import the rpecalc package from src/ without installing it.
sys.path.insert(0, str(PROJECT_DIR / "src"))

from rpecalc.tracker import Tracker, TrackerBusy, TrackerIdle  # noqa: E402

# Saved sets go in data/sets/<lift>/. data/ is git-ignored: it's personal data.
SETS_DIR = PROJECT_DIR / "data" / "sets"

app = Flask(__name__)

STARTED_AT = time.monotonic()
DEMO = False  # set by --demo when the script is run


# --- Demo data ---------------------------------------------------------------
# A fake lifter does 5 reps (3 s each), rests 6 s, and repeats. The bar moves
# up and down along the sensor's z axis, so z reads about 1 g (gravity) plus
# the bar's own acceleration; x and y stay near 0 with a little noise.
DEMO_REPS = 5
DEMO_REP_S = 3.0
DEMO_REST_S = 6.0
DEMO_DEPTH_M = 0.6  # how far the bar travels each rep


def demo_imu() -> dict:
    """A made-up MPU6050 reading, in the same shape as read_imu()."""
    t = (time.monotonic() - STARTED_AT) % (DEMO_REPS * DEMO_REP_S + DEMO_REST_S)
    lifting = t < DEMO_REPS * DEMO_REP_S

    vertical_g = 0.0
    tilt_dps = 0.0
    if lifting:
        # Bar height follows a cosine wave: top -> bottom -> top each rep.
        # Its acceleration is the second derivative of that wave.
        w = 2 * math.pi / DEMO_REP_S
        phase = w * t
        vertical_g = (DEMO_DEPTH_M / 2) * w**2 * math.cos(phase) / 9.81
        tilt_dps = 8 * math.sin(phase)  # the bar rocks slightly as it moves

    def noise(size):
        return random.gauss(0, size)

    return {
        "accel_g": [
            round(noise(0.01), 3),
            round(noise(0.01), 3),
            round(1 + vertical_g + noise(0.01), 3),
        ],
        "gyro_dps": [
            round(tilt_dps + noise(0.5), 2),
            round(noise(0.5), 2),
            round(noise(0.5), 2),
        ],
        "temperature_c": round(27 + noise(0.1), 1),
    }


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
_imu_awake = False


def get_bus():
    """The shared I2C bus (bus 1). Call only while holding _bus_lock."""
    global _bus
    from smbus2 import SMBus  # imported here so the app still starts on a PC

    if _bus is None:
        _bus = SMBus(1)
    return _bus


def read_imu_raw() -> tuple[int, ...]:
    """Raw MPU6050 counts: (ax, ay, az, temp, gx, gy, gz). Raises OSError if unreachable."""
    global _imu_awake
    with _bus_lock:
        bus = get_bus()
        if not _imu_awake:
            bus.write_byte_data(MPU_ADDRESS, REG_PWR_MGMT_1, 0)
            time.sleep(0.05)
            _imu_awake = True
        raw = bus.read_i2c_block_data(MPU_ADDRESS, REG_DATA_START, 14)
    # 7 big-endian signed 16-bit numbers
    return struct.unpack(">7h", bytes(raw))


STANDARD_GRAVITY = 9.80665  # m/s^2 per g


def read_imu_si() -> tuple[float, ...]:
    """One reading for the tracker: (ax, ay, az) in m/s^2, (gx, gy, gz) in rad/s.

    Uses the raw counts (not read_imu's rounded values) to keep full precision.
    """
    if DEMO:
        r = demo_imu()
        return (
            *(v * STANDARD_GRAVITY for v in r["accel_g"]),
            *(math.radians(v) for v in r["gyro_dps"]),
        )
    ax, ay, az, _temp, gx, gy, gz = read_imu_raw()
    return (
        *(v / ACCEL_LSB_PER_G * STANDARD_GRAVITY for v in (ax, ay, az)),
        *(math.radians(v / GYRO_LSB_PER_DPS) for v in (gx, gy, gz)),
    )


def read_imu() -> dict:
    """One rounded reading for the JSON API. Raises OSError if unreachable."""
    ax, ay, az, t, gx, gy, gz = read_imu_raw()
    return {
        "accel_g": [round(v / ACCEL_LSB_PER_G, 3) for v in (ax, ay, az)],
        "gyro_dps": [round(v / GYRO_LSB_PER_DPS, 2) for v in (gx, gy, gz)],
        "temperature_c": round(t / 340 + 36.53, 1),  # formula from the datasheet
    }


# --- Battery (Waveshare UPS HAT (C), INA219 power monitor) -----------------
INA219_ADDRESS = 0x43
REG_BUS_VOLTAGE = 0x02  # battery voltage, no calibration needed
REG_SHUNT_VOLTAGE = 0x01  # voltage across the 0.1 ohm sense resistor; its sign
                          # tells us which way current is flowing

# Resting voltage -> charge for a single-cell lithium battery. The curve is
# flat in the middle, so a straight line from 3.0 V to 4.2 V would be
# misleading. Values in between are interpolated.
LIPO_CURVE = [
    (3.27, 0), (3.61, 5), (3.69, 10), (3.71, 15), (3.73, 20), (3.75, 25),
    (3.77, 30), (3.79, 35), (3.80, 40), (3.82, 45), (3.84, 50), (3.85, 55),
    (3.87, 60), (3.91, 65), (3.95, 70), (3.98, 75), (4.02, 80), (4.08, 85),
    (4.11, 90), (4.15, 95), (4.20, 100),
]
CHARGING_SHUNT_MV = 2.0  # above +2 mV (about 20 mA into the battery) = charging


def voltage_to_percent(volts: float) -> int:
    """Estimate battery charge (0-100) from its voltage."""
    if volts <= LIPO_CURVE[0][0]:
        return 0
    for (v1, p1), (v2, p2) in zip(LIPO_CURVE, LIPO_CURVE[1:]):
        if volts <= v2:
            return round(p1 + (volts - v1) / (v2 - v1) * (p2 - p1))
    return 100


def read_battery() -> dict:
    """Read the UPS HAT. Raises OSError if it can't be reached."""
    with _bus_lock:
        bus = get_bus()
        bus_raw = bus.read_word_data(INA219_ADDRESS, REG_BUS_VOLTAGE)
        shunt_raw = bus.read_word_data(INA219_ADDRESS, REG_SHUNT_VOLTAGE)

    # SMBus reads words little-endian; the INA219 sends them big-endian.
    def swap(word):
        return ((word & 0xFF) << 8) | (word >> 8)

    volts = (swap(bus_raw) >> 3) * 0.004          # 4 mV per bit, low 3 bits are flags
    shunt_mv = struct.unpack(">h", swap(shunt_raw).to_bytes(2, "big"))[0] * 0.01
    return {
        "percent": voltage_to_percent(volts),
        "voltage": round(volts, 3),
        "charging": shunt_mv > CHARGING_SHUNT_MV,
    }


def demo_battery() -> dict:
    """Made-up battery that drains 1% a minute from 82%, then starts again."""
    minutes = (time.monotonic() - STARTED_AT) / 60
    percent = 82 - int(minutes) % 80
    return {"percent": percent, "voltage": None, "charging": False}


# --- Pages -------------------------------------------------------------------
# The three lifts, in the order they appear. The key is used in URLs.
LIFTS = {"squat": "Squat", "bench": "Bench", "deadlift": "Deadlift"}


@app.context_processor
def add_lifts():
    """Make LIFTS available inside every template."""
    return {"lifts": LIFTS}


@app.route("/")
def index():
    """The main dashboard."""
    return render_template("index.html")


@app.route("/lift/<lift>")
def lift(lift):
    """Where a set will be recorded. Empty for now."""
    if lift not in LIFTS:
        abort(404)
    return render_template("lift.html", lift=lift)


@app.route("/history")
def history_default():
    return redirect(url_for("history", lift="squat"))


@app.route("/history/<lift>")
def history(lift):
    """Past sets for one lift. Empty for now."""
    if lift not in LIFTS:
        abort(404)
    return render_template("history.html", lift=lift)


@app.route("/api/battery")
def battery():
    """Battery charge for the indicator in the top right."""
    if DEMO:
        return jsonify(demo_battery())
    try:
        return jsonify(read_battery())
    except (OSError, ImportError) as err:
        return jsonify(error=f"Can't read the battery: {err}"), 503


SHUTDOWN_COMMAND = "/usr/sbin/shutdown"


@app.route("/api/shutdown", methods=["POST"])
def shutdown():
    """Power the Pi off safely, so the battery can then be switched off.

    Needs a sudoers rule letting this user run /usr/sbin/shutdown without a
    password (see the README). In demo mode nothing is shut down.
    """
    if DEMO:
        return jsonify(ok=True, demo=True)

    # Check permission first, so the phone gets a clear error instead of a
    # Pi that silently stays on. "sudo -n" fails instead of asking for a password.
    allowed = subprocess.run(
        ["sudo", "-n", "-l", SHUTDOWN_COMMAND],
        capture_output=True,
    ).returncode == 0
    if not allowed:
        return jsonify(error="The Pi isn't set up to shut down from the dashboard yet."), 500

    # Wait a moment before shutting down, so this reply reaches the phone.
    def power_off():
        time.sleep(1)
        subprocess.run(["sudo", "-n", SHUTDOWN_COMMAND, "-h", "now"])

    threading.Thread(target=power_off, daemon=True).start()
    return jsonify(ok=True)


@app.route("/api/status")
def status():
    """A JSON endpoint. The page's JavaScript calls this every few seconds."""
    cpu_temperature = read_cpu_temperature_c()
    if DEMO:
        cpu_temperature = round(45 + random.gauss(0, 0.5), 1)
    return jsonify(
        hostname=socket.gethostname(),
        server_uptime_s=round(time.monotonic() - STARTED_AT, 1),
        cpu_temperature_c=cpu_temperature,
        demo=DEMO,
    )


@app.route("/api/imu")
def imu():
    """Latest accelerometer and gyro reading, as JSON."""
    if DEMO:
        return jsonify(demo_imu())
    try:
        return jsonify(read_imu())
    except (OSError, ImportError) as err:
        return jsonify(error=f"Can't read MPU6050: {err}"), 503


# --- Tracking sets -------------------------------------------------------------
# One Tracker for the whole app, created on first use (after --demo is read,
# so demo sets are labelled "simulated" and never mistaken for real ones).
_tracker: Tracker | None = None


def get_tracker() -> Tracker:
    global _tracker
    if _tracker is None:
        _tracker = Tracker(
            read_sample=read_imu_si,
            save_dir=SETS_DIR,
            source="simulated" if DEMO else "mpu6050",
        )
    return _tracker


@app.route("/api/sets/start", methods=["POST"])
def start_set():
    """Start tracking a set. Body: {"lift": "squat" | "bench" | "deadlift"}."""
    lift = (request.get_json(silent=True) or {}).get("lift")
    if lift not in LIFTS:
        return jsonify(error=f"Unknown lift: {lift!r}"), 400

    # Check the sensor answers before starting, so the phone hears about a
    # problem now rather than finding an empty set later.
    try:
        read_imu_si()
    except (OSError, ImportError) as err:
        return jsonify(error=f"Can't reach the sensor: {err}"), 503

    try:
        get_tracker().start(lift)
    except TrackerBusy as err:
        return jsonify(error=str(err).capitalize() + ".", **get_tracker().status()), 409
    return jsonify(get_tracker().status())


@app.route("/api/sets/stop", methods=["POST"])
def stop_set():
    """Stop tracking and save the set."""
    try:
        result = get_tracker().stop()
    except TrackerIdle:
        # Already stopped (Stop tapped twice, or the time limit got there
        # first): report the last set rather than an error.
        return jsonify(get_tracker().status()), 409
    return jsonify(result.to_dict())


@app.route("/api/sets/status")
def set_status():
    """Whether a set is being tracked, or how the last one ended."""
    return jsonify(get_tracker().status())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="RPECalc dashboard server")
    parser.add_argument(
        "--demo", action="store_true",
        help="serve made-up sensor data instead of reading the MPU6050",
    )
    DEMO = parser.parse_args().demo
    if DEMO:
        # Pick up edits to templates/index.html on a browser refresh,
        # without restarting the server.
        app.config["TEMPLATES_AUTO_RELOAD"] = True
        print("Demo mode: serving made-up sensor data")

    # host="0.0.0.0" listens on every network interface, so other devices
    # (your phone, your PC) can connect. The default, 127.0.0.1, would only
    # accept connections from the Pi itself.
    app.run(host="0.0.0.0", port=5000)
