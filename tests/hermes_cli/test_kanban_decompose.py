"""Tests for the decomposer module + `hermes kanban decompose` CLI surface.

The auxiliary LLM client is mocked — no network calls. Tests exercise the
prompt plumbing, response parsing, DB writes (via the real DB helper),
and the assignee-fallback logic.
"""

from __future__ import annotations

import json as jsonlib
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from hermes_cli import kanban_db as kb
from hermes_cli import kanban_decompose as decomp


@pytest.fixture
def kanban_home(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    kb.init_db()
    return home


def _fake_aux_response(content: str):
    resp = MagicMock()
    resp.choices = [MagicMock()]
    resp.choices[0].message.content = content
    return resp


def _mock_client_returning(content: str):
    client = MagicMock()
    client.chat.completions.create = MagicMock(return_value=_fake_aux_response(content))
    return client


def _patch_aux_client(content: str, *, model: str = "test-model"):
    # decompose_task now routes through call_llm (see #35566) — mock it at
    # the source module so task config, extra_body, and retries stay out of
    # unit-test scope.
    return patch(
        "agent.auxiliary_client.call_llm",
        return_value=_fake_aux_response(content),
    )


def _patch_extra_body():
    # No-op shim retained for call-site compatibility: extra_body plumbing
    # now lives inside call_llm, which _patch_aux_client already mocks.
    return patch("agent.auxiliary_client.get_auxiliary_extra_body", return_value={})


def _patch_list_profiles(names: list[str]):
    """Pretend the named profiles exist. The decomposer uses
    profiles_mod.list_profiles() to build the roster + valid-set, and
    profiles_mod.profile_exists() to resolve orchestrator/default."""
    from types import SimpleNamespace
    fake_profiles = [
        SimpleNamespace(
            name=n, is_default=(i == 0), description=f"desc for {n}",
            description_auto=False, model="m", provider="p", skill_count=1,
        )
        for i, n in enumerate(names)
    ]
    return [
        patch("hermes_cli.profiles.list_profiles", return_value=fake_profiles),
        patch("hermes_cli.profiles.profile_exists", side_effect=lambda x: x in names),
        patch("hermes_cli.profiles.get_active_profile_name", return_value=names[0] if names else "default"),
    ]


def test_decompose_with_fanout_creates_children(kanban_home):
    with kb.connect() as conn:
        tid = kb.create_task(conn, title="ship a feature", triage=True)

    llm_payload = jsonlib.dumps({
        "fanout": True,
        "rationale": "test split",
        "tasks": [
            {"title": "research", "body": "look it up", "assignee": "researcher", "parents": []},
            {"title": "build", "body": "code it", "assignee": "engineer", "parents": [0]},
        ],
    })

    patches = _patch_list_profiles(["orchestrator", "researcher", "engineer"])
    for p in patches:
        p.start()
    try:
        with _patch_aux_client(llm_payload), _patch_extra_body():
            outcome = decomp.decompose_task(tid, author="me")
    finally:
        for p in patches:
            p.stop()

    assert outcome.ok, outcome.reason
    assert outcome.fanout is True
    assert outcome.child_ids and len(outcome.child_ids) == 2

    with kb.connect() as conn:
        root = kb.get_task(conn, tid)
        c0 = kb.get_task(conn, outcome.child_ids[0])
        c1 = kb.get_task(conn, outcome.child_ids[1])
    assert root.status == "todo"
    assert c0.status == "ready"
    assert c1.status == "todo"
    assert c0.assignee == "researcher"
    assert c1.assignee == "engineer"


def test_decompose_fanout_false_assigns_default_when_unassigned(kanban_home):
    with kb.connect() as conn:
        tid = kb.create_task(conn, title="just one thing", triage=True)

    llm_payload = jsonlib.dumps({
        "fanout": False,
        "rationale": "single unit",
        "title": "Tightened title",
        "body": "**Goal**\nDo the thing.",
    })

    patches = _patch_list_profiles(["orchestrator", "fallback"])
    for p in patches:
        p.start()
    try:
        with _patch_aux_client(llm_payload), _patch_extra_body(), patch(
            "hermes_cli.kanban_decompose._load_config",
            return_value={"kanban": {"default_assignee": "fallback"}},
        ):
            outcome = decomp.decompose_task(tid, author="me")
    finally:
        for p in patches:
            p.stop()

    assert outcome.ok, outcome.reason
    assert outcome.fanout is False
    assert outcome.new_title == "Tightened title"
    with kb.connect() as conn:
        task = kb.get_task(conn, tid)
    assert task is not None
    # specify path with no parents -> recompute_ready flips to 'ready'
    assert task.status == "ready"
    assert task.title == "Tightened title"
    assert task.assignee == "fallback"


def test_decompose_fanout_false_preserves_existing_assignee(kanban_home):
    with kb.connect() as conn:
        tid = kb.create_task(
            conn,
            title="already routed",
            assignee="engineer",
            triage=True,
        )

    llm_payload = jsonlib.dumps({
        "fanout": False,
        "rationale": "single unit",
        "title": "Tightened title",
        "body": "Keep existing lane.",
        "assignee": "fallback",
    })

    patches = _patch_list_profiles(["orchestrator", "engineer", "fallback"])
    for p in patches:
        p.start()
    try:
        with _patch_aux_client(llm_payload), _patch_extra_body(), patch(
            "hermes_cli.kanban_decompose._load_config",
            return_value={"kanban": {"default_assignee": "fallback"}},
        ):
            outcome = decomp.decompose_task(tid, author="me")
    finally:
        for p in patches:
            p.stop()

    assert outcome.ok, outcome.reason
    with kb.connect() as conn:
        task = kb.get_task(conn, tid)
    assert task is not None
    assert task.assignee == "engineer"
    assert task.title == "Tightened title"


def test_decompose_fanout_false_uses_valid_llm_assignee(kanban_home):
    with kb.connect() as conn:
        tid = kb.create_task(conn, title="route me", triage=True)

    llm_payload = jsonlib.dumps({
        "fanout": False,
        "rationale": "single unit",
        "title": "Tightened title",
        "body": "Route to specialist.",
        "assignee": "engineer",
    })

    patches = _patch_list_profiles(["orchestrator", "engineer", "fallback"])
    for p in patches:
        p.start()
    try:
        with _patch_aux_client(llm_payload), _patch_extra_body(), patch(
            "hermes_cli.kanban_decompose._load_config",
            return_value={"kanban": {"default_assignee": "fallback"}},
        ):
            outcome = decomp.decompose_task(tid, author="me")
    finally:
        for p in patches:
            p.stop()

    assert outcome.ok, outcome.reason
    with kb.connect() as conn:
        task = kb.get_task(conn, tid)
    assert task is not None
    assert task.assignee == "engineer"


def test_decompose_fanout_false_invalid_llm_assignee_uses_default(kanban_home):
    with kb.connect() as conn:
        tid = kb.create_task(conn, title="route me safely", triage=True)

    llm_payload = jsonlib.dumps({
        "fanout": False,
        "rationale": "single unit",
        "title": "Tightened title",
        "body": "Route to fallback.",
        "assignee": "made_up",
    })

    patches = _patch_list_profiles(["orchestrator", "fallback"])
    for p in patches:
        p.start()
    try:
        with _patch_aux_client(llm_payload), _patch_extra_body(), patch(
            "hermes_cli.kanban_decompose._load_config",
            return_value={"kanban": {"default_assignee": "fallback"}},
        ):
            outcome = decomp.decompose_task(tid, author="me")
    finally:
        for p in patches:
            p.stop()

    assert outcome.ok, outcome.reason
    with kb.connect() as conn:
        task = kb.get_task(conn, tid)
    assert task is not None
    assert task.assignee == "fallback"


def test_decompose_unknown_assignee_falls_back_to_default(kanban_home):
    with kb.connect() as conn:
        tid = kb.create_task(conn, title="x", triage=True)

    # Roster only has 'orchestrator' and 'fallback'; LLM picks 'made_up'.
    llm_payload = jsonlib.dumps({
        "fanout": True,
        "rationale": "test",
        "tasks": [
            {"title": "do X", "body": "", "assignee": "made_up", "parents": []},
        ],
    })

    patches = _patch_list_profiles(["orchestrator", "fallback"])
    for p in patches:
        p.start()
    try:
        with patch.dict(
            "os.environ", {}, clear=False,
        ), _patch_aux_client(llm_payload), _patch_extra_body(), \
            patch(
                "hermes_cli.kanban_decompose._load_config",
                return_value={
                    "kanban": {
                        "orchestrator_profile": "orchestrator",
                        "default_assignee": "fallback",
                    }
                },
            ):
            outcome = decomp.decompose_task(tid, author="me")
    finally:
        for p in patches:
            p.stop()

    assert outcome.ok, outcome.reason
    assert outcome.child_ids and len(outcome.child_ids) == 1
    with kb.connect() as conn:
        child = kb.get_task(conn, outcome.child_ids[0])
    # 'made_up' wasn't in roster, so assignee rewritten to 'fallback'
    assert child.assignee == "fallback"


def test_decompose_handles_malformed_llm_json(kanban_home):
    with kb.connect() as conn:
        tid = kb.create_task(conn, title="x", triage=True)

    patches = _patch_list_profiles(["orchestrator"])
    for p in patches:
        p.start()
    try:
        with _patch_aux_client("not json at all, sorry"), _patch_extra_body():
            outcome = decomp.decompose_task(tid, author="me")
    finally:
        for p in patches:
            p.stop()

    assert outcome.ok is False
    assert "malformed JSON" in outcome.reason


def test_decompose_returns_false_when_task_not_triage(kanban_home):
    with kb.connect() as conn:
        tid = kb.create_task(conn, title="x")  # ready, not triage

    patches = _patch_list_profiles(["orchestrator"])
    for p in patches:
        p.start()
    try:
        outcome = decomp.decompose_task(tid, author="me")
    finally:
        for p in patches:
            p.stop()
    assert outcome.ok is False
    assert "not in triage" in outcome.reason


def test_decompose_no_aux_client_configured(kanban_home):
    with kb.connect() as conn:
        tid = kb.create_task(conn, title="x", triage=True)

    patches = _patch_list_profiles(["orchestrator"])
    for p in patches:
        p.start()
    try:
        # call_llm raises RuntimeError when no provider is configured; the
        # decomposer must convert that into a failed outcome, not a crash.
        with patch(
            "agent.auxiliary_client.call_llm",
            side_effect=RuntimeError("No LLM provider configured"),
        ):
            outcome = decomp.decompose_task(tid, author="me")
    finally:
        for p in patches:
            p.stop()

    assert outcome.ok is False
    # call_llm's no-provider RuntimeError surfaces via the LLM-error branch.
    assert "LLM error" in outcome.reason


# ── Teams: a board's roster scopes who the decomposer may route to ─────────


def test_roster_defaults_to_every_profile_when_board_has_no_team(kanban_home):
    """Boards created before teams existed have no roster and must keep
    seeing the full profile list."""
    patches = _patch_list_profiles(["alice", "bob", "carol"])
    for p in patches:
        p.start()
    try:
        roster, valid = decomp._build_roster(None)
    finally:
        for p in patches:
            p.stop()

    assert valid == {"alice", "bob", "carol"}
    assert [entry["name"] for entry in roster] == ["alice", "bob", "carol"]


def test_roster_is_scoped_to_the_board_team(kanban_home):
    patches = _patch_list_profiles(["alice", "bob", "carol"])
    for p in patches:
        p.start()
    try:
        roster, valid = decomp._build_roster(["alice", "carol"])
    finally:
        for p in patches:
            p.stop()

    assert valid == {"alice", "carol"}
    assert [entry["name"] for entry in roster] == ["alice", "carol"]


def test_roster_drops_team_members_that_are_not_installed(kanban_home):
    """A renamed or uninstalled profile must not be offered as an assignee —
    the dispatcher could never run it."""
    patches = _patch_list_profiles(["alice", "bob"])
    for p in patches:
        p.start()
    try:
        roster, valid = decomp._build_roster(["alice", "ghost"])
    finally:
        for p in patches:
            p.stop()

    assert valid == {"alice"}
    assert [entry["name"] for entry in roster] == ["alice"]


def test_roster_falls_back_to_everyone_when_no_member_is_installed(kanban_home):
    """An entirely stale roster would strand every child task, so fall back
    to the full list and let default_assignee catch the work."""
    patches = _patch_list_profiles(["alice", "bob"])
    for p in patches:
        p.start()
    try:
        roster, valid = decomp._build_roster(["ghost", "phantom"])
    finally:
        for p in patches:
            p.stop()

    assert valid == {"alice", "bob"}


def test_board_lead_overrides_the_global_config(kanban_home):
    cfg = {"kanban": {"orchestrator_profile": "alice", "default_assignee": "alice"}}
    patches = _patch_list_profiles(["alice", "bob"])
    for p in patches:
        p.start()
    try:
        board = {"orchestrator_profile": "bob", "default_assignee": "bob"}
        assert decomp._resolve_orchestrator_profile(cfg, board) == "bob"
        assert decomp._resolve_default_assignee(cfg, board) == "bob"
        # No board override → the global still wins.
        assert decomp._resolve_orchestrator_profile(cfg, {}) == "alice"
    finally:
        for p in patches:
            p.stop()


def test_board_lead_that_no_longer_exists_falls_back(kanban_home):
    """A stale board.json must not strand the root task on a deleted profile."""
    cfg = {"kanban": {"orchestrator_profile": "bob"}}
    patches = _patch_list_profiles(["alice", "bob"])
    for p in patches:
        p.start()
    try:
        assert decomp._resolve_orchestrator_profile(cfg, {"orchestrator_profile": "ghost"}) == "bob"
        # Neither exists → active default profile.
        assert decomp._resolve_orchestrator_profile({}, {"orchestrator_profile": "ghost"}) == "alice"
    finally:
        for p in patches:
            p.stop()


def test_board_metadata_normalizes_a_roster(kanban_home):
    """board.json is user-editable and arrives over REST — blanks, dupes and
    non-strings must not reach the decomposer."""
    kb.create_board("squad")
    meta = kb.write_board_metadata("squad", roster=["  alice ", "bob", "alice", "", "  "])

    assert meta["roster"] == ["alice", "bob"]
    assert kb.read_board_metadata("squad")["roster"] == ["alice", "bob"]

    # PATCH semantics: unspecified fields are preserved, [] clears the team.
    kb.write_board_metadata("squad", name="Squad")
    assert kb.read_board_metadata("squad")["roster"] == ["alice", "bob"]
    kb.write_board_metadata("squad", roster=[])
    assert kb.read_board_metadata("squad")["roster"] == []


def test_board_metadata_normalizes_a_hand_edited_roster(kanban_home):
    """board.json is hand-editable, so a syntactically valid file can still
    hold the wrong TYPE. An unnormalized roster either crashes the decomposer
    (non-iterable) or gets iterated character-wise (string), silently widening
    the team to every profile."""
    import json as _json

    kb.create_board("squad")
    path = kb.board_metadata_path("squad")

    for bad in ("alice", 5, True, None, {"a": 1}):
        path.write_text(_json.dumps({"roster": bad}), encoding="utf-8")
        assert kb.read_board_metadata("squad")["roster"] == [], bad
        # Must not raise out of the decomposer either.
        patches = _patch_list_profiles(["alice", "bob"])
        for p in patches:
            p.start()
        try:
            _, valid = decomp._build_roster(kb.read_board_metadata("squad")["roster"])
        finally:
            for p in patches:
                p.stop()
        assert valid == {"alice", "bob"}

    # Junk entries inside a real list are dropped, good ones survive.
    path.write_text(_json.dumps({"roster": ["alice", "", {"x": 1}, "alice", 7]}), encoding="utf-8")
    assert kb.read_board_metadata("squad")["roster"] == ["alice", "7"]

    # Non-string scalars in the other new fields degrade instead of leaking.
    path.write_text(_json.dumps({"orchestrator_profile": 5, "archived": "yes"}), encoding="utf-8")
    meta = kb.read_board_metadata("squad")
    assert meta["orchestrator_profile"] == "5"
    assert meta["archived"] is True
