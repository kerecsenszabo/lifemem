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
        }

        assert tools["get_profile"].annotations.read_only_hint is True
        assert tools["recall"].annotations.read_only_hint is True
        assert tools["forget"].annotations.destructive_hint is True
        assert tools["remember"].annotations.idempotent_hint is True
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
