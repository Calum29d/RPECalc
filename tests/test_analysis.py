"""Tests for the (placeholder) set analysis behind the dashboard graphs."""

import pytest

from rpecalc.analysis import analyse_set


@pytest.mark.parametrize("reps", [1, 3, 5, 10, 30])
def test_one_value_per_rep(reps):
    result = analyse_set("squat", reps)

    assert len(result["velocity_m_s"]) == reps
    assert len(result["rpe"]) == reps
    assert result["estimated_rpe"] == result["rpe"][-1]


def test_is_clearly_marked_as_example_data():
    # Must stay True until real velocity estimation and the RPE model exist,
    # so the dashboard never presents made-up numbers as measurements.
    assert analyse_set("bench", 5)["example"] is True


def test_rpe_stays_on_the_scale_in_half_points():
    for reps in (1, 5, 12, 30):
        for rpe in analyse_set("deadlift", reps)["rpe"]:
            assert 1 <= rpe <= 10
            assert (rpe * 2).is_integer()


def test_speed_fades_across_the_set():
    v = analyse_set("squat", 6)["velocity_m_s"]
    assert v[-1] < v[0]
    assert analyse_set("squat", 6)["velocity_loss_pct"] > 0


def test_same_set_gives_the_same_example():
    assert analyse_set("squat", 5, seed="a.csv") == analyse_set("squat", 5, seed="a.csv")


def test_missing_reps_still_gives_a_result():
    assert len(analyse_set("bench", None)["rpe"]) > 0
