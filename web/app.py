"""Flask web server for the RPECalc phone dashboard.

Pages (built from templates/, styled by static/style.css):
    /                  main dashboard: pick a lift, battery, shut down
    /lift/<lift>       record a set, then rate it, correct it or discard it
    /history/<lift>    past sets for one lift, by day
    /history/<lift>/<file>   one past set with its bar speed graphs

JSON API (called by static/app.js and, later, the recording pages):
    /api/battery       charge from the UPS HAT
    /api/shutdown      POST: power the Pi off safely
    /api/sets/start    POST {"lift", "weight_kg", "reps"}: start tracking a set
    /api/sets/stop     POST: stop, save to data/sets/<lift>/, return the set
                       with its bar speed per rep ("analysis", see rpecalc/velocity.py)
    /api/sets/status   is a set being tracked, or how did the last one end
    /api/sets/<lift>/unrated          today's latest set, if not rated yet
    /api/sets/<lift>/<file>           PATCH: correct weight/reps, add your RPE
    /api/sets/<lift>/<file>/discard   POST: hide a set (restorable)
    /api/sets/<lift>/<file>/restore   POST: undo a discard
    /api/time          POST {"epoch_ms", "utc_offset_min"}: the phone's time, since
                       the Pi doesn't know it without internet (see rpecalc/clock.py)
    /api/status, /api/imu   Pi and sensor readings

Run on the Pi (from the project folder, with the venv active):

    python web/app.py

then open http://rpecalc.local:5000 on any device on the same network.
"""

import math
import socket
import struct
import subprocess
import sys
import threading
import time
from datetime import date, datetime
from pathlib import Path

from flask import Flask, abort, jsonify, redirect, render_template, request, url_for

PROJECT_DIR = Path(__file__).resolve().parents[1]
# Let this script import the rpecalc package from src/ without installing it.
sys.path.insert(0, str(PROJECT_DIR / "src"))

from rpecalc.clock import Clock  # noqa: E402
from rpecalc.recording import MAX_REPS, MAX_WEIGHT_KG, load_recording, read_set_details  # noqa: E402
from rpecalc.sets import (  # noqa: E402
    SET_NAME, SetNotFound, discard_set, latest_set, list_sets, restore_set, set_path, update_set,
)
from rpecalc.tracker import Tracker, TrackerBusy, TrackerIdle  # noqa: E402
from rpecalc.velocity import analyse_velocity  # noqa: E402

# Saved sets go in data/sets/<lift>/. data/ is git-ignored: it's personal data.
SETS_DIR = PROJECT_DIR / "data" / "sets"

app = Flask(__name__)

STARTED_AT = time.monotonic()
clock = Clock()   # use this, not datetime.now(), for anything the lifter sees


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



# --- Pages -------------------------------------------------------------------
# The three lifts, in the order they appear. The key is used in URLs.
LIFTS = {"squat": "Squat", "bench": "Bench", "deadlift": "Deadlift"}


@app.context_processor
def add_lifts():
    """Make LIFTS available inside every template."""
    return {"lifts": LIFTS}


def day_label(day: date) -> str:
    """"today", "yesterday", "Tue", or "3 Dec" for anything older than a week."""
    days_ago = (clock.now().date() - day).days
    if days_ago == 0:
        return "today"
    if days_ago == 1:
        return "yesterday"
    if 0 < days_ago < 7:
        return day.strftime("%a")
    return f"{day.day} {day.strftime('%b')}"


def set_day(path: Path) -> date | None:
    """The local date a set was recorded, from its file name."""
    match = SET_NAME.match(path.name)
    return datetime.strptime(match.group(1), "%Y-%m-%d_%H-%M-%S").date() if match else None


def format_kg(kg: float) -> str:
    return f"{kg:g} kg"


def last_set_summary(lift: str) -> dict:
    """The lift's most recent set, for its button on the home page.

    {"load": "100 kg × 5" or None, "when": "today" or "", "rpe": 8.5 or None,
    "speeds": [0.52, 0.49, ...]}, or None when there are no sets yet.
    """
    path = latest_set(SETS_DIR, lift)
    if path is None:
        return None
    details = read_set_details(path)
    day = set_day(path)
    load = None
    # Older sets were saved before weight and reps were asked for.
    if details["weight_kg"] is not None and details["reps"] is not None:
        load = f"{format_kg(details['weight_kg'])} × {details['reps']}"
    return {
        "load": load,
        "when": day_label(day) if day is not None else "",
        "rpe": details["reported_rpe"],
        "speeds": rep_speeds(path),
    }


@app.route("/")
def index():
    """The main dashboard."""
    last_sets = {key: last_set_summary(key) for key in LIFTS}
    return render_template("index.html", last_sets=last_sets)


@app.route("/lift/<lift>")
def lift(lift):
    """Record a set: weight and reps, Start/Stop, then rate it."""
    if lift not in LIFTS:
        abort(404)
    return render_template("lift.html", lift=lift, last_set=last_set_summary(lift))


@app.route("/history")
def history_default():
    return redirect(url_for("history", lift="squat"))


def day_heading(day: date) -> str:
    """"Today", "Yesterday", or "Sat 12 Dec": a heading for a day's sets."""
    days_ago = (clock.now().date() - day).days
    if days_ago == 0:
        return "Today"
    if days_ago == 1:
        return "Yesterday"
    return f"{day.strftime('%a')} {day.day} {day.strftime('%b')}"


def past_sets(lift: str) -> list[dict]:
    """A lift's saved sets grouped by day, newest day and newest set first.

    Each day is {"heading": "Today", "sets": [...]}, and each set is
    {"time": "14:26", "load": "100 kg × 5" or None, "rpe": 8.5 or None,
    "speeds": [0.52, 0.49, ...]}. Only the newest sets get their speeds (see
    HISTORY_SPEEDS), so a long history doesn't keep a Pi Zero busy.
    """
    days: list[dict] = []
    for index, path in enumerate(reversed(list_sets(SETS_DIR, lift))):
        started = datetime.strptime(SET_NAME.match(path.name).group(1), "%Y-%m-%d_%H-%M-%S")
        details = read_set_details(path)
        load = None
        if details["weight_kg"] is not None and details["reps"] is not None:
            load = f"{format_kg(details['weight_kg'])} × {details['reps']}"
        heading = day_heading(started.date())
        if not days or days[-1]["heading"] != heading:
            days.append({"heading": heading, "sets": []})
        days[-1]["sets"].append({
            "file": path.name,
            "time": started.strftime("%H:%M"),
            "load": load,
            "rpe": details["reported_rpe"],
            "speeds": rep_speeds(path) if index < HISTORY_SPEEDS else [],
        })
    return days


@app.route("/history/<lift>")
def history(lift):
    """Past sets for one lift, newest first."""
    if lift not in LIFTS:
        abort(404)
    return render_template("history.html", lift=lift, days=past_sets(lift))


@app.route("/history/<lift>/<name>")
def set_detail(lift, name):
    """One past set: its load, when, its RPE, and the same graphs as after recording."""
    try:
        path = saved_set_path(lift, name)
    except SetNotFound:
        abort(404)
    if not path.is_file():   # discarded, or never existed
        abort(404)
    details = describe_saved(lift, name)
    started = datetime.strptime(SET_NAME.match(name).group(1), "%Y-%m-%d_%H-%M-%S")
    load = None
    if details["weight_kg"] is not None and details["reps"] is not None:
        load = f"{format_kg(details['weight_kg'])} × {details['reps']}"
    day = day_heading(started.date())
    if day in ("Today", "Yesterday"):
        day = day.lower()   # it follows the lift's name: "Squat, today at 14:26"
    when = f"{day} at {started:%H:%M}"
    return render_template("set.html", lift=lift, set=details, load=load, when=when)


@app.route("/api/battery")
def battery():
    """Battery charge for the indicator in the top right."""
    try:
        return jsonify(read_battery())
    except (OSError, ImportError) as err:
        return jsonify(error=f"Can't read the battery: {err}"), 503


# The one command the sudoers rule allows (see deploy/allow-shutdown.sh).
SHUTDOWN_ARGS = ["/usr/sbin/shutdown", "-h", "now"]


@app.route("/api/shutdown", methods=["POST"])
def shutdown():
    """Power the Pi off safely, so the battery can then be switched off.

    Needs a sudoers rule letting this user run that command without a
    password: run deploy/allow-shutdown.sh once (see the README). A set that
    is being recorded is saved first, so it isn't lost.
    """
    # Check permission first, so the phone gets a clear error instead of a
    # Pi that silently stays on. "sudo -n" fails instead of asking for a password.
    allowed = subprocess.run(
        ["sudo", "-n", "-l", *SHUTDOWN_ARGS],
        capture_output=True,
    ).returncode == 0
    if not allowed:
        return jsonify(
            error="The Pi isn't set up to shut down from the dashboard yet. "
                  "On the Pi, run: sudo sh deploy/allow-shutdown.sh"
        ), 500

    saved_set = False
    if get_tracker().is_tracking:
        try:
            get_tracker().stop()
            saved_set = True
        except TrackerIdle:
            pass  # it finished by itself a moment ago, and was saved

    # Wait a moment before shutting down, so this reply reaches the phone.
    def power_off():
        time.sleep(1)
        subprocess.run(["sudo", "-n", *SHUTDOWN_ARGS])

    threading.Thread(target=power_off, daemon=True).start()
    return jsonify(ok=True, saved_set=saved_set)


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
        return jsonify(error=f"Can't read the MPU6050: {err}"), 503


@app.route("/api/time", methods=["POST"])
def set_time():
    """Take the phone's time. "changed" says whether dates on the page may now be wrong."""
    body = request.get_json(silent=True) or {}
    try:
        changed = clock.set_from_phone(body.get("epoch_ms"), body.get("utc_offset_min"))
    except ValueError as err:
        return jsonify(error=f"Couldn't use that time: {err}."), 400
    return jsonify(changed=changed)


# --- Tracking sets -------------------------------------------------------------
# One Tracker for the whole app, created on first use.
_tracker: Tracker | None = None


def get_tracker() -> Tracker:
    global _tracker
    if _tracker is None:
        _tracker = Tracker(
            read_sample=read_imu_si,
            save_dir=SETS_DIR,
            source="mpu6050",
            now=clock.now,
        )
    return _tracker


@app.route("/api/sets/start", methods=["POST"])
def start_set():
    """Start tracking a set.

    Body: {"lift": "squat" | "bench" | "deadlift", "weight_kg": 100, "reps": 5}
    and optionally the phone's time, as for /api/time, to date the set by.
    """
    body = request.get_json(silent=True) or {}
    lift = body.get("lift")
    if lift not in LIFTS:
        return jsonify(error=f"Unknown lift: {lift!r}"), 400

    # Weight and reps are required: without them the set can't be grouped
    # with others of the same load later.
    try:
        weight_kg = float(body.get("weight_kg"))
        reps = int(body.get("reps"))
    except (TypeError, ValueError):
        return jsonify(error="Enter the weight and reps before recording."), 400
    if not 0 < weight_kg <= MAX_WEIGHT_KG:
        return jsonify(error=f"Weight must be between 0 and {MAX_WEIGHT_KG:g} kg."), 400
    if not 1 <= reps <= MAX_REPS:
        return jsonify(error=f"Reps must be between 1 and {MAX_REPS}."), 400

    # Check the sensor answers before starting, so the phone hears about a
    # problem now rather than finding an empty set later.
    try:
        read_imu_si()
    except (OSError, ImportError) as err:
        return jsonify(error=f"Can't reach the sensor: {err}"), 503

    # Sent again here in case the Pi has restarted since the page was opened.
    # A bad time is no reason to refuse a set.
    try:
        clock.set_from_phone(body.get("epoch_ms"), body.get("utc_offset_min"))
    except ValueError:
        pass

    try:
        get_tracker().start(lift, weight_kg=weight_kg, reps=reps)
    except TrackerBusy as err:
        return jsonify(error=str(err).capitalize() + ".", **get_tracker().status()), 409
    return jsonify(get_tracker().status())


# Analysing a set takes a moment on a Pi Zero, and the page asks for the same
# set again every time it's rated or edited. Keyed on the file's modified time,
# so a correction to the reps (which rewrites the file) is analysed afresh.
_analysis_cache: dict[tuple[str, int], dict] = {}
ANALYSIS_CACHE_SIZE = 8


def analyse_saved_set(path: Path) -> dict:
    """Bar speed for each rep of a saved set, as JSON (see rpecalc.velocity).

    Never raises: a set that can't be analysed still has to be ratable, so a
    failure comes back as {"error": ...} for the page to show.
    """
    try:
        key = (str(path), path.stat().st_mtime_ns)
        if key not in _analysis_cache:
            if len(_analysis_cache) >= ANALYSIS_CACHE_SIZE:
                _analysis_cache.clear()
            _analysis_cache[key] = analyse_velocity(load_recording(path)).to_dict()
        return _analysis_cache[key]
    except Exception as err:  # noqa: BLE001 - see docstring
        app.logger.exception("Couldn't analyse %s", path)
        return {"error": f"Couldn't work out bar speed for this set ({type(err).__name__})."}


# Bar speed per rep for the small rep ladders on the home page and in Past
# lifts. Just a few numbers per set, so every set's are kept until it changes.
_speeds_cache: dict[tuple[str, int], list[float]] = {}
HISTORY_SPEEDS = 40   # Past lifts works out speeds for this many of the newest sets


def rep_speeds(path: Path) -> list[float]:
    """Each rep's bar speed (m/s) for a saved set; [] if it can't be worked out."""
    try:
        key = (str(path), path.stat().st_mtime_ns)
    except OSError:
        return []
    if key not in _speeds_cache:
        analysis = analyse_saved_set(path)
        _speeds_cache[key] = [rep["mean_m_s"] for rep in analysis.get("reps", [])]
    return _speeds_cache[key]


def describe_set(result) -> dict:
    """A finished set as JSON, with its bar speed analysis when it was saved.

    Details come from the saved file, so corrections made after the set show up.
    """
    data = result.to_dict()
    if result.path is not None and result.path.is_file():
        details = read_set_details(result.path)
        data.update(
            weight_kg=details["weight_kg"], reps=details["reps"],
            reported_rpe=details["reported_rpe"],
            analysis=analyse_saved_set(result.path),
        )
    return data


def tracker_status() -> dict:
    status = get_tracker().status()
    last = get_tracker().last_result
    # A discarded set is gone as far as the page is concerned.
    if not status["tracking"] and last is not None and (last.path is None or last.path.is_file()):
        status["last_set"] = describe_set(last)
    return status


def describe_saved(lift: str, name: str) -> dict:
    """A saved set as JSON, in the same shape as describe_set."""
    path = set_path(SETS_DIR, lift, name)
    details = read_set_details(path)
    last = get_tracker().last_result
    extra = last.to_dict() if last is not None and last.path == path else {}
    return {
        **extra,
        "lift": lift,
        "file": name,
        "weight_kg": details["weight_kg"],
        "reps": details["reps"],
        "reported_rpe": details["reported_rpe"],
        "analysis": analyse_saved_set(path),
    }


@app.route("/api/sets/stop", methods=["POST"])
def stop_set():
    """Stop tracking, save the set, and return it."""
    try:
        result = get_tracker().stop()
    except TrackerIdle:
        # Already stopped (Stop tapped twice, or the time limit got there
        # first): report the last set rather than an error.
        return jsonify(tracker_status()), 409
    return jsonify(describe_set(result))


@app.route("/api/sets/status")
def set_status():
    """Whether a set is being tracked, or how the last one ended."""
    return jsonify(tracker_status())


@app.route("/api/sets/<lift>/unrated")
def unrated_set(lift):
    """Today's most recent set for this lift, if it hasn't been rated yet.

    The lift page reopens it, so a set isn't lost from rating just because
    the page was reloaded or closed after Stop. {"set": null} if there's none.
    """
    if lift not in LIFTS:
        abort(404)
    path = latest_set(SETS_DIR, lift)
    if path is None or set_day(path) != clock.now().date():
        return jsonify(set=None)
    if read_set_details(path)["reported_rpe"] is not None:
        return jsonify(set=None)
    return jsonify(set=describe_saved(lift, path.name))


def saved_set_path(lift: str, name: str) -> Path:
    if lift not in LIFTS:
        raise SetNotFound(name)
    return set_path(SETS_DIR, lift, name)


@app.route("/api/sets/<lift>/<name>", methods=["PATCH"])
def edit_set(lift, name):
    """Correct a saved set or add how hard it felt.

    Body: any of {"weight_kg": 100, "reps": 5, "reported_rpe": 8.5}.
    "reported_rpe": null removes the rating.
    """
    body = request.get_json(silent=True) or {}
    try:
        path = saved_set_path(lift, name)
        weight_kg = float(body["weight_kg"]) if "weight_kg" in body else None
        reps = int(body["reps"]) if "reps" in body else None
        rpe = body.get("reported_rpe")
        update_set(
            path, weight_kg=weight_kg, reps=reps,
            reported_rpe=float(rpe) if rpe is not None else None,
            clear_rpe="reported_rpe" in body and rpe is None,
        )
    except SetNotFound:
        return jsonify(error="That set isn't on the Pi any more."), 404
    except (TypeError, ValueError) as err:
        message = str(err) if str(err)[:1].isupper() else "Check the weight, reps and RPE."
        return jsonify(error=message), 400
    return jsonify(describe_saved(lift, name))


@app.route("/api/sets/<lift>/<name>/discard", methods=["POST"])
def discard(lift, name):
    """Throw a set away (a false start, say). Restorable with /restore."""
    try:
        discard_set(saved_set_path(lift, name))
    except SetNotFound:
        return jsonify(error="That set isn't on the Pi any more."), 404
    return jsonify(ok=True)


@app.route("/api/sets/<lift>/<name>/restore", methods=["POST"])
def restore(lift, name):
    """Undo a discard."""
    try:
        restore_set(saved_set_path(lift, name))
    except SetNotFound:
        return jsonify(error="That set can't be restored."), 404
    except FileExistsError:
        return jsonify(error="That set has already been restored."), 409
    return jsonify(describe_saved(lift, name))


if __name__ == "__main__":
    # host="0.0.0.0" listens on every network interface, so other devices
    # (your phone, your PC) can connect. The default, 127.0.0.1, would only
    # accept connections from the Pi itself.
    app.run(host="0.0.0.0", port=5000)
