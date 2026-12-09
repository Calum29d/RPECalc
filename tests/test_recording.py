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
