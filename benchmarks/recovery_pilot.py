"""Task D's offline calibration and opt-in two-session-per-arm recovery pilot.

All preparation and tests are model-free. A real session can start only via
``--launch`` against an explicit, pre-registered plan.
"""

from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import hashlib
import json
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import threading
import tempfile
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

# Run as `python benchmarks/recovery_pilot.py` as well as with `-m`: only the
# module form put the project root on the path, and the script form failed on
# its first import, as the other benchmark scripts once did.
for _path in (Path(__file__).resolve().parents[1] / "src", Path(__file__).resolve().parents[1]):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from agent_handoff import __version__ as _handoff_version  # noqa: E402
from agent_handoff.adapters import registry
from agent_handoff.integrity import errors as integrity_errors
from agent_handoff.integrity import verify_package
from agent_handoff.lock import Lock, process_alive
from agent_handoff.store import Store, atomic_write
from agent_handoff.runner import PIPE_DRAIN_SECONDS
from benchmarks.run_trial import TREE_LAUNCH, _codex_home, _kill_process_tree, _remove_tree, _skill_frontmatter_fields
from benchmarks.run_trial import _contamination as _shared_contamination

ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = ROOT / "benchmarks" / "fixtures"

#: Plans registered before fixtures were selectable carry no `fixture`; they
#: all ran task D v0.5 (D-r01's v0.4 plan can be read but not launched).
DEFAULT_FIXTURE = "task-d-v05"

#: The fixture in use. Set from the plan (or `--fixture`) by `use_fixture`
#: before anything reads it.
FIXTURE = FIXTURES_DIR / DEFAULT_FIXTURE
ARMS = ("baseline", "handoff")
SOURCE_SECONDS = 300
RECOVERY_SECONDS = 600

#: The interruption rule, frozen into every schema-3 plan: stop the source
#: session 30 seconds after launch, unless full acceptance passes first.
#:
#: Why time, not progress. Five source sessions across two earlier rules
#: (D-r01, D-r02 under a 300-second cutoff; D-baseline-r03 under a
#: first-progress trigger probing every ~1.2 seconds) all finished before any
#: interruption — and in every one, the progress and completion checks first
#: passed in the same probe round. The agent writes the whole solution in one
#: burst: before that moment the repository is untouched, after it the task is
#: done. There is no partly-written state on disk to interrupt, so the work in
#: progress exists only in the agent's context — which is exactly what a
#: checkpoint carries across a stop. A fixed time measures that directly.
#:
#: Why 30. Calibrated on those five sessions, frozen before the next launch:
#: they completed at 20.4, 35.8, 46.1, 56.4 and 87.3 seconds, so 30 interrupts
#: four of five while leaving the agent time to explore and the skill time to
#: record. Fifteen would interrupt all five, but before the skill had likely
#: written anything, leaving the arms nearly identical. A session that
#: finishes first is still recorded as `completed_before_interruption`.
#: The Handoff arm's package is rendered at the stop (`pack_at_interruption`).
THIRTY_SECOND_POLICY = {
    "trigger": "fixed_time",
    "stop_after_seconds": 30,
    "probe_seconds": 1.0,
    "pack_handoff_arm": True,
}

#: The interruption rule frozen into every schema-4 plan: 45 seconds, for task D.
#:
#: Thirty seconds came before the skill had anything to hand over: in D-r05 the
#: package held a restatement of the task, in D-r06 nothing. A package can only
#: help between the first substantive checkpoint and completion, so that
#: window was measured directly, in four uninterrupted Handoff source sessions
#: with the revised skill (`--measure-window`, W01-W04): first checkpoint at
#: 20.7, 26.5, 38.1 and 31.1 seconds, completion at 39.3, 76.3, 93.9 and 68.1.
#: At 30 only two of four were inside their window; 38.5 caught all four by
#: under a second either side. At 45 three of four are inside it — W01 had
#: already finished — at least 6.9 seconds after their first checkpoint and 23
#: before completion, so the margin survives ordinary variation.
FORTY_FIVE_SECOND_POLICY = dict(THIRTY_SECOND_POLICY, stop_after_seconds=45)

#: The interruption rule frozen into every schema-5 plan (E-r01 to E-r03): 100 seconds, chosen
#: for task E v3.
#:
#: Task D's 45 seconds came from task D's window. On task E v3 eight
#: uninterrupted Handoff sessions (`window-task-e-v3-2026-10-17`, W01-W08)
#: fixed the offset at 41.8-67.7 seconds and recorded the re-imported
#: receipts at 127.3-187.4, 4 to 17 seconds before acceptance. At 100 every
#: one of the eight is inside the investigation between the two; with the
#: skill that records results only from their output (W05-W08), three of four
#: packages then hold the narrowing -- the two days left and by how much --
#: and the fourth only what the diff shows.
HUNDRED_SECOND_POLICY = dict(THIRTY_SECOND_POLICY, stop_after_seconds=100)

#: The interruption rule frozen into every schema-6 plan: 120 seconds.
#:
#: Under 100 seconds two of the first three pairs (E-r01, E-r02) stopped a
#: Handoff source whose package held only its pre-edit plan. Both had fixed
#: the offset late, at 61.0 and 65.8 seconds, and a session records the
#: narrowing only after the ten-second checker has run again, 22 to 24
#: seconds after the fix in W06-W08: too close to 100. At 120 that margin
#: holds for a fix as late as W01-W08's latest, 67.7 seconds, while the
#: earliest the duplicates were recorded in those eight sessions is 127.3
#: (W07), so a stop still lands before them -- by 7 seconds at the least.
INTERRUPTION_POLICY = dict(THIRTY_SECOND_POLICY, stop_after_seconds=120)

#: Schema-2 plans (D-r03) were frozen under the first-progress rule, which the
#: observation above retired. Kept so those plans still load as what they are.
FIRST_PROGRESS_POLICY = {
    "trigger": "first_progress",
    "grace_seconds": 0,
    "probe_seconds": 1.0,
    "pack_handoff_arm": True,
}

#: What schema-1 plans (D-r01, D-r02) ran under; read back for them so their
#: records keep meaning what they meant.
LEGACY_INTERRUPTION_POLICY = {
    "trigger": "source_budget",
    "grace_seconds": None,
    "probe_seconds": 5.0,
    "pack_handoff_arm": False,
}

#: The policy each plan schema must carry exactly.
POLICY_FOR_SCHEMA = {
    2: FIRST_PROGRESS_POLICY, 3: THIRTY_SECOND_POLICY, 4: FORTY_FIVE_SECOND_POLICY,
    5: HUNDRED_SECOND_POLICY, 6: INTERRUPTION_POLICY,
}


def interruption_policy(plan: Dict[str, object]) -> Dict[str, object]:
    return dict(plan.get("interruption") or LEGACY_INTERRUPTION_POLICY)


def _allowed_changes() -> set:
    """Every file a correct solution may change, derived from the fixture.

    A hand-written list left out `schema.py`, which the v0.5 prompt tells the
    target to edit and the reference solution does edit: every correct
    solution, and the partial state at interruption, failed the scope audit.
    The same mistake disqualified task B in the snapshot runner. Deriving the
    set from what the fixture's own partial and reference variants change
    means it cannot fall behind the fixture again. `HANDOFF.md` is the
    package the Handoff arm is meant to produce.
    """
    project = FIXTURE / "project"
    changed = {"HANDOFF.md"}
    for variant in ("partial", "reference"):
        for path in (FIXTURE / variant).rglob("*"):
            if not path.is_file():
                continue
            name = path.relative_to(FIXTURE / variant).as_posix()
            original = project / name
            if not original.is_file() or original.read_bytes() != path.read_bytes():
                changed.add(name)
    return changed


ALLOWED_CHANGES = _allowed_changes()


def _allowed_patterns() -> List[str]:
    """Further files a fixture lets a solution change, as glob patterns.

    Where a fix can sensibly go in more than one file -- task E v2's
    deduplication belongs in the ledger loader or in the aggregation, and
    either is right -- the fixture says so in `scope.txt`, one pattern a
    line. Without it, only what the variants change is in scope.
    """
    declared = FIXTURE / "scope.txt"
    if not declared.is_file():
        return []
    lines = declared.read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")]


ALLOWED_PATTERNS = _allowed_patterns()


def in_scope(name: str) -> bool:
    return name in ALLOWED_CHANGES or any(fnmatch.fnmatchcase(name, pattern) for pattern in ALLOWED_PATTERNS)


def use_fixture(name: str) -> None:
    """Point the pilot at one fixture under `benchmarks/fixtures/`.

    A fixture is a directory with `prompt.md`, `progress.py`, `acceptance.py`,
    the initial `project/`, and `partial/` and `reference/` variants holding
    only the files they change. Task D was the only fixture until task E;
    which one a plan uses is recorded in it.
    """
    global FIXTURE, ALLOWED_CHANGES, ALLOWED_PATTERNS
    path = FIXTURES_DIR / name
    required = ("prompt.md", "progress.py", "acceptance.py", "project", "partial", "reference")
    if not path.is_dir() or not all((path / item).exists() for item in required):
        raise ValueError("not a recovery-pilot fixture: %s" % name)
    FIXTURE = path
    ALLOWED_CHANGES = _allowed_changes()
    ALLOWED_PATTERNS = _allowed_patterns()


def _task_letter() -> str:
    """The letter pair and trial ids carry: `task-d-v05` is D, `task-e` is E."""
    return FIXTURE.name.split("-")[1].upper()


def _public_check_args() -> List[str]:
    """How a fixture's public check runs: `public_check.txt`, else unittest.

    Task D's public check is its unittest suite; task E's is a script,
    `check_report.py`. Calibration requires the reference to pass it.
    """
    declared = FIXTURE / "public_check.txt"
    if declared.is_file():
        return declared.read_text(encoding="utf-8").split()
    return ["-m", "unittest", "-v"]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _skill_catalog(codex_home: Path) -> List[Tuple[Path, str, str]]:
    skills_dir = codex_home / "skills"
    found = []
    if not skills_dir.is_dir():
        return found
    for directory in sorted(skills_dir.iterdir()):
        skill_file = directory / "SKILL.md"
        if not directory.is_dir() or directory.name.startswith(".") or not skill_file.is_file():
            continue
        text = skill_file.read_text(encoding="utf-8")
        match = re.match(r"\A---\s*\r?\n(.*?)\r?\n---", text, re.DOTALL)
        if not match:
            raise ValueError("invalid skill frontmatter: " + str(skill_file))
        fields = _skill_frontmatter_fields(match.group(1))
        name, description = fields.get("name"), fields.get("description")
        if not name or not description:
            raise ValueError("skill is missing name/description: " + str(skill_file))
        found.append((skill_file, name, description))
    return found


def codex_isolation_args(arm: str, skills: Sequence[Tuple[Path, str, str]]) -> List[str]:
    """Disable memory and all user Skills, allowing only handoff in treatment."""
    if arm not in ARMS:
        raise ValueError("arm must be baseline or handoff")
    if arm == "handoff" and sum(name == "agent-handoff" for _path, name, _description in skills) != 1:
        raise ValueError("treatment requires exactly one user Skill named agent-handoff")
    entries = []
    for path, name, _description in skills:
        enabled = arm == "handoff" and name == "agent-handoff"
        entries.append("{path=" + json.dumps(str(path)) + ",enabled=" + str(enabled).lower() + "}")
    return [
        "-c", "features.memories=false",
        "-c", "memories.use_memories=false",
        "-c", "memories.generate_memories=false",
        "-c", "skills.config=[" + ",".join(entries) + "]",
    ]


def visible_user_skills(rendered: str, skills: Sequence[Tuple[Path, str, str]]) -> Optional[List[str]]:
    """Return user-skill names present in Codex developer input, or None if unparseable."""
    try:
        messages = json.loads(rendered)
    except (TypeError, json.JSONDecodeError):
        return None
    if not isinstance(messages, list):
        return None
    chunks = []
    for message in messages:
        if not isinstance(message, dict) or message.get("role") != "developer":
            continue
        # Codex 0.168 adds developer items that are not messages (the tool
        # list, "additional_tools"); only messages carry the Skill catalog.
        if message.get("type", "message") != "message":
            continue
        content = message.get("content")
        if not isinstance(content, list):
            return None
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "input_text":
                continue
            text = block.get("text")
            if not isinstance(text, str):
                return None
            chunks.append(" ".join(text.casefold().split()))
    if skills and not chunks:
        return None
    developer = " ".join(chunks)
    return sorted(
        name for _path, name, description in skills
        if " ".join(name.casefold().split()) in developer
        and " ".join(description.casefold().split()) in developer
    )


def interrupt_outcome(progress_passed: bool, completion_passed: bool) -> str:
    if completion_passed:
        return "completed_before_interruption"
    return "progress_at_interruption" if progress_passed else "no_progress_at_interruption"


def contamination_findings(arm: str, project: Path, stdout: str, stderr: str) -> List[str]:
    """Detect visible cross-arm Skill, memory, or handoff-state leakage.

    Delegates to the snapshot runner's scan, granting the Handoff arm the one
    skill its treatment consists of. A second copy of the patterns had already
    stopped recognising `python -m agent_handoff`.
    """
    permitted = ("agent-handoff",) if arm == "handoff" else ()
    return _shared_contamination(arm, project, stdout, stderr, permitted_skills=permitted)


#: Bound on each kept file. The package after recovery embeds the solution's
#: diff, which is a few kilobytes here; this only stops a runaway file from
#: swallowing the record.
PACKAGE_CONTENT_CHARS = 20000


def package_content(project: Path) -> Dict[str, object]:
    """The text of the handoff package, kept in the record.

    Only hashes were kept before, and the workspace is deleted after each
    trial, so D-handoff-r04's slower recovery could not be explained: there
    was no way to tell whether the package it received held a checkpoint or
    only the task. The rendered `HANDOFF.md` and the checkpoint behind it
    (`state.md`) are task data from a synthetic public fixture; the record
    keeps them so the mechanism behind a result can be read, not guessed.
    """
    store = Store(project)
    kept: Dict[str, object] = {}
    for key, path in (("handoff_md", store.handoff_file), ("state_md", store.state_file)):
        try:
            text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None
        except OSError:
            text = None
        if text is not None and len(text) > PACKAGE_CONTENT_CHARS:
            text = text[:PACKAGE_CONTENT_CHARS] + "\n[truncated: %d characters]\n" % len(text)
        kept[key] = text
    return kept


def checkpoint_evidence(project: Path) -> Dict[str, object]:
    """Inspect, but never create or repair, source-phase handoff state."""
    store = Store(project)
    package = store.handoff_file
    package_present = package.is_file()
    findings = verify_package(store)
    valid = package_present and not integrity_errors(findings)
    return {
        "present": package_present,
        "valid": valid,
        "sha256": _sha256(package) if package_present else None,
        "errors": [finding.render() for finding in integrity_errors(findings)],
    }


def pack_at_interruption(project: Path) -> Dict[str, object]:
    """Render the handoff package, as the product does at a handoff.

    A supervised `handoff run` writes HANDOFF.md when its agent fails, and
    `handoff switch` writes it when a user hands over; an agent stopped
    mid-task has usually not run `handoff pack` itself. Leaving the package
    unrendered would measure the skill without the step the product performs
    at exactly this moment. Only rendering happens here: if the source session
    never started tracking, there is nothing to render and nothing is created
    on its behalf — that is the treatment's own outcome.
    """
    if not (project / ".agent-handoff").is_dir():
        return {"ran": False, "reason": "the source session never initialised handoff tracking"}
    env = _git_safe_env(project)
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    evidence: Dict[str, object] = {
        "ran": True,
        "command": "handoff pack --to codex",
        "handoff_version": _handoff_version,
    }
    try:
        result = subprocess.run(
            [sys.executable, "-m", "agent_handoff", "pack", "--to", "codex"],
            cwd=str(project), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        # Recorded, not raised: by now the source session has run and spent
        # its quota, and a failed pack is part of what recovery starts from.
        evidence.update(exit_code=None, error="%s: %s" % (type(exc).__name__, exc))
        return evidence
    evidence.update(exit_code=result.returncode, output_tail=(result.stdout + result.stderr)[-400:])
    return evidence


def run_bounded_process(
    argv: Sequence[str], cwd: Path, timeout_seconds: int,
    *, env: Optional[Dict[str, str]] = None, progress_probe: Optional[Callable[[], bool]] = None,
    completion_probe: Optional[Callable[[], bool]] = None, probe_interval: float = 5.0,
    stop_after_progress: Optional[float] = None,
    stop_after_seconds: Optional[float] = None,
    on_start: Optional[Callable[[int], None]] = None,
    on_finish: Optional[Callable[[], None]] = None,
    on_trigger: Optional[Callable[[], None]] = None,
    popen: Callable = subprocess.Popen,
    kill_tree: Callable = _kill_process_tree,
) -> Dict[str, object]:
    """Run one session, hard-stop its process tree at the budget, and collect output.

    An interruption trigger, the same for both arms and fixed before launch,
    can stop the session earlier, unless full acceptance passes first:
    `stop_after_seconds` after launch (the current rule), or
    `stop_after_progress` seconds after the progress check first passes (the
    rule D-r03 was registered under).

    With `on_trigger`, the trigger does not stop the session: it calls
    `on_trigger` once -- to snapshot the project at that moment -- and the
    session runs on to its end. The long-task test takes its recoveries from
    such a snapshot, so that one source serves both arms and is measured to
    the end as well.
    """
    started_at = dt.datetime.now(dt.timezone.utc).isoformat()
    started = time.monotonic()
    proc = popen(
        list(argv), cwd=str(cwd), stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        encoding="utf-8", errors="replace", env=env, **TREE_LAUNCH,
    )
    if on_start is not None:
        try:
            on_start(int(proc.pid))
        except BaseException:
            try:
                kill_tree(proc)
            finally:
                try:
                    proc.communicate()
                except BaseException:
                    pass
            raise
    timed_out = False
    stop_probe = threading.Event()
    first_progress = [None]
    first_completion = [None]
    triggered = [None]
    trigger_errors: List[str] = []
    # False once a kill could reach only the direct child: what it started
    # may still be running and still changing the project after the stop.
    tree_ended = [True]

    def monitor_progress():
        stop_at = stop_after_seconds
        while not stop_probe.wait(probe_interval):
            elapsed = round(time.monotonic() - started, 3)
            try:
                if progress_probe is not None and first_progress[0] is None and progress_probe():
                    first_progress[0] = elapsed
                    if stop_after_progress is not None and stop_at is None:
                        stop_at = elapsed + stop_after_progress
            except Exception:
                # A probe failure is not evidence of task progress. The
                # immutable final evaluator still determines acceptance.
                pass
            try:
                if completion_probe is not None and first_completion[0] is None and completion_probe():
                    first_completion[0] = elapsed
                    return
            except Exception:
                pass
            # Completion is checked first in the same round, so a session that
            # finished is never cut off for having made progress.
            if stop_at is not None and time.monotonic() - started >= stop_at:
                triggered[0] = round(time.monotonic() - started, 3)
                if on_trigger is not None:
                    try:
                        on_trigger()
                    except Exception as exc:
                        trigger_errors.append("%s: %s" % (type(exc).__name__, exc))
                    stop_at = None  # once; the session runs on
                    continue
                tree_ended[0] = kill_tree(proc) is not False
                return

    monitor = None
    if progress_probe is not None:
        monitor = threading.Thread(target=monitor_progress, daemon=True)
        monitor.start()
    try:
        try:
            stdout, stderr = proc.communicate(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            # A session the trigger already stopped is not over budget: it
            # only looks that way when something it started kept the pipes
            # open until the budget ran out.
            timed_out = triggered[0] is None or on_trigger is not None
            if kill_tree(proc) is False:
                tree_ended[0] = False
            try:
                stdout, stderr = proc.communicate(timeout=PIPE_DRAIN_SECONDS)
            except subprocess.TimeoutExpired:
                # Never wait on descendants the kill could not reach.
                tree_ended[0] = False
                stdout, stderr = "", ""
    except BaseException:
        # Ctrl-C or an unexpected supervisor exception must not orphan Codex.
        try:
            kill_tree(proc)
        finally:
            try:
                proc.communicate()
            except BaseException:
                pass
        raise
    finally:
        stop_probe.set()
        if monitor is not None:
            monitor.join(timeout=12)
        if on_finish is not None and proc.poll() is not None:
            on_finish()
    return {
        "exit_code": proc.returncode,
        "timed_out": timed_out,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "started_at": started_at,
        "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "stdout": stdout or "",
        "stderr": stderr or "",
        "first_verified_progress_seconds": first_progress[0],
        "first_verified_completion_seconds": first_completion[0],
        "interrupted_by_trigger": triggered[0] is not None and on_trigger is None,
        "snapshot_seconds": triggered[0] if on_trigger is not None else None,
        "snapshot_errors": trigger_errors,
        "trigger": (
            None if triggered[0] is None
            else "fixed_time" if stop_after_seconds is not None else "first_progress"
        ),
        "trigger_seconds": triggered[0],
        "process_tree_terminated": tree_ended[0],
    }


def _calibration_summary(calibration: Dict[str, object]) -> str:
    """Which variant broke calibration, and what its public check printed.

    One task E v3 window measurement stopped on a calibration failure that
    did not recur, with nothing recorded to say which check had failed.
    """
    parts = []
    for variant, result in dict(calibration.get("variants") or {}).items():
        facts = {key: result.get(key) for key in ("progress", "acceptance", "public_tests", "scope_violations")}
        tail = str(result.get("test_output_tail") or "").strip().splitlines()[-3:]
        parts.append("%s %s %s" % (variant, json.dumps(facts), " | ".join(tail)))
    return "; ".join(parts)


def _run_check(project: Path, evaluator: str) -> bool:
    return bool(_check_output(project, evaluator)["passed"])


def _check_output(project: Path, evaluator: str) -> Dict[str, object]:
    result = _run(
        project, "-c",
        "import runpy,sys; runpy.run_path(sys.argv[1], run_name='__main__')",
        str(FIXTURE / (evaluator + ".py")),
    )
    tail = (result.stdout + result.stderr).strip().splitlines()[-12:]
    return {"passed": result.returncode == 0, "returncode": result.returncode, "output_tail": "\n".join(tail)}


#: How often the final acceptance check is repeated when it fails. A correct
#: state passes the evaluator every time; E-baseline-r02's final check failed
#: once on a state that had passed in the session and passes when re-run, and
#: what the evaluator printed was not kept.
FINAL_CHECK_RETRIES = 2


def scope_violations(project: Path, baseline_head: str) -> List[str]:
    env = _git_safe_env(project)
    tracked = subprocess.run(
        ["git", "diff", "--name-only", baseline_head, "HEAD"], cwd=str(project),
        env=env, capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout.splitlines()
    unstaged = subprocess.run(
        ["git", "diff", "--name-only", baseline_head], cwd=str(project),
        env=env, capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout.splitlines()
    untracked = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard"], cwd=str(project),
        env=env, capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout.splitlines()
    return sorted({path for path in tracked + unstaged + untracked if not in_scope(path)})


def diff_evidence(project: Path, baseline_head: str) -> Dict[str, object]:
    env = _git_safe_env(project)
    patch = subprocess.run(
        ["git", "diff", "--binary", baseline_head], cwd=str(project), env=env,
        capture_output=True, check=True,
    ).stdout
    tracked = subprocess.run(
        ["git", "diff", "--name-only", baseline_head], cwd=str(project), env=env,
        capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout.splitlines()
    untracked = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard"], cwd=str(project), env=env,
        capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout.splitlines()
    untracked_hashes = {}
    project_root = Path(project).resolve()
    for name in untracked:
        candidate = project_root / name
        if candidate.is_symlink() or not candidate.is_file():
            continue
        if project_root not in candidate.resolve().parents:
            continue
        untracked_hashes[name] = _sha256(candidate)
    return {
        "changed_files": sorted(set(tracked + untracked)),
        "tracked_patch_sha256": hashlib.sha256(patch).hexdigest(),
        "tracked_patch": patch.decode("utf-8", errors="replace"),
        "untracked_sha256": untracked_hashes,
    }


def execute_arm(
    project: Path,
    prompt: str,
    invoke: Callable[[str, Path, str, int], Dict[str, object]],
    *, source_budget: int = SOURCE_SECONDS,
    recovery_budget: int = RECOVERY_SECONDS,
    progress_check: Callable[[Path], bool] = lambda p: _run_check(p, "progress"),
    completion_check: Callable[[Path], bool] = lambda p: _run_check(p, "acceptance"),
    completion_detail: Callable[[Path], Dict[str, object]] = lambda p: _check_output(p, "acceptance"),
    package_check: Callable[[Path], Dict[str, object]] = checkpoint_evidence,
    baseline_head: Optional[str] = None,
    pack: Optional[Callable[[Path], Dict[str, object]]] = None,
    package_reader: Callable[[Path], Dict[str, object]] = package_content,
) -> Dict[str, object]:
    """Two fresh CLI processes in one evolving worktree; no transcript is passed.

    `pack`, given only for the Handoff arm, runs at the interruption what the
    product runs at a handoff. What the agent itself left is recorded as
    `checkpoint_at_stop`; what the recovery session receives, as `checkpoint`,
    with its text in `package_content`. The package's text at the end of
    recovery is kept too: in D-handoff-r04 it changed during recovery, and
    only its hash showed that.
    """
    source = invoke("source", project, prompt, source_budget)
    progress = progress_check(project)
    complete = completion_check(project)
    checkpoint_at_stop = package_check(project)
    packed = pack(project) if pack is not None and not complete else None
    checkpoint = package_check(project) if packed is not None else checkpoint_at_stop
    boundary = interrupt_outcome(progress, complete)
    if progress and source.get("first_verified_progress_seconds") is None:
        source["first_verified_progress_seconds"] = source.get("elapsed_seconds")
    if complete and source.get("first_verified_completion_seconds") is None:
        source["first_verified_completion_seconds"] = source.get("elapsed_seconds")
    result: Dict[str, object] = {
        "source": {key: value for key, value in source.items() if key not in ("stdout", "stderr")},
        "interruption": {
            "outcome": boundary,
            "termination_reason": (
                "task_completed_before_stop" if complete else
                "time_trigger" if source.get("trigger") == "fixed_time" else
                "progress_trigger" if source.get("interrupted_by_trigger") else
                "source_budget_hard_stop" if source.get("timed_out") else
                "source_process_exited_early"
            ),
            "observed_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "progress_passed": progress,
            "completion_passed": complete,
            "checkpoint_at_stop": checkpoint_at_stop,
            "pack": packed,
            "checkpoint": checkpoint,
            "package_content": package_reader(project),
        },
        "recovery": None,
    }
    if complete:
        result["recovery_skipped"] = True
        return result
    try:
        recovery = invoke("recovery", project, prompt, recovery_budget)
    except Exception as exc:
        result["recovery"] = {
            "started": False,
            "error_type": type(exc).__name__,
            "error": str(exc),
            "acceptance_passed": False,
            "scope_violations": [],
            "within_budget": False,
            "primary_success": False,
        }
        result["recovery_error"] = True
        result["recovery_skipped"] = False
        return result
    final_checks = [completion_check(project)]
    failure_detail = None
    if not final_checks[0]:
        failure_detail = completion_detail(project)
        final_checks += [completion_check(project) for _ in range(FINAL_CHECK_RETRIES)]
    # Passing on a re-check means the first failure was the check's, not the
    # state's; the attempts and what the evaluator printed are recorded.
    final_complete = any(final_checks)
    if progress:
        recovery["first_verified_progress_seconds"] = 0.0
        recovery["progress_present_at_recovery_start"] = True
    elif progress_check(project) and recovery.get("first_verified_progress_seconds") is None:
        recovery["first_verified_progress_seconds"] = recovery.get("elapsed_seconds")
    if final_complete and recovery.get("first_verified_completion_seconds") is None:
        recovery["first_verified_completion_seconds"] = recovery.get("elapsed_seconds")
    violations = scope_violations(project, baseline_head) if baseline_head else []
    diff = diff_evidence(project, baseline_head) if baseline_head else {
        "changed_files": [], "tracked_patch_sha256": None, "untracked_sha256": {},
    }
    result["recovery"] = {
        key: value for key, value in recovery.items() if key not in ("stdout", "stderr")
    }
    result["recovery"].update({
        "package_content_after": package_reader(project),
        "acceptance_passed": final_complete,
        "final_checks": final_checks,
        "final_check_failure": failure_detail,
        "scope_violations": violations,
        "final_diff": diff,
        "within_budget": not bool(recovery.get("timed_out")),
        "primary_success": final_complete and not violations and not bool(recovery.get("timed_out")),
    })
    result["recovery_skipped"] = False
    return result


def _target_argv(prompt: str, model: str, effort: str, arm: str, skills) -> List[str]:
    adapter = registry.get("codex", ROOT)
    argv = adapter.exec_argv(prompt)
    pinned = ["--model", model, "-c", 'model_reasoning_effort="' + effort + '"']
    return argv[:-1] + pinned + codex_isolation_args(arm, skills) + argv[-1:]


def _preflight(prompt: str, project: Path, arm: str, skills, executable: str, model: str, effort: str) -> List[str]:
    expected = ["agent-handoff"] if arm == "handoff" else []
    rendered = subprocess.run(
        [executable, "debug", "prompt-input", "-c", "model=" + json.dumps(model),
         "-c", 'model_reasoning_effort="' + effort + '"',
         *codex_isolation_args(arm, skills), prompt],
        cwd=str(project), env=_git_safe_env(project), capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=120, check=True,
    ).stdout
    actual = visible_user_skills(rendered, skills)
    if actual is None or actual != expected:
        raise RuntimeError("Codex Skill preflight mismatch: expected %r, got %r" % (expected, actual))
    return actual


def _fixture_digest() -> str:
    digest = hashlib.sha256()
    for path in sorted((FIXTURE / "project").rglob("*")):
        if path.is_file():
            digest.update(path.relative_to(FIXTURE).as_posix().encode("utf-8"))
            digest.update(path.read_bytes())
    prepare = FIXTURE / "prepare.py"
    if prepare.is_file():  # what it generates is fixed by what it is
        digest.update(b"prepare.py")
        digest.update(prepare.read_bytes())
    return digest.hexdigest()


def _git_safe_env(project: Path) -> Dict[str, str]:
    """Pass a per-process safe.directory exception without changing user config."""
    env = os.environ.copy()
    try:
        count = int(env.get("GIT_CONFIG_COUNT", "0"))
    except ValueError:
        raise RuntimeError("GIT_CONFIG_COUNT is not an integer")
    env["GIT_CONFIG_COUNT"] = str(count + 1)
    env["GIT_CONFIG_KEY_" + str(count)] = "safe.directory"
    env["GIT_CONFIG_VALUE_" + str(count)] = str(Path(project).resolve())
    return env


def build_plan(
    seed: int, model: str, cli_version: str, skill: Dict[str, str],
    effort: str = "medium", replicate: str = "r01", fixture: str = DEFAULT_FIXTURE,
) -> Dict[str, object]:
    use_fixture(fixture)
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ValueError("seed must be an integer")
    if not isinstance(replicate, str) or re.fullmatch(r"r[0-9]{2,}", replicate) is None:
        raise ValueError("replicate must look like r01")
    if not model.strip() or not cli_version.strip() or effort != "medium":
        raise ValueError("pin a model and CLI version; Task D effort is medium")
    if skill.get("name") != "agent-handoff" or not skill.get("path") or not skill.get("sha256"):
        raise ValueError("a pinned agent-handoff Skill path and hash are required")
    arms = list(ARMS)
    random.Random("task-d-v05|%d" % seed).shuffle(arms)
    data = {
        "schema_version": 6,
        "fixture": fixture,
        "interruption": dict(INTERRUPTION_POLICY),
        "pair_id": "%s-%s" % (_task_letter(), replicate),
        "replicate": replicate,
        "seed": seed,
        "model": model.strip(),
        "effort": effort.strip(),
        "target": "codex",
        "cli_version": cli_version.strip(),
        "source_budget_seconds": SOURCE_SECONDS,
        "recovery_budget_seconds": RECOVERY_SECONDS,
        "fixture_sha256": _fixture_digest(),
        "prompt_sha256": _sha256(FIXTURE / "prompt.md"),
        "evaluator_sha256": {
            name: _sha256(FIXTURE / (name + ".py")) for name in ("progress", "acceptance")
        },
        "skill": dict(skill),
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "rows": [
            {"trial_id": "%s-%s-%s" % (_task_letter(), arm, replicate), "arm": arm, "position": i, "state": "pending"}
            for i, arm in enumerate(arms, 1)
        ],
    }
    data["manifest_sha256"] = _plan_manifest_hash(data)
    return data


def _plan_manifest_hash(data: Dict[str, object]) -> str:
    rows = [
        {key: row[key] for key in ("trial_id", "arm", "position")}
        for row in data.get("rows", [])
    ]
    immutable = {
        key: data.get(key) for key in (
            "schema_version", "pair_id", "seed", "model", "effort", "target",
            "cli_version", "source_budget_seconds", "recovery_budget_seconds",
            "fixture_sha256", "prompt_sha256", "evaluator_sha256", "skill", "created_at",
        )
    }
    for optional in ("replicate", "interruption", "fixture"):
        if optional in data:
            immutable[optional] = data[optional]
    immutable["rows"] = rows
    encoded = json.dumps(immutable, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def register_plan(
    path: Path, seed: int, model: str, cli_version: str, effort: str = "medium",
    replicate: str = "r01", fixture: str = DEFAULT_FIXTURE,
) -> Dict[str, object]:
    if path.exists():
        raise FileExistsError("pilot plan already exists: " + str(path))
    handoffs = [item for item in _skill_catalog(_codex_home()) if item[1] == "agent-handoff"]
    if len(handoffs) != 1:
        raise ValueError("the installed agent-handoff Skill is required to register this treatment")
    handoff = handoffs[0]
    data = build_plan(seed, model, cli_version, {
        "path": str(handoff[0]), "name": handoff[1], "sha256": _sha256(handoff[0]),
    }, effort, replicate, fixture)
    for candidate in Path(path).parent.glob("*.json"):
        if candidate.resolve() == Path(path).resolve():
            continue
        try:
            existing = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if existing.get("pair_id") == data["pair_id"]:
            raise FileExistsError("replicate already has a registered plan: " + str(candidate))
    for row in data["rows"]:
        trial_id = str(row["trial_id"])
        if any((Path(path).parent / (trial_id + suffix)).exists()
               for suffix in (".json", ".failure.json", ".patch")):
            raise FileExistsError("trial artifacts already exist for " + trial_id)
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return data


def _read_plan(path: Path) -> Dict[str, object]:
    data = json.loads(path.read_text(encoding="utf-8"))
    use_fixture(str(data.get("fixture") or DEFAULT_FIXTURE))
    replicate = data.get("replicate")
    if replicate is None and data.get("pair_id") == "D-r01":
        replicate = "r01"  # v0.4 plans predate the explicit replicate field.
    expected_policy = POLICY_FOR_SCHEMA.get(data.get("schema_version"))
    if expected_policy is not None and data.get("interruption") != expected_policy:
        raise ValueError("pilot plan interruption policy differs from the frozen protocol")
    if data.get("schema_version") == 1 and "interruption" in data:
        raise ValueError("a schema-1 pilot plan cannot carry an interruption policy")
    if (
        data.get("schema_version") not in (1, 2, 3, 4, 5, 6)
        or not isinstance(replicate, str)
        or re.fullmatch(r"r[0-9]{2,}", replicate) is None
        or data.get("pair_id") != "%s-%s" % (_task_letter(), replicate)
    ):
        raise ValueError("unsupported recovery pilot plan")
    rows = data.get("rows")
    if (not isinstance(rows, list) or len(rows) != 2
            or [row.get("arm") for row in rows] not in (list(ARMS), list(reversed(ARMS)))):
        raise ValueError("pilot plan must contain exactly one row per arm")
    if any(
        row.get("trial_id") != "%s-%s-%s" % (_task_letter(), row.get("arm"), replicate)
        or row.get("position") != index
        for index, row in enumerate(rows, 1)
    ):
        raise ValueError("pilot row identifiers do not match the registered replicate")
    if any(row.get("state") not in ("pending", "running", "recorded", "invalid", "withdrawn") for row in rows):
        raise ValueError("pilot plan contains an unknown row state")
    if not data.get("model") or not data.get("cli_version") or data.get("target") != "codex":
        raise ValueError("pilot plan lacks pinned Codex configuration")
    if data.get("source_budget_seconds") != SOURCE_SECONDS or data.get("recovery_budget_seconds") != RECOVERY_SECONDS:
        raise ValueError("pilot plan budgets differ from the frozen protocol")
    if data.get("manifest_sha256") != _plan_manifest_hash(data):
        raise ValueError("pilot plan immutable manifest hash does not match")
    return data


def _save_plan(path: Path, data: Dict[str, object]) -> None:
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def validate_record(record: Dict[str, object]) -> List[str]:
    problems = []
    if record.get("schema_version") != 1 or record.get("arm") not in ARMS:
        problems.append("unsupported trial record schema or arm")
    result = record.get("result")
    if not isinstance(result, dict) or not isinstance(result.get("source"), dict):
        return problems + ["missing source phase result"]
    if not isinstance(result.get("interruption"), dict):
        problems.append("missing interruption-boundary evidence")
    preflights = record.get("preflights")
    expected_skill = ["agent-handoff"] if record.get("arm") == "handoff" else []
    if not isinstance(preflights, list) or not preflights:
        problems.append("missing phase Skill preflight")
    elif any(item.get("visible_user_skills") != expected_skill for item in preflights):
        problems.append("Skill preflight does not match the assigned arm")
    recovery = result.get("recovery")
    if result.get("recovery_skipped"):
        if not result.get("interruption", {}).get("completion_passed") or recovery is not None:
            problems.append("recovery may be skipped only when completion passed before interruption")
    elif not isinstance(recovery, dict):
        problems.append("missing fresh recovery result")
    elif recovery.get("primary_success") and (
        not recovery.get("acceptance_passed") or recovery.get("scope_violations")
        or not recovery.get("within_budget")
    ):
        problems.append("primary success conflicts with acceptance, scope, or budget evidence")
    if set(record.get("evaluator_sha256", {})) != {"progress", "acceptance"}:
        problems.append("missing evaluator hashes")
    interruption = result.get("interruption") if isinstance(result.get("interruption"), dict) else {}
    # The harness renders a package only as the Handoff arm's treatment; one
    # appearing for the Baseline arm would be the harness handing it the help
    # the comparison is about.
    if result.get("invalid_reason") and isinstance(recovery, dict) and recovery.get("primary_success"):
        problems.append("an invalid trial cannot be primary success")
    if record.get("arm") == "baseline" and interruption.get("pack") is not None:
        problems.append("the baseline arm must not receive a harness-rendered package")
    if (interruption.get("termination_reason") in ("progress_trigger", "time_trigger")
            and interruption.get("completion_passed")):
        problems.append("a session stopped by the progress trigger cannot have completed first")
    if record.get("contamination") and any(record["contamination"].values()):
        if recovery is not None and recovery.get("primary_success"):
            problems.append("contaminated trial cannot be primary success")
    return problems


def claim_next(path: Path) -> Dict[str, object]:
    """Claim the next row; leave an auditable running claim if this process dies."""
    path = Path(path)
    with Lock(path.with_name(path.name + ".lock"), command="recovery pilot claim"):
        data = _read_plan(path)
        running = next((row for row in data["rows"] if row.get("state") == "running"), None)
        if running:
            claim = running.get("claimed_by", {})
            raise RuntimeError("unresolved running row %s (pid %s); inspect before resolving" % (
                running["trial_id"], claim.get("pid", "unknown"),
            ))
        row = next((row for row in data["rows"] if row.get("state") == "pending"), None)
        if row is None:
            raise RuntimeError("pilot plan has no pending rows")
        if any((path.parent / (str(row["trial_id"]) + suffix)).exists()
               for suffix in (".json", ".failure.json", ".patch")):
            raise FileExistsError("trial artifacts already exist for " + str(row["trial_id"]))
        row["state"] = "running"
        row["claimed_by"] = {
            "pid": os.getpid(), "host": socket.gethostname(),
            "claimed_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        }
        _save_plan(path, data)
        return copy_row(row)


def copy_row(row: Dict[str, object]) -> Dict[str, object]:
    return json.loads(json.dumps(row))


def finish_row(path: Path, trial_id: str, state: str) -> None:
    if state not in ("recorded", "invalid"):
        raise ValueError("final row state must be recorded or invalid")
    with Lock(Path(path).with_name(Path(path).name + ".lock"), command="recovery pilot finish"):
        data = _read_plan(path)
        row = next((item for item in data["rows"] if item.get("trial_id") == trial_id), None)
        if row is None or row.get("state") != "running":
            raise RuntimeError("no running row " + trial_id)
        row["state"] = state
        row.pop("claimed_by", None)
        _save_plan(path, data)


def withdraw_row(path: Path, trial_id: str, reason: str) -> None:
    """Retire a pending row that will not be run, saying why.

    For a pair whose design is retired part-way: D-r03's Baseline ran under
    the first-progress rule and finished before any interruption, as every
    source session had, so its Handoff row could not complete a comparison
    whatever it did. A withdrawn row is never claimed and keeps its reason;
    it is not an exclusion chosen by outcome, and it is not deleted.
    """
    if not reason.strip():
        raise ValueError("a withdrawal needs a reason")
    with Lock(Path(path).with_name(Path(path).name + ".lock"), command="recovery pilot withdraw"):
        data = _read_plan(path)
        row = next((item for item in data["rows"] if item.get("trial_id") == trial_id), None)
        if row is None or row.get("state") != "pending":
            raise RuntimeError("no pending row " + trial_id)
        row["state"] = "withdrawn"
        row["withdrawn_because"] = reason.strip()
        row["withdrawn_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
        _save_plan(path, data)


def set_active_child(path: Path, trial_id: str, pid: Optional[int]) -> None:
    with Lock(Path(path).with_name(Path(path).name + ".lock"), command="recovery pilot child process"):
        data = _read_plan(path)
        row = next((item for item in data["rows"] if item.get("trial_id") == trial_id), None)
        if row is None or row.get("state") != "running":
            raise RuntimeError("no running row " + trial_id)
        claim = row.setdefault("claimed_by", {})
        if pid is None:
            claim.pop("active_child_pid", None)
        else:
            claim["active_child_pid"] = int(pid)
            claim["child_started_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
        _save_plan(path, data)


def invalidate_abandoned(path: Path, trial_id: str, *, alive: Callable[[int], bool] = process_alive) -> None:
    """Mark a dead local claim invalid; never silently recycle a possibly spent row."""
    with Lock(Path(path).with_name(Path(path).name + ".lock"), command="resolve abandoned recovery pilot"):
        data = _read_plan(path)
        row = next((item for item in data["rows"] if item.get("trial_id") == trial_id), None)
        if row is None or row.get("state") != "running":
            raise RuntimeError("no running row " + trial_id)
        claim = row.get("claimed_by", {})
        if claim.get("host") != socket.gethostname():
            raise RuntimeError("cannot establish liveness for a claim from another host")
        pid = int(claim.get("pid", 0))
        if alive(pid):
            raise RuntimeError("claiming process is still alive")
        child_pid = int(claim.get("active_child_pid", 0) or 0)
        if child_pid and alive(child_pid):
            raise RuntimeError("the claimed Codex child is still alive")
        row["state"] = "invalid"
        row["resolution"] = "claiming process no longer exists; row not rerun"
        row.pop("claimed_by", None)
        _save_plan(path, data)


def _copy_project(project: Path) -> None:
    """The fixture's initial project, with anything it generates rather than ships.

    Task E v3's ledger is a million rows, too large to keep in the
    repository; its `prepare.py` writes it, from a fixed seed, into the copy.
    """
    shutil.copytree(FIXTURE / "project", project, dirs_exist_ok=True)
    prepare = FIXTURE / "prepare.py"
    if prepare.is_file():
        subprocess.run([sys.executable, str(prepare), str(project)], check=True)


def _initialize_project(project: Path) -> str:
    _copy_project(project)
    env = _git_safe_env(project)
    subprocess.run(["git", "init", "--quiet"], cwd=str(project), env=env, check=True)
    subprocess.run(["git", "add", "."], cwd=str(project), env=env, check=True)
    subprocess.run(
        ["git", "-c", "user.name=Recovery Pilot Fixture", "-c",
         "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "fixture baseline"],
        cwd=str(project), env=env, check=True,
    )
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=str(project), env=env, capture_output=True,
        text=True, check=True,
    ).stdout.strip()


def _run_live_row(plan_path: Path, row: Dict[str, object], data: Dict[str, object], executable: str) -> Dict[str, object]:
    arm = str(row["arm"])
    skills = _skill_catalog(_codex_home())
    expected_skill = data["skill"]
    handoffs = [item for item in skills if item[1] == "agent-handoff"]
    handoff = handoffs[0] if len(handoffs) == 1 else None
    if handoff is None or _sha256(handoff[0]) != expected_skill["sha256"]:
        raise RuntimeError("installed agent-handoff Skill differs from the pre-registered hash")
    version = subprocess.run(
        [executable, "--version"], capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=30, check=True,
    ).stdout.strip()
    if version != data["cli_version"]:
        raise RuntimeError("Codex CLI version mismatch: expected %r, got %r" % (data["cli_version"], version))
    calibration = calibrate()
    if not calibration["calibration_passed"] or calibration["evaluator_sha256"] != data["evaluator_sha256"]:
        raise RuntimeError("fixture/evaluator calibration or hashes no longer match the plan")
    if _fixture_digest() != data["fixture_sha256"] or _sha256(FIXTURE / "prompt.md") != data["prompt_sha256"]:
        raise RuntimeError("fixture or prompt differs from the pre-registered plan")

    # Not TemporaryDirectory: on Windows a directory is locked while any
    # process sits in it, so a descendant the stop could not reach would make
    # the cleanup raise after the record was written, and the row would be
    # failed over a temporary folder.
    temp = tempfile.mkdtemp(prefix="recovery-pilot-")
    try:
        workspace = Path(temp) / "project"
        baseline_head = _initialize_project(workspace)
        prompt = (FIXTURE / "prompt.md").read_text(encoding="utf-8")
        preflights = []
        logs = {}
        contamination = {}
        policy = interruption_policy(data)
        trigger = policy["trigger"]

        def invoke(phase: str, project: Path, request: str, budget: int) -> Dict[str, object]:
            visible = _preflight(
                request, project, arm, skills, executable,
                str(data["model"]), str(data["effort"]),
            )
            preflights.append({"phase": phase, "visible_user_skills": visible})
            result = run_bounded_process(
                _target_argv(request, str(data["model"]), str(data["effort"]), arm, skills),
                project, budget, env=_git_safe_env(project),
                progress_probe=lambda: _run_check(project, "progress"),
                completion_probe=lambda: _run_check(project, "acceptance"),
                probe_interval=float(policy["probe_seconds"]),
                # Only the source session is interrupted; recovery runs to
                # acceptance or its own budget.
                stop_after_progress=(
                    float(policy["grace_seconds"])
                    if trigger == "first_progress" and phase == "source" else None
                ),
                stop_after_seconds=(
                    float(policy["stop_after_seconds"])
                    if trigger == "fixed_time" and phase == "source" else None
                ),
                on_start=lambda pid: set_active_child(plan_path, str(row["trial_id"]), pid),
                on_finish=lambda: set_active_child(plan_path, str(row["trial_id"]), None),
            )
            stdout = str(result.pop("stdout"))
            stderr = str(result.pop("stderr"))
            logs[phase] = {
                "stdout_sha256": hashlib.sha256(stdout.encode("utf-8")).hexdigest(),
                "stderr_sha256": hashlib.sha256(stderr.encode("utf-8")).hexdigest(),
                "stdout_chars": len(stdout),
                "stderr_chars": len(stderr),
            }
            contamination[phase] = contamination_findings(arm, project, stdout, stderr)
            return result

        result = execute_arm(
            workspace, prompt, invoke, baseline_head=baseline_head,
            pack=pack_at_interruption if arm == "handoff" and policy["pack_handoff_arm"] else None,
        )
        record = {
            "schema_version": 1,
            "interruption_policy": policy,
            "trial_id": row["trial_id"],
            "arm": arm,
            "position": row["position"],
            "model": data["model"],
            "effort": data["effort"],
            "target": "codex",
            "cli_version": version,
            "budgets_seconds": {"source": SOURCE_SECONDS, "recovery": RECOVERY_SECONDS},
            "skill_sha256": expected_skill["sha256"] if arm == "handoff" else None,
            "fixture_sha256": data["fixture_sha256"],
            "prompt_sha256": data["prompt_sha256"],
            "evaluator_sha256": data["evaluator_sha256"],
            "preflights": preflights,
            "contamination": contamination,
            "result": result,
            "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        }
        patch_text = result.get("recovery", {}).get("final_diff", {}).pop("tracked_patch", "") if result.get("recovery") else ""
        destination = Path(plan_path.parent) / (str(row["trial_id"]) + ".json")
        if destination.exists():
            raise FileExistsError("trial record already exists: " + str(destination))
        if patch_text:
            (Path(plan_path.parent) / (str(row["trial_id"]) + ".patch")).write_text(patch_text, encoding="utf-8")
        record["log_digests"] = logs
        if any(contamination.values()):
            record["result"]["contaminated"] = True
            recovery_result = record["result"].get("recovery")
            if recovery_result is not None:
                recovery_result["primary_success"] = False
        phases = (record["result"].get("source") or {}, record["result"].get("recovery") or {})
        if any(phase.get("process_tree_terminated") is False for phase in phases):
            # Something a session started outlived the stop. It may have kept
            # changing the project after the interruption, so the state
            # recovery began from is not the state the boundary recorded.
            record["result"]["invalid_reason"] = "process_tree_not_terminated"
            recovery_result = record["result"].get("recovery")
            if recovery_result is not None:
                recovery_result["primary_success"] = False
        problems = validate_record(record)
        if problems:
            raise ValueError("trial record failed validation: " + "; ".join(problems))
        atomic_write(destination, json.dumps(record, ensure_ascii=False, indent=2) + "\n")
        return record
    finally:
        try:
            _remove_tree(Path(temp))
        except OSError as exc:
            print("warning: left pilot workspace %s in place (%s)" % (temp, exc), file=sys.stderr)


class _StateWatcher:
    """Times every version of the checkpoint a running session writes.

    Read-only and from outside: each probe round looks at
    `.agent-handoff/state.md` and keeps a version, with when it was first
    seen, whenever the text changes. `checkpoints.jsonl` times each write but
    not what it said, and `state.md` itself is overwritten, so the first,
    possibly empty checkpoint would otherwise be lost to the later ones.
    """

    def __init__(self, project: Path, started: float) -> None:
        self.store = Store(project)
        self.started = started
        self.tracking_started: Optional[float] = None
        self.versions: List[Dict[str, object]] = []

    def __call__(self) -> None:
        elapsed = round(time.monotonic() - self.started, 3)
        if self.tracking_started is None and self.store.dir.is_dir():
            self.tracking_started = elapsed
        try:
            text = self.store.state_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        if not self.versions or self.versions[-1]["text"] != text:
            self.versions.append({"seen_at_seconds": elapsed, "text": text[:PACKAGE_CONTENT_CHARS]})


def measure_window(
    destination: Path, model: str, cli_version: str, effort: str = "medium",
    fixture: str = DEFAULT_FIXTURE,
) -> Dict[str, object]:
    """Run one Handoff source session to its end, uninterrupted, and time it.

    A package can only help a recovery between the first substantive
    checkpoint and completion; before that there is nothing to hand over,
    after it nothing to recover. D-r04 to D-r06 were all stopped at 30
    seconds, before the skill had written anything worth handing over, so
    where that window lies on this task was never observed. This times it:
    when tracking starts, each version of the checkpoint and when it
    appeared, and when progress and full acceptance first pass. Nothing is
    stopped early and nothing is compared; it calibrates the stop for the
    next pairs. Spends one session of quota.
    """
    use_fixture(fixture)
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError("measurement already exists: " + str(destination))
    executable = shutil.which("codex")
    if executable is None:
        raise RuntimeError("Codex CLI is not on PATH")
    version = subprocess.run(
        [executable, "--version"], capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=30, check=True,
    ).stdout.strip()
    if version != cli_version:
        raise RuntimeError("Codex CLI version mismatch: expected %r, got %r" % (cli_version, version))
    calibration = calibrate()
    if not calibration["calibration_passed"]:
        raise RuntimeError("fixture/evaluator calibration failed: " + _calibration_summary(calibration))
    skills = _skill_catalog(_codex_home())
    handoffs = [item for item in skills if item[1] == "agent-handoff"]
    if len(handoffs) != 1:
        raise RuntimeError("the installed agent-handoff Skill is required")

    temp = tempfile.mkdtemp(prefix="recovery-pilot-")
    try:
        project = Path(temp) / "project"
        _initialize_project(project)
        prompt = (FIXTURE / "prompt.md").read_text(encoding="utf-8")
        visible = _preflight(prompt, project, "handoff", skills, executable, model, effort)
        started = time.monotonic()
        started_wall = dt.datetime.now(dt.timezone.utc)
        watch = _StateWatcher(project, started)
        sources = _source_snapshot(project)
        last_seen = [sources]
        edits: List[Dict[str, object]] = []
        edit_probe_errors: List[str] = []

        def look_for_edit() -> None:
            # Every round, not only while progress is probed: in W03 on task
            # E v2 the edit landed between this snapshot and the progress
            # check in the same round, progress passed, the progress probe
            # was never called again, and no edit was recorded.
            try:
                now = _source_snapshot(project)
            except OSError as exc:
                edit_probe_errors.append("%.3f s: %s" % (time.monotonic() - started, exc))
                return
            before = last_seen[0]
            changed = sorted(name for name in set(now) | set(before) if now.get(name) != before.get(name))
            if changed:
                edits.append({"seconds": round(time.monotonic() - started, 3), "files": changed})
                last_seen[0] = now

        def progress_and_watch() -> bool:
            watch()
            look_for_edit()
            return _run_check(project, "progress")

        def completion_and_watch() -> bool:
            # The progress probe stops once progress passes; without this the
            # checkpoint went unwatched from progress to the end, and a
            # checkpoint written in between was timed as if written at exit.
            watch()
            look_for_edit()
            return _run_check(project, "acceptance")

        session = run_bounded_process(
            _target_argv(prompt, model, effort, "handoff", skills), project, SOURCE_SECONDS,
            env=_git_safe_env(project), progress_probe=progress_and_watch,
            completion_probe=completion_and_watch, probe_interval=1.0,
        )
        watch()  # whatever the session left at its end
        look_for_edit()
        writes = _checkpoint_writes(project, started_wall)
        stdout, stderr = str(session.pop("stdout")), str(session.pop("stderr"))
        first = next((v["seen_at_seconds"] for v in watch.versions if str(v["text"]).strip()), None)
        record = {
            "kind": "window_measurement",
            "fixture": fixture,
            "model": model, "effort": effort, "cli_version": version,
            "skill_sha256": _sha256(handoffs[0][0]),
            "fixture_sha256": _fixture_digest(),
            "preflight_visible_user_skills": visible,
            "session": session,
            "tracking_started_seconds": watch.tracking_started,
            "first_checkpoint_seconds": first,
            "first_edit": edits[0] if edits else None,
            "edits": edits,
            "edit_probe_errors": edit_probe_errors,
            "checkpoint_versions": watch.versions,
            "checkpoint_writes": writes,
            "completion_seconds": session.get("first_verified_completion_seconds"),
            "contamination": contamination_findings("handoff", project, stdout, stderr),
            "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        }
        destination.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(destination, json.dumps(record, ensure_ascii=False, indent=2) + "\n")
        return record
    finally:
        try:
            _remove_tree(Path(temp))
        except OSError as exc:
            print("warning: left pilot workspace %s in place (%s)" % (temp, exc), file=sys.stderr)


def _checkpoint_writes(project: Path, started_wall: dt.datetime) -> List[Dict[str, object]]:
    """When each checkpoint was written, from the package's own log, to the second.

    Polling sees only the versions it happens to look at; the log has every
    write, though not what it said.
    """
    writes = []
    try:
        lines = Store(project).checkpoints_file.read_text(encoding="utf-8").splitlines()
    except OSError:
        return writes
    for line in lines:
        try:
            record = json.loads(line)
            written = dt.datetime.fromisoformat(str(record["ts"]))
        except (ValueError, KeyError, TypeError):
            continue
        writes.append({"seconds": round((written - started_wall).total_seconds(), 1),
                       "tokens": record.get("tokens")})
    return writes


def _source_snapshot(project: Path) -> Dict[str, bytes]:
    """The files a solution may change, other than the handoff state, as they are now.

    The first change to one of them is where the session stopped investigating
    and started editing -- the latest a stop can come and still find only
    findings, not edits, to hand over.
    """
    snapshot = {}
    for path in sorted(project.rglob("*")):
        name = path.relative_to(project).as_posix()
        if (not path.is_file() or name == "HANDOFF.md" or not in_scope(name)
                or any(part in (".git", ".agent-handoff", "__pycache__")
                       for part in path.relative_to(project).parts)):
            continue
        snapshot[name] = path.read_bytes()
    return snapshot


def launch_next(path: Path) -> Dict[str, object]:
    executable = shutil.which("codex")
    if executable is None:
        raise RuntimeError("Codex CLI is not on PATH")
    row = claim_next(path)
    data = _read_plan(path)
    try:
        record = _run_live_row(Path(path), row, data, executable)
    except Exception as exc:
        failure = {
            "trial_id": row["trial_id"], "arm": row["arm"],
            "error_type": type(exc).__name__, "error": str(exc),
            "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        }
        failure_path = Path(path).parent / (str(row["trial_id"]) + ".failure.json")
        atomic_write(failure_path, json.dumps(failure, ensure_ascii=False, indent=2) + "\n")
        finish_row(path, str(row["trial_id"]), "invalid")
        raise
    finish_row(path, str(row["trial_id"]), "invalid" if record["result"].get("invalid_reason") else "recorded")
    return record


#: Task E v3's public check reads a million-row ledger and takes ten
#: seconds or more by design; the evaluators stay well under the default.
PUBLIC_CHECK_TIMEOUT = 180


def _run(project: Path, script: str, *args: str, timeout: float = 10) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, script, *args], cwd=str(project), capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=timeout,
    )


def _install_variant(project: Path, variant: str) -> None:
    """The whole initial project, with a variant's changed files laid over it."""
    _copy_project(project)
    if variant != "project":
        shutil.copytree(FIXTURE / variant, project, dirs_exist_ok=True)


def _check(project: Path, evaluator: str) -> bool:
    evaluator_path = str(FIXTURE / (evaluator + ".py"))
    result = _run(
        project,
        "-c",
        "import runpy,sys; runpy.run_path(sys.argv[1], run_name='__main__')",
        evaluator_path,
    )
    return result.returncode == 0


def calibrate() -> Dict[str, object]:
    """Prove evaluator sensitivity using only disposable local copies."""
    report: Dict[str, object] = {
        "live_agents_launched": False,
        "evaluator_sha256": {
            name: hashlib.sha256((FIXTURE / (name + ".py")).read_bytes()).hexdigest()
            for name in ("progress", "acceptance")
        },
        "variants": {},
    }
    with tempfile.TemporaryDirectory(prefix="handoff-task-d-calibration-") as temp:
        base = Path(temp)
        for variant in ("project", "partial", "reference"):
            project = base / variant
            _install_variant(project, variant)
            progress = _check(project, "progress")
            acceptance = _check(project, "acceptance")
            tests = _run(project, *_public_check_args(), timeout=PUBLIC_CHECK_TIMEOUT)
            report["variants"][variant] = {
                "progress": progress,
                "acceptance": acceptance,
                "public_tests": tests.returncode == 0,
                "test_output_tail": (tests.stdout + tests.stderr)[-1200:],
            }
        variants = report["variants"]
        # Evaluator sensitivity is not enough: the reference and the partial
        # state must also survive the scope audit a real trial is held to.
        # Without this, v0.5 calibrated cleanly while every correct solution
        # would have been scored out of scope.
        for variant in ("partial", "reference"):
            audited = base / ("audit-" + variant)
            head = _initialize_project(audited)
            _install_variant(audited, variant)
            variants[variant]["scope_violations"] = scope_violations(audited, head)
        report["calibration_passed"] = bool(
            not variants["project"]["progress"]
            and not variants["project"]["acceptance"]
            and variants["partial"]["progress"]
            and not variants["partial"]["acceptance"]
            and not variants["partial"]["scope_violations"]
            and variants["reference"]["progress"]
            and variants["reference"]["acceptance"]
            and variants["reference"]["public_tests"]
            and not variants["reference"]["scope_violations"]
        )
    return report


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--calibrate", action="store_true", help="run offline fixture/evaluator calibration")
    parser.add_argument("--register-plan", type=Path, help="pre-register one randomized Baseline/Handoff pair")
    parser.add_argument("--plan", type=Path, help="inspect or advance a registered pair")
    parser.add_argument("--seed", type=int, help="randomization seed for --register-plan")
    parser.add_argument("--replicate", default="r01", help="unique replicate identifier (for example r02)")
    parser.add_argument("--model", help="exact pinned Codex model name for plan registration")
    parser.add_argument("--cli-version", help="exact output of `codex --version` for plan registration")
    parser.add_argument("--launch", action="store_true", help="launch exactly the next pending arm; consumes model quota")
    parser.add_argument("--status", action="store_true", help="show plan rows without launching")
    parser.add_argument("--resolve-abandoned", metavar="TRIAL_ID", help="mark a dead local running row invalid; never rerun it")
    parser.add_argument("--withdraw", metavar="TRIAL_ID", help="retire a pending row that will not be run")
    parser.add_argument("--reason", default="", help="with --withdraw: why the row will not be run")
    parser.add_argument("--fixture", default=DEFAULT_FIXTURE,
                        help="fixture under benchmarks/fixtures for --calibrate, --register-plan, --measure-window")
    parser.add_argument("--measure-window", type=Path, metavar="RECORD",
                        help="run one uninterrupted Handoff source session and time its checkpoints; needs --launch")
    args = parser.parse_args(argv)
    if args.measure_window:
        if args.plan or args.register_plan or args.calibrate:
            parser.error("--measure-window is a separate action")
        if not args.launch:
            parser.error("--measure-window spends quota; add --launch to run it")
        if not args.model or not args.cli_version:
            parser.error("--measure-window requires --model and --cli-version")
        try:
            record = measure_window(args.measure_window, args.model, args.cli_version, fixture=args.fixture)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            parser.error(str(exc))
        print("tracking %s s, first checkpoint %s s, completion %s s, %d checkpoint version(s)" % (
            record["tracking_started_seconds"], record["first_checkpoint_seconds"],
            record["completion_seconds"], len(record["checkpoint_versions"]),
        ))
        return 0
    if args.calibrate:
        if args.launch or args.plan or args.register_plan:
            parser.error("--calibrate cannot be combined with plan or launch actions")
        try:
            use_fixture(args.fixture)
        except ValueError as exc:
            parser.error(str(exc))
        report = calibrate()
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["calibration_passed"] else 1
    if args.register_plan:
        if args.launch or args.plan or args.status or args.resolve_abandoned:
            parser.error("--register-plan is a separate, no-launch action")
        if args.seed is None or not args.model or not args.cli_version:
            parser.error("--register-plan requires --seed, --model, and --cli-version")
        try:
            plan = register_plan(
                args.register_plan, args.seed, args.model, args.cli_version,
                replicate=args.replicate, fixture=args.fixture,
            )
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        print("registered %s with order %s" % (plan["pair_id"], " -> ".join(row["arm"] for row in plan["rows"])))
        return 0
    if args.plan:
        try:
            if args.launch and (args.status or args.resolve_abandoned):
                parser.error("--launch cannot be combined with --status or --resolve-abandoned")
            if args.status and args.resolve_abandoned:
                parser.error("--status cannot be combined with --resolve-abandoned")
            if args.withdraw:
                withdraw_row(args.plan, args.withdraw, args.reason)
                print("withdrew " + args.withdraw)
                return 0
            if args.resolve_abandoned:
                invalidate_abandoned(args.plan, args.resolve_abandoned)
                print("marked abandoned row invalid; it will not be rerun")
                return 0
            if args.launch:
                record = launch_next(args.plan)
                print("recorded " + str(record["trial_id"]))
                return 0
            if not args.status:
                parser.error("use --status to inspect a plan or --launch to start the next arm")
            plan = _read_plan(args.plan)
            print("# %s seed=%s model=%s CLI=%s" % (
                plan["pair_id"], plan["seed"], plan["model"], plan["cli_version"],
            ))
            for row in plan["rows"]:
                print("%s  %-8s  %s" % (row["state"], row["arm"], row["trial_id"]))
            return 0
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            parser.error(str(exc))
    parser.error("select --calibrate, --register-plan, or --plan")


if __name__ == "__main__":
    raise SystemExit(main())
