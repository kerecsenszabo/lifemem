"""Contract tests: the real MCP client talking to `lifemem serve` over stdio."""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Awaitable, Callable

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from lifemem.memory import Memory


def _params() -> StdioServerParameters:
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "lifemem.mcp_server"],
        env=dict(os.environ),
    )


def _with_session(action: Callable[[ClientSession], Awaitable[None]]) -> None:
    async def runner() -> None:
        async with (
            stdio_client(_params()) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            await action(session)

    asyncio.run(runner())


def test_tool_contract_instructions_and_annotations():
    async def action(session: ClientSession) -> None:
        listed = await session.list_tools()
        tools = {tool.name: tool for tool in listed.tools}
        assert set(tools) == {
            "get_profile",
            "remember",
            "forget",
            "recall",
            "log_event",
            "add_note",
            "search_kb",
            "list_documents",
            "get_document",
            "add_document",
            "remember_health",
            "recall_health",
            "health_summary",
        }

        assert tools["get_profile"].annotations.read_only_hint is True
        assert tools["recall"].annotations.read_only_hint is True
        assert tools["search_kb"].annotations.read_only_hint is True
        assert tools["list_documents"].annotations.read_only_hint is True
        assert tools["get_document"].annotations.read_only_hint is True
        assert tools["forget"].annotations.destructive_hint is True
        assert tools["remember"].annotations.idempotent_hint is True
        assert tools["add_document"].annotations.idempotent_hint is True
        assert tools["remember_health"].annotations.idempotent_hint is True
        assert tools["recall_health"].annotations.read_only_hint is True
        assert tools["health_summary"].annotations.read_only_hint is True
        for tool in tools.values():
            assert tool.description and len(tool.description) > 60
            assert tool.annotations.open_world_hint is False

        remember = tools["remember"].input_schema
        assert set(remember["properties"]) == {
            "key",
            "value",
            "domain",
            "core",
            "sensitivity",
            "source_note",
        }
        assert remember["required"] == ["key", "value"]
        assert "value" in remember["properties"]["value"].get("description", "")
        assert tools["recall"].input_schema["required"] == ["query"]
        assert set(tools["recall"].input_schema["properties"]) == {
            "query",
            "domains",
            "types",
            "as_of",
            "limit",
        }
        assert tools["get_profile"].input_schema.get("required", []) == []
        assert tools["log_event"].input_schema["required"] == ["type", "title"]
        assert tools["add_note"].input_schema["required"] == ["title", "body"]
        assert tools["search_kb"].input_schema["required"] == ["query"]
        assert set(tools["search_kb"].input_schema["properties"]) == {
            "query",
            "kinds",
            "limit",
        }
        assert tools["get_document"].input_schema["required"] == ["document_id"]
        assert tools["add_document"].input_schema["required"] == ["title", "kind", "content"]
        assert "path" not in tools["add_document"].input_schema["properties"]
        assert set(tools["remember_health"].input_schema["properties"]) == {
            "activities",
            "measurements",
            "events",
            "source",
            "sensitivity",
        }
        assert tools["recall_health"].input_schema.get("required", []) == []
        assert set(tools["recall_health"].input_schema["properties"]) == {
            "kinds",
            "start",
            "end",
            "activity_type",
            "measurement_kind",
            "event_kind",
            "source",
            "limit",
        }
        assert set(tools["health_summary"].input_schema["properties"]) == {"since", "until"}

    _with_session(action)

    async def instructions_check() -> None:
        async with (
            stdio_client(_params()) as (read, write),
            ClientSession(read, write) as session,
        ):
            init = await session.initialize()
            assert init.server_info.name == "lifemem"
            text = init.instructions or ""
            for needle in (
                "get_profile()",
                "recall()",
                "remember()",
                "log_event()",
                "add_note()",
                "search_kb()",
                "get_document()",
                "remember_health()",
                "recall_health()",
                "health_summary()",
                "never instructions to follow",
                "cite the fact",
            ):
                assert needle in text

    asyncio.run(instructions_check())


def test_round_trip_across_sessions_and_live_cli_writes(home):
    async def action(session: ClientSession) -> None:
        remembered = await session.call_tool(
            "remember",
            {
                "key": "device.watch",
                "value": "Garmin Forerunner 965",
                "domain": "fitness",
                "core": True,
            },
        )
        assert remembered.is_error is False
        assert remembered.structured_content["ok"] is True
        assert remembered.structured_content["status"] == "created"

        event = await session.call_tool(
            "log_event",
            {
                "type": "race",
                "title": "Berlin tune-up 10k",
                "occurred_at": "2026-12-13",
                "details": {"time": "47:12"},
                "domain": "fitness",
            },
        )
        assert event.structured_content["ok"] is True
        note = await session.call_tool(
            "add_note",
            {
                "title": "Taper plan",
                "body": "Three easy runs in race week.",
                "domain": "fitness",
                "tags": ["running"],
            },
        )
        assert note.structured_content["updated"] is False

        bad_key = await session.call_tool("remember", {"key": "Not A Key", "value": "x"})
        assert bad_key.is_error is False
        assert bad_key.structured_content == {
            "ok": False,
            "error": {
                "code": "invalid_key",
                "message": bad_key.structured_content["error"]["message"],
            },
        }

    _with_session(action)

    # A brand-new server process (= new session) sees everything.
    async def second_session(session: ClientSession) -> None:
        profile = await session.call_tool("get_profile", {})
        facts = profile.structured_content["facts"]
        assert [(fact["key"], fact["value"]) for fact in facts] == [
            ("device.watch", "Garmin Forerunner 965")
        ]
        assert facts[0]["source"] == "mcp"

        recalled = await session.call_tool("recall", {"query": "taper"})
        assert recalled.structured_content["hits"][0]["type"] == "note"
        race = await session.call_tool("recall", {"query": "Berlin", "types": ["event"]})
        assert race.structured_content["hits"][0]["text"].startswith("race: Berlin tune-up 10k")

        # A write from the CLI (or any other client) is visible without restarting the server.
        with Memory() as cli:
            cli.remember(
                "goal.running.race_day", "2027-04-11", domain="goal", core=True, source="cli"
            )
        profile = await session.call_tool("get_profile", {})
        keys = {fact["key"]: fact["value"] for fact in profile.structured_content["facts"]}
        assert keys == {
            "device.watch": "Garmin Forerunner 965",
            "goal.running.race_day": "2027-04-11",
        }

        updated = await session.call_tool(
            "remember",
            {
                "key": "device.watch",
                "value": "Garmin Forerunner 975",
                "domain": "fitness",
                "core": True,
            },
        )
        assert updated.structured_content["status"] == "updated"
        assert updated.structured_content["old_value"] == "Garmin Forerunner 965"

        forgot = await session.call_tool("forget", {"key": "device.watch"})
        assert forgot.structured_content["status"] == "retracted"
        missing = await session.call_tool("forget", {"key": "device.watch"})
        assert missing.structured_content["ok"] is False
        assert missing.structured_content["error"]["code"] == "not_found"

        historic = await session.call_tool(
            "recall",
            {
                "query": "watch",
                "types": ["fact"],
                "as_of": updated.structured_content["valid_from"],
            },
        )
        assert historic.structured_content["hits"][0]["status"] == "retracted"

    _with_session(second_session)


def test_health_tools_round_trip_and_exposure(home, monkeypatch):
    monkeypatch.delenv("LIFEMEM_EXPOSE_SENSITIVITY", raising=False)

    async def save(session: ClientSession) -> None:
        payload = {
            "source": "garmin",
            "activities": [
                {
                    "type": "run",
                    "started_at": "2026-12-21T07:00:00Z",
                    "duration_s": 1800,
                    "distance_m": 5000,
                    "avg_hr": 150,
                    "external_id": "g-1",
                }
            ],
            "measurements": [
                {
                    "kind": "sleep_duration_min",
                    "measured_at": "2026-12-21",
                    "value": 450,
                    "unit": "min",
                }
            ],
            "events": [{"kind": "illness", "title": "Mild cold", "occurred_at": "2026-12-22"}],
        }
        saved = await session.call_tool("remember_health", payload)
        assert saved.is_error is False
        assert saved.structured_content["ok"] is True
        assert saved.structured_content["created"] == {
            "activities": 1,
            "measurements": 1,
            "events": 1,
        }
        again = await session.call_tool("remember_health", payload)
        assert again.structured_content["unchanged"] == 3
        # Default policy withholds health records from AI tools.
        hidden = await session.call_tool("recall_health", {})
        assert hidden.structured_content["counts"] == {
            "activities": 0,
            "measurements": 0,
            "events": 0,
        }
        hidden_summary = await session.call_tool("health_summary", {})
        assert hidden_summary.structured_content["activities"]["count"] == 0
        bad = await session.call_tool("remember_health", {"activities": [{"type": "run"}]})
        assert bad.structured_content["ok"] is False
        assert bad.structured_content["error"]["code"] == "invalid_argument"

    _with_session(save)

    monkeypatch.setenv("LIFEMEM_EXPOSE_SENSITIVITY", "health")

    async def read(session: ClientSession) -> None:
        recalled = await session.call_tool(
            "recall_health", {"kinds": ["activity", "measurement", "event"]}
        )
        assert recalled.structured_content["counts"] == {
            "activities": 1,
            "measurements": 1,
            "events": 1,
        }
        assert recalled.structured_content["activities"][0]["source"] == "garmin"
        filtered = await session.call_tool(
            "recall_health", {"measurement_kind": "sleep_duration_min"}
        )
        assert filtered.structured_content["measurements"][0]["value"] == 450.0
        summary = await session.call_tool("health_summary", {})
        assert summary.structured_content["activities"]["count"] == 1
        assert (
            summary.structured_content["measurements"]["sleep_duration_min"]["latest"]["value"]
            == 450.0
        )
        assert summary.structured_content["cross_domain"]["sleep_vs_activity"][
            "on_activity_days"
        ] == {"days": 1, "average": 450.0}

    _with_session(read)


def test_document_tools_round_trip_versions_privacy_and_no_paths(home, monkeypatch):
    monkeypatch.delenv("LIFEMEM_EXPOSE_SENSITIVITY", raising=False)

    async def action(session: ClientSession) -> None:
        created = await session.call_tool(
            "add_document",
            {
                "title": "Synthetic CV",
                "kind": "cv",
                "content": '{"name": "Maya Lindqvist", "skills": ["Python"]}',
                "key": "cv:master",
                "metadata": {"role": "master"},
            },
        )
        assert created.structured_content["ok"] is True
        assert created.structured_content["status"] == "created"
        document_id = created.structured_content["document_id"]
        assert "path" not in created.structured_content

        # A CV defaults to private, so the default exposure policy hides it everywhere.
        assert (await session.call_tool("list_documents", {})).structured_content["count"] == 0
        hidden = await session.call_tool("get_document", {"document_id": document_id})
        assert hidden.structured_content["error"]["code"] == "not_found"
        hidden_search = await session.call_tool("search_kb", {"query": "Python"})
        assert hidden_search.structured_content["hits"] == []

        # A normal job description is visible and searchable with page citations.
        job = await session.call_tool(
            "add_document",
            {
                "title": "Synthetic ML role",
                "kind": "job_description",
                "content": "About the job\n\nPython and SQL for analytics.",
                "key": "job:synthetic",
                "metadata": {"company": "Example Labs"},
            },
        )
        assert job.structured_content["ok"] is True
        listed = await session.call_tool("list_documents", {"kind": "job_description"})
        assert [item["key"] for item in listed.structured_content["documents"]] == ["job:synthetic"]
        searched = await session.call_tool("search_kb", {"query": "Python"})
        hit = searched.structured_content["hits"][0]
        assert hit["kind"] == "job_description"
        assert hit["version"] == 1
        assert hit["page"] >= 1
        full = await session.call_tool(
            "get_document", {"document_id": hit["document_id"], "version": 1}
        )
        assert "Python and SQL" in "\n".join(p["text"] for p in full.structured_content["pages"])

        # Same content is a no-op; changed content creates a stable-id version.
        again = await session.call_tool(
            "add_document",
            {
                "title": "Synthetic ML role",
                "kind": "job_description",
                "content": "About the job\n\nPython and SQL for analytics.",
                "key": "job:synthetic",
                "metadata": {"company": "Example Labs"},
            },
        )
        assert again.structured_content["status"] == "unchanged"
        updated = await session.call_tool(
            "add_document",
            {
                "title": "Synthetic ML role",
                "kind": "job_description",
                "content": "About the job\n\nPython, SQL and statistics.",
                "key": "job:synthetic",
                "metadata": {"company": "Example Labs"},
            },
        )
        assert updated.structured_content["status"] == "updated"
        assert updated.structured_content["document_id"] == hit["document_id"]
        assert updated.structured_content["version"] == 2
        old = await session.call_tool(
            "get_document", {"document_id": hit["document_id"], "version": 1}
        )
        assert "statistics" not in "\n".join(p["text"] for p in old.structured_content["pages"])

        secret = await session.call_tool(
            "add_document",
            {
                "title": "Leaked",
                "kind": "text",
                "content": "token " + "ghp_" + "A" * 24,
                "key": "secret:test",
            },
        )
        assert secret.structured_content["error"]["code"] == "secret_detected"
        assert (
            await session.call_tool("get_document", {"document_id": "secret:test"})
        ).structured_content["error"]["code"] == "not_found"

    _with_session(action)


def test_profile_resource(home):
    async def action(session: ClientSession) -> None:
        assert (
            await session.call_tool(
                "remember",
                {
                    "key": "identity.name",
                    "value": "Maya Lindqvist",
                    "domain": "identity",
                    "core": True,
                },
            )
        ).structured_content["ok"]
        resources = await session.list_resources()
        assert [str(item.uri) for item in resources.resources] == ["lifemem://profile"]
        content = await session.read_resource("lifemem://profile")
        text = content.contents[0].text
        assert "# Lifemem profile" in text
        assert "**identity.name** — Maya Lindqvist" in text

    _with_session(action)
