"""Import external health/activity files into provider-neutral records.

Supported formats: FIT (binary activity files), GPX, TCX, generic JSON and CSV/TSV.
Nothing here touches the network or knows about a specific vendor account.
"""

from __future__ import annotations

import contextlib
import csv
import io
import json
import math
import struct
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from lifemem.models import LifememError, iso

SUPPORTED_FORMATS = ("fit", "gpx", "tcx", "json", "csv")
_SPORT_WORDS = (
    ("run", "run"),
    ("jog", "run"),
    ("cycl", "ride"),
    ("bik", "ride"),
    ("swim", "swim"),
    ("walk", "walk"),
    ("hik", "hike"),
    ("row", "row"),
    ("ski", "ski"),
    ("snowboard", "snowboard"),
    ("strength", "strength"),
    ("weight", "strength"),
    ("yoga", "yoga"),
    ("pilates", "pilates"),
    ("climb", "climb"),
    ("golf", "golf"),
    ("tennis", "tennis"),
    ("football", "soccer"),
    ("soccer", "soccer"),
    ("basketball", "basketball"),
    ("workout", "workout"),
    ("train", "workout"),
    ("other", "other"),
)
_TCX_SPORTS = {
    "running": "run",
    "biking": "ride",
    "swimming": "swim",
    "walking": "walk",
    "hiking": "hike",
    "rowing": "row",
    "fitnessequipment": "workout",
    "crosscountryskiing": "ski",
    "others": "other",
    "other": "other",
}


@dataclass
class ParsedImport:
    activities: list[dict[str, Any]] = field(default_factory=list)
    measurements: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    source: str | None = None
    warnings: list[str] = field(default_factory=list)


def normalize_sport(text: str | None, *, default: str = "other") -> str:
    if not text:
        return default
    lowered = text.strip().lower()
    for needle, mapped in _SPORT_WORDS:
        if needle in lowered:
            return mapped
    cleaned = "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in lowered).strip("_")
    if cleaned and cleaned[0].isalpha() and len(cleaned) <= 40:
        return cleaned
    return default


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6_371_000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * radius * math.asin(min(1.0, math.sqrt(a)))


class _FitReader:
    FIT_EPOCH = datetime(1989, 12, 31, tzinfo=UTC)

    def __init__(self, data: bytes) -> None:
        if len(data) < 12:
            raise LifememError("invalid_argument", "FIT file is too short.")
        header_size = data[0]
        if header_size < 12 or len(data) < header_size:
            raise LifememError("invalid_argument", "FIT header size is invalid.")
        if data[8:12] != b".FIT":
            raise LifememError("invalid_argument", "not a FIT file (missing .FIT marker).")
        data_size = int.from_bytes(data[4:8], "little")
        end = header_size + data_size
        if end > len(data):
            raise LifememError("invalid_argument", "FIT file is truncated.")
        if len(data) >= end + 2:
            expected = int.from_bytes(data[end : end + 2], "little")
            if _fit_crc(data[:end]) != expected:
                raise LifememError("invalid_argument", "FIT file CRC mismatch.")
        self.body = data[header_size:end]

    @classmethod
    def timestamp(cls, seconds: Any) -> str | None:
        if not isinstance(seconds, (int, float)) or isinstance(seconds, bool):
            return None
        if seconds < 0x10000000:  # values below the FIT "system time" threshold are relative
            return None
        return iso(cls.FIT_EPOCH + timedelta(seconds=float(seconds)))

    def messages(self) -> list[tuple[int, dict[int, Any]]]:
        out: list[tuple[int, dict[int, Any]]] = []
        defs: dict[int, tuple[str, int, list[tuple[int, int, int]], list[tuple[int, int]]]] = {}
        body = self.body
        pos = 0
        last_ts: int | None = None
        while pos < len(body):
            header = body[pos]
            pos += 1
            if header & 0x80:  # compressed timestamp header
                local_type = (header >> 5) & 0x03
                offset = header & 0x1F
                definition = defs.get(local_type)
                if definition is None:
                    raise LifememError("invalid_argument", "FIT data message without definition.")
                endian, global_num, fields, dev_fields = definition
                msg, pos = self._read_data(body, pos, endian, fields, dev_fields)
                if last_ts is not None:
                    new_ts = (last_ts & ~0x1F) + offset
                    if offset < (last_ts & 0x1F):
                        new_ts += 0x20
                    last_ts = new_ts
                    msg[253] = new_ts
                out.append((global_num, msg))
                continue
            if header & 0x40:  # definition message
                local_type = header & 0x0F
                has_dev = bool(header & 0x20)
                if pos + 5 > len(body):
                    raise LifememError("invalid_argument", "FIT definition message is truncated.")
                pos += 1  # reserved
                architecture = body[pos]
                pos += 1
                endian = ">" if architecture else "<"
                byteorder = "big" if architecture else "little"
                global_num = int.from_bytes(body[pos : pos + 2], byteorder)
                pos += 2
                num_fields = body[pos]
                pos += 1
                fields: list[tuple[int, int, int]] = []
                if pos + num_fields * 3 > len(body):
                    raise LifememError("invalid_argument", "FIT field definitions are truncated.")
                for _ in range(num_fields):
                    fields.append((body[pos], body[pos + 1], body[pos + 2]))
                    pos += 3
                dev_fields: list[tuple[int, int]] = []
                if has_dev:
                    if pos >= len(body):
                        raise LifememError(
                            "invalid_argument", "FIT developer field definitions are truncated."
                        )
                    num_dev = body[pos]
                    pos += 1
                    if pos + num_dev * 3 > len(body):
                        raise LifememError(
                            "invalid_argument", "FIT developer field definitions are truncated."
                        )
                    for _ in range(num_dev):
                        dev_fields.append((body[pos], body[pos + 1]))
                        pos += 3
                defs[local_type] = (endian, global_num, fields, dev_fields)
                continue
            local_type = header & 0x0F
            definition = defs.get(local_type)
            if definition is None:
                raise LifememError("invalid_argument", "FIT data message without definition.")
            endian, global_num, fields, dev_fields = definition
            msg, pos = self._read_data(body, pos, endian, fields, dev_fields)
            if isinstance(msg.get(253), int):
                last_ts = msg[253]
            out.append((global_num, msg))
        return out

    @staticmethod
    def _read_data(
        body: bytes,
        pos: int,
        endian: str,
        fields: list[tuple[int, int, int]],
        dev_fields: list[tuple[int, int]],
    ) -> tuple[dict[int, Any], int]:
        msg: dict[int, Any] = {}
        for field_num, size, base_type in fields:
            if pos + size > len(body):
                raise LifememError("invalid_argument", "FIT data message is truncated.")
            msg[field_num] = _fit_decode(body[pos : pos + size], base_type, endian)
            pos += size
        for _field_num, size in dev_fields:
            if pos + size > len(body):
                raise LifememError("invalid_argument", "FIT data message is truncated.")
            pos += size
        return msg, pos


def _fit_crc(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc & 0xFFFF


_FIT_INTEGER_TYPES: dict[int, tuple[bool, int]] = {
    0x00: (False, 1),  # enum
    0x01: (True, 1),  # sint8
    0x02: (False, 1),  # uint8
    0x03: (True, 2),  # sint16
    0x04: (False, 2),  # uint16
    0x05: (True, 4),  # sint32
    0x06: (False, 4),  # uint32
    0x0A: (False, 1),  # uint8z
    0x0B: (False, 2),  # uint16z
    0x0C: (False, 4),  # uint32z
    0x0E: (True, 8),  # sint64
    0x0F: (False, 8),  # uint64
    0x10: (False, 8),  # uint64z
}
_FIT_INVALID: dict[int, int] = {
    0x00: 0xFF,
    0x01: 0x7F,
    0x02: 0xFF,
    0x03: 0x7FFF,
    0x04: 0xFFFF,
    0x05: 0x7FFFFFFF,
    0x06: 0xFFFFFFFF,
    0x0A: 0,
    0x0B: 0,
    0x0C: 0,
    0x0E: 0x7FFFFFFFFFFFFFFF,
    0x0F: 0,
    0x10: 0,
}


def _fit_decode(raw: bytes, base_type: int, endian: str) -> Any:
    type_num = base_type & 0x1F
    size = len(raw)
    if type_num == 0x07:  # string
        return raw.split(b"\x00", 1)[0].decode("utf-8", errors="replace")
    if type_num == 0x0D:  # byte
        return raw[0] if size == 1 else raw.hex()
    if type_num in (0x08, 0x09):  # float32 / float64
        if size not in (4, 8) or raw == b"\xff" * size:
            return None
        return struct.unpack(endian + ("f" if size == 4 else "d"), raw)[0]
    if type_num not in _FIT_INTEGER_TYPES or size == 0:
        return None
    signed, _ = _FIT_INTEGER_TYPES[type_num]
    value = int.from_bytes(raw, byteorder="big" if endian == ">" else "little", signed=signed)
    if type_num in (0x00, 0x01, 0x02) and size != 1:
        return None
    return None if value == _FIT_INVALID[type_num] else value


_FIT_SPORT_MAP = {
    1: "run",
    2: "ride",
    4: "workout",
    5: "swim",
    10: "workout",
    11: "walk",
    12: "ski",
    13: "ski",
    14: "snowboard",
    15: "row",
    16: "climb",
    17: "hike",
    21: "ride",
    25: "golf",
    38: "other",
}
_FIT_SUB_SPORT_MAP = {
    1: "run",
    3: "run",
    5: "ride",
    6: "ride",
    7: "ride",
    8: "ride",
    14: "row",
    15: "workout",
    16: "workout",
    17: "swim",
    18: "swim",
    19: "workout",
    20: "strength",
    26: "workout",
    43: "yoga",
    44: "pilates",
    45: "run",
}


def _parse_fit(data: bytes) -> ParsedImport:
    messages = _FitReader(data).messages()
    file_type = None
    records: list[dict[int, Any]] = []
    sessions: list[dict[int, Any]] = []
    laps: list[dict[int, Any]] = []
    has_activity_msg = False
    for global_num, msg in messages:
        if global_num == 0:
            file_type = msg.get(0, file_type)
        elif global_num == 20:
            records.append(msg)
        elif global_num == 18:
            sessions.append(msg)
        elif global_num == 19:
            laps.append(msg)
        elif global_num == 34:
            has_activity_msg = True
    parsed = ParsedImport()
    if not (sessions or laps or records or has_activity_msg):
        if file_type not in (4, None):
            parsed.warnings.append("FIT file is not an activity file; nothing imported.")
        else:
            parsed.warnings.append("FIT file contains no activity data.")
        return parsed

    session = sessions[-1] if sessions else None
    sport = None
    sub_sport = None
    if session is not None:
        sport = session.get(5)
        sub_sport = session.get(6)
    if sub_sport in _FIT_SUB_SPORT_MAP:
        activity_type = _FIT_SUB_SPORT_MAP[sub_sport]
    elif sport in _FIT_SPORT_MAP:
        activity_type = _FIT_SPORT_MAP[sport]
    else:
        activity_type = "workout" if has_activity_msg or laps else "other"

    timestamps = [m.get(253) for m in records if isinstance(m.get(253), int)]
    started_raw = None
    if session is not None and isinstance(session.get(2), int):
        started_raw = session[2]
    elif laps and isinstance(laps[0].get(2), int):
        started_raw = laps[0][2]
    elif timestamps:
        started_raw = min(timestamps)
    started_at = _FitReader.timestamp(started_raw)

    end_raw = None
    if timestamps:
        end_raw = max(timestamps)
    if session is not None and isinstance(session.get(253), int):
        end_raw = session[253]
    ended_at = _FitReader.timestamp(end_raw)

    duration = None
    if session is not None:
        duration = session.get(8) or session.get(7)
    if duration is None and laps:
        total = sum(lap.get(8) or lap.get(7) or 0 for lap in laps)
        duration = total if total > 0 else None
    if duration is None and started_raw is not None and end_raw is not None:
        duration = max(0, end_raw - started_raw)
    if duration is not None:
        duration = float(duration) / 1000.0

    distance = session.get(9) if session is not None else None
    if distance is None and laps:
        total = sum(lap.get(9) or 0 for lap in laps)
        distance = total if total > 0 else None
    if distance is not None:
        distance = float(distance) / 100.0
    calories = session.get(11) if session is not None else None
    if calories is None and laps:
        total = sum(lap.get(11) or 0 for lap in laps)
        calories = total if total > 0 else None
    avg_hr = session.get(15) if session is not None else None
    max_hr = session.get(16) if session is not None else None
    if avg_hr is None and laps:
        lap_hrs = [lap.get(15) for lap in laps if lap.get(15) is not None]
        avg_hr = sum(lap_hrs) / len(lap_hrs) if lap_hrs else None
    if max_hr is None and laps:
        lap_max = [lap.get(16) for lap in laps if lap.get(16) is not None]
        max_hr = max(lap_max) if lap_max else None
    hr_points = [m.get(3) for m in records if m.get(3) is not None]
    if avg_hr is None and hr_points:
        avg_hr = sum(hr_points) / len(hr_points)
    if max_hr is None and hr_points:
        max_hr = max(hr_points)
    cadence = session.get(17) if session is not None else None
    if cadence is None and laps:
        laps_cadence = [lap.get(17) for lap in laps if lap.get(17) is not None]
        cadence = sum(laps_cadence) / len(laps_cadence) if laps_cadence else None
    cadence_points = [m.get(4) for m in records if m.get(4)]
    if cadence is None and cadence_points:
        cadence = sum(cadence_points) / len(cadence_points)
    power = session.get(19) if session is not None else None
    if power is None and laps:
        lap_power = [lap.get(19) for lap in laps if lap.get(19) is not None]
        power = sum(lap_power) / len(lap_power) if lap_power else None
    power_points = [m.get(7) for m in records if m.get(7)]
    if power is None and power_points:
        power = sum(power_points) / len(power_points)
    ascent = session.get(21) if session is not None else None
    if ascent is None:
        altitudes = [
            float(m.get(78) if m.get(78) is not None else m.get(2)) / 5.0 - 500.0
            for m in records
            if (m.get(78) is not None or m.get(2) is not None)
        ]
        climb = sum(max(0.0, altitudes[i] - altitudes[i - 1]) for i in range(1, len(altitudes)))
        ascent = climb if altitudes else None

    if started_at is None:
        parsed.warnings.append("FIT file has no timestamp; nothing imported.")
        return parsed
    activity: dict[str, Any] = {
        "type": activity_type,
        "started_at": started_at,
        "ended_at": ended_at,
    }
    optional = {
        "duration_s": duration,
        "distance_m": distance,
        "elevation_gain_m": ascent,
        "avg_hr": avg_hr,
        "max_hr": max_hr,
        "calories": calories,
        "avg_cadence": cadence,
        "avg_power_w": power,
    }
    for key, value in optional.items():
        if value is not None:
            activity[key] = round(float(value), 3)
    parsed.activities.append(activity)
    return parsed


def _parse_gpx(text: str) -> ParsedImport:
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise LifememError("invalid_argument", f"invalid GPX XML: {exc}") from exc
    points: list[dict[str, Any]] = []
    title: str | None = None
    sport_text: str | None = None
    for element in root.iter():
        name = _local_name(element.tag)
        if name == "trk" or name == "metadata":
            for child in element:
                child_name = _local_name(child.tag)
                if child_name == "name" and title is None and (child.text or "").strip():
                    title = child.text.strip()[:200]
                if child_name == "type" and sport_text is None and (child.text or "").strip():
                    sport_text = child.text.strip()
        elif name == "trkpt":
            lat = element.attrib.get("lat")
            lon = element.attrib.get("lon")
            if lat is None or lon is None:
                continue
            try:
                point: dict[str, Any] = {"lat": float(lat), "lon": float(lon)}
            except ValueError:
                continue
            for child in element.iter():
                child_name = _local_name(child.tag)
                text_value = (child.text or "").strip()
                if not text_value:
                    continue
                if child_name == "ele":
                    with contextlib.suppress(ValueError):
                        point["ele"] = float(text_value)
                elif child_name == "time":
                    point["time"] = parse_gpx_time(text_value)
                elif child_name == "hr":
                    with contextlib.suppress(ValueError):
                        point["hr"] = float(text_value)
            points.append(point)
    parsed = ParsedImport()
    if not points:
        parsed.warnings.append("GPX file has no track points; nothing imported.")
        return parsed
    times = [point["time"] for point in points if point.get("time") is not None]
    started_at = min(times) if times else None
    ended_at = max(times) if times else None
    if started_at is None:
        parsed.warnings.append("GPX file has no track timestamps; nothing imported.")
        return parsed
    distance = 0.0
    elevation_gain = 0.0
    previous: dict[str, Any] | None = None
    for point in points:
        if previous is not None:
            distance += _haversine_m(previous["lat"], previous["lon"], point["lat"], point["lon"])
            if previous.get("ele") is not None and point.get("ele") is not None:
                elevation_gain += max(0.0, point["ele"] - previous["ele"])
        previous = point
    hrs = [point["hr"] for point in points if point.get("hr") is not None]
    activity: dict[str, Any] = {
        "type": normalize_sport(sport_text),
        "started_at": started_at,
        "ended_at": ended_at,
        "duration_s": round(
            (
                datetime.fromisoformat(ended_at.replace("Z", "+00:00"))
                - datetime.fromisoformat(started_at.replace("Z", "+00:00"))
            ).total_seconds(),
            3,
        ),
        "distance_m": round(distance, 1),
        "elevation_gain_m": round(elevation_gain, 1),
    }
    if hrs:
        activity["avg_hr"] = round(sum(hrs) / len(hrs), 1)
        activity["max_hr"] = round(max(hrs), 1)
    if title:
        activity["title"] = title
    parsed.activities.append(activity)
    return parsed


def parse_gpx_time(text: str) -> str | None:
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return iso(parsed)


def _parse_tcx(text: str) -> ParsedImport:
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise LifememError("invalid_argument", f"invalid TCX XML: {exc}") from exc
    parsed = ParsedImport()

    def child_text(element: ET.Element, name: str) -> str | None:
        for child in element.iter():
            if _local_name(child.tag) == name and (child.text or "").strip():
                return child.text.strip()
        return None

    def child_float(element: ET.Element, name: str) -> float | None:
        value = child_text(element, name)
        if value is None:
            return None
        try:
            return float(value)
        except ValueError:
            return None

    def container_float(element: ET.Element, name: str) -> float | None:
        for child in element.iter():
            if _local_name(child.tag) != name:
                continue
            text_value = (child.text or "").strip()
            if not text_value:
                for sub in child.iter():
                    if sub is child:
                        continue
                    if _local_name(sub.tag).lower() == "value":
                        text_value = (sub.text or "").strip()
                        if text_value:
                            break
            if not text_value:
                continue
            try:
                return float(text_value)
            except ValueError:
                continue
        return None

    activities = [element for element in root.iter() if _local_name(element.tag) == "Activity"]
    for element in activities:
        sport = element.attrib.get("Sport") or child_text(element, "Sport")
        started_at = parse_gpx_time(child_text(element, "StartTime") or "")
        laps = [child for child in element.iter() if _local_name(child.tag) == "Lap"]
        total_time = 0.0
        total_distance = 0.0
        total_calories = 0.0
        lap_hrs: list[float] = []
        lap_max_hrs: list[float] = []
        lap_cadences: list[float] = []
        for lap in laps:
            total_time += child_float(lap, "TotalTimeSeconds") or 0.0
            total_distance += child_float(lap, "DistanceMeters") or 0.0
            total_calories += child_float(lap, "Calories") or 0.0
            avg = container_float(lap, "AverageHeartRateBpm")
            if avg is not None:
                lap_hrs.append(avg)
            maximum = container_float(lap, "MaximumHeartRateBpm")
            if maximum is not None:
                lap_max_hrs.append(maximum)
            cadence = child_float(lap, "Cadence")
            if cadence is not None:
                lap_cadences.append(cadence)

        trackpoints = [child for child in element.iter() if _local_name(child.tag) == "Trackpoint"]
        times = []
        hrs: list[float] = []
        altitudes: list[float] = []
        distances: list[float] = []
        cadences: list[float] = []
        coordinates: list[tuple[float, float]] = []
        for point in trackpoints:
            moment = parse_gpx_time(child_text(point, "Time") or "")
            if moment is not None:
                times.append(moment)
            hr = container_float(point, "HeartRateBpm")
            if hr is not None:
                hrs.append(hr)
            altitude = child_float(point, "AltitudeMeters")
            if altitude is not None:
                altitudes.append(altitude)
            if child_text(point, "DistanceMeters") is not None:
                distances.append(float(child_text(point, "DistanceMeters") or 0))
            cadence = child_float(point, "Cadence")
            if cadence is not None:
                cadences.append(cadence)
            lat = child_text(point, "LatitudeDegrees")
            lon = child_text(point, "LongitudeDegrees")
            if lat is not None and lon is not None:
                with contextlib.suppress(ValueError):
                    coordinates.append((float(lat), float(lon)))
        if started_at is None and times:
            started_at = min(times)
        if started_at is None:
            parsed.warnings.append("TCX activity has no start time; skipped.")
            continue
        if total_time <= 0.0:
            if times:
                total_time = (
                    datetime.fromisoformat(max(times).replace("Z", "+00:00"))
                    - datetime.fromisoformat(min(times).replace("Z", "+00:00"))
                ).total_seconds()
            elif child_text(element, "StartTime"):
                total_time = 0.0
        if total_distance <= 0.0:
            if distances:
                total_distance = max(distances)
            elif coordinates:
                total_distance = sum(
                    _haversine_m(
                        coordinates[i - 1][0],
                        coordinates[i - 1][1],
                        coordinates[i][0],
                        coordinates[i][1],
                    )
                    for i in range(1, len(coordinates))
                )
        elevation_gain = sum(
            max(0.0, altitudes[i] - altitudes[i - 1]) for i in range(1, len(altitudes))
        )
        avg_hr = sum(lap_hrs) / len(lap_hrs) if lap_hrs else (sum(hrs) / len(hrs) if hrs else None)
        max_hr = max(lap_max_hrs) if lap_max_hrs else (max(hrs) if hrs else None)
        cadence = (
            sum(lap_cadences) / len(lap_cadences)
            if lap_cadences
            else (sum(cadences) / len(cadences) if cadences else None)
        )
        activity: dict[str, Any] = {
            "type": _TCX_SPORTS.get((sport or "").strip().lower(), normalize_sport(sport)),
            "started_at": started_at,
            "duration_s": round(total_time, 3),
        }
        if total_distance > 0:
            activity["distance_m"] = round(total_distance, 1)
        if elevation_gain > 0:
            activity["elevation_gain_m"] = round(elevation_gain, 1)
        if total_calories > 0:
            activity["calories"] = round(total_calories, 1)
        if avg_hr is not None:
            activity["avg_hr"] = round(avg_hr, 1)
        if max_hr is not None:
            activity["max_hr"] = round(max_hr, 1)
        if cadence is not None:
            activity["avg_cadence"] = round(cadence, 1)
        title = child_text(element, "Notes")
        if title:
            activity["title"] = title[:200]
        external_id = child_text(element, "Id")
        if external_id:
            activity["external_id"] = external_id[:200]
        parsed.activities.append(activity)
    if not parsed.activities and not parsed.warnings:
        parsed.warnings.append("TCX file has no activities; nothing imported.")
    return parsed


def _parse_json(text: str) -> ParsedImport:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LifememError("invalid_argument", f"invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise LifememError(
            "invalid_argument",
            "health JSON must be an object with optional source and lists of "
            "activities, measurements and events.",
        )
    parsed = ParsedImport()
    if isinstance(data.get("source"), str):
        parsed.source = data["source"]
    for key in ("activities", "measurements", "events"):
        value = data.get(key, [])
        if not isinstance(value, list):
            raise LifememError("invalid_argument", f"health JSON field {key!r} must be a list.")
        if not all(isinstance(item, dict) for item in value):
            raise LifememError(
                "invalid_argument", f"health JSON field {key!r} must contain objects."
            )
        getattr(parsed, key).extend(value)
    return parsed


_ACTIVITY_NUMERIC_CSV = (
    "duration_s",
    "distance_m",
    "elevation_gain_m",
    "avg_hr",
    "max_hr",
    "calories",
    "avg_cadence",
    "avg_power_w",
)


def _parse_csv(text: str, *, delimiter: str = ",") -> ParsedImport:
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if reader.fieldnames is None:
        return ParsedImport(warnings=["CSV file has no header row; nothing imported."])
    parsed = ParsedImport()
    measurements: list[dict[str, Any]] = []
    for row_number, raw_row in enumerate(reader, start=2):
        row = {
            (key or "").strip().lower(): (value or "").strip()
            for key, value in raw_row.items()
            if key is not None
        }
        if not any(row.values()):
            continue
        record = row.get("record", "").lower()
        if not record:
            if (
                row.get("started_at")
                or row.get("activity_type")
                or row.get("duration_s")
                or row.get("distance_m")
            ):
                record = "activity"
            elif row.get("value"):
                record = "measurement"
            elif row.get("title"):
                record = "event"
            elif row.get("kind"):
                record = "measurement"
            else:
                parsed.warnings.append(
                    f"CSV row {row_number}: could not infer record type; skipped."
                )
                continue
        if record == "activity":
            known = {
                "record",
                "type",
                "activity_type",
                "title",
                "started_at",
                "ended_at",
                "external_id",
                "metrics",
                "notes",
                "source",
                "sensitivity",
                *[name for name in _ACTIVITY_NUMERIC_CSV],
            }
            item: dict[str, Any] = {}
            for key, value in row.items():
                if not value or key in {"record", "activity_type"}:
                    continue
                if key in _ACTIVITY_NUMERIC_CSV:
                    try:
                        item[key] = float(value)
                    except ValueError as exc:
                        raise LifememError(
                            "invalid_argument", f"CSV row {row_number}: {key} must be a number."
                        ) from exc
                elif key == "type":
                    item["type"] = value
                elif key == "metrics":
                    try:
                        item["metrics"] = json.loads(value)
                    except json.JSONDecodeError as exc:
                        raise LifememError(
                            "invalid_argument", f"CSV row {row_number}: invalid metrics JSON."
                        ) from exc
                elif key in {
                    "title",
                    "started_at",
                    "ended_at",
                    "external_id",
                    "notes",
                    "source",
                    "sensitivity",
                }:
                    item[key] = value
                else:
                    metrics = item.setdefault("metrics", {})
                    if not isinstance(metrics, dict):
                        raise LifememError(
                            "invalid_argument",
                            f"CSV row {row_number}: metrics must be an object for extra columns.",
                        )
                    metrics[key] = value
            if "type" not in item and row.get("activity_type"):
                item["type"] = row["activity_type"]
            if "type" not in item:
                raise LifememError(
                    "invalid_argument", f"CSV row {row_number}: activity needs a type column."
                )
            parsed.activities.append(item)
        elif record == "measurement":
            item = {}
            for key in (
                "kind",
                "measured_at",
                "value",
                "unit",
                "external_id",
                "source",
                "sensitivity",
            ):
                if row.get(key):
                    item[key] = row[key]
            if "kind" not in item and row.get("type"):
                item["kind"] = row["type"]
            if "measured_at" not in item and row.get("date"):
                item["measured_at"] = row["date"]
            if "value" in item:
                try:
                    item["value"] = float(item["value"])
                except ValueError as exc:
                    raise LifememError(
                        "invalid_argument", f"CSV row {row_number}: value must be a number."
                    ) from exc
            metadata: dict[str, Any] = {}
            if row.get("metadata"):
                try:
                    loaded = json.loads(row["metadata"])
                except json.JSONDecodeError as exc:
                    raise LifememError(
                        "invalid_argument", f"CSV row {row_number}: invalid metadata JSON."
                    ) from exc
                if not isinstance(loaded, dict):
                    raise LifememError(
                        "invalid_argument", f"CSV row {row_number}: metadata must be an object."
                    )
                metadata.update(loaded)
            known = {
                "record",
                "type",
                "kind",
                "measured_at",
                "date",
                "value",
                "unit",
                "metadata",
                "external_id",
                "source",
                "sensitivity",
            }
            for key, value in row.items():
                if value and key not in known:
                    metadata[key] = value
            if metadata:
                item["metadata"] = metadata
            measurements.append(item)
        elif record == "event":
            item = {}
            for key in ("kind", "title", "occurred_at", "external_id", "source", "sensitivity"):
                if row.get(key):
                    item[key] = row[key]
            if "kind" not in item and row.get("type"):
                item["kind"] = row["type"]
            if "occurred_at" not in item and row.get("date"):
                item["occurred_at"] = row["date"]
            if row.get("details"):
                try:
                    item["details"] = json.loads(row["details"])
                except json.JSONDecodeError as exc:
                    raise LifememError(
                        "invalid_argument", f"CSV row {row_number}: invalid details JSON."
                    ) from exc
            known = {
                "record",
                "type",
                "kind",
                "title",
                "occurred_at",
                "date",
                "details",
                "external_id",
                "source",
                "sensitivity",
            }
            extra = {key: value for key, value in row.items() if value and key not in known}
            if extra:
                details = item.get("details")
                if details is None:
                    item["details"] = extra
                elif isinstance(details, dict):
                    item["details"] = {**extra, **details}
                else:
                    raise LifememError(
                        "invalid_argument",
                        f"CSV row {row_number}: details must be an object with extra columns.",
                    )
            parsed.events.append(item)
        else:
            raise LifememError(
                "invalid_argument",
                f"CSV row {row_number}: record must be activity, measurement or event.",
            )
    parsed.measurements.extend(measurements)
    return parsed


def detect_format(path: Path) -> str:
    suffix = path.suffix.lower().lstrip(".")
    if suffix == "tsv":
        return "csv"
    if suffix not in SUPPORTED_FORMATS:
        raise LifememError(
            "invalid_argument",
            f"unsupported file type {path.suffix or '(none)'!r} for {path.name}; "
            "use .fit, .gpx, .tcx, .json, .csv or .tsv.",
        )
    return suffix


def parse_file(path: Path, fmt: str | None = None) -> ParsedImport:
    """Parse one file into normalized records without touching the database."""
    path = Path(path).expanduser()
    if not path.is_file():
        raise LifememError("not_found", f"file not found: {path}")
    resolved = (fmt or detect_format(path)).lower()
    if resolved not in SUPPORTED_FORMATS:
        raise LifememError(
            "invalid_argument", f"format must be one of: {', '.join(SUPPORTED_FORMATS)}."
        )
    try:
        if resolved == "fit":
            return _parse_fit(path.read_bytes())
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise LifememError("invalid_argument", f"cannot read {path}: {exc}") from exc
    if resolved == "gpx":
        return _parse_gpx(text)
    if resolved == "tcx":
        return _parse_tcx(text)
    if resolved == "json":
        return _parse_json(text)
    delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
    if delimiter == ",":
        sample = text[:4096]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;")
            delimiter = dialect.delimiter
        except csv.Error:
            delimiter = ","
    return _parse_csv(text, delimiter=delimiter)
