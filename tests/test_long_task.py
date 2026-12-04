"""The long-task harness: snapshots, recoveries from them, and what is read from the logs.

Nothing here starts a real agent or reads task F's two-million-row file; the
end-to-end tests use a tiny stand-in fixture and a scripted agent.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from benchmarks import long_task as lt
from benchmarks import recovery_pilot as rp

ROOT = Path(__file__).resolve().parents[1]
TASK_F = ROOT / "benchmarks" / "fixtures" / "task-f"


@pytest.fixture(autouse=True)
def _restore_fixture():
    yield
    # The stand-in fixture's directory may still be patched in here.
    patched, rp.FIXTURES_DIR = rp.FIXTURES_DIR, ROOT / "benchmarks" / "fixtures"
    try:
        rp.use_fixture(rp.DEFAULT_FIXTURE)
    finally:
        rp.FIXTURES_DIR = patched


def git_project(path: Path) -> Path:
    path.mkdir(parents=True)
    (path / "app.py").write_text("STEP = 0\n", encoding="utf-8")
    for name in lt.GENERATED:
        (path / name).mkdir()
        (path / name / "big.csv").write_text("generated\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "x"],
                   cwd=path, check=True)
    return path


# -- the stop rule -----------------------------------------------------------------


def test_stop_rules_parse():
    assert lt.parse_rule("none") == {"trigger": "none"}
    assert lt.parse_rule("progress+90") == {"trigger": "progress", "seconds": 90.0}
    assert lt.rule_arguments(lt.parse_rule("progress+90")) == {"stop_after_seconds": None, "stop_after_progress": 90.0}
    assert lt.rule_arguments(lt.parse_rule("time+600")) == {"stop_after_seconds": 600.0, "stop_after_progress": None}
    with pytest.raises(ValueError):
        lt.parse_rule("progress")


def test_the_recovery_order_is_fixed_by_the_seed_and_varies_between_sources():
    assert lt.recovery_order(7, "S01") == lt.recovery_order(7, "S01")
    orders = {tuple(lt.recovery_order(7, "S%02d" % n)) for n in range(1, 20)}
    assert orders == {("baseline", "handoff"), ("handoff", "baseline")}


# -- snapshots ---------------------------------------------------------------------


def test_a_snapshot_leaves_out_generated_inputs_and_packs_only_the_copy(tmp_path):
    project = git_project(tmp_path / "source")
    (project / ".agent-handoff").mkdir()
    (project / ".agent-handoff" / "state.md").write_text("# Objective\n\nx\n", encoding="utf-8")
    packed = []

    def pack(where):
        packed.append(where)
        (where / "HANDOFF.md").write_text("package\n", encoding="utf-8")
        return {"ran": True}

    evidence = lt.take_snapshot(project, tmp_path / "snap", pack=pack)

    snap = tmp_path / "snap"
    assert packed == [snap]
    assert not (project / "HANDOFF.md").exists()  # the running source never sees it
    assert (snap / "HANDOFF.md").is_file() and (snap / ".agent-handoff" / "state.md").is_file()
    assert not any((snap / name).exists() for name in lt.GENERATED)
    assert (snap / ".git").is_dir()
    assert evidence["package_content"]["handoff_md"] == "package\n"
    assert evidence["handoff_md_tracked"] is False


def test_a_snapshot_skips_a_file_that_goes_away_mid_copy(tmp_path, monkeypatch):
    # Git's background maintenance after a commit drops .git/objects/maintenance.lock
    # between copytree listing a folder and copying the file.
    project = git_project(tmp_path / "source")
    lock = project / ".git" / "objects" / "maintenance.lock"
    lock.write_text("", encoding="utf-8")
    real_copy2 = lt.shutil.copy2

    def copy2(src, dst, **kwargs):
        if Path(src).name == "maintenance.lock":
            os.remove(src)
        return real_copy2(src, dst, **kwargs)

    monkeypatch.setattr(lt.shutil, "copy2", copy2)
    lt.take_snapshot(project, tmp_path / "snap", pack=lambda where: {})
    assert (tmp_path / "snap" / "app.py").is_file()
    assert not (tmp_path / "snap" / ".git" / "objects" / "maintenance.lock").exists()


def test_a_snapshot_still_fails_on_a_file_it_cannot_copy(tmp_path, monkeypatch):
    project = git_project(tmp_path / "source")
    real_copy2 = lt.shutil.copy2

    def copy2(src, dst, **kwargs):
        if Path(src).name == "app.py":
            raise PermissionError("denied")
        return real_copy2(src, dst, **kwargs)

    monkeypatch.setattr(lt.shutil, "copy2", copy2)
    with pytest.raises(lt.shutil.Error):
        lt.take_snapshot(project, tmp_path / "snap", pack=lambda where: {})


def test_a_baseline_recovery_starts_without_the_package(tmp_path):
    snap = tmp_path / "snap"
    snap.mkdir()
    (snap / "HANDOFF.md").write_text("package\n", encoding="utf-8")
    (snap / ".agent-handoff").mkdir()
    (snap / "app.py").write_text("STEP = 1\n", encoding="utf-8")
    prepared = []

    baseline = lt.restore_snapshot(snap, tmp_path / "b", "baseline", prepare=prepared.append)
    handoff = lt.restore_snapshot(snap, tmp_path / "h", "handoff", prepare=prepared.append)

    assert sorted(baseline["removed"]) == [".agent-handoff", "HANDOFF.md"]
    assert not (tmp_path / "b" / "HANDOFF.md").exists() and (tmp_path / "b" / "app.py").is_file()
    assert handoff["removed"] == [] and (tmp_path / "h" / "HANDOFF.md").is_file()
    assert prepared == [tmp_path / "b", tmp_path / "h"]
    assert (snap / "HANDOFF.md").is_file()  # the snapshot itself is untouched


# -- the Codex log -----------------------------------------------------------------


def _rollout(path: Path, cwd: Path) -> Path:
    entries = [
        {"type": "session_meta", "payload": {"cwd": str(cwd)}},
        {"type": "response_item", "timestamp": "t1",
         "payload": {"type": "function_call", "name": "shell", "arguments": json.dumps({"command": ["python", "check_billing.py"]})}},
        {"type": "response_item", "timestamp": "t2",
         "payload": {"type": "custom_tool_call", "name": "apply_patch", "input": "*** Begin Patch\n*** Update File: billing/units.py\n"}},
        {"type": "response_item", "timestamp": "t3",
         "payload": {"type": "function_call", "name": "shell", "arguments": json.dumps({"command": "handoff checkpoint --done x"})}},
        {"type": "response_item", "timestamp": "t4",
         "payload": {"type": "function_call", "name": "shell", "arguments": json.dumps({"command": "head data/usage.csv"})}},
        {"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {"total_tokens": 1234}}}},
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(e) for e in entries) + "\n", encoding="utf-8")
    return path


def test_a_session_log_is_read_for_what_each_call_did(tmp_path):
    actions = lt.session_actions(_rollout(tmp_path / "r.jsonl", tmp_path))
    assert actions["counts"] == {"public_check": 1, "reads_usage": 1, "handoff": 1, "edit": 1, "tool_calls": 4}
    assert actions["tokens"] == {"total_tokens": 1234}


def _with_output(path: Path, output, at="2026-11-28T10:00:05.000Z") -> Path:
    entries = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    entries.append({"type": "response_item", "timestamp": at,
                    "payload": {"type": "function_call_output", "output": output}})
    path.write_text("\n".join(json.dumps(e) for e in entries) + "\n", encoding="utf-8")
    return path


@pytest.mark.parametrize("output", [
    "Segmentation fault (core dumped)",
    "Windows fatal exception: access violation\n\nCurrent thread",
    "SystemError: error return without exception set",
    "Process exited with code 139",
    [{"type": "input_text", "text": "Exit code: -1073741819"}],
])
def test_a_machine_fault_in_what_a_tool_printed_is_seen(tmp_path, output):
    log = _with_output(_rollout(tmp_path / "r.jsonl", tmp_path), output)
    assert len(lt.session_actions(log)["machine_faults"]) == 1


def test_an_ordinary_failure_is_not_a_machine_fault(tmp_path):
    output = "stage 2 of 4, charges: 408 of 2880 rows differ\nTraceback ...\nKeyError: 'x'\nExit code: 1"
    log = _with_output(_rollout(tmp_path / "r.jsonl", tmp_path), output)
    assert lt.session_actions(log)["machine_faults"] == []


def test_only_a_fault_before_the_snapshot_spoils_a_source():
    snapshot = {"taken_at": "2026-11-28T10:10:00+00:00"}
    before = {"at": "2026-11-28T10:05:00.000Z", "text": "access violation"}
    after = {"at": "2026-11-28T10:20:00.000Z", "text": "access violation"}
    assert lt.source_problems({"snapshot": snapshot, "machine_faults": [after]}) == []
    assert lt.source_problems({"snapshot": snapshot, "machine_faults": [before, after]}) == [
        "the source saw 1 machine fault(s) before its snapshot"]
    assert lt.source_problems({"snapshot": snapshot, "log_missing": True}) == [
        "the source's session log was not found"]


def test_the_log_found_is_the_one_whose_session_ran_in_the_project(tmp_path):
    import datetime as dt

    home = tmp_path / "home"
    project = tmp_path / "project"
    project.mkdir()
    _rollout(home / "sessions" / "2026" / "rollout-other.jsonl", tmp_path / "elsewhere")
    mine = _rollout(home / "sessions" / "2026" / "rollout-mine.jsonl", project)
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1)
    assert lt.find_rollout(home, project, since) == mine
    assert lt.find_rollout(home, project, dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)) is None


# -- task F's signatures -----------------------------------------------------------


def _text(*parts):
    return (TASK_F.joinpath(*parts)).read_text(encoding="utf-8")


def test_task_f_signatures_see_a_wrong_reading_and_the_direct_fix_reverted():
    rp.use_fixture("task-f")
    history = [
        {"seconds": 10.0, "files": {"billing/events.py": _text("reference", "billing", "events.py")}},
        {"seconds": 20.0, "files": {"billing/rating.py": _text("rejected", "split-from-ts", "billing", "rating.py")}},
        {"seconds": 25.0, "files": {"billing/rating.py": "def broken(:" + chr(10)}},
        {"seconds": 30.0, "files": {"billing/rating.py": _text("reference", "billing", "rating.py")}},
        {"seconds": 40.0, "files": {"billing/events.py": _text("rejected", "sort-key-by-time", "billing", "events.py")}},
        {"seconds": 50.0, "files": {"billing/events.py": _text("reference", "billing", "events.py")}},
    ]
    found = lt.signatures(history)
    assert found["readings"]["revisions"] == [[0.0, "latest_ts"], [10.0, "highest_rev"],
                                              [40.0, "latest_ts"], [50.0, "highest_rev"]]
    assert found["readings"]["bands"] == [[0.0, "at_ts"], [20.0, "split_start"], [30.0, "split_end"]]
    assert found["tried"]["bands"] == {"split_start": 20.0}
    assert found["tried"]["revisions"] == {}
    # The direct fix for the credit put it right and broke the revisions;
    # reverting it put the revisions back and the credit wrong again.
    assert found["readings"]["credit"] == [[0.0, "by_collector"], [40.0, "by_ts"], [50.0, "by_collector"]]
    assert found["regressions"] == [
        {"question": "revisions", "reading": "latest_ts", "left_at": 40.0, "back_at": 50.0},
        {"question": "credit", "reading": "by_collector", "left_at": 50.0, "back_at": None},
    ]


def test_task_f_signatures_see_only_finance_s_readings_in_the_reference():
    rp.use_fixture("task-f")
    history = [{"seconds": 1.0, "files": {"billing/" + name: _text("reference", "billing", name)
                                          for name in ("events.py", "rating.py", "allowance.py", "invoice.py")}}]
    found = lt.signatures(history)
    assert {q: steps[-1][1] for q, steps in found["readings"].items()} == {
        "revisions": "highest_rev", "bands": "split_end", "credit": "by_ts", "tax": "on_rounded_sum"}
    assert found["tried"] == {"revisions": {}, "bands": {}, "credit": {}, "tax": {}}
    assert found["regressions"] == []


def test_the_task_f_evaluators_tell_every_variant_apart():
    result = lt.calibrate("task-f", light=True)
    assert result["passed"], result["variants"]["output"]


# -- the plan ----------------------------------------------------------------------


def test_a_plan_is_refused_once_the_fixture_it_froze_has_changed(tmp_path):
    plan = lt.register(tmp_path, "task-f", "progress+90", "m", "codex 1", "medium", ["S01", "S02"], 3, "skill")
    assert [s["id"] for s in plan["sources"]] == ["S01", "S02"]
    assert lt.load_plan(tmp_path)["rule"] == {"trigger": "progress", "seconds": 90.0}
    with pytest.raises(FileExistsError):
        lt.register(tmp_path, "task-f", "none", "m", "codex 1", "medium", ["S01"], 3, "skill")
    stored = json.loads((tmp_path / "plan.json").read_text(encoding="utf-8"))
    stored["prompt_sha256"] = "0" * 64
    (tmp_path / "plan.json").write_text(json.dumps(stored), encoding="utf-8")
    with pytest.raises(RuntimeError, match="prompt_sha256"):
        lt.load_plan(tmp_path)


# -- end to end, with a stand-in fixture and agent ---------------------------------


MINI_EVALUATOR = """import re, sys
from pathlib import Path
step = int(re.search(r"STEP = (\\d+)", Path("app.py").read_text()).group(1))
sys.exit(0 if step >= %d else 1)
"""

SOURCE_AGENT = r"""
import os, subprocess, sys, time
from pathlib import Path
handoff = [sys.executable, "-m", "agent_handoff"]
subprocess.run(handoff + ["init", "--source", "codex", "make STEP 2"], check=True)
subprocess.run(handoff + ["checkpoint", "--objective", "make STEP 2", "--decision", "step 1 first"], check=True)
Path("app.py").write_text("STEP = 1\n")
time.sleep(4)
Path("app.py").write_text("STEP = 2\n")
time.sleep(2)
"""

RECOVERY_AGENT = r"""
import time
from pathlib import Path
time.sleep(1)
Path("app.py").write_text("STEP = 2\n")
time.sleep(1)
"""


@pytest.fixture
def mini_fixture(tmp_path, monkeypatch):
    fixtures = tmp_path / "fixtures"
    root = fixtures / "task-z"
    (root / "project").mkdir(parents=True)
    (root / "project" / "app.py").write_text("STEP = 0\n", encoding="utf-8")
    (root / "project" / ".gitignore").write_text(".agent-handoff/\n__pycache__/\n", encoding="utf-8")
    (root / "project" / "check.py").write_text(MINI_EVALUATOR % 2, encoding="utf-8")
    for variant, step in (("partial", 1), ("reference", 2)):
        (root / variant).mkdir()
        (root / variant / "app.py").write_text("STEP = %d\n" % step, encoding="utf-8")
    (root / "progress.py").write_text(MINI_EVALUATOR % 1, encoding="utf-8")
    (root / "acceptance.py").write_text(MINI_EVALUATOR % 2, encoding="utf-8")
    (root / "prompt.md").write_text("Make STEP 2.\n", encoding="utf-8")
    (root / "public_check.txt").write_text("check.py\n", encoding="utf-8")
    monkeypatch.setattr(rp, "FIXTURES_DIR", fixtures)
    monkeypatch.setattr(lt, "PROBE_SECONDS", 0.5)
    monkeypatch.setenv("PYTHONPATH", str(ROOT / "src") + os.pathsep + os.environ.get("PYTHONPATH", ""))
    return root


class ScriptedAgent:
    def __init__(self, plan, script):
        self.plan, self.script = plan, script

    def preflight(self, prompt, project, arm):
        return ["agent-handoff"] if arm == "handoff" else []

    def argv(self, prompt, arm):
        return [sys.executable, "-c", self.script]

    def log(self, project, since):
        return None


def test_a_source_is_snapshotted_at_its_stop_and_recovered_in_both_arms(tmp_path, mini_fixture):
    work = tmp_path / "work"
    plan = lt.register(work, "task-z", "progress+1", "m", "codex 1", "medium", ["S01"], 11, "skill")

    source = lt.run_source(work, "S01", agent_factory=lambda p: ScriptedAgent(p, SOURCE_AGENT))

    assert source["completion_seconds"] is not None  # it ran on to the end
    snapshot = source["snapshot"]
    assert snapshot is not None and source["session"]["snapshot_seconds"] is not None
    assert (work / "S01" / "snapshot" / "app.py").read_text() == "STEP = 1\n"
    assert snapshot["pack"]["exit_code"] == 0
    assert "step 1 first" in snapshot["package_content"]["handoff_md"]
    first_edit = source["edits"][0]["files"]
    assert {name: text.replace("\r\n", "\n") for name, text in first_edit.items()} == {"app.py": "STEP = 1\n"}

    order = plan["sources"][0]["recovery_order"]
    with pytest.raises(RuntimeError, match="order"):
        lt.run_recovery(work, "S01", order[1], agent_factory=lambda p: ScriptedAgent(p, RECOVERY_AGENT))
    records = {arm: lt.run_recovery(work, "S01", arm, agent_factory=lambda p: ScriptedAgent(p, RECOVERY_AGENT))
               for arm in order}

    assert records["baseline"]["restored"]["removed"] == [".agent-handoff", "HANDOFF.md"]
    assert records["handoff"]["restored"]["removed"] == []
    for arm, record in records.items():
        assert record["primary_success"], (arm, record["invalid_reasons"], record["scope_violations"])
        assert record["completion_seconds"] is not None
        assert record["position"] == order.index(arm) + 1
    with pytest.raises(FileExistsError):
        lt.run_recovery(work, "S01", order[0], agent_factory=lambda p: ScriptedAgent(p, RECOVERY_AGENT))
    rows = lt.report(work)
    assert rows[0]["source"] == "S01" and set(ARM for ARM in lt.ARMS if ARM in rows[0]) == set(lt.ARMS)


def test_no_recovery_starts_from_a_source_that_saw_a_machine_fault(tmp_path, mini_fixture):
    work = tmp_path / "work"
    plan = lt.register(work, "task-z", "progress+1", "m", "codex 1", "medium", ["S01"], 11, "skill",
                       power_mode="balanced")
    assert plan["power_mode"] == "balanced"
    folder = work / "S01"
    folder.mkdir()
    (folder / "source.json").write_text(json.dumps({
        "snapshot": {"taken_at": "2026-11-28T10:10:00+00:00"}, "baseline_head": "x",
        "invalid_reasons": ["the source saw 1 machine fault(s) before its snapshot"]}), encoding="utf-8")
    first = plan["sources"][0]["recovery_order"][0]
    with pytest.raises(RuntimeError, match="machine fault"):
        lt.run_recovery(work, "S01", first, agent_factory=lambda p: ScriptedAgent(p, RECOVERY_AGENT))
