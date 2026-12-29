"""Human-readable Markdown export for Lifemem memory."""

from __future__ import annotations

import json

from lifemem.memory import Memory
from lifemem.models import decode_value, format_value


def export_markdown(memory: Memory) -> str:
    """Render the full store (facts with history, events, notes) as Markdown."""
    data = memory.export_data()
    lines: list[str] = [
        "# Lifemem export",
        "",
        f"_Exported {data['exported_at']} · {len(data['facts'])} fact rows · "
        f"{len(data['events'])} events · {len(data['notes'])} notes_",
        "",
    ]

    active = [row for row in data["facts"] if row["status"] == "active"]
    active.sort(key=lambda row: (row["domain"], row["key"]))
    lines.extend(["## Active facts", ""])
    if active:
        for row in active:
            marker = " (core)" if row["core"] else ""
            lines.append(
                f"- **{row['key']}**{marker}: {format_value(decode_value(row['value']))} — "
                f"since {row['valid_from'][:10]}, source {row['source']}, `{row['id']}`"
            )
    else:
        lines.append("_None._")
    lines.append("")

    history = [row for row in data["facts"] if row["status"] != "active"]
    lines.extend(["## Fact history", ""])
    if history:
        for row in history:
            ended = row["valid_to"][:10] if row["valid_to"] else "?"
            lines.append(
                f"- {row['valid_from'][:10]} → {ended} · **{row['key']}**: "
                f"{format_value(decode_value(row['value']))} ({row['status']}, `{row['id']}`)"
            )
    else:
        lines.append("_None._")
    lines.append("")

    lines.extend(["## Timeline", ""])
    if data["events"]:
        for row in reversed(data["events"]):
            extra = ""
            if row["details"]:
                details = json.loads(row["details"])
                if isinstance(details, dict) and details:
                    extra = " — " + ", ".join(
                        f"{key}={format_value(value)}" for key, value in details.items()
                    )
                else:
                    extra = " — " + format_value(details)
            lines.append(
                f"- {row['occurred_at'][:10]} · **{row['type']}** · {row['title']}{extra} "
                f"(`{row['id']}`)"
            )
    else:
        lines.append("_None._")
    lines.append("")

    lines.extend(["## Notes", ""])
    if data["notes"]:
        for row in data["notes"]:
            tags = json.loads(row["tags"])
            tag_line = f" _tags: {', '.join(tags)}_" if tags else ""
            lines.append(f"### {row['title']} (`{row['id']}`)")
            lines.append("")
            lines.append(f"_{row['domain']} · updated {row['updated_at'][:10]}_{tag_line}")
            lines.append("")
            lines.append(row["body"])
            lines.append("")
    else:
        lines.append("_None._")
        lines.append("")

    lines.extend(["## Health activities", ""])
    health_activities = data.get("health_activities", [])
    if health_activities:
        for row in health_activities:
            details = []
            if row.get("duration_s") is not None:
                details.append(f"{row['duration_s'] / 60:.1f} min")
            if row.get("distance_m") is not None:
                details.append(f"{row['distance_m'] / 1000:.2f} km")
            suffix = f" ({', '.join(details)})" if details else ""
            title = f" · {row['title']}" if row.get("title") else ""
            lines.append(
                f"- {row['started_at'][:10]} · **{row['type']}**{title}{suffix} "
                f"— source {row['source']}, `{row['id']}`"
            )
    else:
        lines.append("_None._")
    lines.append("")

    lines.extend(["## Health measurements", ""])
    health_measurements = data.get("health_measurements", [])
    if health_measurements:
        for row in health_measurements:
            unit = f" {row['unit']}" if row.get("unit") else ""
            lines.append(
                f"- {row['measured_at'][:10]} · **{row['kind']}**: {row['value']:g}{unit} "
                f"— source {row['source']}, `{row['id']}`"
            )
    else:
        lines.append("_None._")
    lines.append("")

    lines.extend(["## Health events", ""])
    health_events = data.get("health_events", [])
    if health_events:
        for row in health_events:
            lines.append(
                f"- {row['occurred_at'][:10]} · **{row['kind']}** · {row['title']} "
                f"— source {row['source']}, `{row['id']}`"
            )
    else:
        lines.append("_None._")
    lines.append("")
    return "\n".join(lines)
