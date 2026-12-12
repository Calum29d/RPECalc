"""Tests for the IMU recording data format."""

import numpy as np
import pytest

from rpecalc.recording import (
    COLUMNS,
    ImuSample,
    Recording,
    load_recording,
    save_recording,
)


def make_samples(n: int = 5, rate_hz: float = 100.0) -> list[ImuSample]:
    """A stationary sensor lying flat: gravity on +z, no rotation."""
    return [ImuSample(i / rate_hz, 0.0, 0.0, 9.81, 0.0, 0.0, 0.0) for i in range(n)]


def test_from_samples_builds_expected_shape_and_views():
    rec = Recording.from_samples(make_samples(5), source="simulated", nominal_rate_hz=100)

    assert len(rec) == 5
    assert rec.data.shape == (5, len(COLUMNS))
    assert rec.accel.shape == (5, 3)
    assert rec.gyro.shape == (5, 3)
    np.testing.assert_allclose(rec.accel[:, 2], 9.81)
    assert rec.duration_s == pytest.approx(0.04)
    assert rec.is_simulated


def test_save_then_load_round_trips(tmp_path):
    original = Recording.from_samples(
        make_samples(50), source="simulated", nominal_rate_hz=100, notes="unit test"
    )
    path = tmp_path / "rec.csv"

    save_recording(original, path)
    loaded = load_recording(path)

    np.testing.assert_allclose(loaded.data, original.data)
    assert loaded.source == original.source
    assert loaded.nominal_rate_hz == original.nominal_rate_hz
    assert loaded.created_utc == original.created_utc
    assert loaded.notes == "unit test"


def test_saved_file_is_human_readable(tmp_path):
    path = tmp_path / "rec.csv"
    save_recording(Recording.from_samples(make_samples(2), "simulated", 100), path)

    lines = path.read_text().splitlines()

    assert "# source: simulated" in lines
    assert "# " + ",".join(COLUMNS) in lines


def test_single_sample_round_trips(tmp_path):
    path = tmp_path / "one.csv"
    save_recording(Recording.from_samples(make_samples(1), "simulated", 100), path)

    assert len(load_recording(path)) == 1


def test_unknown_source_is_rejected():
    with pytest.raises(ValueError, match="source"):
        Recording.from_samples(make_samples(), source="guess", nominal_rate_hz=100)


def test_non_increasing_timestamps_are_rejected():
    samples = make_samples(3)
    samples[2] = samples[2]._replace(t=samples[1].t)  # duplicate timestamp

    with pytest.raises(ValueError, match="increasing"):
        Recording.from_samples(samples, source="simulated", nominal_rate_hz=100)


def test_nan_values_are_rejected():
    samples = make_samples(3)
    samples[1] = samples[1]._replace(ax=float("nan"))

    with pytest.raises(ValueError, match="NaN"):
        Recording.from_samples(samples, source="simulated", nominal_rate_hz=100)


def test_wrong_number_of_columns_is_rejected():
    with pytest.raises(ValueError, match="shape"):
        Recording(data=np.zeros((4, 6)), source="simulated", nominal_rate_hz=100)


def test_set_details_round_trip(tmp_path):
    path = tmp_path / "set.csv"
    original = Recording.from_samples(
        make_samples(3), "simulated", 100, lift="deadlift", weight_kg=180.5, reps=3
    )

    save_recording(original, path)
    loaded = load_recording(path)

    assert (loaded.lift, loaded.weight_kg, loaded.reps) == ("deadlift", 180.5, 3)
    assert "# weight_kg: 180.5" in path.read_text().splitlines()


def test_set_details_are_optional(tmp_path):
    path = tmp_path / "plain.csv"
    save_recording(Recording.from_samples(make_samples(3), "simulated", 100), path)

    loaded = load_recording(path)

    assert (loaded.lift, loaded.weight_kg, loaded.reps) == (None, None, None)
    assert "weight_kg" not in path.read_text()


@pytest.mark.parametrize("weight_kg, reps", [(0, 5), (-20, 5), (1000, 5), (100, 0), (100, 31)])
def test_impossible_weight_or_reps_are_rejected(weight_kg, reps):
    with pytest.raises(ValueError):
        Recording.from_samples(make_samples(), "simulated", 100, weight_kg=weight_kg, reps=reps)


def test_reported_rpe_round_trips_and_header_reads_alone(tmp_path):
    from rpecalc.recording import read_set_details

    rec = Recording.from_samples(make_samples(), source="simulated", nominal_rate_hz=100.0,
                                 lift="bench", weight_kg=80.0, reps=3)
    rec.reported_rpe = 9.5
    path = tmp_path / "set.csv"
    save_recording(rec, path)
    assert load_recording(path).reported_rpe == 9.5
    assert read_set_details(path) == {
        "lift": "bench", "weight_kg": 80.0, "reps": 3, "reported_rpe": 9.5,
        "created_utc": rec.created_utc,
    }


@pytest.mark.parametrize("rpe", [0.5, 8.25, 10.5])
def test_impossible_reported_rpe_is_rejected(rpe):
    with pytest.raises(ValueError):
        Recording(np.zeros((1, 7)), "simulated", 100.0, reported_rpe=rpe)
