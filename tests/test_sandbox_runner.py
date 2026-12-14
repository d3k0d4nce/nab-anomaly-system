import time

from backend.services import sandbox_runner as runner_mod


def _wait(runner, timeout=2.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = runner.status()
        if state["status"] != "running":
            return state
        time.sleep(0.01)
    raise AssertionError(f"runner did not finish: {runner.status()}")


def test_runner_marks_done_and_keeps_report(monkeypatch):
    payload = {"aggregate": {"trials": 2}, "results": []}

    def fake_run(**kwargs):
        kwargs["progress"](1, 2)
        kwargs["progress"](2, 2)
        return payload

    monkeypatch.setattr(runner_mod, "run_stage5", fake_run)
    runner = runner_mod.SandboxRunner()
    assert runner.start() is True
    state = _wait(runner)
    assert state["status"] == "done"
    assert state["progress_done"] == 2
    assert state["progress_total"] == 2
    assert state["report"] == payload


def test_runner_surfaces_errors(monkeypatch):
    def fake_run(**kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(runner_mod, "run_stage5", fake_run)
    runner = runner_mod.SandboxRunner()
    runner.start()
    state = _wait(runner)
    assert state["status"] == "error"
    assert "boom" in state["error"]
