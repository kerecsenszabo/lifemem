"""Memory service rules: facts, superseding, recall, events, notes, export, purge."""

from __future__ import annotations

import json
import re

import pytest

from lifemem import config
from lifemem.memory import Memory
from lifemem.models import MAX_CORE_FACTS, LifememError

ID_RE = re.compile(r"^(f|ev|n)_\d{8}T\d{6}_[0-9a-f]{6}$")


# -- facts ---------------------------------------------------------------


def test_remember_creates_fact_with_id_timestamp_and_source(memory):
    result = memory.remember(
        "device.watch",
        "Garmin Forerunner 965",
        domain="fitness",
        core=True,
        source_note="told in chat",
    )
    assert result["ok"] is True
    assert result["status"] == "created"
    assert result["key"] == "device.watch"
    assert ID_RE.match(result["fact_id"])
    assert result["valid_from"].endswith("Z")

    profile = memory.get_profile()
    assert profile["count"] == 1
    fact = profile["facts"][0]
    assert fact == {
        "id": result["fact_id"],
        "key": "device.watch",
        "value": "Garmin Forerunner 965",
        "domain": "fitness",
        "core": True,
        "sensitivity": "normal",
        "valid_from": result["valid_from"],
        "source": "user",
        "source_note": "told in chat",
    }


def test_get_profile_hides_non_core_facts_unless_include_all(memory):
    memory.remember("preference.communication", "Direct, concise", domain="preference", core=True)
    memory.remember(
        "preference.job_search.contract_roles", "No contract roles", domain="preference"
    )
    assert [fact["key"] for fact in memory.get_profile()["facts"]] == ["preference.communication"]
    everything = memory.get_profile(include_all=True)
    assert everything["count"] == 2
    assert {fact["key"] for fact in everything["facts"]} == {
        "preference.communication",
        "preference.job_search.contract_roles",
    }
    filtered = memory.get_profile(include_all=True, domains=["goal"])
    assert filtered["count"] == 0


def test_remember_same_value_is_unchanged(memory):
    first = memory.remember("device.watch", "Garmin Forerunner 965", core=True)
    second = memory.remember("device.watch", "Garmin Forerunner 965", core=True)
    assert second["status"] == "unchanged"
    assert second["fact_id"] == first["fact_id"]
    assert memory.counts()["active_facts"] == 1
    assert memory.counts()["historical_facts"] == 0


def test_remember_supersedes_and_preserves_history(memory):
    first = memory.remember("device.watch", "Garmin Forerunner 265", domain="fitness", core=True)
    second = memory.remember("device.watch", "Garmin Forerunner 965", domain="fitness", core=True)

    assert second["status"] == "updated"
    assert second["old_value"] == "Garmin Forerunner 265"
    assert "Garmin Forerunner 965" in second["note"]
    assert second["fact_id"] != first["fact_id"]

    rows = memory.list_facts(include_history=True)
    old = next(row for row in rows if row["id"] == first["fact_id"])
    new = next(row for row in rows if row["id"] == second["fact_id"])
    assert old["status"] == "superseded"
    assert old["valid_to"] == second["valid_from"]
    assert new["status"] == "active"
    assert new["valid_to"] is None
    assert memory.get_profile()["facts"][0]["value"] == "Garmin Forerunner 965"
    assert memory.counts() == {
        "active_facts": 1,
        "core_facts": 1,
        "historical_facts": 1,
        "events": 0,
        "notes": 0,
    }
    supersedes = memory._conn.execute(
        "SELECT supersedes FROM facts WHERE id = ?", (second["fact_id"],)
    ).fetchone()[0]
    assert supersedes == first["fact_id"]


def test_recall_as_of_returns_the_value_true_at_that_time(memory):
    first = memory.remember("device.watch", "Garmin Forerunner 265", domain="fitness", core=True)
    middle = first["valid_from"]
    second = memory.remember("device.watch", "Garmin Forerunner 965", domain="fitness", core=True)

    historical = memory.recall("watch", types=["fact"], as_of=middle)["hits"]
    assert [(hit["text"], hit["status"]) for hit in historical] == [
        ("device.watch = Garmin Forerunner 265", "superseded")
    ]
    current = memory.recall("watch", types=["fact"], as_of=second["valid_from"])["hits"]
    assert [(hit["text"], hit["status"]) for hit in current] == [
        ("device.watch = Garmin Forerunner 965", "active")
    ]
    latest = memory.recall("watch", types=["fact"])["hits"]
    assert [hit["id"] for hit in latest] == [second["fact_id"]]
    # A date before the fact existed returns nothing.
    assert memory.recall("watch", types=["fact"], as_of="2020-01-01")["hits"] == []


def test_forget_retracts_without_deleting_history(memory):
    created = memory.remember("device.watch", "Garmin Forerunner 965", core=True)
    forgot = memory.forget("device.watch", reason="sold it")
    assert forgot["status"] == "retracted"
    assert forgot["old_value"] == "Garmin Forerunner 965"
    assert forgot["reason"] == "sold it"
    assert memory.get_profile()["count"] == 0
    assert memory.recall("watch", types=["fact"])["hits"] == []
    historic = memory.recall("watch", types=["fact"], as_of=created["valid_from"])["hits"]
    assert historic and historic[0]["status"] == "retracted"
    assert memory.counts()["historical_facts"] == 1

    with pytest.raises(LifememError) as excinfo:
        memory.forget("device.watch")
    assert excinfo.value.code == "not_found"


def test_remember_after_forget_creates_a_new_active_fact(memory):
    memory.remember("device.watch", "Garmin Forerunner 265")
    memory.forget("device.watch")
    recreated = memory.remember("device.watch", "Garmin Forerunner 965")
    assert recreated["status"] == "created"
    assert memory.get_profile(include_all=True)["facts"][0]["value"] == "Garmin Forerunner 965"


@pytest.mark.parametrize(
    "key",
    ["", "A", "Device.Watch", "device watch", "device..", "x" * 65, ".watch", "watch/1", "café"],
)
def test_invalid_keys_are_rejected(memory, key):
    with pytest.raises(LifememError) as excinfo:
        memory.remember(key, "value")
    assert excinfo.value.code == "invalid_key"


def test_value_validation(memory):
    with pytest.raises(LifememError) as excinfo:
        memory.remember("note.null", None)
    assert excinfo.value.code == "invalid_argument"

    with pytest.raises(LifememError) as excinfo:
        memory.remember("note.big", "x" * 2001)
    assert excinfo.value.code == "too_large"

    with pytest.raises(LifememError) as excinfo:
        memory.remember("note.bigcore", "x" * 201, core=True)
    assert excinfo.value.code == "too_large"

    with pytest.raises(LifememError) as excinfo:
        memory.remember("note.object", {"not", "serialisable"})
    assert excinfo.value.code == "invalid_argument"

    with pytest.raises(LifememError) as excinfo:
        memory.remember("note.domain", "x", domain="Not A Domain")
    assert excinfo.value.code == "invalid_argument"

    with pytest.raises(LifememError) as excinfo:
        memory.remember("note.sensitivity", "x", sensitivity="secret")
    assert excinfo.value.code == "invalid_argument"

    with pytest.raises(LifememError) as excinfo:
        memory.remember("note.core", "x", core="yes")
    assert excinfo.value.code == "invalid_argument"


def test_values_round_trip_as_json(memory):
    memory.remember("goal.races.count", 3, domain="goal")
    memory.remember(
        "goal.races.targets", {"half": "sub 2:00", "dates": ["2027-04-11"]}, domain="goal"
    )
    memory.remember("preference.remote_only", True, domain="preference")
    facts = {fact["key"]: fact["value"] for fact in memory.get_profile(include_all=True)["facts"]}
    assert facts == {
        "goal.races.count": 3,
        "goal.races.targets": {"half": "sub 2:00", "dates": ["2027-04-11"]},
        "preference.remote_only": True,
    }


def test_core_profile_limit(memory):
    for index in range(MAX_CORE_FACTS):
        memory.remember(f"fact.core_{index:02d}", f"value {index}", core=True)
    with pytest.raises(LifememError) as excinfo:
        memory.remember("fact.one_too_many", "value", core=True)
    assert excinfo.value.code == "core_limit"
    # Non-core facts are unaffected, and replacing an existing core fact still works.
    memory.remember("fact.extra", "not core")
    replaced = memory.remember("fact.core_00", "new value", core=True)
    assert replaced["status"] == "updated"
    assert memory.counts()["core_facts"] == MAX_CORE_FACTS


# -- recall --------------------------------------------------------------


def _seed_timeline(memory):
    memory.remember("device.watch", "Garmin Forerunner 965", domain="fitness", core=True)
    memory.remember(
        "preference.job_search.contract_roles", "No contract roles for now", domain="preference"
    )
    memory.log_event(
        "applied",
        "Applied to Northwind — Senior AI Engineer",
        occurred_at="2026-11-18",
        details={"company": "Northwind", "channel": "referral"},
        domain="career",
    )
    memory.log_event(
        "race",
        "Berlin tune-up 10k",
        occurred_at="2026-12-13",
        details={"time": "47:12"},
        domain="fitness",
    )
    memory.add_note(
        "Taper plan",
        "Race week: three easy runs of 30-40 minutes, no hard intervals after Tuesday.",
        domain="fitness",
        tags=["running", "plan"],
    )


def test_recall_searches_facts_events_and_notes(memory):
    _seed_timeline(memory)
    hits = memory.recall("Northwind")["hits"]
    assert hits and hits[0]["type"] == "event"
    assert "Applied to Northwind" in hits[0]["text"]
    assert hits[0]["source"] == "user"

    hits = memory.recall("taper")["hits"]
    assert hits and hits[0]["type"] == "note"
    assert hits[0]["title"] == "Taper plan"
    assert "Three easy runs" in hits[0]["text"] or "three easy runs" in hits[0]["text"]

    hits = memory.recall("Forerunner")["hits"]
    assert hits and hits[0]["type"] == "fact"
    assert hits[0]["text"] == "device.watch = Garmin Forerunner 965"

    for hit in memory.recall("Northwind taper watch")["hits"]:
        assert {"type", "id", "title", "text", "domain", "date", "source", "score"} <= hit.keys()


def test_recall_filters_by_type_domain_and_limit(memory):
    _seed_timeline(memory)
    assert {hit["type"] for hit in memory.recall("race", types=["event"])["hits"]} == {"event"}
    assert memory.recall("watch", types=["event", "note"])["hits"] == []
    career = memory.recall("Northwind", domains=["career"])["hits"]
    assert career and all(hit["domain"] == "career" for hit in career)
    assert memory.recall("Northwind", domains=["fitness"])["hits"] == []
    assert len(memory.recall("Northwind race watch", limit=1)["hits"]) == 1


def test_recall_validation(memory):
    for kwargs in (
        {"query": "  "},
        {"query": "x", "limit": 0},
        {"query": "x", "limit": 26},
        {"query": "x", "types": ["bogus"]},
        {"query": "x", "domains": ["Bad Domain"]},
        {"query": "x", "as_of": "yesterday"},
    ):
        with pytest.raises(LifememError) as excinfo:
            memory.recall(**kwargs)
        assert excinfo.value.code == "invalid_argument"


def test_recall_falls_back_to_substring_matching(memory):
    _seed_timeline(memory)
    hits = memory.recall("Forerun")["hits"]
    assert hits and hits[0]["title"] == "device.watch"
    hits = memory.recall("Forerunner-570")["hits"]
    assert hits and hits[0]["title"] == "device.watch"


def test_recall_ignores_fts_syntax_in_user_queries(memory):
    _seed_timeline(memory)
    for query in ['"quote"', "AND OR NOT", "*", "watch))", "NEAR(watch taper)"]:
        result = memory.recall(query)
        assert result["ok"] is True


# -- events and notes ----------------------------------------------------


def test_log_event_normalises_dates_and_stores_details(memory):
    result = memory.log_event(
        "applied",
        "Applied to Contoso — ML Platform Engineer",
        occurred_at="2026-12-03",
        details={"company": "Contoso"},
        domain="career",
    )
    assert result["occurred_at"] == "2026-12-03T00:00:00.000000Z"
    assert ID_RE.match(result["event_id"])
    listed = memory.list_events()
    assert listed[0]["details"] == {"company": "Contoso"}
    assert listed[0]["source"] == "user"

    default_date = memory.log_event("milestone", "Started a new plan")
    assert default_date["occurred_at"].endswith("T00:00:00.000000Z")


def test_log_event_validation(memory):
    for kwargs in (
        {"event_type": "Not a type", "title": "x"},
        {"event_type": "applied", "title": "   "},
        {"event_type": "applied", "title": "x", "occurred_at": "last week"},
    ):
        with pytest.raises(LifememError) as excinfo:
            memory.log_event(**kwargs)
        assert excinfo.value.code == "invalid_argument"


def test_add_note_create_update_and_search(memory):
    created = memory.add_note(
        "Career check-in", "Contract roles are a no for now.", domain="career", tags=["decision"]
    )
    assert ID_RE.match(created["note_id"])
    assert created["updated"] is False

    replaced = memory.add_note(
        "Career check-in v2",
        "Remote contract only, 3+ months.",
        domain="career",
        note_id=created["note_id"],
    )
    assert replaced == {"ok": True, "note_id": created["note_id"], "updated": True}
    notes = memory.list_notes(domain="career")
    assert len(notes) == 1
    assert notes[0]["body"] == "Remote contract only, 3+ months."
    assert memory.recall("remote contract")["hits"][0]["id"] == created["note_id"]

    with pytest.raises(LifememError) as excinfo:
        memory.add_note("x", "y", note_id="n_missing")
    assert excinfo.value.code == "not_found"


def test_add_note_validation(memory):
    with pytest.raises(LifememError) as excinfo:
        memory.add_note("", "body")
    assert excinfo.value.code == "invalid_argument"
    with pytest.raises(LifememError) as excinfo:
        memory.add_note("title", "x" * 50001)
    assert excinfo.value.code == "too_large"
    with pytest.raises(LifememError) as excinfo:
        memory.add_note("title", "body", tags="not-a-list")
    assert excinfo.value.code == "invalid_argument"


# -- files, export, purge, stats -----------------------------------------


def test_profile_markdown_is_generated_and_updated(memory, home):
    memory.remember("device.watch", "Garmin Forerunner 965", domain="fitness", core=True)
    text = config.profile_path(home).read_text(encoding="utf-8")
    assert "# Lifemem profile" in text
    assert "## fitness" in text
    assert "**device.watch** — Garmin Forerunner 965" in text
    memory.forget("device.watch")
    assert "Garmin Forerunner 965" not in config.profile_path(home).read_text(encoding="utf-8")


def test_export_import_round_trip_is_lossless_and_idempotent(tmp_path, memory, home):
    _seed_timeline(memory)
    first = memory.remember("device.watch", "Garmin Forerunner 975", domain="fitness", core=True)
    assert first["status"] == "updated"
    exported = memory.export_data()
    assert exported["format"] == "lifemem-export"
    assert exported["version"] == 3

    target_home = tmp_path / "restored"
    with Memory(target_home) as restored:
        result = restored.import_data(json.loads(json.dumps(exported)))
        assert result["imported"] == {
            "facts": 3,
            "events": 2,
            "notes": 1,
            "documents": 0,
            "document_versions": 0,
            "document_pages": 0,
            "health_activities": 0,
            "health_measurements": 0,
            "health_events": 0,
        }
        assert restored.get_profile()["facts"][0]["value"] == "Garmin Forerunner 975"
        assert restored.recall("Northwind")["hits"][0]["type"] == "event"
        assert restored.counts() == memory.counts()
        again = restored.import_data(exported)
        assert again["imported"] == {
            "facts": 0,
            "events": 0,
            "notes": 0,
            "documents": 0,
            "document_versions": 0,
            "document_pages": 0,
            "health_activities": 0,
            "health_measurements": 0,
            "health_events": 0,
        }
        with pytest.raises(LifememError) as excinfo:
            restored.import_data({"format": "something-else"})
        assert excinfo.value.code == "invalid_argument"


def test_purge_removes_one_key_or_everything(memory):
    _seed_timeline(memory)
    memory.remember("device.watch", "Garmin Forerunner 975", domain="fitness", core=True)
    one = memory.purge("device.watch")
    assert one["deleted"] == {"facts": 2}
    assert memory.counts()["active_facts"] == 1
    assert memory.recall("watch", types=["fact"], as_of="2030-01-01")["hits"] == []

    everything = memory.purge()
    assert everything["deleted"] == {
        "facts": 1,
        "events": 2,
        "notes": 1,
        "documents": 0,
        "document_versions": 0,
        "document_pages": 0,
        "health_activities": 0,
        "health_measurements": 0,
        "health_events": 0,
    }
    assert memory.counts() == {
        "active_facts": 0,
        "core_facts": 0,
        "historical_facts": 0,
        "events": 0,
        "notes": 0,
    }
    assert memory._conn.execute("SELECT COUNT(*) FROM search_fts").fetchone()[0] == 0


def test_stats_counters_are_local_and_increment(memory):
    memory.remember("device.watch", "Garmin Forerunner 965", core=True)
    memory.get_profile()
    memory.recall("watch")
    memory.log_event("race", "Berlin tune-up 10k")
    memory.add_note("Taper plan", "Three easy runs.")
    memory.forget("device.watch")
    snapshot = memory.stats_snapshot()
    assert snapshot["home"] == str(memory.home)
    assert snapshot["calls"] == {
        "add_note": 1,
        "forget": 1,
        "get_profile": 1,
        "log_event": 1,
        "recall": 1,
        "remember": 1,
    }
    assert snapshot["content"]["events"] == 1
    assert snapshot["content"]["notes"] == 1
