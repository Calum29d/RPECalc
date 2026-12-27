"""Dating sets by the phone's clock when the Pi's own is wrong."""

import importlib.util
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from rpecalc.clock import Clock
from rpecalc.recording import load_recording

# Half past midnight in British Summer Time: still the day before in UTC.
GYM = datetime(2030, 7, 4, 0, 30, tzinfo=timezone(timedelta(hours=1)))
GYM_TIME = {"epoch_ms": GYM.timestamp() * 1000, "utc_offset_min": 60}


def test_uses_the_pis_time_until_the_phone_gives_one():
    clock = Clock()
    assert abs(clock.now() - datetime.now(timezone.utc)) < timedelta(seconds=5)

    assert clock.set_from_phone(**GYM_TIME) is True
    assert abs(clock.now() - GYM) < timedelta(seconds=5)
    assert clock.now().strftime("%Y-%m-%d %H:%M") == "2030-07-04 00:30"


def test_time_carries_on_and_ignores_the_pis_clock_jumping(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(time, "monotonic", lambda: 100.0)
    clock.set_from_phone(**GYM_TIME)
    monkeypatch.setattr(time, "time", lambda: 0.0)
    monkeypatch.setattr(time, "monotonic", lambda: 100.0 + 3600)
    assert clock.now() == GYM + timedelta(hours=1)


def test_only_a_noticeable_difference_counts_as_a_change():
    clock = Clock()
    clock.set_from_phone(**GYM_TIME)
    assert clock.set_from_phone(GYM_TIME["epoch_ms"] + 5000, 60) is False
    assert clock.set_from_phone(GYM_TIME["epoch_ms"], 120) is True   # a new time zone


@pytest.mark.parametrize("epoch_ms, offset", [
    (None, None), ("soon", 0), (0, 0), (float("nan"), 0), (float("inf"), 0),
    (GYM_TIME["epoch_ms"], 5000), (GYM_TIME["epoch_ms"], float("nan")), ([], {}),
])
def test_nonsense_times_are_refused_and_change_nothing(epoch_ms, offset):
    clock = Clock()
    with pytest.raises(ValueError):
        clock.set_from_phone(epoch_ms, offset)
    assert abs(clock.now() - datetime.now(timezone.utc)) < timedelta(seconds=5)


@pytest.fixture
def web(tmp_path, monkeypatch):
    app_path = Path(__file__).resolve().parents[1] / "web" / "app.py"
    spec = importlib.util.spec_from_file_location("rpecalc_web_app_clock", app_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "SETS_DIR", tmp_path)
    monkeypatch.setattr(module, "read_imu_si", lambda: (0.0, 0.0, 9.81, 0.0, 0.0, 0.0))
    module.app.config["TESTING"] = True
    return module


def record(client, **extra):
    started = client.post("/api/sets/start", json={"lift": "squat", "weight_kg": 100, "reps": 5, **extra})
    assert started.status_code == 200
    time.sleep(0.1)
    return client.post("/api/sets/stop").get_json()["file"]


def test_a_set_is_dated_by_the_phone(web, tmp_path):
    client = web.app.test_client()
    name = record(client, **GYM_TIME)

    assert name.startswith("2030-07-04_00-30-")
    saved = datetime.fromisoformat(load_recording(tmp_path / "squat" / name).created_utc)
    assert abs(saved - GYM) < timedelta(seconds=10)
    # "Today" follows the phone too, so the set can be found and rated.
    assert client.get("/api/sets/squat/unrated").get_json()["set"]["file"] == name
    assert "Today" in client.get("/history/squat").get_data(as_text=True)


def test_a_bad_time_never_stops_a_set(web):
    name = record(web.app.test_client(), epoch_ms="soon", utc_offset_min=None)
    assert name.startswith(datetime.now().strftime("%Y-%m-%d"))


def test_the_time_route(web):
    client = web.app.test_client()
    assert client.post("/api/time", json=GYM_TIME).get_json() == {"changed": True}
    assert client.post("/api/time", json=GYM_TIME).get_json() == {"changed": False}
    assert client.post("/api/time", json={}).status_code == 400
    assert client.post("/api/time", data="hello").status_code == 400
