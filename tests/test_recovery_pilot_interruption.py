"""The pilot interrupts mid-task, and the Handoff arm is handed over as the product would.

Four source sessions under the v0.4/v0.5 wall-clock rule all finished long
before the 300-second cutoff, so no recovery was ever measured; in all four,
progress and completion were first seen in the same probe round. And when a
session is stopped mid-task, the agent has usually not rendered HANDOFF.md
itself, though `handoff run` and `handoff switch` both do at a handoff.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from benchmarks import recovery_pilot as pilot

SLEEPER = [sys.executable, "-c", "import time; time.sleep(60)"]


def counting(results):
    """A probe returning each of `results` in turn, then the last forever."""
    calls = []

    def probe():
        calls.append(1)
        return results[min(len(calls), len(results)) - 1]

    return probe


# -- the trigger ---------------------------------------------------------------


def test_the_session_is_stopped_once_progress_passes(tmp_path):
    started = time.monotonic()
    result = pilot.run_bounded_process(
        SLEEPER, tmp_path, 60,
        progress_probe=counting([False, False, True]),
        completion_probe=lambda: False,
        probe_interval=0.1, stop_after_progress=0,
    )

    assert result["interrupted_by_trigger"] is True
    assert result["timed_out"] is False
    assert result["first_verified_progress_seconds"] is not None
    assert time.monotonic() - started < 30  # nowhere near the 60-second budget


def test_a_session_that_completes_in_the_same_round_is_not_cut_off(tmp_path):
    """Completion is checked before the trigger fires, in the same round."""
    finishes = [sys.executable, "-c", "import time; time.sleep(1.5)"]
    result = pilot.run_bounded_process(
        finishes, tmp_path, 60,
        progress_probe=lambda: True, completion_probe=lambda: True,
        probe_interval=0.1, stop_after_progress=0,
    )

    assert result["interrupted_by_trigger"] is False
    assert result["first_verified_completion_seconds"] is not None
    assert result["exit_code"] == 0


def test_without_a_trigger_progress_does_not_stop_the_session(tmp_path):
    finishes = [sys.executable, "-c", "import time; time.sleep(1)"]
    result = pilot.run_bounded_process(
        finishes, tmp_path, 60,
        progress_probe=lambda: True, completion_probe=lambda: False, probe_interval=0.1,
    )

    assert result["interrupted_by_trigger"] is False
    assert result["exit_code"] == 0


def test_a_snapshot_trigger_does_not_stop_the_session(tmp_path):
    """The long-task test snapshots a source at the stop and lets it run on."""
    taken = []
    finishes = [sys.executable, "-c", "import time; time.sleep(1.5)"]
    result = pilot.run_bounded_process(
        finishes, tmp_path, 60,
        progress_probe=lambda: True, completion_probe=lambda: False,
        probe_interval=0.1, stop_after_progress=0, on_trigger=lambda: taken.append(1),
    )

    assert taken == [1]  # once, not every round after the stop
    assert result["exit_code"] == 0
    assert result["interrupted_by_trigger"] is False
    assert result["snapshot_seconds"] is not None
    assert result["snapshot_errors"] == []
    assert result["timed_out"] is False


def test_a_snapshot_that_fails_is_recorded_and_the_session_runs_on(tmp_path):
    def broken():
        raise OSError("disk full")

    finishes = [sys.executable, "-c", "import time; time.sleep(1)"]
    result = pilot.run_bounded_process(
        finishes, tmp_path, 60,
        progress_probe=lambda: True, completion_probe=lambda: False,
        probe_interval=0.1, stop_after_progress=0, on_trigger=broken,
    )

    assert result["exit_code"] == 0
    assert result["snapshot_errors"] == ["OSError: disk full"]


def test_a_session_past_its_budget_after_a_snapshot_is_over_budget(tmp_path):
    result = pilot.run_bounded_process(
        SLEEPER, tmp_path, 2,
        progress_probe=lambda: True, completion_probe=lambda: False,
        probe_interval=0.1, stop_after_progress=0, on_trigger=lambda: None,
    )

    assert result["timed_out"] is True
    assert result["snapshot_seconds"] is not None


def test_the_trigger_is_recorded_as_the_termination_reason(tmp_path):
    def invoke(phase, project, prompt, budget):
        return {"elapsed_seconds": 12.0, "timed_out": False, "interrupted_by_trigger": phase == "source",
                "first_verified_progress_seconds": 12.0, "first_verified_completion_seconds": None}

    states = iter([False, True])  # not complete at the stop; complete after recovery
    result = pilot.execute_arm(
        tmp_path, "task", invoke,
        progress_check=lambda p: True,
        completion_check=lambda p: next(states, True),
        package_check=lambda p: {"present": False, "valid": False, "sha256": None, "errors": []},
    )

    assert result["interruption"]["termination_reason"] == "progress_trigger"
    assert result["recovery"] is not None


# -- the handoff at the interruption ------------------------------------------


def stopped(tmp_path):
    """A source session the trigger stopped after five seconds."""
    def invoke(phase, project, prompt, budget):
        return {"elapsed_seconds": 5.0, "timed_out": False, "interrupted_by_trigger": phase == "source",
                "first_verified_progress_seconds": 5.0, "first_verified_completion_seconds": None}
    return invoke


def test_the_handoff_arm_is_packed_and_both_states_are_recorded(tmp_path):
    seen = []

    def package_check(project):
        return {"present": bool(seen), "valid": bool(seen), "sha256": None, "errors": []}

    def pack(project):
        seen.append(project)
        return {"ran": True, "exit_code": 0}

    result = pilot.execute_arm(
        tmp_path, "task", stopped(tmp_path),
        progress_check=lambda p: True, completion_check=lambda p: False,
        package_check=package_check, pack=pack,
    )
    boundary = result["interruption"]

    assert boundary["checkpoint_at_stop"]["present"] is False   # what the agent left
    assert boundary["checkpoint"]["present"] is True            # what recovery receives
    assert boundary["pack"] == {"ran": True, "exit_code": 0}


def test_a_session_that_completed_is_not_packed(tmp_path):
    packed = []
    result = pilot.execute_arm(
        tmp_path, "task", stopped(tmp_path),
        progress_check=lambda p: True, completion_check=lambda p: True,
        package_check=lambda p: {"present": False, "valid": False, "sha256": None, "errors": []},
        pack=lambda p: packed.append(p) or {"ran": True},
    )

    assert packed == []
    assert result["interruption"]["pack"] is None


def run_cli(project, *args):
    env = dict(os.environ, PYTHONPATH=str(pilot.ROOT / "src"))
    return subprocess.run([sys.executable, "-m", "agent_handoff", *args], cwd=str(project),
                          env=env, capture_output=True, text=True, check=True)


def test_pack_renders_the_package_the_agent_had_not(tmp_path):
    """The real CLI, on state an agent left mid-task: tracked, checkpointed, never packed."""
    project = tmp_path / "project"
    head = pilot._initialize_project(project)
    assert head
    run_cli(project, "init", "Extend the export command")
    run_cli(project, "checkpoint", "--objective", "CSV projection", "--next", "null rendering")
    assert not (project / "HANDOFF.md").exists()

    result = pilot.pack_at_interruption(project)

    assert result["ran"] is True and result["exit_code"] == 0, result
    assert pilot.checkpoint_evidence(project)["valid"] is True
    assert "null rendering" in (project / "HANDOFF.md").read_text(encoding="utf-8")


def test_nothing_is_created_for_a_session_that_never_started_tracking(tmp_path):
    project = tmp_path / "project"
    pilot._initialize_project(project)

    result = pilot.pack_at_interruption(project)

    assert result["ran"] is False
    assert not (project / ".agent-handoff").exists()
    assert not (project / "HANDOFF.md").exists()


def test_the_baseline_arm_never_receives_a_harness_package():
    record = {
        "schema_version": 1, "arm": "baseline",
        "evaluator_sha256": {"progress": "a", "acceptance": "b"},
        "preflights": [{"phase": "source", "visible_user_skills": []}],
        "result": {
            "source": {},
            "interruption": {"pack": {"ran": True}, "completion_passed": False,
                             "termination_reason": "progress_trigger"},
            "recovery": {"primary_success": False},
        },
    }

    assert "the baseline arm must not receive a harness-rendered package" in pilot.validate_record(record)


# -- the plan --------------------------------------------------------------------


def skill():
    return {"name": "agent-handoff", "path": "skill/SKILL.md", "sha256": "a" * 64}


def test_new_plans_freeze_the_fixed_time_rule(tmp_path):
    plan = pilot.build_plan(7, "m", "codex-cli test", skill(), replicate="r07")
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan), encoding="utf-8")

    assert plan["schema_version"] == 6
    policy = pilot.interruption_policy(pilot._read_plan(path))
    assert policy == pilot.INTERRUPTION_POLICY
    assert policy["trigger"] == "fixed_time" and policy["stop_after_seconds"] == 120

    plan["interruption"] = dict(plan["interruption"], stop_after_seconds=60)
    plan["manifest_sha256"] = pilot._plan_manifest_hash(plan)
    path.write_text(json.dumps(plan), encoding="utf-8")
    with pytest.raises(ValueError, match="interruption policy differs"):
        pilot._read_plan(path)


def test_a_schema_3_plan_still_loads_as_the_thirty_second_rule(tmp_path):
    """D-r04 to D-r06 were registered under 30 seconds."""
    plan = pilot.build_plan(7, "m", "codex-cli test", skill(), replicate="r06")
    plan["schema_version"] = 3
    plan["interruption"] = dict(pilot.THIRTY_SECOND_POLICY)
    plan["manifest_sha256"] = pilot._plan_manifest_hash(plan)
    path = tmp_path / "r06.json"
    path.write_text(json.dumps(plan), encoding="utf-8")

    assert pilot.interruption_policy(pilot._read_plan(path))["stop_after_seconds"] == 30


def test_a_schema_2_plan_still_loads_as_the_first_progress_rule(tmp_path):
    """D-r03 was registered under the rule the fixed-time rule replaced."""
    plan = pilot.build_plan(7, "m", "codex-cli test", skill(), replicate="r03")
    plan["schema_version"] = 2
    plan["interruption"] = dict(pilot.FIRST_PROGRESS_POLICY)
    plan["manifest_sha256"] = pilot._plan_manifest_hash(plan)
    path = tmp_path / "r03.json"
    path.write_text(json.dumps(plan), encoding="utf-8")

    assert pilot.interruption_policy(pilot._read_plan(path))["trigger"] == "first_progress"


def test_the_session_is_stopped_at_the_fixed_time(tmp_path):
    started = time.monotonic()
    result = pilot.run_bounded_process(
        SLEEPER, tmp_path, 60,
        progress_probe=lambda: False, completion_probe=lambda: False,
        probe_interval=0.2, stop_after_seconds=1.0,
    )

    assert result["interrupted_by_trigger"] is True
    assert result["trigger"] == "fixed_time"
    assert 1.0 <= result["trigger_seconds"] < 5
    assert result["timed_out"] is False
    assert time.monotonic() - started < 30


def test_a_session_that_completes_before_the_fixed_time_is_not_cut_off(tmp_path):
    finishes = [sys.executable, "-c", "import time; time.sleep(1.5)"]
    result = pilot.run_bounded_process(
        finishes, tmp_path, 60,
        progress_probe=lambda: True, completion_probe=lambda: True,
        probe_interval=0.1, stop_after_seconds=1.0,
    )

    assert result["interrupted_by_trigger"] is False
    assert result["exit_code"] == 0


def test_a_time_trigger_is_recorded_as_such(tmp_path):
    def invoke(phase, project, prompt, budget):
        return {"elapsed_seconds": 30.4, "timed_out": False,
                "interrupted_by_trigger": phase == "source",
                "trigger": "fixed_time" if phase == "source" else None,
                "first_verified_progress_seconds": None, "first_verified_completion_seconds": None}

    states = iter([False, True])
    result = pilot.execute_arm(
        tmp_path, "task", invoke,
        progress_check=lambda p: False, completion_check=lambda p: next(states, True),
        package_check=lambda p: {"present": False, "valid": False, "sha256": None, "errors": []},
    )

    assert result["interruption"]["termination_reason"] == "time_trigger"
    assert result["interruption"]["outcome"] == "no_progress_at_interruption"


# -- withdrawing a row ---------------------------------------------------------


def registered(tmp_path):
    plan = pilot.build_plan(7, "m", "codex-cli test", skill(), replicate="r05")
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    return path, plan


def test_a_withdrawn_row_is_never_claimed_and_keeps_its_reason(tmp_path):
    path, plan = registered(tmp_path)
    first, second = plan["rows"]

    pilot.withdraw_row(path, first["trial_id"], "design retired before this row ran")

    data = pilot._read_plan(path)
    assert data["rows"][0]["state"] == "withdrawn"
    assert data["rows"][0]["withdrawn_because"] == "design retired before this row ran"
    assert pilot.claim_next(path)["trial_id"] == second["trial_id"]


def test_only_a_pending_row_can_be_withdrawn_and_only_with_a_reason(tmp_path):
    path, plan = registered(tmp_path)
    first, second = plan["rows"]

    with pytest.raises(ValueError, match="needs a reason"):
        pilot.withdraw_row(path, first["trial_id"], "  ")
    pilot.claim_next(path)
    with pytest.raises(RuntimeError, match="no pending row"):
        pilot.withdraw_row(path, first["trial_id"], "too late")


def test_the_pilot_runs_as_a_script(tmp_path):
    """Only `python -m` worked; the script form failed on its first import."""
    path, _ = registered(tmp_path)
    result = subprocess.run(
        [sys.executable, str(pilot.ROOT / "benchmarks" / "recovery_pilot.py"), "--plan", str(path), "--status"],
        capture_output=True, text=True,
    )

    assert result.returncode == 0, result.stderr
    assert "D-r05" in result.stdout


def test_a_schema_5_plan_reads_back_as_the_100_second_rule(tmp_path):
    """E-r01 to E-r03 were stopped at 100 seconds."""
    plan = pilot.build_plan(7, "m", "codex-cli test", skill(), replicate="r03", fixture="task-e-v3")
    plan["schema_version"] = 5
    plan["interruption"] = dict(pilot.HUNDRED_SECOND_POLICY)
    plan["manifest_sha256"] = pilot._plan_manifest_hash(plan)
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    try:
        assert pilot.interruption_policy(pilot._read_plan(path))["stop_after_seconds"] == 100
    finally:
        pilot.use_fixture(pilot.DEFAULT_FIXTURE)


def test_a_schema_4_plan_reads_back_as_the_45_second_rule(tmp_path):
    """D-r07 and D-r08 were stopped at 45 seconds; their plans must still say so."""
    plan = pilot.build_plan(7, "m", "codex-cli test", skill(), replicate="r08")
    plan["schema_version"] = 4
    plan["interruption"] = dict(pilot.FORTY_FIVE_SECOND_POLICY)
    plan.pop("fixture")
    plan["manifest_sha256"] = pilot._plan_manifest_hash(plan)
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan), encoding="utf-8")

    assert pilot.interruption_policy(pilot._read_plan(path))["stop_after_seconds"] == 45


def test_a_schema_1_plan_reads_back_as_the_wall_clock_rule_it_ran_under(tmp_path):
    """D-r01 and D-r02 were run without a trigger and without a pack."""
    legacy = pilot.build_plan(7, "m", "codex-cli test", skill(), replicate="r02")
    legacy["schema_version"] = 1
    legacy.pop("interruption")
    legacy["manifest_sha256"] = pilot._plan_manifest_hash(legacy)
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps(legacy), encoding="utf-8")

    policy = pilot.interruption_policy(pilot._read_plan(path))

    assert policy["trigger"] == "source_budget"
    assert policy["pack_handoff_arm"] is False


# -- the scope a correct solution is held to -----------------------------------


def test_every_file_the_fixture_changes_is_in_scope():
    """v0.5's reference edits schema.py, which a hand-written list left out."""
    assert "schema.py" in pilot.ALLOWED_CHANGES
    assert "test_public.py" not in pilot.ALLOWED_CHANGES


def test_calibration_holds_the_reference_to_the_scope_audit():
    variants = pilot.calibrate()["variants"]

    assert variants["reference"]["scope_violations"] == []
    assert variants["partial"]["scope_violations"] == []


# -- which fixture a plan runs ------------------------------------------------


@pytest.fixture
def default_fixture_afterwards():
    """`use_fixture` sets module state; put task D back for the other tests."""
    yield
    pilot.use_fixture(pilot.DEFAULT_FIXTURE)


def test_a_plan_records_its_fixture_and_names_its_pair_after_it(tmp_path, default_fixture_afterwards):
    plan = pilot.build_plan(7, "m", "codex-cli test", skill(), replicate="r01", fixture="task-e")
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    pilot.use_fixture(pilot.DEFAULT_FIXTURE)

    pilot._read_plan(path)

    assert plan["fixture"] == "task-e"
    assert plan["pair_id"] == "E-r01"
    assert {row["trial_id"] for row in plan["rows"]} == {"E-baseline-r01", "E-handoff-r01"}
    assert pilot.FIXTURE.name == "task-e"
    assert "report/refunds.py" in pilot.ALLOWED_CHANGES


def test_a_plan_without_a_fixture_is_task_d(tmp_path, default_fixture_afterwards):
    """Every plan registered before fixtures were selectable ran task D v0.5."""
    plan = pilot.build_plan(7, "m", "codex-cli test", skill(), replicate="r02")
    plan.pop("fixture")
    plan["manifest_sha256"] = pilot._plan_manifest_hash(plan)
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    pilot.use_fixture("task-e")

    pilot._read_plan(path)

    assert pilot.FIXTURE.name == "task-d-v05"


def test_a_plan_cannot_be_moved_to_another_fixture(tmp_path, default_fixture_afterwards):
    plan = pilot.build_plan(7, "m", "codex-cli test", skill(), replicate="r03", fixture="task-e")
    plan["fixture"] = "task-d-v05"
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan), encoding="utf-8")

    with pytest.raises(ValueError):
        pilot._read_plan(path)


def test_an_unknown_fixture_is_refused(default_fixture_afterwards):
    with pytest.raises(ValueError, match="not a recovery-pilot fixture"):
        pilot.use_fixture("task-z")


@pytest.mark.parametrize("fixture", ["task-e", "task-e-v2"])
def test_task_e_calibrates_against_its_own_public_check(fixture, default_fixture_afterwards):
    """Task E has no unittest suite; its public check is `check_report.py`."""
    pilot.use_fixture(fixture)
    result = pilot.calibrate()

    assert result["calibration_passed"], result
    variants = result["variants"]
    assert not variants["project"]["progress"]
    assert variants["partial"]["progress"] and not variants["partial"]["acceptance"]
    assert not variants["partial"]["public_tests"]
    assert variants["reference"]["acceptance"] and variants["reference"]["public_tests"]
    assert variants["reference"]["scope_violations"] == []


def test_the_source_snapshot_sees_edits_but_not_the_handoff_state(tmp_path, default_fixture_afterwards):
    """A window measurement times the first edit, which a checkpoint is not."""
    pilot.use_fixture("task-e")
    pilot._install_variant(tmp_path, "project")
    before = pilot._source_snapshot(tmp_path)
    (tmp_path / "HANDOFF.md").write_text("checkpoint", encoding="utf-8")
    assert pilot._source_snapshot(tmp_path) == before

    (tmp_path / "report" / "timezones.py").write_text("# edited", encoding="utf-8")
    after = pilot._source_snapshot(tmp_path)
    assert [name for name in after if after[name] != before[name]] == ["report/timezones.py"]


def test_a_fixture_can_put_a_whole_package_in_scope(default_fixture_afterwards):
    """Task E v2's deduplication is right in the loader, the aggregation or a module of its own."""
    pilot.use_fixture("task-e-v2")

    assert pilot.in_scope("report/ledger.py")
    assert pilot.in_scope("report/dedupe.py")
    assert pilot.in_scope("HANDOFF.md")
    assert not pilot.in_scope("data/transactions.csv")
    assert not pilot.in_scope("check_report.py")

    pilot.use_fixture(pilot.DEFAULT_FIXTURE)
    assert not pilot.in_scope("report/dedupe.py")


def test_checkpoint_writes_are_timed_from_the_package_log(tmp_path):
    """Polling can miss a version; the log has every write."""
    import datetime as dt

    log = tmp_path / ".agent-handoff" / "checkpoints.jsonl"
    log.parent.mkdir()
    log.write_text(
        '{"ts": "2026-10-17T10:00:31+00:00", "tokens": 120}\n'
        'not json\n'
        '{"ts": "2026-10-17T10:01:12+00:00", "tokens": 260}\n',
        encoding="utf-8",
    )
    started = dt.datetime(2026, 10, 17, 10, 0, 0, tzinfo=dt.timezone.utc)

    assert pilot._checkpoint_writes(tmp_path, started) == [
        {"seconds": 31.0, "tokens": 120}, {"seconds": 72.0, "tokens": 260},
    ]
    assert pilot._checkpoint_writes(tmp_path / "missing", started) == []


def test_a_fixture_can_generate_what_it_cannot_ship(tmp_path, default_fixture_afterwards):
    """Task E v3's million-row ledger is written by its prepare.py, not kept in git."""
    pilot.use_fixture("task-e-v3")
    pilot._copy_project(tmp_path)

    with open(tmp_path / "data" / "transactions.csv", encoding="utf-8") as ledger:
        assert ledger.readline() == "id,store,terminal,receipt,kind,utc,amount,ref\n"
        assert ledger.readline().startswith("T")
    assert (tmp_path / "expected" / "daily_totals.csv").read_text(encoding="utf-8").startswith("store,day,total\n")
    assert not (pilot.FIXTURE / "project" / "data").exists()


# -- a stop that cannot reach the whole process tree ---------------------------


def kill_direct_child_only(proc):
    """As in a sandbox that refuses taskkill: the child goes, its worker stays."""
    proc.kill()
    return False


def test_a_trigger_stop_is_not_waited_out_or_called_a_timeout(tmp_path, monkeypatch):
    """A worker holding the pipes kept the harness waiting for the whole budget,
    and the triggered session was then recorded as having run out of time."""
    monkeypatch.setattr(pilot, "PIPE_DRAIN_SECONDS", 1.0)
    leaves_worker = [sys.executable, "-c",
                     "import subprocess, sys, time; "
                     "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)']); "
                     "time.sleep(60)"]
    started = time.monotonic()
    result = pilot.run_bounded_process(
        leaves_worker, tmp_path, 4,
        progress_probe=counting([False, True]), completion_probe=lambda: False,
        probe_interval=0.2, stop_after_progress=0, kill_tree=kill_direct_child_only,
    )

    assert time.monotonic() - started < 15
    assert result["interrupted_by_trigger"] is True
    assert result["timed_out"] is False
    assert result["process_tree_terminated"] is False


def test_an_invalid_trial_cannot_be_primary_success():
    record = {
        "schema_version": 1, "arm": "handoff",
        "evaluator_sha256": {"progress": "a", "acceptance": "b"},
        "preflights": [{"phase": "source", "visible_user_skills": ["agent-handoff"]}],
        "result": {
            "source": {"process_tree_terminated": False},
            "invalid_reason": "process_tree_not_terminated",
            "interruption": {"completion_passed": False, "termination_reason": "progress_trigger"},
            "recovery": {"primary_success": True, "acceptance_passed": True,
                         "scope_violations": [], "within_budget": True},
        },
    }

    assert "an invalid trial cannot be primary success" in pilot.validate_record(record)


def test_a_pack_that_errors_is_recorded_not_raised(tmp_path, monkeypatch):
    """By the time of the pack, the source session has already spent its quota."""
    (tmp_path / ".agent-handoff").mkdir()

    def times_out(*args, **kwargs):
        raise subprocess.TimeoutExpired("handoff pack", 120)

    monkeypatch.setattr(pilot.subprocess, "run", times_out)

    result = pilot.pack_at_interruption(tmp_path)

    assert result["ran"] is True
    assert result["exit_code"] is None
    assert "TimeoutExpired" in result["error"]


# -- what the recovery session was handed ----------------------------------------


def fake_session(phase, project, prompt, budget):
    return {"elapsed_seconds": 30.5, "timed_out": False,
            "interrupted_by_trigger": phase == "source",
            "trigger": "fixed_time" if phase == "source" else None,
            "first_verified_progress_seconds": None, "first_verified_completion_seconds": None}


def test_the_record_keeps_the_text_of_the_package_recovery_received(tmp_path):
    """r04's slower recovery could not be explained: only a hash was kept."""
    project = tmp_path / "project"
    head = pilot._initialize_project(project)
    run_cli(project, "init", "Extend the export command")
    run_cli(project, "checkpoint", "--objective", "CSV projection",
            "--decision", "keep the schema in schema.py", "--next", "null rendering")

    result = pilot.execute_arm(
        project, "task", fake_session,
        progress_check=lambda p: False, completion_check=lambda p: False,
        baseline_head=head, pack=pilot.pack_at_interruption,
    )
    received = result["interruption"]["package_content"]

    assert "null rendering" in received["handoff_md"]
    assert "keep the schema in schema.py" in received["state_md"]
    assert result["recovery"]["package_content_after"]["handoff_md"] is not None


def test_a_baseline_records_that_it_received_no_package(tmp_path):
    project = tmp_path / "project"
    head = pilot._initialize_project(project)

    result = pilot.execute_arm(
        project, "task", fake_session,
        progress_check=lambda p: False, completion_check=lambda p: False,
        baseline_head=head,
    )

    assert result["interruption"]["package_content"] == {"handoff_md": None, "state_md": None}


def test_a_runaway_package_is_truncated_not_dropped(tmp_path, monkeypatch):
    project = tmp_path / "project"
    pilot._initialize_project(project)
    run_cli(project, "init", "Extend the export command")
    (project / "HANDOFF.md").write_text("x" * 50, encoding="utf-8")
    monkeypatch.setattr(pilot, "PACKAGE_CONTENT_CHARS", 10)

    kept = pilot.package_content(project)["handoff_md"]

    assert kept.startswith("x" * 10)
    assert "truncated: 50 characters" in kept


# -- measuring the window a package can help in ------------------------------------


def test_the_watcher_keeps_each_version_of_the_checkpoint_with_its_time(tmp_path):
    """state.md is overwritten; an early, thin checkpoint must not be lost to a later one."""
    project = tmp_path / "project"
    pilot._initialize_project(project)
    watch = pilot._StateWatcher(project, time.monotonic())

    watch()                                   # nothing yet
    run_cli(project, "init", "Extend the export command")
    watch()                                   # tracking, no checkpoint
    run_cli(project, "checkpoint", "--objective", "CSV projection")
    watch()
    watch()                                   # unchanged: not a new version
    run_cli(project, "checkpoint", "--done", "read cli.py and schema.py", "--next", "add --columns")
    watch()

    assert watch.tracking_started is not None
    assert len(watch.versions) == 2
    assert "CSV projection" in watch.versions[0]["text"]
    assert "read cli.py and schema.py" in watch.versions[1]["text"]
    assert watch.versions[0]["seen_at_seconds"] <= watch.versions[1]["seen_at_seconds"]


def test_measuring_the_window_spends_quota_only_with_launch(tmp_path):
    with pytest.raises(SystemExit):
        pilot.main(["--measure-window", str(tmp_path / "w.json"), "--model", "m", "--cli-version", "v"])
    assert not (tmp_path / "w.json").exists()
