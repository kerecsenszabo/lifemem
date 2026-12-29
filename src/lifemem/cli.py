"""Lifemem command line interface."""

from __future__ import annotations

import hashlib
import json
import re
import shlex
import sqlite3
import sys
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
from lifemem.documents import Documents
from lifemem.export import export_markdown
from lifemem.health import Health
from lifemem.health_import import SUPPORTED_FORMATS, parse_file
from lifemem.memory import Memory
from lifemem.models import LifememError, format_value, validate_sensitivity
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
            with Documents() as documents:
                doc_counts = documents.counts()
            with Health() as health_store:
                health_counts = health_store.counts()
            if integrity == "ok":
                add(
                    "Database",
                    "pass",
                    f"{content['active_facts']} active facts ({content['core_facts']} core), "
                    f"{content['events']} events, {content['notes']} notes, "
                    f"{doc_counts['documents']} documents "
                    f"({doc_counts['document_versions']} versions), "
                    f"{health_counts['health_activities']} activities, "
                    f"{health_counts['health_measurements']} measurements, "
                    f"{health_counts['health_events']} health events",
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


# -- documents and career commands --------------------------------------

documents_app = typer.Typer(
    help="Remember, search, track and version documents (CVs, job descriptions, reports)."
)
career_app = typer.Typer(help="Import the CV, job descriptions and generated CV reports.")
kb_app = typer.Typer(help="Client-facing knowledge-base access (respects the exposure policy).")
health_app = typer.Typer(
    help="Import and inspect health, activity, sleep and body data (local, provider-neutral)."
)
app.add_typer(documents_app, name="documents")
app.add_typer(career_app, name="career")
app.add_typer(kb_app, name="kb")
app.add_typer(health_app, name="health")


def _metadata_arg(raw: str | None) -> dict[str, Any] | None:
    if raw is None:
        return None
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        _fail("--metadata must be a JSON object.")
    if not isinstance(value, dict):
        _fail("--metadata must be a JSON object.")
    return value


def _print_document_result(result: dict[str, Any], json_out: bool) -> None:
    if json_out:
        _show(result)
        return
    verb = {
        "created": "Remembered",
        "updated": "Updated",
        "unchanged": "Unchanged",
    }[result["status"]]
    console.print(
        f"[green]{verb}[/green] document {result['key']}  "
        f"[dim]({result['document_id']} v{result['version']}, "
        f"{result['page_count']} page(s))[/dim]"
    )


@documents_app.command("add")
def documents_add(
    path: Annotated[
        str, typer.Argument(help="UTF-8/JSON file, a directory of such files, or - for stdin.")
    ],
    kind: Annotated[str, typer.Option("--kind", help="Document kind, e.g. text, cv, cv_report.")],
    title: Annotated[str | None, typer.Option("--title", help="Human-readable title.")] = None,
    key: Annotated[
        str | None, typer.Option("--key", help="Stable identity; reuse it to add a new version.")
    ] = None,
    sensitivity: Annotated[
        str | None, typer.Option("--sensitivity", help="normal, private or health.")
    ] = None,
    metadata: Annotated[
        str | None, typer.Option("--metadata", help="JSON object with document metadata.")
    ] = None,
    track: Annotated[
        bool, typer.Option("--track", help="Bind the file path so `documents sync` updates it.")
    ] = False,
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """Remember a file (or supplied text) as a document. Existing keys get a new version."""
    parsed_metadata = _metadata_arg(metadata)
    try:
        with Documents() as documents:
            if path == "-":
                if track:
                    _fail("--track cannot be used with stdin (there is no path to track).")
                content = sys.stdin.read()
                result = documents.add_document(
                    title or "Untitled document",
                    kind,
                    content,
                    key=key,
                    sensitivity=sensitivity,
                    metadata=parsed_metadata,
                    source="cli",
                )
            else:
                file_path = Path(path).expanduser()
                if file_path.is_dir():
                    results: list[dict[str, Any]] = []
                    errors: list[dict[str, Any]] = []
                    for candidate in sorted(file_path.rglob("*")):
                        if not candidate.is_file() or candidate.suffix.lower() not in {
                            ".txt",
                            ".md",
                            ".json",
                        }:
                            continue
                        try:
                            if track:
                                results.append(
                                    documents.track(
                                        candidate,
                                        kind,
                                        key=key,
                                        title=candidate.stem if title is None else title,
                                        sensitivity=sensitivity,
                                        metadata=parsed_metadata,
                                    )
                                )
                            else:
                                results.append(
                                    documents.add_file(
                                        candidate,
                                        kind,
                                        title=candidate.stem if title is None else title,
                                        key=key,
                                        sensitivity=sensitivity,
                                        metadata=parsed_metadata,
                                        source="cli",
                                    )
                                )
                        except LifememError as exc:
                            errors.append(
                                {"file": candidate.name, "code": exc.code, "message": exc.message}
                            )
                    if json_out:
                        _show({"ok": not errors, "results": results, "errors": errors})
                    else:
                        console.print(
                            f"[green]Processed[/green] {len(results)} file(s), "
                            f"{len(errors)} error(s)."
                        )
                        for error in errors:
                            err_console.print(f"  [red]{error['file']}[/red]: {error['message']}")
                    if errors:
                        raise typer.Exit(1)
                    return
                if track:
                    result = documents.track(
                        file_path,
                        kind,
                        key=key,
                        title=title,
                        sensitivity=sensitivity,
                        metadata=parsed_metadata,
                    )
                else:
                    result = documents.add_file(
                        file_path,
                        kind,
                        title=title,
                        key=key,
                        sensitivity=sensitivity,
                        metadata=parsed_metadata,
                        source="cli",
                    )
    except LifememError as exc:
        _fail(exc.message)
    _print_document_result(result, json_out)


@documents_app.command("track")
def documents_track(
    path: Annotated[Path, typer.Argument(help="Local file to track.")],
    kind: Annotated[str, typer.Option("--kind", help="Document kind.")],
    key: Annotated[str | None, typer.Option("--key", help="Stable document key.")] = None,
    title: Annotated[str | None, typer.Option("--title", help="Title.")] = None,
    sensitivity: Annotated[
        str | None, typer.Option("--sensitivity", help="normal, private or health.")
    ] = None,
    metadata: Annotated[
        str | None, typer.Option("--metadata", help="JSON object with document metadata.")
    ] = None,
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """Track a local file by path; later `documents sync` versions it when content changes."""
    try:
        with Documents() as documents:
            result = documents.track(
                path,
                kind,
                key=key,
                title=title,
                sensitivity=sensitivity,
                metadata=_metadata_arg(metadata),
            )
    except LifememError as exc:
        _fail(exc.message)
    _print_document_result(result, json_out)


@documents_app.command("sync")
def documents_sync(
    paths: Annotated[list[Path] | None, typer.Argument(help="Tracked file(s) to sync.")] = None,
    all_sources: Annotated[bool, typer.Option("--all", help="Sync every tracked file.")] = False,
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """Re-read tracked files and add immutable versions for changed content."""
    if not paths and not all_sources:
        _fail("pass a tracked path or use --all.")
    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    try:
        with Documents() as documents:
            if all_sources:
                outcome = documents.sync(all_sources=True)
                results.extend(outcome["synced"])
                errors.extend(outcome["errors"])
            else:
                for path in paths or []:
                    try:
                        outcome = documents.sync(path)
                        results.extend(outcome["synced"])
                        errors.extend(outcome["errors"])
                    except LifememError as exc:
                        errors.append({"path": str(path), "code": exc.code, "message": exc.message})
    except LifememError as exc:
        _fail(exc.message)
    payload = {"ok": not errors, "synced": results, "errors": errors}
    if json_out:
        _show(payload)
    else:
        console.print(f"[green]Synced[/green] {len(results)} document(s), {len(errors)} error(s).")
        for error in errors:
            label = error.get("key") or error.get("path") or "document"
            err_console.print(f"  [red]{label}[/red]: {error['message']}")
    if errors:
        raise typer.Exit(1)


@documents_app.command("sources")
def documents_sources(
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """List tracked local files (owner-only view; paths are never exposed over MCP)."""
    try:
        with Documents() as documents:
            sources = documents.list_sources()
    except LifememError as exc:
        _fail(exc.message)
    if json_out:
        _show({"ok": True, "sources": sources})
        return
    if not sources:
        console.print(
            "No tracked files yet. Use [cyan]lifemem documents track FILE --kind …[/cyan]."
        )
        return
    table = Table(title=f"Tracked sources · {len(sources)}")
    table.add_column("Key", style="bold")
    table.add_column("Kind", style="magenta")
    table.add_column("Path", overflow="fold")
    table.add_column("Last sync", style="dim")
    for source in sources:
        table.add_row(
            source["key"], source["kind"], source["path"], str(source["last_synced_at"] or "—")
        )
    console.print(table)


@documents_app.command("untrack")
def documents_untrack(
    path: Annotated[Path, typer.Argument(help="Tracked file path.")],
) -> None:
    """Stop tracking a path; the remembered document and versions stay stored."""
    try:
        with Documents() as documents:
            documents.untrack(path)
    except LifememError as exc:
        _fail(exc.message)
    console.print(f"[green]Untracked[/green] {path}")


@documents_app.command("list")
def documents_list(
    kind: Annotated[str | None, typer.Option("--kind", help="Filter by document kind.")] = None,
    query: Annotated[str | None, typer.Option("--query", help="Search title/key/metadata.")] = None,
    limit: Annotated[int, typer.Option("--limit", min=1, max=50, help="Maximum documents.")] = 20,
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """List remembered documents (owner view: includes private and health documents)."""
    try:
        with Documents() as documents:
            result = documents.list_documents(
                kind=kind, query=query, limit=limit, expose=ALL_SENSITIVITIES
            )
    except LifememError as exc:
        _fail(exc.message)
    if json_out:
        _show(result)
        return
    if not result["documents"]:
        console.print("No documents yet. Use [cyan]lifemem documents add FILE --kind …[/cyan].")
        return
    table = Table(title=f"Documents · {result['count']}")
    table.add_column("ID", style="dim")
    table.add_column("Kind", style="magenta")
    table.add_column("Title", style="bold", overflow="fold")
    table.add_column("Key", style="dim", overflow="fold")
    table.add_column("Ver", justify="right")
    table.add_column("Sens", style="dim")
    for document in result["documents"]:
        table.add_row(
            document["id"],
            document["kind"],
            document["title"],
            document["key"],
            f"{document['current_version']} ({document['versions']})",
            document["sensitivity"],
        )
    console.print(table)


@documents_app.command("search")
def documents_search(
    query: Annotated[str, typer.Argument(help="What to look for.")],
    kind: Annotated[
        list[str] | None, typer.Option("--kind", help="Limit to a document kind (repeatable).")
    ] = None,
    limit: Annotated[int, typer.Option("--limit", min=1, max=20, help="Maximum hits.")] = 8,
    json_out: Annotated[
        bool, typer.Option("--json", help="Print JSON (same shape as MCP).")
    ] = False,
) -> None:
    """Search document pages and print citations (owner view: all sensitivities)."""
    try:
        with Documents() as documents:
            result = documents.search_kb(query, kinds=kind, limit=limit, expose=ALL_SENSITIVITIES)
    except LifememError as exc:
        _fail(exc.message)
    if json_out:
        _show(result)
        return
    hits = result["hits"]
    if not hits:
        console.print(f"No document matches for {query!r}.")
        return
    table = Table(title=f"Documents · {query!r} · {len(hits)} hits")
    table.add_column("Citation", style="dim", no_wrap=True)
    table.add_column("Kind", style="magenta", no_wrap=True)
    table.add_column("Title", style="bold", overflow="fold")
    table.add_column("Evidence", overflow="fold")
    for hit in hits:
        citation = f"{hit['document_id']} v{hit['version']} p{hit['page']}"
        table.add_row(citation, hit["kind"], hit["title"], hit["text"])
    console.print(table)


@documents_app.command("show")
def documents_show(
    document_id: Annotated[str, typer.Argument(help="Document id or key.")],
    version: Annotated[int | None, typer.Option("--version", help="Specific version.")] = None,
    page: Annotated[int | None, typer.Option("--page", help="One page only.")] = None,
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """Read a document version with page-cited text (owner view)."""
    try:
        with Documents() as documents:
            result = documents.get_document(
                document_id, version=version, page=page, expose=ALL_SENSITIVITIES
            )
    except LifememError as exc:
        _fail(exc.message)
    if json_out:
        _show(result)
        return
    document = result["document"]
    info = result["version"]
    console.print(
        f"[bold]{document['title']}[/bold] · {document['kind']} · {document['id']} "
        f"v{info['number']} · {document['sensitivity']}"
    )
    for item in result["pages"]:
        anchor = f" · {item['anchor']}" if item.get("anchor") else ""
        console.print(f"[dim]--- page {item['page']}{anchor} ---[/dim]")
        console.print(item["text"])


@documents_app.command("purge")
def documents_purge(
    document_id: Annotated[str, typer.Argument(help="Document id or key.")],
    yes: Annotated[
        bool, typer.Option("--yes", help="Confirm the irreversible hard delete.")
    ] = False,
) -> None:
    """Hard-delete a document, all its versions, pages, sources and unreferenced blobs."""
    if not yes:
        _fail("document purge is irreversible; re-run with --yes to confirm.")
    try:
        with Documents() as documents:
            result = documents.purge_document(document_id)
    except LifememError as exc:
        _fail(exc.message)
    deleted = ", ".join(f"{count} {name}" for name, count in result["deleted"].items())
    console.print(f"[red]Purged[/red] {result['scope']}: {deleted}")


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "-", value.lower()).strip("-")
    return slug or "job"


def _job_file_metadata(text: str, slug: str) -> dict[str, Any]:
    metadata: dict[str, Any] = {
        "job_slug": slug,
        "job_fingerprint": hashlib.sha256(text.strip().encode("utf-8")).hexdigest(),
    }
    labels = {
        "company": "company",
        "title": "job_title",
        "location": "location",
        "url": "url",
        "posted": "posted_at",
        "posted_at": "posted_at",
    }
    for line in text.splitlines()[:30]:
        if not line.strip():
            continue
        match = re.match(
            r"^(company|title|location|url|posted(?:_at)?):\s*(.+)$", line.strip(), re.I
        )
        if match:
            metadata[labels[match.group(1).lower()]] = match.group(2).strip()
    return metadata


def _link_report_cv(documents: Documents, report: dict[str, Any], metadata: dict[str, Any]) -> None:
    """Attach the matching CV document/version when a report records its content hash."""
    digest = report.get("source_cv_sha256")
    if not isinstance(digest, str):
        return
    linked = documents.find_version_by_content_hash("cv", digest)
    if linked is None:
        return
    metadata["cv_key"] = linked["key"]
    metadata["cv_document_id"] = linked["document_id"]
    metadata["cv_version"] = linked["version"]


@career_app.command("sync")
def career_sync(
    cv: Annotated[str | None, typer.Option("--cv", help="CV JSON file (or - for stdin).")] = None,
    cv_sensitivity: Annotated[
        str,
        typer.Option(
            "--cv-sensitivity",
            help="Sensitivity for the master CV (default: private; use normal for a public CV).",
        ),
    ] = "private",
    jobs: Annotated[
        Path | None, typer.Option("--jobs", help="Directory of job-description .txt files.")
    ] = None,
    reports: Annotated[
        Path | None, typer.Option("--reports", help="Directory of *.report.json files.")
    ] = None,
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """Read provided CV, JD and report paths, track them and version changed content."""
    if cv is None and jobs is None and reports is None:
        _fail("provide at least one of --cv, --jobs or --reports.")
    try:
        cv_sensitivity = validate_sensitivity(cv_sensitivity)
    except LifememError as exc:
        _fail(exc.message)
    synced: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    try:
        with Documents() as documents:
            if cv is not None:
                try:
                    if cv == "-":
                        content = sys.stdin.read()
                        synced.append(
                            documents.add_document(
                                "CV",
                                "cv",
                                content,
                                key="cv:master",
                                sensitivity=cv_sensitivity,
                                metadata={"role": "master"},
                                source="cli",
                            )
                        )
                    else:
                        synced.append(
                            documents.track(
                                Path(cv),
                                "cv",
                                key="cv:master",
                                title="CV",
                                sensitivity=cv_sensitivity,
                                metadata={"role": "master"},
                            )
                        )
                except LifememError as exc:
                    errors.append({"source": "cv", "code": exc.code, "message": exc.message})

            if jobs is not None:
                if not jobs.is_dir():
                    _fail(f"--jobs must be a directory: {jobs}")
                for file_path in sorted(jobs.glob("*.txt")):
                    try:
                        text = file_path.read_text(encoding="utf-8")
                    except OSError as exc:
                        errors.append(
                            {
                                "source": file_path.name,
                                "code": "invalid_argument",
                                "message": str(exc),
                            }
                        )
                        continue
                    slug = _slugify(file_path.stem)
                    metadata = _job_file_metadata(text, slug)
                    try:
                        synced.append(
                            documents.track(
                                file_path,
                                "job_description",
                                key=f"job:{slug}",
                                title=str(metadata.get("job_title") or slug),
                                sensitivity="normal",
                                metadata=metadata,
                            )
                        )
                    except LifememError as exc:
                        errors.append(
                            {"source": file_path.name, "code": exc.code, "message": exc.message}
                        )

            if reports is not None:
                if not reports.is_dir():
                    _fail(f"--reports must be a directory: {reports}")
                for file_path in sorted(reports.glob("*.report.json")):
                    try:
                        report = json.loads(file_path.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError) as exc:
                        errors.append(
                            {
                                "source": file_path.name,
                                "code": "invalid_argument",
                                "message": str(exc),
                            }
                        )
                        continue
                    fingerprint = (
                        report.get("job_fingerprint") if isinstance(report, dict) else None
                    )
                    metadata: dict[str, Any] = {}
                    if isinstance(fingerprint, str) and fingerprint:
                        linked = documents.find_by_metadata(
                            "job_description",
                            "job_fingerprint",
                            fingerprint,
                            expose=ALL_SENSITIVITIES,
                        )
                        if linked is not None:
                            metadata["job_key"] = linked["key"]
                            metadata["job_slug"] = linked["metadata"].get("job_slug")
                            metadata["job_document_id"] = linked["id"]
                    if isinstance(report, dict):
                        _link_report_cv(documents, report, metadata)
                    label = report.get("label") if isinstance(report, dict) else None
                    title = (
                        label
                        if isinstance(label, str) and label.strip()
                        else file_path.name.removesuffix(".report.json")
                    )
                    try:
                        synced.append(
                            documents.track(
                                file_path,
                                "cv_report",
                                key=f"cv_report:{_slugify(file_path.name.removesuffix('.report.json'))}",
                                title=title,
                                sensitivity="private",
                                metadata=metadata,
                            )
                        )
                    except LifememError as exc:
                        errors.append(
                            {"source": file_path.name, "code": exc.code, "message": exc.message}
                        )
    except LifememError as exc:
        _fail(exc.message)
    payload = {"ok": not errors, "synced": synced, "errors": errors}
    if json_out:
        _show(payload)
    else:
        console.print(
            f"[green]Career sync[/green] · {len(synced)} document(s), {len(errors)} error(s)."
        )
        for item in synced:
            console.print(
                f"  {item['key']} → {item['document_id']} v{item['version']} "
                f"({item['status']}, {item['page_count']} page(s))"
            )
        for error in errors:
            err_console.print(f"  [red]{error['source']}[/red]: {error['message']}")
    if errors:
        raise typer.Exit(1)


@kb_app.command("search")
def kb_search(
    query: Annotated[str, typer.Argument(help="What to look for.")],
    kind: Annotated[
        list[str] | None, typer.Option("--kind", help="Limit to a document kind (repeatable).")
    ] = None,
    limit: Annotated[int, typer.Option("--limit", min=1, max=20, help="Maximum hits.")] = 8,
    json_out: Annotated[
        bool, typer.Option("--json", help="Print JSON (same shape as MCP).")
    ] = False,
) -> None:
    """Search documents as an AI client would, obeying LIFEMEM_EXPOSE_SENSITIVITY."""
    try:
        with Documents() as documents:
            result = documents.search_kb(query, kinds=kind, limit=limit)
    except LifememError as exc:
        _fail(exc.message)
    if json_out:
        _show(result)
        return
    hits = result["hits"]
    if not hits:
        console.print(f"No visible document matches for {query!r}.")
        return
    for hit in hits:
        citation = f"{hit['document_id']} v{hit['version']} p{hit['page']}"
        console.print(f"[dim]{citation}[/dim] [bold]{hit['title']}[/bold]\n{hit['text']}\n")


@career_app.command("register-artifact")
def career_register_artifact(
    job: Annotated[str, typer.Option("--job", help="Job slug or job:<slug> key.")],
    file: Annotated[Path, typer.Option("--file", help="Generated *.report.json file.")],
    title: Annotated[str | None, typer.Option("--title", help="Artifact title.")] = None,
    generated_at: Annotated[
        str | None, typer.Option("--generated-at", help="ISO date/timestamp of generation.")
    ] = None,
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """Register a generated CV report and log a private cv_generated event."""
    slug = job.removeprefix("job:")
    try:
        raw = file.read_text(encoding="utf-8")
        report = json.loads(raw)
    except (OSError, json.JSONDecodeError) as exc:
        _fail(f"cannot read report JSON: {exc}")
    if not isinstance(report, dict):
        _fail("report JSON must be an object.")
    artifact_title = title or (
        report.get("label") if isinstance(report.get("label"), str) else file.stem
    )
    metadata: dict[str, Any] = {"job_slug": slug, "job_key": f"job:{slug}"}
    if isinstance(report.get("job_fingerprint"), str):
        metadata["job_fingerprint"] = report["job_fingerprint"]
    try:
        with Documents() as documents:
            _link_report_cv(documents, report, metadata)
            added = documents.add_file(
                file,
                "cv_report",
                title=str(artifact_title),
                key=f"cv_report:{slug}:{_slugify(file.name.removesuffix('.report.json'))}",
                sensitivity="private",
                metadata=metadata,
                source="cli",
            )
            with Memory() as memory:
                event_id = None
                if added["status"] != "unchanged":
                    event = memory.log_event(
                        "cv_generated",
                        f"Generated CV report: {artifact_title}"[:200],
                        occurred_at=generated_at,
                        details={
                            "job_key": f"job:{slug}",
                            "job_slug": slug,
                            "document_id": added["document_id"],
                            "version": added["version"],
                        },
                        domain="career",
                        sensitivity="private",
                        source="cli",
                    )
                    event_id = event["event_id"]
    except LifememError as exc:
        _fail(exc.message)
    result = {"ok": True, **added, "event_id": event_id}
    if json_out:
        _show(result)
        return
    console.print(
        f"[green]Registered[/green] {added['key']} → {added['document_id']} "
        f"v{added['version']} [dim](event: {event_id or 'already registered'})[/dim]"
    )


# -- health commands -----------------------------------------------------


def _health_files(paths: list[Path]) -> list[Path]:
    files: list[Path] = []
    for raw in paths:
        path = raw.expanduser()
        if path.is_dir():
            for candidate in sorted(path.rglob("*")):
                if candidate.is_file() and candidate.suffix.lower() in {
                    f".{fmt}" for fmt in SUPPORTED_FORMATS
                } | {".tsv"}:
                    files.append(candidate)
        else:
            files.append(path)
    return files


@health_app.command("import")
def health_import(
    paths: Annotated[
        list[Path],
        typer.Argument(help="Files (FIT, GPX, TCX, JSON, CSV/TSV) or directories of them."),
    ],
    source: Annotated[
        str | None,
        typer.Option("--source", help="Provider tag, e.g. garmin, strava, apple_health, import."),
    ] = None,
    format_: Annotated[
        str | None,
        typer.Option("--format", help="Force fit, gpx, tcx, json or csv (default: by extension)."),
    ] = None,
    sensitivity: Annotated[
        str, typer.Option("--sensitivity", help="normal, private or health (default health).")
    ] = "health",
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """Import activity, sleep, vitals and health-event files into local memory."""
    if format_ is not None and format_.lower() not in SUPPORTED_FORMATS:
        _fail(f"--format must be one of: {', '.join(SUPPORTED_FORMATS)}.")
    try:
        sensitivity = validate_sensitivity(sensitivity)
        files = _health_files(paths)
        if not files:
            _fail("no supported files found.")
        results: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        with Health() as health:
            for file_path in files:
                try:
                    parsed = parse_file(file_path, format_)
                    resolved_source = source or parsed.source or "import"
                    result = health.remember_records(
                        activities=parsed.activities,
                        measurements=parsed.measurements,
                        events=parsed.events,
                        source=resolved_source,
                        sensitivity=sensitivity,
                        strict=False,
                    )
                    item: dict[str, Any] = {
                        "file": file_path.name,
                        "source": resolved_source,
                        "created": result["created"],
                        "unchanged": result["unchanged"],
                        "warnings": parsed.warnings,
                    }
                    if result.get("errors"):
                        item["errors"] = result["errors"]
                        for error in result["errors"]:
                            errors.append(
                                {
                                    "file": file_path.name,
                                    "code": error["code"],
                                    "message": error["message"],
                                }
                            )
                    results.append(item)
                except LifememError as exc:
                    errors.append(
                        {"file": file_path.name, "code": exc.code, "message": exc.message}
                    )
    except LifememError as exc:
        _fail(exc.message)
    totals = {
        "activities": sum(item["created"]["activities"] for item in results),
        "measurements": sum(item["created"]["measurements"] for item in results),
        "events": sum(item["created"]["events"] for item in results),
        "unchanged": sum(item["unchanged"] for item in results),
    }
    payload = {"ok": not errors, "files": results, "totals": totals, "errors": errors}
    if json_out:
        _show(payload)
    else:
        console.print(
            f"[green]Imported[/green] {totals['activities']} activities, "
            f"{totals['measurements']} measurements, {totals['events']} health events "
            f"from {len(results)} file(s) "
            f"[dim]({totals['unchanged']} already present)[/dim]"
        )
        for item in results:
            for warning in item["warnings"]:
                console.print(f"  [yellow]{item['file']}[/yellow]: {warning}")
        for error in errors:
            err_console.print(f"  [red]{error['file']}[/red]: {error['message']}")
    if errors:
        raise typer.Exit(1)


@health_app.command("activities")
def health_activities(
    activity_type: Annotated[
        str | None, typer.Option("--type", help="Filter by activity type, e.g. run.")
    ] = None,
    since: Annotated[str | None, typer.Option("--since", help="ISO date or timestamp.")] = None,
    until: Annotated[str | None, typer.Option("--until", help="ISO date or timestamp.")] = None,
    source: Annotated[str | None, typer.Option("--source", help="Filter by provider tag.")] = None,
    limit: Annotated[int, typer.Option("--limit", min=1, max=200, help="Maximum rows.")] = 50,
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """List remembered activities (owner view: all sensitivities)."""
    try:
        with Health() as health:
            result = health.recall(
                kinds=["activity"],
                start=since,
                end=until,
                activity_type=activity_type,
                source=source,
                limit=limit,
                expose=ALL_SENSITIVITIES,
            )
    except LifememError as exc:
        _fail(exc.message)
    if json_out:
        _show(result)
        return
    activities = result["activities"]
    if not activities:
        console.print("No activities remembered yet.")
        return
    table = Table(title=f"Activities · {len(activities)}", show_lines=False)
    table.add_column("Date", style="bold")
    table.add_column("Type")
    table.add_column("Title")
    table.add_column("Duration", justify="right")
    table.add_column("Distance", justify="right")
    table.add_column("HR", justify="right")
    table.add_column("Source")
    table.add_column("ID", style="dim")
    for row in activities:
        duration = f"{row['duration_s'] / 60:.1f} min" if row["duration_s"] is not None else "—"
        distance = f"{row['distance_m'] / 1000:.2f} km" if row["distance_m"] is not None else "—"
        hr = f"{row['avg_hr']:.0f}" if row["avg_hr"] is not None else "—"
        table.add_row(
            str(row["started_at"])[:10],
            row["type"],
            row["title"] or "—",
            duration,
            distance,
            hr,
            row["source"],
            row["id"],
        )
    console.print(table)


@health_app.command("measurements")
def health_measurements(
    kind: Annotated[str | None, typer.Option("--kind", help="Filter by measurement kind.")] = None,
    since: Annotated[str | None, typer.Option("--since", help="ISO date or timestamp.")] = None,
    until: Annotated[str | None, typer.Option("--until", help="ISO date or timestamp.")] = None,
    source: Annotated[str | None, typer.Option("--source", help="Filter by provider tag.")] = None,
    limit: Annotated[int, typer.Option("--limit", min=1, max=200, help="Maximum rows.")] = 50,
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """List remembered measurements such as sleep, HRV, resting HR or weight."""
    try:
        with Health() as health:
            result = health.recall(
                kinds=["measurement"],
                start=since,
                end=until,
                measurement_kind=kind,
                source=source,
                limit=limit,
                expose=ALL_SENSITIVITIES,
            )
    except LifememError as exc:
        _fail(exc.message)
    if json_out:
        _show(result)
        return
    measurements = result["measurements"]
    if not measurements:
        console.print("No measurements remembered yet.")
        return
    table = Table(title=f"Measurements · {len(measurements)}", show_lines=False)
    table.add_column("Date", style="bold")
    table.add_column("Kind")
    table.add_column("Value", justify="right")
    table.add_column("Unit")
    table.add_column("Source")
    table.add_column("ID", style="dim")
    for row in measurements:
        table.add_row(
            str(row["measured_at"])[:10],
            row["kind"],
            f"{row['value']:g}",
            row["unit"] or "—",
            row["source"],
            row["id"],
        )
    console.print(table)


@health_app.command("events")
def health_events(
    kind: Annotated[str | None, typer.Option("--kind", help="Filter by event kind.")] = None,
    since: Annotated[str | None, typer.Option("--since", help="ISO date or timestamp.")] = None,
    until: Annotated[str | None, typer.Option("--until", help="ISO date or timestamp.")] = None,
    source: Annotated[str | None, typer.Option("--source", help="Filter by provider tag.")] = None,
    limit: Annotated[int, typer.Option("--limit", min=1, max=200, help="Maximum rows.")] = 50,
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """List remembered health events (illness, injury, medication, appointment...)."""
    try:
        with Health() as health:
            result = health.recall(
                kinds=["event"],
                start=since,
                end=until,
                event_kind=kind,
                source=source,
                limit=limit,
                expose=ALL_SENSITIVITIES,
            )
    except LifememError as exc:
        _fail(exc.message)
    if json_out:
        _show(result)
        return
    events = result["events"]
    if not events:
        console.print("No health events remembered yet.")
        return
    table = Table(title=f"Health events · {len(events)}", show_lines=False)
    table.add_column("Date", style="bold")
    table.add_column("Kind")
    table.add_column("Title")
    table.add_column("Source")
    table.add_column("ID", style="dim")
    for row in events:
        table.add_row(
            str(row["occurred_at"])[:10],
            row["kind"],
            row["title"],
            row["source"],
            row["id"],
        )
    console.print(table)


@health_app.command("summary")
def health_summary_cmd(
    since: Annotated[str | None, typer.Option("--since", help="ISO date or timestamp.")] = None,
    until: Annotated[str | None, typer.Option("--until", help="ISO date or timestamp.")] = None,
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """Show deterministic aggregates over remembered health data (owner view)."""
    try:
        with Health() as health:
            result = health.summary(since=since, until=until, expose=ALL_SENSITIVITIES)
    except LifememError as exc:
        _fail(exc.message)
    if json_out:
        _show(result)
        return
    activities = result["activities"]
    console.print(
        f"[bold]Health summary[/bold] · {activities['count']} activities · "
        f"{result['events']['count']} health events"
    )
    if activities["by_type"]:
        table = Table(title="Activities by type", show_lines=False)
        table.add_column("Type", style="bold")
        table.add_column("Count", justify="right")
        table.add_column("Duration (min)", justify="right")
        table.add_column("Distance (km)", justify="right")
        table.add_column("Elevation (m)", justify="right")
        for name, values in activities["by_type"].items():
            table.add_row(
                name,
                str(values["count"]),
                f"{values['duration_s'] / 60:.1f}",
                f"{values['distance_m'] / 1000:.2f}",
                f"{values['elevation_gain_m']:.0f}",
            )
        console.print(table)
    if result["measurements"]:
        table = Table(title="Measurements", show_lines=False)
        table.add_column("Kind", style="bold")
        table.add_column("Count", justify="right")
        table.add_column("Average", justify="right")
        table.add_column("Min", justify="right")
        table.add_column("Max", justify="right")
        table.add_column("Latest", justify="right")
        table.add_column("Unit")
        for name, values in result["measurements"].items():
            table.add_row(
                name,
                str(values["count"]),
                f"{values['average']:g}",
                f"{values['min']:g}",
                f"{values['max']:g}",
                f"{values['latest']['value']:g}",
                values["unit"] or "—",
            )
        console.print(table)
    sleep = result["cross_domain"].get("sleep_vs_activity")
    if sleep:
        on_days = sleep["on_activity_days"]
        rest_days = sleep["on_rest_days"]
        console.print(
            f"  Sleep ({sleep['measurement_kind']}): "
            f"{on_days['days']} activity day(s) avg {on_days['average']}, "
            f"{rest_days['days']} rest day(s) avg {rest_days['average']}"
        )


@health_app.command("purge")
def health_purge(
    record_id: Annotated[
        str | None, typer.Argument(help="Health record id (ha_…, hm_… or hx_…).")
    ] = None,
    all_: Annotated[bool, typer.Option("--all", help="Hard-delete all health records.")] = False,
    yes: Annotated[
        bool, typer.Option("--yes", help="Confirm the irreversible hard delete.")
    ] = False,
) -> None:
    """Hard-delete one health record or all health records (irreversible)."""
    if not yes:
        _fail("purge is irreversible; re-run with --yes to confirm.")
    if all_ and record_id is not None:
        _fail("pass either a record id or --all, not both.")
    if not all_ and record_id is None:
        _fail("pass a record id or --all.")
    try:
        with Health() as health:
            result = health.purge_all() if all_ else health.purge_record(record_id or "")
    except LifememError as exc:
        _fail(exc.message)
    if all_:
        deleted = ", ".join(f"{count} {name}" for name, count in result.items())
        console.print(f"[red]Purged[/red] all health records: {deleted}")
    else:
        deleted = ", ".join(f"{count} {name}" for name, count in result["deleted"].items())
        console.print(f"[red]Purged[/red] {result['scope']}: {deleted}")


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
    message = (
        f"[green]Imported[/green] {counts['facts']} facts, {counts['events']} events, "
        f"{counts['notes']} notes"
    )
    if counts.get("documents"):
        message += f", {counts['documents']} documents"
    if (
        counts.get("health_activities")
        or counts.get("health_measurements")
        or counts.get("health_events")
    ):
        message += (
            f", {counts.get('health_activities', 0)} activities, "
            f"{counts.get('health_measurements', 0)} measurements, "
            f"{counts.get('health_events', 0)} health events"
        )
    console.print(message)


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
        with Documents() as documents:
            document_counts = documents.privacy_counts()
        with Health() as health:
            health_counts = health.privacy_counts()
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
    table.add_column("Documents", justify="right")
    table.add_column("Health", justify="right")
    table.add_column("AI can see")
    for name in ("normal", "private", "health"):
        shown = "[green]yes[/green]" if name in report["exposed_to_ai"] else "[yellow]no[/yellow]"
        health_total = sum(counts[name] for counts in health_counts.values())
        table.add_row(
            name,
            str(report["content"]["facts"][name]),
            str(report["content"]["events"][name]),
            str(report["content"]["notes"][name]),
            str(document_counts[name]),
            str(health_total),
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
        with Documents() as documents:
            document_counts = documents.counts()
        with Health() as health:
            health_counts = health.counts()
    except LifememError as exc:
        _fail(exc.message)
    console.print(f"[bold]Lifemem stats[/bold] · {snapshot['home']}")
    content = Table(box=None, show_header=True, pad_edge=False)
    content.add_column("Content")
    content.add_column("Count", justify="right")
    for name, value in {**snapshot["content"], **document_counts, **health_counts}.items():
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
