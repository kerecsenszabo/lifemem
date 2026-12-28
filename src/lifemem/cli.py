"""Lifemem command line interface."""

from __future__ import annotations

import json
import shlex
import sqlite3
import tempfile
from pathlib import Path
from typing import Annotated, Any, NoReturn

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from lifemem import config
from lifemem.connect import (
    CLIENT_NAMES,
    ConnectResult,
    connect_client,
    detect_clients,
    registration_status,
    snippet,
)
from lifemem.demo import run_demo, seed_demo
from lifemem.export import export_markdown
from lifemem.memory import Memory
from lifemem.models import LifememError, format_value
from lifemem.privacy import ALL_SENSITIVITIES

app = typer.Typer(
    name="lifemem",
    help="Lifemem — your life, remembered by any AI. Local-first personal memory MCP server.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
)
console = Console()
err_console = Console(stderr=True)


def _fail(message: str, code: int = 1) -> NoReturn:
    err_console.print(f"[red]Error:[/red] {message}")
    raise typer.Exit(code)


def _parse_value(raw: str) -> Any:
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def _show(result: dict[str, Any]) -> None:
    typer.echo(json.dumps(result, indent=2, ensure_ascii=False, default=str))


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"lifemem {config.app_version()}")
        raise typer.Exit()


@app.callback()
def _root(
    version: Annotated[
        bool,
        typer.Option(
            "--version", callback=_version_callback, is_eager=True, help="Show version and exit."
        ),
    ] = False,
) -> None:
    """Lifemem — your life, remembered by any AI."""


# -- setup ---------------------------------------------------------------


@app.command()
def init(
    demo: Annotated[
        bool, typer.Option("--demo", help="Seed the synthetic demo persona (Maya Lindqvist).")
    ] = False,
    force: Annotated[
        bool, typer.Option("--force", help="Erase existing Lifemem data in this data directory.")
    ] = False,
) -> None:
    """Create the Lifemem data directory and database (optionally with demo data)."""
    home = config.data_home()
    try:
        with Memory() as memory:
            wiped = memory.purge()["deleted"] if force else None
            if demo:
                seed_demo(memory)
            snapshot = memory.stats_snapshot()
    except LifememError as exc:
        _fail(exc.message)
    console.print(f"[bold green]Lifemem ready[/bold green] at {home}")
    if wiped:
        console.print(
            f"  Erased existing data: {wiped['facts']} facts, {wiped['events']} events, "
            f"{wiped['notes']} notes"
        )
    content = snapshot["content"]
    console.print(
        f"  {content['active_facts']} active facts ({content['core_facts']} core), "
        f"{content['events']} events, {content['notes']} notes"
    )
    if demo:
        console.print("  Demo persona [bold]Maya Lindqvist[/bold] seeded.")
    console.print(
        "\nNext:\n"
        "  1. [cyan]lifemem connect[/cyan]   register Lifemem with your AI client\n"
        "  2. [cyan]lifemem doctor[/cyan]    check everything\n"
        '  3. Open a new conversation and say: "What do you know about me?"'
    )


@app.command()
def demo(
    keep: Annotated[
        bool, typer.Option("--keep", help="Keep the throwaway sandbox and print its path.")
    ] = False,
) -> None:
    """Run a scripted, sandboxed tour of Lifemem (no AI client or real data needed)."""
    run_demo(console=console, keep=keep)


@app.command()
def serve() -> None:
    """Run the Lifemem MCP server over stdio (this is what AI clients launch)."""
    from lifemem.mcp_server import run

    run()


def _report_connect(result: ConnectResult) -> None:
    label = f"[bold]{result.client}[/bold]"
    if result.action == "error":
        err_console.print(f"{label}: [red]{result.message}[/red]")
        if result.command:
            console.print("  " + shlex.join(result.command))
        return
    console.print(f"{label}: [green]{result.action}[/green] — {result.message}")
    if result.action == "printed":
        if result.command:
            console.print(f"  [cyan]{shlex.join(result.command)}[/cyan]")
        elif result.path is not None:
            console.print(
                Panel(Text(snippet(result.client)), title=str(result.path), border_style="dim")
            )
    if result.instruction_action == "added":
        console.print(
            "  [dim]Start a new session in the client so the instruction is picked up.[/dim]"
        )
    if result.instruction_text:
        console.print(
            Panel(
                Text(result.instruction_text),
                title="Paste into custom instructions",
                border_style="dim",
            )
        )


@app.command()
def connect(
    clients: Annotated[
        list[str] | None,
        typer.Argument(
            help=f"Clients to connect: {', '.join(CLIENT_NAMES)} (default: auto-detect)."
        ),
    ] = None,
    print_only: Annotated[
        bool, typer.Option("--print", help="Only print the command or config; change nothing.")
    ] = False,
    instructions: Annotated[
        bool,
        typer.Option(
            "--instructions",
            help="Also add Lifemem's 3-line instruction block to the client's global instructions.",
        ),
    ] = False,
    project: Annotated[
        bool,
        typer.Option("--project", help="Use project scope instead of global/user scope."),
    ] = False,
) -> None:
    """Register Lifemem with your AI client(s)."""
    selected = list(clients) if clients else detect_clients()
    if not selected:
        console.print(
            "[yellow]No supported MCP client detected.[/yellow] Showing setup for every client:"
        )
        selected = list(CLIENT_NAMES)
        print_only = True
    failed = False
    for client in selected:
        try:
            result = connect_client(
                client, apply=not print_only, instructions=instructions, project=project
            )
        except ValueError as exc:
            err_console.print(f"[red]Error:[/red] {exc}")
            failed = True
            continue
        _report_connect(result)
        failed = failed or not result.ok
    if failed:
        raise typer.Exit(1)


@app.command()
def doctor() -> None:
    """Check the store, FTS5, permissions, a live self-test and your client connections."""
    home = config.data_home()
    rows: list[tuple[str, str, str]] = []
    failed = False

    def add(check: str, status: str, detail: str) -> None:
        nonlocal failed
        if status == "fail":
            failed = True
        rows.append((check, status, detail))

    add("Python", "pass", f"{'.'.join(map(str, __import__('sys').version_info[:3]))}")

    try:
        probe = sqlite3.connect(":memory:")
        probe.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        probe.execute("INSERT INTO t(x) VALUES ('full text search works')")
        probe.execute("SELECT * FROM t WHERE t MATCH 'search'").fetchall()
        probe.close()
        add("SQLite FTS5", "pass", f"SQLite {sqlite3.sqlite_version}")
    except sqlite3.Error as exc:
        add("SQLite FTS5", "fail", str(exc))

    if home.exists():
        mode = oct(home.stat().st_mode & 0o777)
        add("Data directory", "pass" if home.is_dir() else "fail", f"{home} (mode {mode})")
    else:
        add("Data directory", "warn", f"{home} does not exist yet — run `lifemem init`")

    if config.db_path(home).exists():
        try:
            with Memory() as memory:
                integrity = memory._conn.execute("PRAGMA integrity_check").fetchone()[0]
                content = memory.counts()
            if integrity == "ok":
                add(
                    "Database",
                    "pass",
                    f"{content['active_facts']} active facts ({content['core_facts']} core), "
                    f"{content['events']} events, {content['notes']} notes",
                )
            else:
                add("Database", "fail", f"integrity check: {integrity}")
        except Exception as exc:  # noqa: BLE001 - doctor reports any failure
            add("Database", "fail", str(exc))
    else:
        add("Database", "warn", "not initialized yet — run `lifemem init`")

    try:
        with tempfile.TemporaryDirectory(prefix="lifemem-doctor-") as sandbox:
            with Memory(sandbox) as memory:
                memory.remember("doctor.check", "ok", core=True)
                profile = memory.get_profile()
                hits = memory.recall("doctor check")["hits"]
                memory.forget("doctor.check")
            passed = profile["count"] == 1 and any(hit["title"] == "doctor.check" for hit in hits)
        add(
            "Self-test", "pass" if passed else "fail", "remember -> get_profile -> recall -> forget"
        )
    except Exception as exc:  # noqa: BLE001 - doctor reports any failure
        add("Self-test", "fail", str(exc))

    detected = detect_clients()
    if detected:
        for client in detected:
            status = registration_status(client)
            state = "pass" if status in ("configured", "managed by client CLI") else "warn"
            hint = "" if state == "pass" else " — run `lifemem connect " + client + "`"
            add(f"Client: {client}", state, status + hint)
    else:
        add("Clients", "warn", "no supported client detected — run `lifemem connect --print`")

    if config.db_path(home).exists():
        try:
            with Memory() as memory:
                report = memory.privacy_report()
            withheld = (
                f"; {report['withheld_from_ai']} record(s) withheld from AI"
                if report["withheld_from_ai"]
                else ""
            )
            add(
                "Privacy policy", "pass", f"AI sees: {', '.join(report['exposed_to_ai'])}{withheld}"
            )
        except (LifememError, OSError) as exc:
            add("Privacy policy", "fail", getattr(exc, "message", str(exc)))
    else:
        add("Privacy policy", "warn", "no store yet — default: AI sees normal only")

    table = Table(title=f"lifemem doctor · {home}", show_lines=False)
    table.add_column("Check", style="bold")
    table.add_column("Status")
    table.add_column("Detail", overflow="fold")
    styles = {
        "pass": "[green]pass[/green]",
        "warn": "[yellow]warn[/yellow]",
        "fail": "[red]fail[/red]",
    }
    for check, status, detail in rows:
        table.add_row(check, styles[status], detail)
    console.print(table)
    if failed:
        raise typer.Exit(1)
    console.print(
        "[green]All checks passed.[/green]"
        if not any(r[1] == "warn" for r in rows)
        else "[yellow]Usable with warnings.[/yellow]"
    )


# -- memory commands -----------------------------------------------------


@app.command()
def remember(
    key: Annotated[str, typer.Argument(help="Dotted fact key, e.g. device.watch.")],
    value: Annotated[str, typer.Argument(help="Fact value (JSON if it parses, otherwise text).")],
    domain: Annotated[
        str,
        typer.Option(
            "--domain", help="identity, career, fitness, health, preference, goal, general"
        ),
    ] = "general",
    core: Annotated[
        bool, typer.Option("--core", help="Show in get_profile() in every session.")
    ] = False,
    note: Annotated[str | None, typer.Option("--note", help="Provenance note.")] = None,
    sensitivity: Annotated[
        str, typer.Option("--sensitivity", help="normal, private or health.")
    ] = "normal",
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """Save or update a fact from the shell."""
    try:
        with Memory() as memory:
            result = memory.remember(
                key,
                _parse_value(value),
                domain=domain,
                core=core,
                sensitivity=sensitivity,
                source_note=note,
                source="cli",
            )
    except LifememError as exc:
        _fail(exc.message)
    if json_out:
        _show(result)
        return
    shown = format_value(result["value"])
    if result["status"] == "created":
        console.print(
            f"[green]Remembered[/green] {result['key']} = {shown}  [dim]({result['fact_id']})[/dim]"
        )
    elif result["status"] == "updated":
        console.print(
            f"[green]Updated[/green] {result['key']}: {format_value(result['old_value'])} -> "
            f"{shown}  [dim]({result['fact_id']}; previous value kept in history)[/dim]"
        )
    else:
        console.print(
            f"[dim]Unchanged[/dim] {result['key']} = {shown}  [dim]({result['fact_id']})[/dim]"
        )


@app.command()
def forget(
    key: Annotated[str, typer.Argument(help="Fact key to retract.")],
    reason: Annotated[
        str | None, typer.Option("--reason", help="Why it is being retracted.")
    ] = None,
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """Retract a fact (history is kept; use purge to hard-delete)."""
    try:
        with Memory() as memory:
            result = memory.forget(key, reason=reason)
    except LifememError as exc:
        _fail(exc.message)
    if json_out:
        _show(result)
        return
    console.print(
        f"[green]Forgot[/green] {result['key']} (was {format_value(result['old_value'])})  "
        f"[dim]({result['fact_id']}; history kept)[/dim]"
    )


@app.command()
def profile(
    all_facts: Annotated[bool, typer.Option("--all", help="Include non-core facts.")] = False,
    domain: Annotated[str | None, typer.Option("--domain", help="Filter by domain.")] = None,
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
    md: Annotated[bool, typer.Option("--md", help="Print the Markdown profile.")] = False,
) -> None:
    """Show the core profile (what every AI session sees first)."""
    try:
        with Memory() as memory:
            # The CLI is the owner's local view: it always shows every sensitivity.
            data = memory.get_profile(
                domains=[domain] if domain else None,
                include_all=all_facts,
                expose=ALL_SENSITIVITIES,
            )
            if md:
                typer.echo(memory.render_profile_md(expose=ALL_SENSITIVITIES))
                return
    except LifememError as exc:
        _fail(exc.message)
    if json_out:
        _show(data)
        return
    if not data["facts"]:
        console.print(
            "No facts yet. Add one: "
            "[cyan]lifemem remember device.watch 'Garmin Forerunner 965' --core[/cyan]"
        )
        return
    table = Table(title=f"Lifemem profile · {data['count']} facts", show_lines=False)
    table.add_column("Domain", style="magenta")
    table.add_column("Key", style="bold")
    table.add_column("Value", overflow="fold")
    table.add_column("Source", style="dim")
    table.add_column("Since", style="dim")
    for fact in data["facts"]:
        table.add_row(
            fact["domain"],
            fact["key"],
            format_value(fact["value"]),
            fact["source"],
            fact["valid_from"][:10],
        )
    console.print(table)


@app.command()
def log(
    event_type: Annotated[
        str,
        typer.Argument(
            metavar="TYPE",
            help="applied, interview, rejection, offer, race, injury, milestone, decision...",
        ),
    ],
    title: Annotated[str, typer.Argument(help="One-line summary.")],
    date: Annotated[
        str | None, typer.Option("--date", help="When it happened (YYYY-MM-DD, default today).")
    ] = None,
    domain: Annotated[str, typer.Option("--domain", help="Domain.")] = "general",
    details: Annotated[
        str | None, typer.Option("--details", help="JSON object with specifics.")
    ] = None,
    sensitivity: Annotated[
        str, typer.Option("--sensitivity", help="normal, private or health.")
    ] = "normal",
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """Append a dated event to the timeline."""
    parsed_details = None
    if details is not None:
        try:
            parsed_details = json.loads(details)
        except json.JSONDecodeError:
            _fail('--details must be valid JSON (for example \'{"company": "Acme"}\').')
    try:
        with Memory() as memory:
            result = memory.log_event(
                event_type,
                title,
                occurred_at=date,
                details=parsed_details,
                domain=domain,
                sensitivity=sensitivity,
                source="cli",
            )
    except LifememError as exc:
        _fail(exc.message)
    if json_out:
        _show(result)
        return
    console.print(
        f"[green]Logged[/green] {event_type}: {title} ({result['occurred_at'][:10]})  "
        f"[dim]({result['event_id']})[/dim]"
    )


@app.command()
def events(
    domain: Annotated[str | None, typer.Option("--domain", help="Filter by domain.")] = None,
    since: Annotated[
        str | None, typer.Option("--since", help="Only events on/after this date.")
    ] = None,
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """List the timeline, newest first."""
    try:
        with Memory() as memory:
            data = memory.list_events(domain=domain, since=since)
    except LifememError as exc:
        _fail(exc.message)
    if json_out:
        _show({"ok": True, "events": data})
        return
    if not data:
        console.print("No events yet. Add one: [cyan]lifemem log applied 'Applied to Acme'[/cyan]")
        return
    table = Table(title=f"Timeline · {len(data)} events")
    table.add_column("Date", style="dim", no_wrap=True)
    table.add_column("Type", style="magenta", no_wrap=True)
    table.add_column("Event", overflow="fold")
    table.add_column("ID", style="dim")
    for event in data:
        extra = ""
        if event["details"] is not None:
            extra = f" — {format_value(event['details'])}"
        table.add_row(event["occurred_at"][:10], event["type"], event["title"] + extra, event["id"])
    console.print(table)


@app.command()
def recall(
    query: Annotated[str, typer.Argument(help="What to look for, in natural language.")],
    domain: Annotated[str | None, typer.Option("--domain", help="Filter by domain.")] = None,
    as_of: Annotated[
        str | None, typer.Option("--as-of", help="What was true at this date/timestamp.")
    ] = None,
    limit: Annotated[int, typer.Option("--limit", min=1, max=25, help="Maximum hits.")] = 10,
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """Search facts, timeline events and notes."""
    try:
        with Memory() as memory:
            result = memory.recall(
                query,
                domains=[domain] if domain else None,
                as_of=as_of,
                limit=limit,
                expose=ALL_SENSITIVITIES,
            )
    except LifememError as exc:
        _fail(exc.message)
    if json_out:
        _show(result)
        return
    hits = result["hits"]
    if not hits:
        console.print(f"No matches for {query!r}.")
        return
    table = Table(title=f"Recall · {query!r} · {len(hits)} hits")
    table.add_column("Type", style="magenta", no_wrap=True)
    table.add_column("ID", style="dim", no_wrap=True)
    table.add_column("Date", style="dim", no_wrap=True)
    table.add_column("Hit", overflow="fold")
    for hit in hits:
        extra = (
            f" [dim]({hit['status']})[/dim]" if hit.get("status") not in (None, "active") else ""
        )
        table.add_row(hit["type"], hit["id"], hit["date"][:10], hit["text"] + extra)
    console.print(table)


@app.command()
def note(
    title: Annotated[str, typer.Argument(help="Note title.")],
    body: Annotated[str | None, typer.Option("--body", help="Note text.")] = None,
    file: Annotated[Path | None, typer.Option("--file", help="Read note text from a file.")] = None,
    domain: Annotated[str, typer.Option("--domain", help="Domain.")] = "general",
    tags: Annotated[str | None, typer.Option("--tags", help="Comma-separated tags.")] = None,
    sensitivity: Annotated[
        str, typer.Option("--sensitivity", help="normal, private or health.")
    ] = "normal",
    note_id: Annotated[
        str | None, typer.Option("--id", help="Replace an existing note by id.")
    ] = None,
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """Add (or replace) a free-form note."""
    if file is not None:
        try:
            body = file.read_text(encoding="utf-8")
        except OSError as exc:
            _fail(f"cannot read {file}: {exc}")
    if body is None:
        _fail("provide --body TEXT or --file PATH.")
    tag_list = [tag.strip() for tag in tags.split(",") if tag.strip()] if tags else None
    try:
        with Memory() as memory:
            result = memory.add_note(
                title,
                body,
                domain=domain,
                tags=tag_list,
                sensitivity=sensitivity,
                note_id=note_id,
            )
    except LifememError as exc:
        _fail(exc.message)
    if json_out:
        _show(result)
        return
    verb = "Updated" if result["updated"] else "Added"
    console.print(f"[green]{verb} note[/green] {title!r}  [dim]({result['note_id']})[/dim]")


# -- data commands -------------------------------------------------------


@app.command()
def export(
    format_: Annotated[str, typer.Option("--format", help="json or md.")] = "json",
    output: Annotated[
        Path | None, typer.Option("-o", "--output", help="Write to a file instead of stdout.")
    ] = None,
) -> None:
    """Export all facts (with history), events and notes for backup or reading."""
    if format_ not in ("json", "md"):
        _fail("--format must be json or md.")
    try:
        with Memory() as memory:
            content = (
                export_markdown(memory)
                if format_ == "md"
                else json.dumps(memory.export_data(), indent=2, ensure_ascii=False)
            )
    except LifememError as exc:
        _fail(exc.message)
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(content + ("" if content.endswith("\n") else "\n"), encoding="utf-8")
        console.print(f"Exported to {output}")
    else:
        typer.echo(content)


@app.command("import")
def import_file(
    file: Annotated[Path, typer.Argument(help="A JSON file produced by `lifemem export`.")],
) -> None:
    """Import a JSON export (existing ids are kept; duplicates are skipped)."""
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _fail(f"cannot read {file}: {exc}")
    try:
        with Memory() as memory:
            result = memory.import_data(data)
    except LifememError as exc:
        _fail(exc.message)
    counts = result["imported"]
    console.print(
        f"[green]Imported[/green] {counts['facts']} facts, {counts['events']} events, "
        f"{counts['notes']} notes"
    )


@app.command()
def purge(
    key: Annotated[
        str | None, typer.Option("--key", help="Only hard-delete this key's history.")
    ] = None,
    yes: Annotated[
        bool, typer.Option("--yes", help="Confirm the irreversible hard delete.")
    ] = False,
) -> None:
    """Hard-delete one key's full history, or everything (irreversible)."""
    if not yes:
        _fail("purge is irreversible; re-run with --yes to confirm.")
    try:
        with Memory() as memory:
            result = memory.purge(key)
    except LifememError as exc:
        _fail(exc.message)
    deleted = ", ".join(f"{count} {name}" for name, count in result["deleted"].items())
    console.print(f"[red]Purged[/red] {result['scope']}: {deleted}")


@app.command()
def privacy() -> None:
    """Show what AI clients can see, what is withheld, and where your data lives."""
    home = config.data_home()
    try:
        with Memory() as memory:
            report = memory.privacy_report()
        dir_mode = oct(home.stat().st_mode & 0o777)
        db_mode = oct(config.db_path(home).stat().st_mode & 0o777)
    except (LifememError, OSError) as exc:
        _fail(getattr(exc, "message", str(exc)))
    console.print(f"[bold]Lifemem privacy[/bold] · {home} (dir {dir_mode}, db {db_mode})")
    console.print(f"  {report['description']}")
    console.print(
        f"  Policy env: [cyan]{report['policy_env']}[/cyan] — default is normal only; "
        "set it to e.g. normal,private or all to let AI clients read more."
    )
    table = Table(title="Records by sensitivity", show_lines=False)
    table.add_column("Sensitivity", style="bold")
    table.add_column("Facts", justify="right")
    table.add_column("Events", justify="right")
    table.add_column("Notes", justify="right")
    table.add_column("AI can see")
    for name in ("normal", "private", "health"):
        shown = "[green]yes[/green]" if name in report["exposed_to_ai"] else "[yellow]no[/yellow]"
        table.add_row(
            name,
            str(report["content"]["facts"][name]),
            str(report["content"]["events"][name]),
            str(report["content"]["notes"][name]),
            shown,
        )
    console.print(table)
    if report["withheld_from_ai"]:
        console.print(
            f"  [yellow]{report['withheld_from_ai']} record(s) withheld from AI.[/yellow]"
        )
    console.print(
        "  Local CLI commands (profile, recall, export) always show everything to you, the owner."
    )
    console.print("  Credentials and secrets are refused at write time — they are never stored.")


@app.command()
def stats() -> None:
    """Show local content counts and tool-call counters (no telemetry)."""
    try:
        with Memory() as memory:
            snapshot = memory.stats_snapshot()
    except LifememError as exc:
        _fail(exc.message)
    console.print(f"[bold]Lifemem stats[/bold] · {snapshot['home']}")
    content = Table(box=None, show_header=True, pad_edge=False)
    content.add_column("Content")
    content.add_column("Count", justify="right")
    for name, value in snapshot["content"].items():
        content.add_row(name.replace("_", " "), str(value))
    console.print(content)
    if snapshot["calls"]:
        calls = Table(title="Tool calls (local)", box=None, show_header=True, pad_edge=False)
        calls.add_column("Tool")
        calls.add_column("Calls", justify="right")
        for name, value in snapshot["calls"].items():
            calls.add_row(name, str(value))
        console.print(calls)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
