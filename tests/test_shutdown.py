"""The Shut down button: permission check, saving a set first, and running shutdown."""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.fixture
def web(tmp_path, monkeypatch):
    app_path = Path(__file__).resolve().parents[1] / "web" / "app.py"
    spec = importlib.util.spec_from_file_location("rpecalc_web_app_shutdown", app_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "SETS_DIR", tmp_path)
    module.app.config["TESTING"] = True
    return module


class FakeTracker:
    def __init__(self, tracking):
        self.is_tracking = tracking
        self.stopped = False

    def stop(self):
        self.stopped = True
        self.is_tracking = False


class ImmediateThread:
    """Runs the power-off at once instead of after a second, in the background."""

    def __init__(self, target, daemon=None):
        self.target = target

    def start(self):
        self.target()


def fake_run(calls, allowed):
    def run(args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0 if allowed else 1)
    return run


def patch(web, monkeypatch, *, allowed, tracking=False):
    calls = []
    tracker = FakeTracker(tracking)
    monkeypatch.setattr(web.subprocess, "run", fake_run(calls, allowed))
    monkeypatch.setattr(web.threading, "Thread", ImmediateThread)
    monkeypatch.setattr(web.time, "sleep", lambda _s: None)
    monkeypatch.setattr(web, "get_tracker", lambda: tracker)
    return calls, tracker


def test_refuses_with_setup_instructions_when_not_allowed(web, monkeypatch):
    calls, _ = patch(web, monkeypatch, allowed=False)
    response = web.app.test_client().post("/api/shutdown")
    assert response.status_code == 500
    assert "deploy/allow-shutdown.sh" in response.get_json()["error"]
    # It only asked sudo what's allowed; it never ran shutdown.
    assert calls == [["sudo", "-n", "-l", "/usr/sbin/shutdown", "-h", "now"]]


def test_runs_exactly_the_allowed_command(web, monkeypatch):
    calls, tracker = patch(web, monkeypatch, allowed=True)
    response = web.app.test_client().post("/api/shutdown")
    assert response.get_json() == {"ok": True, "saved_set": False}
    assert calls[-1] == ["sudo", "-n", "/usr/sbin/shutdown", "-h", "now"]
    assert not tracker.stopped


def test_saves_a_set_being_recorded_before_shutting_down(web, monkeypatch):
    calls, tracker = patch(web, monkeypatch, allowed=True, tracking=True)
    response = web.app.test_client().post("/api/shutdown")
    assert response.get_json() == {"ok": True, "saved_set": True}
    assert tracker.stopped
    assert calls[-1] == ["sudo", "-n", "/usr/sbin/shutdown", "-h", "now"]


def test_does_not_stop_a_set_when_shutdown_is_not_allowed(web, monkeypatch):
    _, tracker = patch(web, monkeypatch, allowed=False, tracking=True)
    web.app.test_client().post("/api/shutdown")
    assert not tracker.stopped
