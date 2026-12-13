"""Saved sets: correcting details, rating RPE, discarding and restoring."""

import importlib.util
import sys
from pathlib import Path

import pytest

from rpecalc.recording import ImuSample, Recording, load_recording, read_set_details, save_recording
from rpecalc.sets import (
    SetNotFound,
    discard_set,
    latest_set,
    list_sets,
    restore_set,
    set_path,
    update_set,
)


def save_set(sets_dir: Path, lift: str, name: str, weight_kg=100.0, reps=5) -> Path:
    samples = [ImuSample(i / 100, 0, 0, 9.81, 0, 0, 0) for i in range(10)]
    folder = sets_dir / lift
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    rec = Recording.from_samples(samples, "simulated", 100.0, lift=lift, weight_kg=weight_kg, reps=reps)
    save_recording(rec, path)
    return path


def test_rating_and_corrections_are_saved_without_touching_the_data(tmp_path):
    path = save_set(tmp_path, "squat", "2026-12-12_10-00-00.csv")
    before = load_recording(path).data

    details = update_set(path, weight_kg=102.5, reported_rpe=8.5)

    assert details["weight_kg"] == 102.5
    assert details["reps"] == 5            # unchanged
    assert details["reported_rpe"] == 8.5
    after = load_recording(path)
    assert after.reported_rpe == 8.5
    assert (after.data == before).all()
    assert not list(path.parent.glob("*.tmp"))


def test_rating_can_be_cleared(tmp_path):
    path = save_set(tmp_path, "squat", "2026-12-12_10-00-00.csv")
    update_set(path, reported_rpe=9)
    assert update_set(path, clear_rpe=True)["reported_rpe"] is None


@pytest.mark.parametrize("changes", [
    {"weight_kg": 0}, {"weight_kg": 600}, {"reps": 0}, {"reps": 31},
    {"reported_rpe": 8.3}, {"reported_rpe": 11},
])
def test_impossible_changes_are_rejected(tmp_path, changes):
    path = save_set(tmp_path, "squat", "2026-12-12_10-00-00.csv")
    with pytest.raises(ValueError):
        update_set(path, **changes)
    assert read_set_details(path)["weight_kg"] == 100.0


def test_discard_hides_a_set_and_restore_brings_it_back(tmp_path):
    path = save_set(tmp_path, "bench", "2026-12-12_10-00-00.csv")
    discard_set(path)
    assert list_sets(tmp_path, "bench") == []
    restore_set(path)
    assert list_sets(tmp_path, "bench") == [path]


def test_latest_set_orders_same_second_sets_correctly(tmp_path):
    save_set(tmp_path, "deadlift", "2026-12-12_10-00-00.csv")
    second = save_set(tmp_path, "deadlift", "2026-12-12_10-00-00-2.csv")
    save_set(tmp_path, "deadlift", "2026-12-11_23-59-59.csv")
    assert latest_set(tmp_path, "deadlift") == second
    assert latest_set(tmp_path, "squat") is None


@pytest.mark.parametrize("name", ["../secret.csv", "notes.txt", "2026-12-12.csv"])
def test_set_path_refuses_anything_but_a_set_file(tmp_path, name):
    with pytest.raises(SetNotFound):
        set_path(tmp_path, "squat", name)


# --- The web routes --------------------------------------------------------------

@pytest.fixture
def client(tmp_path, monkeypatch):
    app_path = Path(__file__).resolve().parents[1] / "web" / "app.py"
    spec = importlib.util.spec_from_file_location("rpecalc_web_app", app_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "SETS_DIR", tmp_path)
    module.app.config["TESTING"] = True
    return module.app.test_client()


def test_routes_rate_correct_discard_and_restore(client, tmp_path):
    save_set(tmp_path, "squat", "2026-12-12_10-00-00.csv")
    url = "/api/sets/squat/2026-12-12_10-00-00.csv"

    rated = client.patch(url, json={"reported_rpe": 8}).get_json()
    assert rated["reported_rpe"] == 8.0

    fixed = client.patch(url, json={"reps": 3}).get_json()
    assert fixed["reps"] == 3 and fixed["reported_rpe"] == 8.0

    bad = client.patch(url, json={"weight_kg": 900})
    assert bad.status_code == 400
    assert "500" in bad.get_json()["error"]

    assert client.post(url + "/discard").status_code == 200
    assert client.patch(url, json={"reps": 4}).status_code == 404
    assert client.post(url + "/restore").get_json()["reps"] == 3


def test_routes_refuse_unknown_lifts_and_names(client):
    assert client.patch("/api/sets/curls/2026-12-12_10-00-00.csv", json={}).status_code == 404
    assert client.post("/api/sets/squat/..%2Fapp.py/discard").status_code == 404


def test_home_shows_each_lifts_last_set(client, tmp_path):
    save_set(tmp_path, "bench", "2026-12-12_10-00-00.csv", weight_kg=82.5, reps=3)
    page = client.get("/").get_data(as_text=True)
    assert "82.5 kg × 3" in page
    assert page.count("No sets yet") == 2


def test_past_lifts_has_an_empty_state(client, tmp_path):
    assert "No squat sets yet" in client.get("/history/squat").get_data(as_text=True)


def test_past_lifts_lists_sets_by_day_newest_first(client, tmp_path):
    from datetime import date, timedelta

    today = date.today()
    older = today - timedelta(days=3)
    save_set(tmp_path, "squat", f"{older:%Y-%m-%d}_18-00-00.csv", weight_kg=120.0, reps=5)
    save_set(tmp_path, "squat", f"{today:%Y-%m-%d}_09-15-00.csv", weight_kg=140.0, reps=3)
    rated = save_set(tmp_path, "squat", f"{today:%Y-%m-%d}_09-20-00.csv", weight_kg=142.5, reps=2)
    client.patch(f"/api/sets/squat/{rated.name}", json={"reported_rpe": 9.5})

    page = client.get("/history/squat").get_data(as_text=True)
    assert "No squat sets yet" not in page
    assert page.index("Today") < page.index(f"{older:%a} {older.day} {older:%b}")
    assert page.index("142.5 kg × 2") < page.index("140 kg × 3") < page.index("120 kg × 5")
    assert "RPE 9.5" in page and "09:20" in page
    assert page.count("Not rated") == 2


def test_each_past_set_opens_its_own_page_with_graphs(client, tmp_path):
    name = "2026-12-12_14-26-30.csv"
    save_set(tmp_path, "squat", name, weight_kg=140.0, reps=3)
    client.patch(f"/api/sets/squat/{name}", json={"reported_rpe": 8.5})

    history = client.get("/history/squat").get_data(as_text=True)
    assert f'href="/history/squat/{name}"' in history

    page = client.get(f"/history/squat/{name}")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert "140 kg × 3" in html and "14:26" in html and "RPE 8.5" in html
    assert 'id="speed-card"' in html and 'id="set-analysis"' in html
    assert 'href="/history/squat"' in html   # back to the list


def test_missing_or_discarded_sets_have_no_page(client, tmp_path):
    name = "2026-12-12_14-26-30.csv"
    save_set(tmp_path, "squat", name)
    client.post(f"/api/sets/squat/{name}/discard")

    assert client.get(f"/history/squat/{name}").status_code == 404        # discarded
    assert client.get("/history/squat/2026-12-12_09-00-00.csv").status_code == 404
    assert client.get(f"/history/curls/{name}").status_code == 404        # unknown lift
    assert client.get("/history/squat/notes.txt").status_code == 404      # bad name


def test_unrated_returns_todays_latest_set_until_it_is_rated(client, tmp_path):
    from datetime import date, timedelta

    assert client.get("/api/sets/squat/unrated").get_json() == {"set": None}

    yesterday = (date.today() - timedelta(days=1)).strftime("%Y-%m-%d")
    save_set(tmp_path, "squat", f"{yesterday}_18-00-00.csv")
    assert client.get("/api/sets/squat/unrated").get_json() == {"set": None}   # not today

    name = f"{date.today():%Y-%m-%d}_09-00-00.csv"
    save_set(tmp_path, "squat", name, weight_kg=140.0, reps=3)
    found = client.get("/api/sets/squat/unrated").get_json()["set"]
    assert found["file"] == name and found["weight_kg"] == 140.0

    client.patch(f"/api/sets/squat/{name}", json={"reported_rpe": 9})
    assert client.get("/api/sets/squat/unrated").get_json() == {"set": None}
    assert client.get("/api/sets/curls/unrated").status_code == 404


def test_preliminary_build_has_no_demo_mode_or_example_data(client, tmp_path):
    import sys

    app_module = sys.modules["rpecalc_web_app"]
    assert not hasattr(app_module, "DEMO")
    assert "demo" not in client.get("/api/status").get_json()

    # A set saved with the sensor sitting still: the analysis is real, so it finds no reps
    # rather than making some up.
    save_set(tmp_path, "squat", "2026-12-12_10-00-00.csv")
    edited = client.patch("/api/sets/squat/2026-12-12_10-00-00.csv", json={"reps": 4}).get_json()
    assert "example" not in edited["analysis"]
    assert edited["analysis"]["reps"] == []


def test_a_set_that_cant_be_analysed_can_still_be_rated(client, tmp_path, monkeypatch):
    import sys

    app_module = sys.modules["rpecalc_web_app"]

    def broken(_recording):
        raise RuntimeError("boom")

    monkeypatch.setattr(app_module, "analyse_velocity", broken)
    save_set(tmp_path, "squat", "2026-12-12_10-00-00.csv")

    rated = client.patch("/api/sets/squat/2026-12-12_10-00-00.csv", json={"reported_rpe": 8})

    assert rated.status_code == 200
    assert rated.get_json()["reported_rpe"] == 8.0
    assert "Couldn't work out bar speed" in rated.get_json()["analysis"]["error"]


def test_lift_buttons_and_past_lifts_draw_each_sets_rep_ladder(client, tmp_path, monkeypatch):
    module = sys.modules["rpecalc_web_app"]
    monkeypatch.setattr(module, "rep_speeds", lambda path: [0.5, 0.4])
    save_set(tmp_path, "squat", "2026-12-12_10-00-00.csv", weight_kg=140.0, reps=2)

    home = client.get("/").get_data(as_text=True)
    assert home.count('class="mini-ladder"') == 1            # squat only: the others have no sets
    assert 'width="48.00"' in home and 'width="38.40"' in home   # fastest rep is full width

    history = client.get("/history/squat").get_data(as_text=True)
    assert history.count('class="mini-ladder"') == 1

    lift = client.get("/lift/squat").get_data(as_text=True)
    assert "Last set 140 kg × 2, not rated" in lift


def test_sets_without_reps_draw_no_ladder(client, tmp_path):
    save_set(tmp_path, "squat", "2026-12-12_10-00-00.csv")   # sensor still: no reps found
    assert "mini-ladder" not in client.get("/").get_data(as_text=True)
