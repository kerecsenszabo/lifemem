"""Sandboxed demo: a synthetic persona and a scripted two-session tour."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from lifemem.memory import Memory
from lifemem.models import now_iso

DEMO_PERSONA = "Maya Lindqvist"

PERSONA_FACTS: list[dict[str, Any]] = [
    {
        "key": "identity.name",
        "value": "Maya Lindqvist",
        "domain": "identity",
        "core": True,
        "source_note": "demo persona",
    },
    {
        "key": "identity.location",
        "value": "Berlin, Germany",
        "domain": "identity",
        "core": True,
        "source_note": "demo persona",
    },
    {
        "key": "identity.role",
        "value": "AI engineer",
        "domain": "career",
        "core": True,
        "source_note": "demo persona",
    },
    {
        "key": "preference.communication",
        "value": "Direct, concise, no fluff",
        "domain": "preference",
        "core": True,
        "source_note": "demo persona",
    },
    {
        "key": "device.watch",
        "value": "Garmin Forerunner 265",
        "domain": "fitness",
        "core": True,
        "source_note": "demo persona",
    },
    {
        "key": "goal.running.half_marathon",
        "value": "2027-04-11, sub 2:00",
        "domain": "goal",
        "core": True,
        "source_note": "demo persona",
    },
    {
        "key": "preference.job_search.contract_roles",
        "value": "No contract roles for now",
        "domain": "preference",
        "core": False,
        "source_note": "demo persona",
    },
]

PERSONA_EVENTS: list[dict[str, Any]] = [
    {
        "type": "applied",
        "title": "Applied to Northwind — Senior AI Engineer",
        "occurred_at": "2026-11-18",
        "details": {"company": "Northwind", "channel": "referral"},
        "domain": "career",
    },
    {
        "type": "rejection",
        "title": "Northwind — not moving forward",
        "occurred_at": "2026-11-27",
        "details": {"reason": "role paused"},
        "domain": "career",
    },
    {
        "type": "applied",
        "title": "Applied to Contoso — ML Platform Engineer",
        "occurred_at": "2026-12-03",
        "details": {"company": "Contoso"},
        "domain": "career",
    },
    {
        "type": "race",
        "title": "Berlin tune-up 10k",
        "occurred_at": "2026-12-13",
        "details": {"time": "47:12"},
        "domain": "fitness",
    },
    {
        "type": "milestone",
        "title": "Started 12-week half marathon plan",
        "occurred_at": "2026-12-15",
        "details": {"plan": "12 weeks, 4 runs/week"},
        "domain": "fitness",
    },
]

PERSONA_NOTES: list[dict[str, Any]] = [
    {
        "title": "Taper plan",
        "body": (
            "Last long run on Sunday: 21k easy. Race week: three easy runs of 30-40 minutes, "
            "no hard intervals after Tuesday, sleep 8 hours, nothing new on race day."
        ),
        "domain": "fitness",
        "tags": ["running", "plan"],
    },
    {
        "title": "Career check-in",
        "body": (
            "I want a hands-on AI platform role in a product team, not consulting. Contract roles "
            "are a no for now unless they are remote-first and at least three months long."
        ),
        "domain": "career",
        "tags": ["career", "decision"],
    },
]


def seed_demo(memory: Memory) -> None:
    """Seed the synthetic demo persona into an existing store (idempotent)."""
    for fact in PERSONA_FACTS:
        memory.remember(
            fact["key"],
            fact["value"],
            domain=fact["domain"],
            core=fact["core"],
            source_note=fact.get("source_note"),
            source="demo",
        )
    if not memory.list_events():
        for event in PERSONA_EVENTS:
            memory.log_event(
                event["type"],
                event["title"],
                occurred_at=event["occurred_at"],
                details=event.get("details"),
                domain=event["domain"],
                source="demo",
            )
    if not memory.list_notes():
        for note in PERSONA_NOTES:
            memory.add_note(note["title"], note["body"], domain=note["domain"], tags=note["tags"])


def _value_of(facts: list[dict[str, Any]], key: str) -> Any:
    for fact in facts:
        if fact["key"] == key:
            return fact["value"]
    return None


def run_demo(console: Console | None = None, *, keep: bool = False) -> Path:
    """Run the scripted tour in a temporary sandbox; returns the sandbox path."""
    console = console or Console()
    sandbox = Path(tempfile.mkdtemp(prefix="lifemem-demo-"))
    try:
        console.print(
            Panel.fit(
                "[bold cyan]Lifemem demo[/bold cyan] — a sandboxed tour of persistent personal "
                f"memory\nSynthetic persona: [bold]{DEMO_PERSONA}[/bold] · sandbox: {sandbox}",
                border_style="cyan",
            )
        )
        with Memory(sandbox) as memory:
            seed_demo(memory)
            console.print(
                "\n[dim]Seeded persona profile, 2 applications, a race, a milestone and 2 notes."
                "[/dim]"
            )

            console.print("\n[bold]Session A[/bold] — a fresh conversation with an AI assistant")
            console.print(
                '  [green]User[/green]  "I just switched to a Garmin Forerunner 965 — '
                'and mark that race day is 2027-04-11."'
            )
            first = memory.remember(
                "device.watch",
                "Garmin Forerunner 965",
                domain="fitness",
                core=True,
                source_note="told in session A",
                source="user",
            )
            second = memory.remember(
                "goal.running.race_day",
                "2027-04-11",
                domain="goal",
                core=True,
                source_note="told in session A",
                source="user",
            )
            console.print(
                f"  [blue]AI tool[/blue] remember(device.watch) -> "
                f"[bold]{first['status']}[/bold] ({first['fact_id']})"
            )
            console.print(
                f"  [blue]AI tool[/blue] remember(goal.running.race_day) -> "
                f"[bold]{second['status']}[/bold] ({second['fact_id']})"
            )

        # A brand-new handle = a brand-new session (and works from any client on this store).
        with Memory(sandbox) as later:
            console.print(
                "\n[bold]Session B[/bold] — a different session, days later, knows nothing yet"
            )
            console.print(
                '  [green]User[/green]  "How should I taper this week? And which watch do I use?"'
            )
            profile = later.get_profile()
            watch = _value_of(profile["facts"], "device.watch")
            race_day = _value_of(profile["facts"], "goal.running.race_day")
            console.print(
                f"  [blue]AI tool[/blue] get_profile() -> {profile['count']} core facts, "
                f"including device.watch = [bold]{watch}[/bold], race day = [bold]{race_day}[/bold]"
            )

            console.print(
                '\n[bold]Recall[/bold] — "What did I decide about my taper and half marathon '
                'training?"'
            )
            recall = later.recall("half marathon taper plan")
            table = Table(show_header=True, header_style="bold", box=None, pad_edge=False)
            table.add_column("type", style="magenta", no_wrap=True)
            table.add_column("id", style="dim", no_wrap=True)
            table.add_column("hit")
            for hit in recall["hits"]:
                table.add_row(hit["type"], hit["id"], f"{hit['text']}  [dim]({hit['title']})[/dim]")
            console.print(table)
            console.print(f"  [blue]AI tool[/blue] recall() -> {len(recall['hits'])} cited hits")

            console.print("\n[bold]History[/bold] — superseding a fact never erases the past")
            before_change = now_iso()
            update = later.remember(
                "device.watch",
                "Garmin Forerunner 975",
                domain="fitness",
                core=True,
                source_note="told in session C",
                source="user",
            )
            console.print(
                f"  [blue]AI tool[/blue] remember(device.watch, 'Garmin Forerunner 975') -> "
                f"[bold]{update['status']}[/bold]: {update.get('note')}"
            )
            past = later.recall("watch", types=["fact"], as_of=before_change)
            old = past["hits"][0]["text"] if past["hits"] else "?"
            past_status = past["hits"][0]["status"] if past["hits"] else "none"
            console.print(
                f"  [blue]AI tool[/blue] recall('watch', as_of=just-before-the-change) -> "
                f"[bold]{old}[/bold] [dim]({past_status})[/dim]"
            )
            now_watch = _value_of(later.get_profile()["facts"], "device.watch")
            console.print(
                f"  [blue]AI tool[/blue] get_profile() -> device.watch = [bold]{now_watch}[/bold]"
            )

            stats = later.stats_snapshot()
            console.print(
                "\n[bold green]Done.[/bold green] This entire tour ran in a throwaway sandbox; "
                "no real data was touched."
            )
            console.print(
                f"Content now: {stats['content']['active_facts']} active facts "
                f"({stats['content']['core_facts']} core), "
                f"{stats['content']['historical_facts']} historical, "
                f"{stats['content']['events']} events, {stats['content']['notes']} notes."
            )
        console.print(
            "\n[bold]Next steps[/bold]\n"
            "  1. [cyan]lifemem init[/cyan] (add [cyan]--demo[/cyan] to start with this persona)\n"
            "  2. [cyan]lifemem connect[/cyan]   register Lifemem with your AI client\n"
            "  3. [cyan]lifemem doctor[/cyan]    check everything"
        )
        if keep:
            console.print(f"\n[dim]Sandbox kept at {sandbox}[/dim]")
        return sandbox
    finally:
        if not keep:
            shutil.rmtree(sandbox, ignore_errors=True)
