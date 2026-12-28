"""The scripted demo: throwaway sandbox, synthetic persona, supersede history."""

from __future__ import annotations

import io
import shutil

from rich.console import Console

from lifemem.demo import DEMO_PERSONA, run_demo, seed_demo
from lifemem.memory import Memory


def _console() -> tuple[Console, io.StringIO]:
    stream = io.StringIO()
    return Console(file=stream, width=120, force_terminal=False, color_system=None), stream


def test_demo_shows_two_sessions_recall_and_history_then_cleans_up():
    console, stream = _console()
    sandbox = run_demo(console=console, keep=False)
    text = " ".join(stream.getvalue().split())

    assert "Session A" in text and "Session B" in text
    assert "remember(device.watch) -> updated" in text
    assert "Garmin Forerunner 965" in text
    assert "get_profile() ->" in text and "race day = 2027-04-11" in text
    assert "cited hits" in text
    assert "remember(device.watch, 'Garmin Forerunner 975') -> updated" in text
    assert "Garmin Forerunner 965 (superseded)" in text
    assert "device.watch = Garmin Forerunner 975" in text
    assert "Done." in text
    assert not sandbox.exists()


def test_demo_keep_leaves_an_inspectable_sandbox():
    console, _ = _console()
    sandbox = run_demo(console=console, keep=True)
    try:
        assert sandbox.exists()
        with Memory(sandbox) as memory:
            profile = {fact["key"]: fact["value"] for fact in memory.get_profile()["facts"]}
            assert profile["device.watch"] == "Garmin Forerunner 975"
            assert profile["identity.name"] == DEMO_PERSONA
            history = memory.list_facts(include_history=True)
            watches = [row for row in history if row["key"] == "device.watch"]
            assert sorted(row["value"] for row in watches) == [
                "Garmin Forerunner 265",
                "Garmin Forerunner 965",
                "Garmin Forerunner 975",
            ]
            assert memory.recall("taper")["hits"]
    finally:
        shutil.rmtree(sandbox, ignore_errors=True)


def test_seed_demo_is_idempotent(tmp_path):
    with Memory(tmp_path / "store") as memory:
        seed_demo(memory)
        first = memory.counts()
        seed_demo(memory)
        assert memory.counts() == first
        assert first["core_facts"] == 6
        assert first["events"] == 5
        assert first["notes"] == 2
        assert all(fact["source"] == "demo" for fact in memory.list_facts())
        assert all(event["source"] == "demo" for event in memory.list_events())
