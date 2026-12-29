"""Health file import: FIT, GPX, TCX, JSON and CSV plus CLI commands."""

from __future__ import annotations

import json
import struct
from datetime import UTC, datetime

import pytest
from typer.testing import CliRunner

from lifemem.cli import app
from lifemem.health import Health
from lifemem.health_import import parse_file
from lifemem.models import LifememError
from lifemem.privacy import ALL_SENSITIVITIES

runner = CliRunner()
FIT_EPOCH = datetime(1989, 12, 31, tzinfo=UTC)


def _fit_crc(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc & 0xFFFF


def _fit_seconds(moment: datetime) -> int:
    return int((moment - FIT_EPOCH).total_seconds())


def _build_fit(messages: list[tuple[int, list[tuple[int, int, int, bytes]]]]) -> bytes:
    body = bytearray()
    for local, (global_num, fields) in enumerate(messages):
        body.append(0x40 | local)
        body += bytes([0, 0])  # reserved + little-endian architecture
        body += struct.pack("<H", global_num)
        body.append(len(fields))
        for number, size, base_type, _ in fields:
            body += bytes([number, size, base_type])
        body.append(local)
        for _, _, _, value in fields:
            assert len(value) % 1 == 0
            body += value
    header = bytearray([14, 0x20, 0x00, 0x10])
    header += struct.pack("<I", len(body))
    header += b".FIT"
    header += b"\x00\x00"
    payload = bytes(header) + bytes(body)
    return payload + struct.pack("<H", _fit_crc(payload))


def _sample_fit() -> bytes:
    start = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
    end = datetime(2026, 12, 20, 8, 30, tzinfo=UTC)
    return _build_fit(
        [
            (0, [(0, 1, 0x00, b"\x04"), (4, 4, 0x86, struct.pack("<I", _fit_seconds(start)))]),
            (
                18,
                [
                    (253, 4, 0x86, struct.pack("<I", _fit_seconds(end))),
                    (2, 4, 0x86, struct.pack("<I", _fit_seconds(start))),
                    (5, 1, 0x00, b"\x01"),  # sport: running
                    (6, 1, 0x00, b"\x00"),  # sub_sport: generic
                    (7, 4, 0x86, struct.pack("<I", 1_800_000)),
                    (8, 4, 0x86, struct.pack("<I", 1_790_000)),  # 1790 s
                    (9, 4, 0x86, struct.pack("<I", 500_000)),  # 5000 m
                    (11, 2, 0x84, struct.pack("<H", 320)),
                    (15, 1, 0x02, bytes([150])),
                    (16, 1, 0x02, bytes([176])),
                    (17, 1, 0x02, bytes([172])),
                    (21, 2, 0x84, struct.pack("<H", 45)),
                ],
            ),
            (
                20,
                [
                    (253, 4, 0x86, struct.pack("<I", _fit_seconds(start))),
                    (3, 1, 0x02, bytes([140])),
                    (2, 2, 0x84, struct.pack("<H", 0xD000)),  # 0x0D000? invalid sentinel check
                ],
            ),
        ]
    )


def test_parse_fit_session_and_records(tmp_path):
    path = tmp_path / "activity.fit"
    path.write_bytes(_sample_fit())
    parsed = parse_file(path)
    assert len(parsed.activities) == 1
    activity = parsed.activities[0]
    assert activity["type"] == "run"
    assert activity["started_at"].startswith("2026-12-20T08:00:00")
    assert activity["duration_s"] == 1790.0
    assert activity["distance_m"] == 5000.0
    assert activity["avg_hr"] == 150.0
    assert activity["max_hr"] == 176.0
    assert activity["calories"] == 320.0
    assert activity["avg_cadence"] == 172.0
    assert activity["elevation_gain_m"] == 45.0


def test_fit_crc_mismatch_is_rejected(tmp_path):
    data = bytearray(_sample_fit())
    data[-1] ^= 0xFF
    path = tmp_path / "broken.fit"
    path.write_bytes(bytes(data))
    with pytest.raises(LifememError) as excinfo:
        parse_file(path)
    assert excinfo.value.code == "invalid_argument"
    assert "CRC" in excinfo.value.message


GPX = """<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="synthetic-test" xmlns="http://www.topografix.com/GPX/1/1">
  <trk>
    <name>Morning loop</name>
    <type>running</type>
    <trkseg>
      <trkpt lat="47.5000" lon="19.0400"><ele>100.0</ele><time>2026-12-21T07:00:00Z</time>
        <extensions><hr>140</hr></extensions></trkpt>
      <trkpt lat="47.5090" lon="19.0400"><ele>110.0</ele><time>2026-12-21T07:10:00Z</time>
        <extensions><hr>160</hr></extensions></trkpt>
    </trkseg>
  </trk>
</gpx>
"""

TCX = """<?xml version="1.0" encoding="UTF-8"?>
<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2">
  <Activities>
    <Activity Sport="Biking">
      <Id>2026-12-22T09:00:00Z</Id>
      <Lap StartTime="2026-12-22T09:00:00Z">
        <TotalTimeSeconds>1200</TotalTimeSeconds>
        <DistanceMeters>8000</DistanceMeters>
        <Calories>250</Calories>
        <AverageHeartRateBpm><Value>135</Value></AverageHeartRateBpm>
        <MaximumHeartRateBpm><Value>165</Value></MaximumHeartRateBpm>
        <Cadence>90</Cadence>
      </Lap>
      <Track>
        <Trackpoint><Time>2026-12-22T09:00:00Z</Time><AltitudeMeters>120</AltitudeMeters></Trackpoint>
        <Trackpoint><Time>2026-12-22T09:20:00Z</Time><AltitudeMeters>150</AltitudeMeters></Trackpoint>
      </Track>
    </Activity>
  </Activities>
</TrainingCenterDatabase>
"""

CSV = (
    "record,type,kind,started_at,measured_at,occurred_at,title,value,unit,"
    "duration_s,distance_m,avg_hr,external_id,note\n"
    "activity,run,,2026-12-23T06:30:00Z,,,Tempo run,,,1500,4200,148,csv-1,felt good\n"
    "measurement,,sleep_duration_min,,2026-12-22T23:00:00Z,,,455,min,,,,,from watch\n"
    "measurement,,weight_kg,,2026-12-23T07:00:00Z,,,70.5,kg,,,,,\n"
    "event,,illness,,,2026-12-24,Head cold,,,,,,csv-ev-1,\n"
)

JSON_HEALTH = {
    "source": "strava",
    "activities": [
        {
            "type": "ride",
            "started_at": "2026-12-25T10:00:00Z",
            "duration_s": 2400,
            "distance_m": 20000,
            "avg_hr": 142,
            "external_id": "12345",
            "average_watts": 210,
        }
    ],
    "measurements": [{"kind": "hrv_ms", "measured_at": "2026-12-25", "value": 64, "unit": "ms"}],
    "events": [{"kind": "medication", "title": "Started vitamin D", "occurred_at": "2026-12-25"}],
}


def test_parse_gpx_tcx_json_csv(tmp_path):
    gpx_path = tmp_path / "route.gpx"
    gpx_path.write_text(GPX, encoding="utf-8")
    gpx = parse_file(gpx_path)
    assert len(gpx.activities) == 1
    activity = gpx.activities[0]
    assert activity["type"] == "run"
    assert activity["title"] == "Morning loop"
    assert activity["duration_s"] == 600.0
    assert activity["distance_m"] > 900
    assert activity["elevation_gain_m"] == 10.0
    assert activity["avg_hr"] == 150.0
    assert activity["max_hr"] == 160.0

    tcx_path = tmp_path / "ride.tcx"
    tcx_path.write_text(TCX, encoding="utf-8")
    tcx = parse_file(tcx_path)
    assert len(tcx.activities) == 1
    ride = tcx.activities[0]
    assert ride["type"] == "ride"
    assert ride["duration_s"] == 1200.0
    assert ride["distance_m"] == 8000.0
    assert ride["calories"] == 250.0
    assert ride["avg_hr"] == 135.0
    assert ride["max_hr"] == 165.0
    assert ride["elevation_gain_m"] == 30.0
    assert ride["external_id"] == "2026-12-22T09:00:00Z"

    json_path = tmp_path / "export.json"
    json_path.write_text(json.dumps(JSON_HEALTH), encoding="utf-8")
    loaded = parse_file(json_path)
    assert loaded.source == "strava"
    assert len(loaded.activities) == 1
    assert loaded.activities[0]["average_watts"] == 210
    assert loaded.measurements[0]["kind"] == "hrv_ms"
    assert loaded.events[0]["kind"] == "medication"

    csv_path = tmp_path / "data.csv"
    csv_path.write_text(CSV, encoding="utf-8")
    parsed_csv = parse_file(csv_path)
    assert len(parsed_csv.activities) == 1
    assert parsed_csv.activities[0]["type"] == "run"
    assert parsed_csv.activities[0]["metrics"] == {"note": "felt good"}
    assert {item["kind"] for item in parsed_csv.measurements} == {
        "sleep_duration_min",
        "weight_kg",
    }
    assert parsed_csv.events[0]["kind"] == "illness"
    assert parsed_csv.events[0].get("details") is None


def test_cli_health_import_views_summary_and_purge(home, tmp_path):
    fit_path = tmp_path / "activity.fit"
    fit_path.write_bytes(_sample_fit())
    gpx_path = tmp_path / "route.gpx"
    gpx_path.write_text(GPX, encoding="utf-8")
    json_path = tmp_path / "health.json"
    json_path.write_text(json.dumps(JSON_HEALTH), encoding="utf-8")
    csv_path = tmp_path / "data.csv"
    csv_path.write_text(CSV, encoding="utf-8")

    imported = runner.invoke(
        app,
        ["health", "import", str(fit_path), str(gpx_path), str(json_path), str(csv_path), "--json"],
    )
    assert imported.exit_code == 0, imported.output
    payload = json.loads(imported.output)
    assert payload["ok"] is True
    assert payload["totals"]["activities"] == 4
    assert payload["totals"]["measurements"] == 3
    assert payload["totals"]["events"] == 2
    sources = {item["file"]: item["source"] for item in payload["files"]}
    assert sources["health.json"] == "strava"
    assert sources["activity.fit"] == "import"

    again = runner.invoke(app, ["health", "import", str(fit_path), "--json"])
    assert again.exit_code == 0
    assert json.loads(again.output)["totals"]["unchanged"] == 1

    activities = json.loads(runner.invoke(app, ["health", "activities", "--json"]).output)
    assert activities["counts"]["activities"] == 4
    assert {item["type"] for item in activities["activities"]} == {"run", "ride"}

    runs = json.loads(
        runner.invoke(app, ["health", "activities", "--type", "run", "--json"]).output
    )
    assert runs["counts"]["activities"] == 3

    measurements = json.loads(
        runner.invoke(
            app, ["health", "measurements", "--kind", "sleep_duration_min", "--json"]
        ).output
    )
    assert measurements["counts"]["measurements"] == 1
    assert measurements["measurements"][0]["value"] == 455.0

    events = json.loads(runner.invoke(app, ["health", "events", "--json"]).output)
    assert events["counts"]["events"] == 2

    summary = json.loads(runner.invoke(app, ["health", "summary", "--json"]).output)
    assert summary["activities"]["count"] == 4
    assert summary["measurements"]["sleep_duration_min"]["latest"]["value"] == 455.0

    text_summary = runner.invoke(app, ["health", "summary"])
    assert text_summary.exit_code == 0
    assert "Health summary" in text_summary.output
    assert "Activities by type" in text_summary.output

    listed = runner.invoke(app, ["health", "activities"])
    assert listed.exit_code == 0
    assert "run" in listed.output

    # Owner CLI views show everything; MCP-style exposure hides health by default.
    with Health(home) as health:
        assert health.recall()["counts"]["activities"] == 0
        activities_all = health.recall(expose=ALL_SENSITIVITIES)["activities"]
        record_id = activities_all[0]["id"]
    purged = runner.invoke(app, ["health", "purge", record_id, "--yes"])
    assert purged.exit_code == 0, purged.output
    assert "Purged" in purged.output
    refused = runner.invoke(app, ["health", "purge", record_id])
    assert refused.exit_code == 1
    assert "irreversible" in refused.output
    everything = runner.invoke(app, ["health", "purge", "--all", "--yes"])
    assert everything.exit_code == 0, everything.output
    empty = json.loads(runner.invoke(app, ["health", "activities", "--json"]).output)
    assert empty["counts"]["activities"] == 0


def test_cli_health_import_reports_bad_file_and_skips_invalid_rows(home, tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text('{"source": "manual", "measurements": [{"kind": "x"}]}', encoding="utf-8")
    result = runner.invoke(app, ["health", "import", str(bad), "--json"])
    assert result.exit_code == 1
    payload = json.loads(result.output)
    assert payload["ok"] is False
    assert payload["totals"]["measurements"] == 0
    assert payload["errors"][0]["code"] == "invalid_argument"

    unknown = tmp_path / "unknown.xyz"
    unknown.write_text("x", encoding="utf-8")
    refused = runner.invoke(app, ["health", "import", str(unknown)])
    assert refused.exit_code == 1


def test_cli_privacy_stats_and_doctor_include_health(home, sandbox_home, tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    monkeypatch.delenv("LIFEMEM_EXPOSE_SENSITIVITY", raising=False)
    assert runner.invoke(app, ["init"]).exit_code == 0
    json_path = tmp_path / "health.json"
    json_path.write_text(json.dumps(JSON_HEALTH), encoding="utf-8")
    imported = runner.invoke(app, ["health", "import", str(json_path)])
    assert imported.exit_code == 0, imported.output
    assert "Imported" in imported.output

    privacy = runner.invoke(app, ["privacy"])
    assert privacy.exit_code == 0, privacy.output
    assert "Health" in privacy.output
    assert "3 record(s) withheld from AI" in " ".join(privacy.output.split())

    stats = runner.invoke(app, ["stats"])
    assert stats.exit_code == 0
    assert "health activities" in stats.output

    doctor = runner.invoke(app, ["doctor"])
    assert doctor.exit_code == 0, doctor.output
    assert "activities" in doctor.output
    assert "measurements" in doctor.output
