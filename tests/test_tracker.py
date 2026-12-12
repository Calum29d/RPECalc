"""Tests for tracking a set in the background and saving it."""

import time

import pytest

from rpecalc.recording import load_recording
from rpecalc.tracker import Tracker, TrackerBusy, TrackerIdle

STILL = (0.0, 0.0, 9.81, 0.0, 0.0, 0.0)  # sensor lying flat, not moving


def still_sensor():
    return STILL


def make_tracker(tmp_path, read_sample=still_sensor, **kwargs) -> Tracker:
    return Tracker(read_sample=read_sample, save_dir=tmp_path, source="simulated", **kwargs)


def wait_until_stopped(tracker: Tracker, timeout_s: float = 3.0) -> None:
    deadline = time.monotonic() + timeout_s
    while tracker.is_tracking:
        assert time.monotonic() < deadline, "tracker didn't stop on its own"
        time.sleep(0.01)


def test_start_then_stop_saves_a_loadable_recording(tmp_path):
    tracker = make_tracker(tmp_path, rate_hz=100)

    tracker.start("squat", weight_kg=102.5, reps=5)
    time.sleep(0.3)
    result = tracker.stop()

    assert result.stopped_by == "user"
    assert result.error is None
    assert result.path.parent == tmp_path / "squat"
    rec = load_recording(result.path)
    assert rec.source == "simulated"
    assert (rec.lift, rec.weight_kg, rec.reps) == ("squat", 102.5, 5)
    assert (result.weight_kg, result.reps) == (102.5, 5)
    assert len(rec) == result.samples
    assert rec.accel[0, 2] == pytest.approx(9.81)


def test_samples_arrive_at_roughly_the_requested_rate(tmp_path):
    tracker = make_tracker(tmp_path, rate_hz=100)

    tracker.start("bench")
    time.sleep(0.5)
    result = tracker.stop()

    # About 50 samples in 0.5 s; allow slack for a busy test machine.
    assert 35 <= result.samples <= 60


def test_starting_twice_is_refused(tmp_path):
    tracker = make_tracker(tmp_path)
    tracker.start("squat")
    try:
        with pytest.raises(TrackerBusy):
            tracker.start("bench")
    finally:
        tracker.stop()


def test_stopping_when_idle_is_refused(tmp_path):
    with pytest.raises(TrackerIdle):
        make_tracker(tmp_path).stop()


def test_status_while_tracking_and_after(tmp_path):
    tracker = make_tracker(tmp_path)
    assert tracker.status() == {"tracking": False, "last_set": None}

    tracker.start("deadlift")
    time.sleep(0.1)
    status = tracker.status()
    assert status["tracking"] is True
    assert status["lift"] == "deadlift"
    assert status["samples"] > 0

    tracker.stop()
    after = tracker.status()
    assert after["tracking"] is False
    assert after["last_set"]["lift"] == "deadlift"


def test_time_limit_stops_and_saves_on_its_own(tmp_path):
    tracker = make_tracker(tmp_path, max_duration_s=0.2)

    tracker.start("squat")
    wait_until_stopped(tracker)

    result = tracker.last_result
    assert result.stopped_by == "time limit"
    assert result.path.exists()


def test_lost_sensor_stops_tracking_without_saving(tmp_path):
    def broken_sensor():
        raise OSError("remote I/O error")

    tracker = make_tracker(tmp_path, read_sample=broken_sensor, rate_hz=1000)
    tracker.start("squat")
    wait_until_stopped(tracker)

    result = tracker.last_result
    assert result.stopped_by == "sensor error"
    assert result.path is None
    assert "remote I/O error" in result.error
    assert not (tmp_path / "squat").exists()


def test_occasional_read_errors_are_skipped(tmp_path):
    calls = 0

    def flaky_sensor():
        nonlocal calls
        calls += 1
        if calls % 3 == 0:
            raise OSError("glitch")
        return STILL

    tracker = make_tracker(tmp_path, read_sample=flaky_sensor)
    tracker.start("bench")
    time.sleep(0.3)
    result = tracker.stop()

    assert result.stopped_by == "user"
    assert result.path.exists()


def test_sets_started_in_the_same_second_get_different_files(tmp_path):
    tracker = make_tracker(tmp_path)
    paths = []
    for _ in range(2):
        tracker.start("squat")
        time.sleep(0.05)
        paths.append(tracker.stop().path)

    assert paths[0] != paths[1]
    assert all(p.exists() for p in paths)


def test_status_includes_weight_and_reps(tmp_path):
    tracker = make_tracker(tmp_path)
    tracker.start("bench", weight_kg=80, reps=8)
    try:
        status = tracker.status()
        assert (status["weight_kg"], status["reps"]) == (80, 8)
    finally:
        last = tracker.stop().to_dict()
    assert (last["weight_kg"], last["reps"]) == (80, 8)
