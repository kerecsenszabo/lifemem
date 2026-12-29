"""Generic health/activity memory: validation, dedup, privacy, analytics, export."""

from __future__ import annotations

import socket

import pytest

from lifemem.health import Health
from lifemem.memory import Memory
from lifemem.models import LifememError
from lifemem.privacy import ALL_SENSITIVITIES, ENV_EXPOSE


@pytest.fixture
def health(home):
    with Health(home) as store:
        yield store


def _seed(health: Health) -> dict:
    return health.remember_records(
        source="garmin",
        activities=[
            {
                "type": "run",
                "title": "Easy run",
                "started_at": "2026-12-21T07:00:00Z",
                "duration_s": 1800,
                "distance_m": 5000,
                "avg_hr": 150,
                "external_id": "g-1",
                "weather": "dry",
            },
            {
                "type": "run",
                "started_at": "2026-12-23T07:00:00Z",
                "duration_s": 3600,
                "distance_m": 10000,
                "avg_hr": 155,
                "external_id": "g-2",
            },
            {
                "type": "ride",
                "started_at": "2026-12-24T09:00:00Z",
                "duration_s": 3600,
                "distance_m": 30000,
                "elevation_gain_m": 400,
            },
        ],
        measurements=[
            {
                "kind": "sleep_duration_min",
                "measured_at": "2026-12-21",
                "value": 450,
                "unit": "min",
            },
            {
                "kind": "sleep_duration_min",
                "measured_at": "2026-12-22",
                "value": 390,
                "unit": "min",
            },
            {
                "kind": "sleep_duration_min",
                "measured_at": "2026-12-23",
                "value": 420,
                "unit": "min",
            },
            {
                "kind": "sleep_duration_min",
                "measured_at": "2026-12-24",
                "value": 480,
                "unit": "min",
            },
            {
                "kind": "resting_hr",
                "measured_at": "2026-12-21",
                "value": 52,
                "unit": "bpm",
            },
        ],
        events=[
            {
                "kind": "illness",
                "title": "Mild cold",
                "occurred_at": "2026-12-22",
                "details": {"severity": "mild"},
            }
        ],
    )


def test_remember_records_is_idempotent_and_records_provenance(health):
    result = _seed(health)
    assert result["created"] == {"activities": 3, "measurements": 5, "events": 1}
    assert result["unchanged"] == 0
    again = _seed(health)
    assert again["created"] == {"activities": 0, "measurements": 0, "events": 0}
    assert again["unchanged"] == 9

    recalled = health.recall(expose=ALL_SENSITIVITIES)
    assert recalled["counts"] == {"activities": 3, "measurements": 5, "events": 1}
    newest = recalled["activities"][0]
    assert newest["type"] == "ride"
    run = next(item for item in recalled["activities"] if item["external_id"] == "g-1")
    assert run["source"] == "garmin"
    assert run["metrics"] == {"weather": "dry"}
    assert run["sensitivity"] == "health"


def test_default_exposure_hides_health_records(memory, health, monkeypatch):
    monkeypatch.delenv(ENV_EXPOSE, raising=False)
    _seed(health)
    assert health.recall()["counts"] == {"activities": 0, "measurements": 0, "events": 0}
    summary = health.summary()
    assert summary["activities"]["count"] == 0
    assert summary["measurements"] == {}
    assert summary["events"]["count"] == 0
    assert health.recall(expose=ALL_SENSITIVITIES)["counts"]["activities"] == 3

    report = memory.privacy_report()
    assert report["withheld_from_ai"] == 9
    assert report["content"]["health"]["activities"] == {"normal": 0, "private": 0, "health": 3}
    assert report["content"]["health"]["measurements"]["health"] == 5

    # A record explicitly marked normal is visible under the default policy.
    health.remember_records(
        measurements=[
            {"kind": "steps", "measured_at": "2026-12-21", "value": 8000, "sensitivity": "normal"}
        ]
    )
    assert health.recall()["counts"]["measurements"] == 1
    assert health.summary()["measurements"]["steps"]["latest"]["value"] == 8000


def test_summary_arithmetic_is_deterministic(health):
    _seed(health)
    summary = health.summary(expose=ALL_SENSITIVITIES)
    activities = summary["activities"]
    assert activities["count"] == 3
    assert activities["duration_s"] == 9000
    assert activities["distance_m"] == 45000
    assert activities["elevation_gain_m"] == 400
    assert activities["by_type"]["run"] == {
        "count": 2,
        "duration_s": 5400.0,
        "distance_m": 15000.0,
        "elevation_gain_m": 0.0,
    }
    assert activities["by_type"]["ride"]["count"] == 1
    weeks = {item["week_start"]: item for item in activities["weekly"]}
    assert weeks["2026-12-21"]["activities"] == 3
    assert weeks["2026-12-21"]["duration_s"] == 9000.0

    sleep = summary["measurements"]["sleep_duration_min"]
    assert sleep["count"] == 4
    assert sleep["min"] == 390.0
    assert sleep["max"] == 480.0
    assert sleep["average"] == 435.0
    assert sleep["sum"] == 1740.0
    assert sleep["unit"] == "min"
    assert sleep["latest"]["measured_at"].startswith("2026-12-24")
    assert sleep["latest"]["value"] == 480.0

    assert summary["events"] == {"count": 1, "by_kind": {"illness": 1}}
    comparison = summary["cross_domain"]["sleep_vs_activity"]
    assert comparison["measurement_kind"] == "sleep_duration_min"
    # Activity days: 21 (450), 23 (420), 24 (480); rest day: 22 (390)
    assert comparison["on_activity_days"] == {"days": 3, "average": 450.0}
    assert comparison["on_rest_days"] == {"days": 1, "average": 390.0}

    windowed = health.summary(since="2026-12-23", until="2026-12-23", expose=ALL_SENSITIVITIES)
    assert windowed["activities"]["count"] == 1
    assert windowed["measurements"]["sleep_duration_min"]["count"] == 1


def test_recall_filters(health):
    _seed(health)
    runs = health.recall(activity_type="run", expose=ALL_SENSITIVITIES)
    assert runs["counts"]["activities"] == 2
    assert all(item["type"] == "run" for item in runs["activities"])
    sleep = health.recall(measurement_kind="sleep_duration_min", expose=ALL_SENSITIVITIES)
    assert sleep["counts"]["measurements"] == 4
    events = health.recall(kinds=["event"], expose=ALL_SENSITIVITIES)
    assert events["counts"] == {"activities": 0, "measurements": 0, "events": 1}
    window = health.recall(
        kinds=["activity"], start="2026-12-23", end="2026-12-23", expose=ALL_SENSITIVITIES
    )
    assert [item["external_id"] for item in window["activities"]] == ["g-2"]
    with pytest.raises(LifememError) as excinfo:
        health.recall(kinds=["bogus"])
    assert excinfo.value.code == "invalid_argument"


def test_validation_is_atomic_and_strictness(health):
    with pytest.raises(LifememError) as excinfo:
        health.remember_records(
            activities=[{"type": "run", "started_at": "2026-12-21"}],
            measurements=[{"kind": "weight_kg", "measured_at": "2026-12-21", "value": "heavy"}],
        )
    assert excinfo.value.code == "invalid_argument"
    assert health.counts() == {
        "health_activities": 0,
        "health_measurements": 0,
        "health_events": 0,
    }

    partial = health.remember_records(
        activities=[{"type": "run", "started_at": "2026-12-21"}],
        measurements=[{"kind": "weight_kg", "measured_at": "2026-12-21", "value": "heavy"}],
        strict=False,
    )
    assert partial["created"] == {"activities": 1, "measurements": 0, "events": 0}
    assert partial["skipped_invalid"] == 1
    assert partial["errors"][0]["collection"] == "measurements"

    with pytest.raises(LifememError) as excinfo:
        health.remember_records()
    assert excinfo.value.code == "invalid_argument"
    too_many = [{"kind": "steps", "measured_at": "2026-12-21", "value": 1}] * 201
    with pytest.raises(LifememError) as excinfo:
        health.remember_records(measurements=too_many)
    assert excinfo.value.code == "too_large"


def test_secrets_are_refused(health):
    with pytest.raises(LifememError) as excinfo:
        health.remember_records(events=[{"kind": "note", "title": "pass" + "word=supersecret123"}])
    assert excinfo.value.code == "secret_detected"
    with pytest.raises(LifememError) as excinfo:
        health.remember_records(
            measurements=[
                {
                    "kind": "weight_kg",
                    "measured_at": "2026-12-21",
                    "value": 70,
                    "metadata": {"token": "ghp_" + "a" * 30},
                }
            ]
        )
    assert excinfo.value.code == "secret_detected"
    assert health.counts()["health_measurements"] == 0


def test_export_import_purge_and_no_network(tmp_path, home, health, monkeypatch):
    _seed(health)

    def blocked(*args, **kwargs):
        raise AssertionError("network access attempted during a health operation")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)

    with Memory(home) as memory:
        exported = memory.export_data()
        assert len(exported["health_activities"]) == 3
        assert len(exported["health_measurements"]) == 5
        assert len(exported["health_events"]) == 1

    from lifemem.export import export_markdown

    with Memory(home) as memory:
        md = export_markdown(memory)
    assert "## Health activities" in md
    assert "sleep_duration_min" in md

    restored_home = tmp_path / "restored-health"
    with Memory(restored_home) as restored:
        imported = restored.import_data(exported)
        assert imported["imported"]["health_activities"] == 3
        assert imported["imported"]["health_measurements"] == 5
        assert imported["imported"]["health_events"] == 1
        again = restored.import_data(exported)
        assert again["imported"]["health_activities"] == 0
    with Health(restored_home) as restored_health:
        assert restored_health.counts()["health_activities"] == 3
        record_id = restored_health.recall(expose=ALL_SENSITIVITIES)["activities"][0]["id"]
        removed = restored_health.purge_record(record_id)
        assert removed["deleted"] == {"health_activities": 1}
        with pytest.raises(LifememError) as excinfo:
            restored_health.purge_record(record_id)
        assert excinfo.value.code == "not_found"

    with Memory(home) as memory:
        purged = memory.purge()
        assert purged["deleted"]["health_activities"] == 3
        assert purged["deleted"]["health_measurements"] == 5
        assert purged["deleted"]["health_events"] == 1
