"""The long-task value test: one source, a snapshot at the stop, two recoveries.

See docs/long-task-value-test.md for the design. In short: a Handoff source
session runs a long fixture to its end; when the stop rule fires, the harness
copies the repository and packs the package on the copy, as the product would
at a stop, while the source runs on. From each snapshot two recoveries start,
one with the package and the skill, one without either, and each is timed to
full acceptance. The source, being run to the end, is a window measurement
too.

    python benchmarks/long_task.py calibrate --fixture task-f [--light]
    python benchmarks/long_task.py register --workdir DIR --fixture task-f --rule progress+90 \\
        --model M --cli-version V --sources S01,S02,... --seed N
    python benchmarks/long_task.py source --workdir DIR --id S01
    python benchmarks/long_task.py recover --workdir DIR --id S01 --arm handoff
    python benchmarks/long_task.py report --workdir DIR

`register` freezes the plan: fixture, prompt, evaluators, skill, harness,
model, the stop rule, and each source's recovery order. `source` and
`recover` refuse to run against anything that differs from it. Every command
that starts an agent spends quota; `calibrate`, `register` and `report` do
not. The working directory holds snapshots and records; recoveries run in
fresh temporary directories, so no agent ever sees the plan or an arm's name.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.util
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence

for _path in (Path(__file__).resolve().parents[1] / "src", Path(__file__).resolve().parents[1]):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from agent_handoff.store import atomic_write  # noqa: E402
from benchmarks import recovery_pilot as rp  # noqa: E402

ARMS = rp.ARMS
#: Budgets for sessions planned to run 20-40 minutes uninterrupted.
SOURCE_SECONDS = 3600
RECOVERY_SECONDS = 2400
#: Each probe runs an evaluator on its own small year, a fraction of a second;
#: every second would compete with the session's own checks for the CPU.
PROBE_SECONDS = 2.0
#: Large generated inputs are not snapshotted: `prepare.py` writes them again,
#: identically, into each recovery.
GENERATED = ("data", "expected")
HARNESS_FILES = ("benchmarks/long_task.py", "benchmarks/recovery_pilot.py")


# -- the stop rule --------------------------------------------------------------


def parse_rule(text: str) -> Dict[str, object]:
    """`none`, `time+SECONDS` (after launch) or `progress+SECONDS` (after progress first passes)."""
    if text == "none":
        return {"trigger": "none"}
    match = re.fullmatch(r"(time|progress)\+(\d+(?:\.\d+)?)", text)
    if not match:
        raise ValueError("a stop rule is none, time+SECONDS or progress+SECONDS: %r" % text)
    return {"trigger": match.group(1), "seconds": float(match.group(2))}


def rule_arguments(rule: Dict[str, object]) -> Dict[str, Optional[float]]:
    """The `run_bounded_process` arguments a rule needs."""
    trigger = rule.get("trigger")
    return {
        "stop_after_seconds": float(rule["seconds"]) if trigger == "time" else None,
        "stop_after_progress": float(rule["seconds"]) if trigger == "progress" else None,
    }


def recovery_order(seed: int, source_id: str) -> List[str]:
    """The order a source's two recoveries run in, fixed by the plan's seed."""
    order = list(ARMS)
    random.Random("%d:%s" % (seed, source_id)).shuffle(order)
    return order


# -- snapshots ------------------------------------------------------------------


def take_snapshot(project: Path, destination: Path, pack: Callable[[Path], Dict[str, object]] = rp.pack_at_interruption
                  ) -> Dict[str, object]:
    """Copy the project as it is now, without its generated inputs, and pack on the copy.

    The source keeps running, so the copy is what a kill at this moment
    would have left, save a write in flight. The package is rendered in the
    copy, never in the running source, which must not see it change.
    """
    started = time.monotonic()
    taken_at = dt.datetime.now(dt.timezone.utc).isoformat()
    ignore_top = set(GENERATED)

    def ignore(directory: str, names: List[str]) -> List[str]:
        skipped = [name for name in names if name == "__pycache__"]
        if Path(directory).resolve() == project.resolve():
            skipped += [name for name in names if name in ignore_top]
        return skipped

    try:
        shutil.copytree(project, destination, ignore=ignore, copy_function=shutil.copy2)
    except shutil.Error as error:
        # A file that went away mid-copy, such as a lock git's background
        # maintenance drops after a commit, was not there to copy.
        left = [entry for entry in error.args[0] if os.path.lexists(entry[0])]
        if left:
            raise shutil.Error(left) from error
    copied = round(time.monotonic() - started, 3)
    evidence: Dict[str, object] = {
        "taken_at": taken_at,
        "copy_seconds": copied,
        "checkpoint_at_stop": rp.checkpoint_evidence(destination),
    }
    evidence["pack"] = pack(destination)
    evidence["checkpoint"] = rp.checkpoint_evidence(destination)
    evidence["package_content"] = rp.package_content(destination)
    evidence["handoff_md_tracked"] = _tracked(destination, "HANDOFF.md")
    return evidence


def _tracked(project: Path, name: str) -> bool:
    result = subprocess.run(["git", "ls-files", "--error-unmatch", name], cwd=str(project),
                            env=rp._git_safe_env(project), capture_output=True)
    return result.returncode == 0


def restore_snapshot(snapshot: Path, project: Path, arm: str,
                     prepare: Optional[Callable[[Path], None]] = None) -> Dict[str, object]:
    """A fresh copy of a snapshot for one recovery, stripped of the package for Baseline."""
    if arm not in ARMS:
        raise ValueError("arm must be baseline or handoff")
    shutil.copytree(snapshot, project)
    (prepare or _prepare_generated)(project)
    removed = []
    if arm == "baseline":
        for name in (".agent-handoff", "HANDOFF.md"):
            path = project / name
            if path.is_dir():
                shutil.rmtree(path)
                removed.append(name)
            elif path.exists():
                path.unlink()
                removed.append(name)
    return {"arm": arm, "removed": removed}


def _prepare_generated(project: Path) -> None:
    script = rp.FIXTURE / "prepare.py"
    if script.is_file():
        subprocess.run([sys.executable, str(script), str(project)], check=True)


# -- what a session did, from its Codex log -------------------------------------


def find_rollout(codex_home: Path, project: Path, since: dt.datetime) -> Optional[Path]:
    """The Codex session log whose working directory is `project`, started after `since`."""
    sessions = codex_home / "sessions"
    if not sessions.is_dir():
        return None
    wanted = str(Path(project).resolve()).lower()
    cutoff = since.timestamp() - 5
    for path in sorted(sessions.rglob("rollout-*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True):
        if path.stat().st_mtime < cutoff:
            break
        try:
            with open(path, encoding="utf-8") as handle:
                first = json.loads(handle.readline())
        except (OSError, ValueError):
            continue
        cwd = str((first.get("payload") or {}).get("cwd") or "")
        if cwd and str(Path(cwd).resolve()).lower() == wanted:
            return path
    return None


#: What a tool call's text says it did. Codex's tool names and argument
#: shapes change between versions, so calls are classified by what they ran.
CALL_PATTERNS = {
    "public_check": r"check_billing\.py|check_report\.py",
    "reads_usage": r"usage\.csv|billing\.pipeline|transactions\.csv",
    "handoff": r"(?:^|[\s;&|(\"'])(?:handoff|python -m agent_handoff)\s",
    "edit": r"apply_patch|\*\*\* (?:Update|Add) File",
}


#: Output no code of the session's can produce: the interpreter or the machine
#: failing. On the machine task F was built on, the long check failed this way
#: about once in two dozen runs even in its balanced power mode; a session that
#: saw it was misled by its own tools, and its run measures that, not the task.
MACHINE_FAULT = re.compile(
    r"Segmentation fault|access violation|Fatal Python error|error return without exception set"
    r"|exit(?:ed)?(?: with)? (?:code|status)\W{0,3}(?:139|-1073741819|3221225477)\b|0xC0000005",
    re.IGNORECASE)


def _when(text: Optional[str]) -> Optional[dt.datetime]:
    if not text:
        return None
    try:
        return dt.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None


def session_actions(rollout: Path) -> Dict[str, object]:
    """Tool calls, their kinds, the session's final token usage, and any machine faults it saw."""
    calls: List[Dict[str, object]] = []
    faults: List[Dict[str, object]] = []
    tokens = None
    for line in open(rollout, encoding="utf-8"):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        payload = entry.get("payload") or {}
        if entry.get("type") == "response_item" and payload.get("type") in ("function_call", "custom_tool_call"):
            text = str(payload.get("arguments") or payload.get("input") or "")
            kinds = sorted(kind for kind, pattern in CALL_PATTERNS.items() if re.search(pattern, text))
            if payload.get("name") == "apply_patch" and "edit" not in kinds:
                kinds.append("edit")
            calls.append({"at": entry.get("timestamp"), "tool": payload.get("name"), "kinds": kinds,
                          "text": text[:2000]})
        elif entry.get("type") == "response_item" and payload.get("type") in (
                "function_call_output", "custom_tool_call_output"):
            output = payload.get("output")
            text = output if isinstance(output, str) else json.dumps(output)
            match = MACHINE_FAULT.search(text)
            if match:
                start = max(0, match.start() - 200)
                faults.append({"at": entry.get("timestamp"), "text": text[start:match.end() + 200]})
        elif entry.get("type") == "event_msg" and payload.get("type") == "token_count":
            info = payload.get("info") or {}
            if info.get("total_token_usage"):
                tokens = info["total_token_usage"]
    counts = {kind: sum(kind in call["kinds"] for call in calls) for kind in CALL_PATTERNS}
    counts["tool_calls"] = len(calls)
    return {"counts": counts, "tokens": tokens, "calls": calls, "machine_faults": faults}


# -- edits, with what they said --------------------------------------------------


class EditHistory:
    """Every version of each file a solution may change, with when it was first seen.

    The pilot's edit watcher kept only which files changed. Here the text is
    kept too, because what the test is about -- a decoy tried, a fix tried and
    reverted -- shows only in the versions in between, not in the final diff.
    """

    def __init__(self, project: Path, started: float) -> None:
        self.project = project
        self.started = started
        self.last = rp._source_snapshot(project)
        self.versions: List[Dict[str, object]] = []
        self.errors: List[str] = []

    def __call__(self) -> None:
        try:
            now = rp._source_snapshot(self.project)
        except OSError as exc:
            self.errors.append("%.3f s: %s" % (time.monotonic() - self.started, exc))
            return
        changed = sorted(name for name in set(now) | set(self.last) if now.get(name) != self.last.get(name))
        if changed:
            self.versions.append({
                "seconds": round(time.monotonic() - self.started, 3),
                "files": {name: (now[name].decode("utf-8", "replace") if name in now else None) for name in changed},
            })
            self.last = now


def signatures(history: Sequence[Dict[str, object]]) -> Dict[str, object]:
    """The fixture's own reading of an edit history: decoys tried, fixes reverted.

    A fixture may ship `signatures.py` with `classify(history, original)`,
    where `original` maps each file of the initial project to its text.
    """
    module_path = rp.FIXTURE / "signatures.py"
    if not module_path.is_file():
        return {}
    spec = importlib.util.spec_from_file_location("fixture_signatures", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    original = {
        path.relative_to(rp.FIXTURE / "project").as_posix(): path.read_text(encoding="utf-8")
        for path in (rp.FIXTURE / "project").rglob("*.py")
    }
    return module.classify(list(history), original)


# -- the plan --------------------------------------------------------------------


def _harness_sha256() -> Dict[str, str]:
    return {name: rp._sha256(rp.ROOT / name) for name in HARNESS_FILES}


def plan_hashes(fixture: str) -> Dict[str, object]:
    rp.use_fixture(fixture)
    return {
        "fixture": fixture,
        "fixture_sha256": rp._fixture_digest(),
        "prompt_sha256": rp._sha256(rp.FIXTURE / "prompt.md"),
        "evaluator_sha256": {name: rp._sha256(rp.FIXTURE / (name + ".py")) for name in ("progress", "acceptance")},
        "harness_sha256": _harness_sha256(),
        "signatures_sha256": (rp._sha256(rp.FIXTURE / "signatures.py")
                              if (rp.FIXTURE / "signatures.py").is_file() else None),
    }


def register(workdir: Path, fixture: str, rule: str, model: str, cli_version: str, effort: str,
             sources: Sequence[str], seed: int, skill_sha256: str, power_mode: str = "") -> Dict[str, object]:
    plan_path = Path(workdir) / "plan.json"
    if plan_path.exists():
        raise FileExistsError("a plan is already registered: %s" % plan_path)
    plan = dict(plan_hashes(fixture))
    plan.update({
        "kind": "long_task_plan",
        "registered_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "rule": parse_rule(rule),
        "model": model, "cli_version": cli_version, "effort": effort,
        "skill_sha256": skill_sha256,
        # The machine fails at random under load in its performance mode; the
        # mode every session runs in is part of the plan.
        "power_mode": power_mode,
        "seed": seed,
        "budgets_seconds": {"source": SOURCE_SECONDS, "recovery": RECOVERY_SECONDS},
        "sources": [{"id": source, "recovery_order": recovery_order(seed, source)} for source in sources],
    })
    plan_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(plan_path, json.dumps(plan, indent=2) + "\n")
    return plan


def load_plan(workdir: Path) -> Dict[str, object]:
    """The registered plan, refused if the fixture or the harness has changed since."""
    plan = json.loads((Path(workdir) / "plan.json").read_text(encoding="utf-8"))
    now = plan_hashes(str(plan["fixture"]))
    for key in ("fixture_sha256", "prompt_sha256", "evaluator_sha256", "harness_sha256", "signatures_sha256"):
        if now[key] != plan[key]:
            raise RuntimeError("%s differs from the registered plan" % key)
    return plan


def _source_entry(plan: Dict[str, object], source_id: str) -> Dict[str, object]:
    for entry in plan["sources"]:
        if entry["id"] == source_id:
            return entry
    raise KeyError("source %s is not in the plan" % source_id)


# -- running sessions ------------------------------------------------------------


class Agent:
    """How a session is started: the real Codex, or a stand-in in tests."""

    def __init__(self, plan: Dict[str, object]) -> None:
        self.plan = plan
        self.executable = shutil.which("codex")
        if self.executable is None:
            raise RuntimeError("Codex CLI is not on PATH")
        version = subprocess.run([self.executable, "--version"], capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=30, check=True).stdout.strip()
        if version != plan["cli_version"]:
            raise RuntimeError("Codex CLI version mismatch: expected %r, got %r" % (plan["cli_version"], version))
        self.skills = rp._skill_catalog(rp._codex_home())
        handoffs = [item for item in self.skills if item[1] == "agent-handoff"]
        if len(handoffs) != 1 or rp._sha256(handoffs[0][0]) != plan["skill_sha256"]:
            raise RuntimeError("the installed agent-handoff Skill differs from the registered one")
        self.codex_home = rp._codex_home()
        #: Without its log a session's machine faults cannot be seen.
        self.log_required = True

    def preflight(self, prompt: str, project: Path, arm: str) -> List[str]:
        return rp._preflight(prompt, project, arm, self.skills, self.executable,
                             str(self.plan["model"]), str(self.plan["effort"]))

    def argv(self, prompt: str, arm: str) -> List[str]:
        return rp._target_argv(prompt, str(self.plan["model"]), str(self.plan["effort"]), arm, self.skills)

    def log(self, project: Path, since: dt.datetime) -> Optional[Path]:
        return find_rollout(self.codex_home, project, since)


def _session_record(session: Dict[str, object], agent, project: Path, started_wall: dt.datetime,
                    arm: str, keep: Path) -> Dict[str, object]:
    stdout, stderr = str(session.pop("stdout")), str(session.pop("stderr"))
    record: Dict[str, object] = {
        "session": session,
        "contamination": rp.contamination_findings(arm, project, stdout, stderr),
        "log": None,
        "machine_faults": [],
    }
    rollout = agent.log(project, started_wall)
    if rollout is not None:
        shutil.copyfile(rollout, keep)
        actions = session_actions(keep)
        record["log"] = {"file": keep.name, "counts": actions["counts"], "tokens": actions["tokens"]}
        record["machine_faults"] = actions["machine_faults"]
    elif getattr(agent, "log_required", False):
        record["log_missing"] = True
    return record


def run_source(workdir: Path, source_id: str, agent_factory: Callable[[Dict[str, object]], object] = Agent
               ) -> Dict[str, object]:
    """Run one Handoff source to its end, snapshotting it when the rule fires."""
    plan = load_plan(workdir)
    entry = _source_entry(plan, source_id)
    folder = Path(workdir) / source_id
    if (folder / "source.json").exists():
        raise FileExistsError("source %s has already run" % source_id)
    folder.mkdir(parents=True, exist_ok=True)
    agent = agent_factory(plan)
    calibration = rp.calibrate()
    if not calibration["calibration_passed"]:
        raise RuntimeError("calibration failed: " + rp._calibration_summary(calibration))

    temp = tempfile.mkdtemp(prefix="lt-")
    try:
        project = Path(temp) / "project"
        baseline_head = rp._initialize_project(project)
        prompt = (rp.FIXTURE / "prompt.md").read_text(encoding="utf-8")
        visible = agent.preflight(prompt, project, "handoff")
        started, started_wall = time.monotonic(), dt.datetime.now(dt.timezone.utc)
        watch = rp._StateWatcher(project, started)
        edits = EditHistory(project, started)
        snapshot: Dict[str, object] = {}

        def probe(evaluator: str) -> Callable[[], bool]:
            def run() -> bool:
                watch()
                edits()
                return rp._run_check(project, evaluator)
            return run

        def snap() -> None:
            snapshot.update(take_snapshot(project, folder / "snapshot"))

        session = rp.run_bounded_process(
            agent.argv(prompt, "handoff"), project, SOURCE_SECONDS, env=rp._git_safe_env(project),
            progress_probe=probe("progress"), completion_probe=probe("acceptance"),
            probe_interval=PROBE_SECONDS, on_trigger=snap if plan["rule"]["trigger"] != "none" else None,
            **rule_arguments(plan["rule"]),
        )
        watch()
        edits()
        record = _session_record(session, agent, project, started_wall, "handoff", folder / "source.rollout.jsonl")
        record.update({
            "kind": "long_task_source",
            "source_id": source_id,
            "baseline_head": baseline_head,
            "recovery_order": entry["recovery_order"],
            "preflight_visible_user_skills": visible,
            "tracking_started_seconds": watch.tracking_started,
            "checkpoint_versions": watch.versions,
            "checkpoint_writes": rp._checkpoint_writes(project, started_wall),
            "edits": edits.versions,
            "edit_probe_errors": edits.errors,
            "signatures": signatures(edits.versions),
            "completion_seconds": session.get("first_verified_completion_seconds"),
            "snapshot": snapshot or None,
            "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        })
        record["invalid_reasons"] = source_problems(record)
        atomic_write(folder / "source.json", json.dumps(record, ensure_ascii=False, indent=2) + "\n")
        return record
    finally:
        _cleanup(temp)


def source_problems(record: Dict[str, object]) -> List[str]:
    """Why no recovery may start from this source's snapshot, if anything."""
    problems = []
    if record.get("log_missing"):
        problems.append("the source's session log was not found")
    taken = _when((record.get("snapshot") or {}).get("taken_at"))
    before = [fault for fault in record.get("machine_faults") or []
              if taken is None or (_when(fault.get("at")) or taken) <= taken]
    if before:
        problems.append("the source saw %d machine fault(s) before its snapshot" % len(before))
    if record.get("contamination"):
        problems.append("contaminated")
    if (record.get("session") or {}).get("snapshot_errors"):
        problems.append("the snapshot failed")
    return problems


def run_recovery(workdir: Path, source_id: str, arm: str,
                 agent_factory: Callable[[Dict[str, object]], object] = Agent) -> Dict[str, object]:
    """One recovery from a source's snapshot, timed to full acceptance or its budget."""
    plan = load_plan(workdir)
    entry = _source_entry(plan, source_id)
    folder = Path(workdir) / source_id
    source = json.loads((folder / "source.json").read_text(encoding="utf-8"))
    if not source.get("snapshot"):
        raise RuntimeError("source %s has no snapshot: it finished before the stop" % source_id)
    if source.get("invalid_reasons"):
        raise RuntimeError("no recovery from %s: %s" % (source_id, "; ".join(source["invalid_reasons"])))
    order = list(entry["recovery_order"])
    done = [name for name in order if (folder / ("recovery-%s.json" % name)).exists()]
    if arm in done:
        raise FileExistsError("the %s recovery of %s has already run" % (arm, source_id))
    if order[len(done)] != arm:
        raise RuntimeError("the plan runs %s's recoveries in the order %s" % (source_id, ", ".join(order)))
    agent = agent_factory(plan)

    temp = tempfile.mkdtemp(prefix="lt-")
    try:
        project = Path(temp) / "project"
        restored = restore_snapshot(folder / "snapshot", project, arm)
        prompt = (rp.FIXTURE / "prompt.md").read_text(encoding="utf-8")
        visible = agent.preflight(prompt, project, arm)
        started, started_wall = time.monotonic(), dt.datetime.now(dt.timezone.utc)
        edits = EditHistory(project, started)

        def probe(evaluator: str) -> Callable[[], bool]:
            def run() -> bool:
                edits()
                return rp._run_check(project, evaluator)
            return run

        session = rp.run_bounded_process(
            agent.argv(prompt, arm), project, RECOVERY_SECONDS, env=rp._git_safe_env(project),
            progress_probe=probe("progress"), completion_probe=probe("acceptance"),
            probe_interval=PROBE_SECONDS,
        )
        edits()
        final_checks = [rp._run_check(project, "acceptance")]
        failure = None
        if not final_checks[0]:
            failure = rp._check_output(project, "acceptance")
            final_checks += [rp._run_check(project, "acceptance") for _ in range(rp.FINAL_CHECK_RETRIES)]
        accepted = any(final_checks)
        record = _session_record(session, agent, project, started_wall, arm,
                                 folder / ("recovery-%s.rollout.jsonl" % arm))
        violations = rp.scope_violations(project, str(source["baseline_head"]))
        diff = rp.diff_evidence(project, str(source["baseline_head"]))
        patch = diff.pop("tracked_patch", "")
        if patch:
            (folder / ("recovery-%s.patch" % arm)).write_text(patch, encoding="utf-8")
        completion = session.get("first_verified_completion_seconds")
        if accepted and completion is None:
            completion = session.get("elapsed_seconds")
        record.update({
            "kind": "long_task_recovery",
            "source_id": source_id,
            "arm": arm,
            "position": len(done) + 1,
            "restored": restored,
            "preflight_visible_user_skills": visible,
            "package_content_after": rp.package_content(project),
            "edits": edits.versions,
            "edit_probe_errors": edits.errors,
            "signatures": signatures(edits.versions),
            "acceptance_passed": accepted,
            "final_checks": final_checks,
            "final_check_failure": failure,
            "completion_seconds": completion if accepted else None,
            "scope_violations": violations,
            "final_diff": diff,
            "within_budget": not session.get("timed_out"),
            "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        })
        expected_skills = ["agent-handoff"] if arm == "handoff" else []
        problems = []
        if visible != expected_skills:
            problems.append("skill preflight does not match the arm")
        if record["contamination"]:
            problems.append("contaminated")
        if session.get("process_tree_terminated") is False:
            problems.append("process_tree_not_terminated")
        if record["machine_faults"]:
            problems.append("the session saw %d machine fault(s)" % len(record["machine_faults"]))
        if record.get("log_missing"):
            problems.append("the session log was not found")
        if arm == "baseline" and source["snapshot"].get("handoff_md_tracked"):
            problems.append("the snapshot tracks HANDOFF.md, so the baseline saw it in git")
        record["invalid_reasons"] = problems
        record["primary_success"] = bool(accepted and not violations and record["within_budget"] and not problems)
        atomic_write(folder / ("recovery-%s.json" % arm), json.dumps(record, ensure_ascii=False, indent=2) + "\n")
        return record
    finally:
        _cleanup(temp)


def _cleanup(temp: str) -> None:
    try:
        rp._remove_tree(Path(temp))
    except OSError as exc:
        print("warning: left workspace %s in place (%s)" % (temp, exc), file=sys.stderr)


# -- calibration and the report --------------------------------------------------


def calibrate(fixture: str, light: bool = False) -> Dict[str, object]:
    """The fixture's evaluator check, then (unless light) the pilot's calibration, twice.

    `--light` runs only what reads no large generated input: the fixture's
    own evaluator check over every variant. The full calibration runs the
    public check on the initial, partial and reference states, and runs it a
    second time to see that it gives the same answer: on one machine the
    long check failed at random, with errors no code could produce.
    """
    rp.use_fixture(fixture)
    report: Dict[str, object] = {"fixture": fixture}
    builder = rp.FIXTURE / "build_evaluators.py"
    if builder.is_file():
        result = subprocess.run([sys.executable, str(builder), "--check"], capture_output=True, text=True)
        report["variants"] = {"passed": result.returncode == 0, "output": result.stdout + result.stderr}
    if not light:
        first, second = rp.calibrate(), rp.calibrate()
        report["calibration"] = first
        report["repeatable"] = _calibration_facts(first) == _calibration_facts(second)
        if builder.is_file() and "--public-stages" in builder.read_text(encoding="utf-8"):
            result = subprocess.run([sys.executable, str(builder), "--public-stages"], capture_output=True, text=True)
            report["public_stages"] = {"passed": result.returncode == 0, "output": result.stdout + result.stderr}
    report["passed"] = bool(report.get("variants", {"passed": True})["passed"]
                            and report.get("public_stages", {"passed": True})["passed"]
                            and (light or (report["calibration"]["calibration_passed"] and report["repeatable"])))
    return report


def _calibration_facts(calibration: Dict[str, object]) -> Dict[str, object]:
    return {variant: {key: facts.get(key) for key in ("progress", "acceptance", "public_tests")}
            for variant, facts in dict(calibration.get("variants") or {}).items()}


def report(workdir: Path) -> List[Dict[str, object]]:
    rows = []
    for folder in sorted(p for p in Path(workdir).iterdir() if (p / "source.json").is_file()):
        source = json.loads((folder / "source.json").read_text(encoding="utf-8"))
        row: Dict[str, object] = {
            "source": folder.name,
            "source_completion_seconds": source.get("completion_seconds"),
            "snapshot_seconds": (source.get("session") or {}).get("snapshot_seconds"),
            "source_signatures": source.get("signatures"),
        }
        for arm in ARMS:
            path = folder / ("recovery-%s.json" % arm)
            if not path.is_file():
                continue
            recovery = json.loads(path.read_text(encoding="utf-8"))
            log = recovery.get("log") or {}
            row[arm] = {
                "completion_seconds": recovery.get("completion_seconds"),
                "primary_success": recovery.get("primary_success"),
                "position": recovery.get("position"),
                "counts": log.get("counts"),
                "tokens": (log.get("tokens") or {}).get("total_tokens"),
                "signatures": recovery.get("signatures"),
                "invalid_reasons": recovery.get("invalid_reasons"),
            }
        rows.append(row)
    return rows


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    c = commands.add_parser("calibrate")
    c.add_argument("--fixture", required=True)
    c.add_argument("--light", action="store_true", help="only checks that read no large generated input")
    r = commands.add_parser("register")
    for name in ("--workdir", "--fixture", "--rule", "--model", "--cli-version", "--sources"):
        r.add_argument(name, required=True)
    r.add_argument("--effort", default="medium")
    r.add_argument("--power-mode", required=True, help="the machine's power mode for every session, e.g. balanced")
    r.add_argument("--seed", type=int, required=True)
    s = commands.add_parser("source")
    s.add_argument("--workdir", required=True)
    s.add_argument("--id", required=True)
    v = commands.add_parser("recover")
    v.add_argument("--workdir", required=True)
    v.add_argument("--id", required=True)
    v.add_argument("--arm", choices=ARMS, required=True)
    p = commands.add_parser("report")
    p.add_argument("--workdir", required=True)
    args = parser.parse_args(argv)

    if args.command == "calibrate":
        result = calibrate(args.fixture, light=args.light)
        print(json.dumps(result, indent=2))
        return 0 if result["passed"] else 1
    if args.command == "register":
        skills = [item for item in rp._skill_catalog(rp._codex_home()) if item[1] == "agent-handoff"]
        if len(skills) != 1:
            raise SystemExit("the installed agent-handoff Skill is required")
        plan = register(Path(args.workdir), args.fixture, args.rule, args.model, args.cli_version, args.effort,
                        [s.strip() for s in args.sources.split(",") if s.strip()], args.seed,
                        rp._sha256(skills[0][0]), power_mode=args.power_mode)
        print(json.dumps(plan, indent=2))
        return 0
    if args.command == "source":
        record = run_source(Path(args.workdir), args.id)
        print("source %s: completion %s s, snapshot at %s s" % (
            args.id, record.get("completion_seconds"), record["session"].get("snapshot_seconds")))
        return 0
    if args.command == "recover":
        record = run_recovery(Path(args.workdir), args.id, args.arm)
        print("recovery %s %s: accepted %s at %s s" % (
            args.id, args.arm, record["acceptance_passed"], record.get("completion_seconds")))
        return 0
    print(json.dumps(report(Path(args.workdir)), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
