"""A write the self-hosted server keeps rejecting is retained, but not hammered.

Each rejected request can cost model calls, so the local worker must not multiply
retries by the number of waiting handoffs or keep a short retry interval forever.
"""

import importlib
import json
import sys
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

import pytest

HOUR = 3600


class _Stopped(BaseException):
    """The simulated worker process ended; the worker must not catch it."""


class _Simulation:
    """Run the real worker and evidence store against a fake clock and server."""

    def __init__(self, core, worker, cwd, monkeypatch):
        self.core, self.worker, self.cwd = core, worker, str(cwd)
        self.now = 1_800_000_000.0
        self.stop_at = self.now
        self.rejecting = lambda body: True
        self.requests: list[tuple[float, dict]] = []
        self.stored: list[dict] = []
        self.pending = core.data_dir() / "pending"
        self.pending.mkdir(parents=True)
        monkeypatch.setattr(worker, "time", self)
        monkeypatch.setattr(
            core, "utc_now", lambda: datetime.fromtimestamp(self.now, timezone.utc).isoformat()
        )
        monkeypatch.setattr(core.local_backend, "request", self._request)

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        if self.now >= self.stop_at:
            raise _Stopped

    def _request(self, method, path, payload=None, **kwargs):
        self.requests.append((self.now, payload))
        self.now += 1
        if self.rejecting(payload):
            raise urllib.error.HTTPError(path, 502, "Upstream provider error.", None, None)
        self.stored.append(payload)
        return {"results": []}, 0, 0

    def capture(self, session, prompt):
        store = self.core.EvidenceStore()
        try:
            self.core.record_user_prompt(store, {"cwd": self.cwd, "session_id": session, "prompt": prompt})
        finally:
            store.close()

    def hand_off(self, name, session, reason="session-end"):
        path = self.pending / f"{name}.json"
        path.write_text(json.dumps({"hook_input": {"cwd": self.cwd, "session_id": session}, "reason": reason}))
        return path

    def run_for(self, seconds):
        """Drain like the detached worker until the queue empties or time is up."""
        self.stop_at = self.now + seconds
        try:
            self.worker.drain_local(self.pending / "started.running")
        except _Stopped:
            pass

    def waiting(self):
        return sorted(path.name for path in self.pending.glob("*.json"))

    def stored_text(self):
        return json.dumps([body["messages"] for body in self.stored])


@pytest.fixture
def simulation(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "python"))
    names = (
        "memory_core", "hook_runner", "local_backend", "telemetry", "local_delivery", "native_memory", "flush_worker",
    )
    previous = {name: sys.modules.pop(name, None) for name in names}
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"mode": "self-hosted", "auto_save": True}))
    monkeypatch.setenv("MEM0_MODE", "self-hosted")
    monkeypatch.setenv("MEM0_SETTINGS_FILE", str(settings))
    monkeypatch.setenv("MEM0_CODE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MEM0_CODE_USER_ID", "test-user")
    project = tmp_path / "project"
    project.mkdir()
    try:
        core = importlib.import_module("memory_core")
        worker = importlib.import_module("flush_worker")
        yield _Simulation(core, worker, project, monkeypatch)
    finally:
        for name in names:
            sys.modules.pop(name, None)
            if previous[name] is not None:
                sys.modules[name] = previous[name]


def test_one_round_sends_a_rejected_packet_once_however_many_handoffs_wait(simulation):
    simulation.capture("s1", "Always run the linter before committing.")
    for index in range(5):
        simulation.hand_off(f"job-{index}", "s1")

    simulation.run_for(1)

    assert len(simulation.requests) == 1
    assert len(simulation.waiting()) == 5


def test_waiting_handoffs_do_not_multiply_retries_over_a_day(simulation):
    simulation.capture("s1", "Always run the linter before committing.")
    simulation.hand_off("job-0", "s1")
    simulation.run_for(24 * HOUR)
    single = len(simulation.requests)

    simulation.requests.clear()
    simulation.capture("s2", "Release notes are written in English.")
    simulation.pending.joinpath("job-0.json").unlink()
    for index in range(5):
        simulation.hand_off(f"other-{index}", "s2")
    simulation.run_for(24 * HOUR)

    assert len(simulation.requests) == single


def test_a_new_handoff_does_not_restart_the_backoff_of_its_session(simulation):
    simulation.capture("s1", "Always run the linter before committing.")
    first = simulation.hand_off("job-0", "s1")
    simulation.run_for(600)
    simulation.requests.clear()

    # A later turn replaces the waiting handoff, as the idle checkpoint does.
    first.unlink()
    simulation.capture("s1", "Tests live next to the module they cover.")
    simulation.hand_off("job-1", "s1")
    simulation.run_for(1)

    assert simulation.requests == []


def test_repeated_rejections_keep_widening_the_retry_interval(simulation):
    simulation.capture("s1", "Always run the linter before committing.")
    simulation.hand_off("job-0", "s1")

    simulation.run_for(24 * HOUR)

    times = [when for when, _ in simulation.requests]
    gaps = [after - before for before, after in zip(times, times[1:])]
    assert gaps[8] > gaps[7] > 256
    assert max(gaps) == HOUR + 1  # The cap plus the simulated request time.
    assert len(times) < 40


def test_a_rejected_session_does_not_delay_other_sessions_or_native_memory(simulation, monkeypatch):
    mirrored = []
    monkeypatch.setattr(
        simulation.worker.native_memory, "sync_job",
        lambda store, payload: mirrored.append(payload) or {"status": "native-memory-succeeded"},
    )
    simulation.rejecting = lambda body: body["session_id"] == "s1"
    simulation.capture("s1", "Always run the linter before committing.")
    simulation.hand_off("job-0", "s1")
    simulation.run_for(HOUR)

    simulation.capture("s2", "Release notes are written in English.")
    simulation.hand_off("job-1", "s2")
    simulation.hand_off("job-2", "s1", reason="native-memory")
    simulation.run_for(1)

    assert "Release notes are written in English." in simulation.stored_text()
    assert len(mirrored) == 1
    assert simulation.waiting() == ["job-0.json"]


def test_a_failure_before_the_request_waits_even_when_the_packet_is_already_due(simulation, monkeypatch):
    simulation.capture("s1", "Always run the linter before committing.")
    simulation.hand_off("job-0", "s1")
    simulation.run_for(600)
    calls = []

    def broken(*args):
        calls.append(simulation.now)
        if len(calls) > 50:
            raise _Stopped
        raise OSError("project directory is unavailable")

    monkeypatch.setattr(simulation.worker, "checkpoint_session", broken)
    simulation.run_for(HOUR)

    assert 0 < len(calls) < 50
    assert simulation.waiting() == ["job-0.json"]


def test_hermes_ships_the_same_lock_and_retry_pacing():
    integrations = Path(__file__).resolve().parents[2]
    source = integrations / "agent-plugin-core/python/local_delivery.py"
    assert (integrations / "hermes-plugin-mem0/_delivery_lock.py").read_bytes() == source.read_bytes()


def test_everything_is_stored_once_the_server_accepts_again(simulation):
    simulation.capture("s1", "Always run the linter before committing.")
    for index in range(3):
        simulation.hand_off(f"job-{index}", "s1")
    simulation.run_for(48 * HOUR)
    simulation.capture("s1", "Tests live next to the module they cover.")
    simulation.hand_off("job-3", "s1")
    simulation.run_for(24 * HOUR)
    assert simulation.stored == []
    assert len(simulation.waiting()) == 4

    simulation.rejecting = lambda body: False
    simulation.run_for(48 * HOUR)

    text = simulation.stored_text()
    assert text.count("Always run the linter before committing.") == 1
    assert text.count("Tests live next to the module they cover.") == 1
    assert simulation.waiting() == []
