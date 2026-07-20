
from pathlib import Path

import pytest

from hermes_cli import kanban_db as kb
from hermes_cli import profiles as profiles_mod
from hermes_cli.kanban_swarm import (
    SwarmWorkerSpec,
    create_swarm,
    latest_blackboard,
    post_blackboard_update,
)


@pytest.fixture
def installed_profiles(monkeypatch):
    """Pretend a fixed set of profiles is installed on this machine.

    ``_team_profiles`` drops roster names that aren't installed, so roster
    tests need a deterministic install list. ``profile_exists`` is patched
    alongside it because the default-assignee resolution reads that instead.
    """

    def _install(*names):
        monkeypatch.setattr(
            profiles_mod, "profile_exists", lambda name: name in names
        )
        monkeypatch.setattr(
            profiles_mod,
            "list_profiles",
            lambda: [
                profiles_mod.ProfileInfo(
                    name=n,
                    path=Path("/nonexistent") / n,
                    is_default=False,
                    gateway_running=False,
                    description=f"{n} profile",
                )
                for n in names
            ],
        )

    return _install


def _swarm_on_team(conn, roster, *, default_assignee="fallback-lead"):
    return create_swarm(
        conn,
        goal="Ship the thing.",
        workers=[
            SwarmWorkerSpec(profile="alice", title="Part A", body="A"),
            SwarmWorkerSpec(profile="mallory", title="Part B", body="B"),
        ],
        verifier_assignee="alice",
        synthesizer_assignee="alice",
        roster=roster,
        default_assignee=default_assignee,
    )


def test_create_swarm_builds_parallel_workers_verifier_and_synthesizer(tmp_path):
    conn = kb.connect(tmp_path / "kanban.db")
    try:
        created = create_swarm(
            conn,
            goal="Map the target market and produce a decision memo.",
            workers=[
                SwarmWorkerSpec(profile="researcher-a", title="Market scan", body="Find competitors"),
                SwarmWorkerSpec(profile="researcher-b", title="Customer scan", body="Find customer pains"),
            ],
            verifier_assignee="reviewer",
            synthesizer_assignee="writer",
            tenant="intel",
            created_by="orchestrator",
        )

        root = kb.get_task(conn, created.root_id)
        workers = [kb.get_task(conn, tid) for tid in created.worker_ids]
        verifier = kb.get_task(conn, created.verifier_id)
        synthesizer = kb.get_task(conn, created.synthesizer_id)

        assert root.status == "done"
        assert root.assignee == "orchestrator"
        assert [task.status for task in workers] == ["ready", "ready"]
        assert [task.assignee for task in workers] == ["researcher-a", "researcher-b"]
        assert verifier.status == "todo"
        assert synthesizer.status == "todo"
        assert set(kb.parent_ids(conn, created.verifier_id)) == set(created.worker_ids)
        assert kb.parent_ids(conn, created.synthesizer_id) == [created.verifier_id]
        assert all(created.root_id in (task.body or "") for task in workers)
    finally:
        conn.close()


def test_swarm_blackboard_merges_structured_updates(tmp_path):
    conn = kb.connect(tmp_path / "kanban.db")
    try:
        created = create_swarm(
            conn,
            goal="Collect evidence.",
            workers=[SwarmWorkerSpec(profile="researcher", title="Evidence", body="Find proof")],
            verifier_assignee="reviewer",
            synthesizer_assignee="writer",
        )

        post_blackboard_update(
            conn,
            created.root_id,
            author="researcher",
            key="sources",
            value=["https://example.com/a"],
        )
        post_blackboard_update(
            conn,
            created.root_id,
            author="reviewer",
            key="risks",
            value={"missing_primary_source": True},
        )

        board = latest_blackboard(conn, created.root_id)
        assert board["sources"] == ["https://example.com/a"]
        assert board["risks"] == {"missing_primary_source": True}
        assert board["_authors"]["sources"] == "researcher"
    finally:
        conn.close()


def test_swarm_verifier_and_synthesis_are_dependency_gated(tmp_path):
    conn = kb.connect(tmp_path / "kanban.db")
    try:
        created = create_swarm(
            conn,
            goal="Research two branches then verify and synthesize.",
            workers=[
                SwarmWorkerSpec(profile="a", title="Branch A", body="A"),
                SwarmWorkerSpec(profile="b", title="Branch B", body="B"),
            ],
            verifier_assignee="reviewer",
            synthesizer_assignee="writer",
        )

        kb.complete_task(
            conn,
            created.worker_ids[0],
            summary="A done",
            metadata={"confidence": 0.8},
        )
        kb.recompute_ready(conn)
        assert kb.get_task(conn, created.verifier_id).status == "todo"
        assert kb.get_task(conn, created.synthesizer_id).status == "todo"

        kb.complete_task(conn, created.worker_ids[1], summary="B done")
        kb.recompute_ready(conn)
        assert kb.get_task(conn, created.verifier_id).status == "ready"
        assert kb.get_task(conn, created.synthesizer_id).status == "todo"

        kb.complete_task(
            conn,
            created.verifier_id,
            summary="Verified both branches",
            metadata={"gate": "pass"},
        )
        kb.recompute_ready(conn)
        assert kb.get_task(conn, created.synthesizer_id).status == "ready"
    finally:
        conn.close()


def test_swarm_without_roster_keeps_every_requested_profile(tmp_path, installed_profiles):
    installed_profiles("alice")
    conn = kb.connect(tmp_path / "kanban.db")
    try:
        created = _swarm_on_team(conn, [])
        workers = [kb.get_task(conn, tid) for tid in created.worker_ids]
        assert [task.assignee for task in workers] == ["alice", "mallory"]
        assert kb.get_task(conn, created.verifier_id).assignee == "alice"
    finally:
        conn.close()


def test_swarm_roster_covering_every_worker_changes_nothing(tmp_path, installed_profiles):
    installed_profiles("alice", "mallory")
    conn = kb.connect(tmp_path / "kanban.db")
    try:
        created = _swarm_on_team(conn, ["alice", "mallory"])
        workers = [kb.get_task(conn, tid) for tid in created.worker_ids]
        assert [task.assignee for task in workers] == ["alice", "mallory"]
        assert kb.get_task(conn, created.synthesizer_id).assignee == "alice"
    finally:
        conn.close()


def test_swarm_reroutes_off_roster_worker_to_default_assignee(tmp_path, installed_profiles):
    installed_profiles("alice", "mallory")
    conn = kb.connect(tmp_path / "kanban.db")
    try:
        created = _swarm_on_team(conn, ["alice"])
        workers = [kb.get_task(conn, tid) for tid in created.worker_ids]
        # Rerouted, not dropped: the verifier gates on every worker card.
        assert len(created.worker_ids) == 2
        assert [task.assignee for task in workers] == ["alice", "fallback-lead"]
        assert [task.title for task in workers] == ["Part A", "Part B"]
    finally:
        conn.close()


def test_swarm_all_stale_roster_falls_back_to_every_profile(tmp_path, installed_profiles):
    installed_profiles("alice", "mallory")
    conn = kb.connect(tmp_path / "kanban.db")
    try:
        created = _swarm_on_team(conn, ["renamed-away", "never-installed"])
        workers = [kb.get_task(conn, tid) for tid in created.worker_ids]
        assert [task.assignee for task in workers] == ["alice", "mallory"]
    finally:
        conn.close()


def test_swarm_reads_roster_from_the_active_board(tmp_path, installed_profiles):
    """The CLI passes no roster — the board's team must still scope routing."""
    installed_profiles("alice", "mallory")
    kb.write_board_metadata(
        kb.get_current_board(), roster=["alice"], default_assignee="alice",
    )
    conn = kb.connect(tmp_path / "kanban.db")
    try:
        created = create_swarm(
            conn,
            goal="Ship the thing.",
            workers=[
                SwarmWorkerSpec(profile="alice", title="Part A", body="A"),
                SwarmWorkerSpec(profile="mallory", title="Part B", body="B"),
            ],
            verifier_assignee="mallory",
            synthesizer_assignee="alice",
        )
        workers = [kb.get_task(conn, tid) for tid in created.worker_ids]
        assert [task.assignee for task in workers] == ["alice", "alice"]
        assert kb.get_task(conn, created.verifier_id).assignee == "alice"
    finally:
        conn.close()
