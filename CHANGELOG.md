# Changelog

This project was built in the phases its [design notes](docs/design.md) lay
out. Where an entry says a thing was *found*, it was found by using the tool
against a real repository or by checking a real agent — those are called out,
because they are the ones that changed the design rather than the code.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
this project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html) and
is still below 1.0, so the interface may still change.

## [Unreleased]

## [0.14.0] — 2026-12-06

The skill costs fewer steps per task, and the README says what the tool is
for: keeping an interruption from costing the work, not making the next
agent faster, which two experiments looked for and did not find. Given a
small fix directly, Codex ran two commands for tracking with the new skill
where it ran four or five with the old, and recorded as much. Upgrading:

- Reinstall the skill from `skills/agent-handoff/` wherever it is
  installed; `handoff agents` reports a copy that differs as outdated.

### Changed

- The README now says what the tool is for and what it is not: it keeps an
  interruption from costing the work, and the task goes on with the next
  agent; it has not been shown to make that agent much faster. Two
  experiments with Codex looked for a speed-up and found none on local
  tasks, as the [recovery pilot](docs/recovery-pilot-findings.md) and the
  [long-task test](docs/long-task-value-test.md) record. The Chinese README
  is brought level with the English one, which it had fallen behind.

- The skill costs fewer steps per task. Tracking now starts with the first
  checkpoint, `handoff init` and `handoff checkpoint` in one shell command
  before the first edit, rather than with a version check and an `init` of
  their own; it says that a small change needs one checkpoint and one test
  record; and it is about 30% shorter, so it costs less to read each time
  it loads. The rules the recovery pilot found mattered are unchanged: a
  substantive checkpoint before the first edit, a finding recorded when it
  is settled, the first check after a fix recorded at once, and only
  results that have been read. Measured with Codex on the failover
  drill's task, it ran two commands for tracking where the old skill ran
  four or five; see [the drill](docs/failover-drill.md#the-shorter-skill-measured-with-codex).

## [0.13.0] — 2026-11-23

An agent worked with directly now tracks its work: the skill's description
said to use it for work "that may outlast one agent", which an agent cannot
know, and Claude Code, given a small fix, loaded the skill and never used
it. The package it starts now names it as the agent doing the work, and
it can hand on from the end of the chain. Python 3.10 is now the minimum.
Upgrading:

- Reinstall the skill from `skills/agent-handoff/` wherever it is
  installed; `handoff agents` reports a copy that differs as outdated.
  Expect an agent to start tracking even small changes to a repository.
- Python 3.9 is no longer supported.
- `handoff switch` from the last agent in the chain now hands to an
  earlier agent that has not run out on the task, where it used to report
  the chain exhausted.

### Changed

- Python 3.10 or later is now required. Python 3.9 reached end of life in
  October 2025, and GitHub's current Ubuntu runner no longer offers it: CI
  kept it only by pinning that job to Ubuntu 24.04. Nothing in the code
  depended on 3.9; the built-in TOML reader is still what loads the config
  on 3.10, which has no `tomllib`.

- The skill's description now says when to use it in terms an agent can
  check: before changing any file in a Git repository to implement, fix,
  debug or test something, however small the task looks, and whenever the
  repository already has a package. It said "work that may outlast one
  agent", which an agent cannot know: given a small fix directly, Claude
  Code loaded the skill and never used it, so a stop would have handed over
  only a diff. With the new description it used the skill in both runs,
  checkpointing its diagnosis before the first edit and recording the test
  result from its output. Reinstall the skill wherever it is installed.

### Fixed

- An agent working directly recorded the configured primary, not itself,
  as the agent doing the work: the skill ran `handoff init` without
  `--source`, so a Claude Code package named Codex, and `handoff switch`
  would have handed the task to Claude Code itself. The skill now tells the
  agent to pass its own name.

- `handoff init` and `handoff switch` refused an agent last in the chain:
  with the default chain, `handoff init --source claude-code` failed with
  "no fallback agent", because only agents after the source were looked
  at. An agent working directly can be anywhere in the chain, so when
  nothing comes after it they now take the first other agent that has not
  run out on the task. Found when Claude Code, told by the skill to pass
  its own name, spent three extra calls getting past the refusal.

## [0.12.0] — 2026-11-22

A review of the supervised-run changes since 0.9.2, and Windows CI, found
nine ways a run could go wrong; they are fixed here. The worst: a done
check that could not run at all launched every agent in the chain against
it. `handoff agents` and `handoff init` now also say which installed agents
lack the agent-handoff skill. Upgrading:

- A done check that cannot run — its program not found, exit 126 or 127, or
  past its timeout — now ends the run as `exited`, unverified, instead of
  handing the task on. If `handoff run` says "done check could not run",
  fix `done_check`.
- A done check containing `*`, `(` or `)` is no longer allowed for Claude
  Code without asking, so under `handoff run` it cannot run it. Put such a
  check in a script and name the script instead.
- CPU use alone keeps a silent agent from being handed on for at most four
  stall timeouts; output and changes to the work tree are unaffected.
- `handoff agents` and `handoff init` may print a note about an agent's
  missing or outdated skill. The skill itself is unchanged.

### Added

- `handoff agents` and `handoff init` say when an installed agent has no
  agent-handoff skill, with how to install it, and when `handoff` runs from
  a checkout, when an installed copy differs from the checkout's;
  `handoff agents -v` shows where each agent's skill was found. Codex is
  looked for in `$CODEX_HOME` (or `~/.codex`) and the project's `.codex/`,
  Claude Code in `$CLAUDE_CONFIG_DIR` (or `~/.claude`), the project's
  `.claude/`, and an `agent-handoff@...` entry in `enabledPlugins`. Without
  the skill an agent worked with directly never checkpoints: in a failover
  drill Claude Code, which had none on that machine, edited before
  checkpointing and handed over only a diff, and nothing had said the skill
  was missing. Other agents have no known skill location and are reported
  as unknown, never as missing.

### Fixed

- A `done_check` that could not run at all walked the whole chain. A
  mistyped or missing program, or a check past its timeout, was taken as
  unfinished work, so every agent in the chain was launched in turn against
  a check none of them could pass. A check whose program cannot be found,
  that exits 126 or 127, or that times out now ends the run as `exited`,
  unverified, and `handoff run` says why. The program is looked up before
  running, since `cmd.exe` reports an unknown command with exit 1, the same
  as a failing test run; compound commands and shell builtins are left to
  the shell.

- A `done_check` containing `*`, `(` or `)` was put into Claude Code's
  permission rules as written: `*` is a wildcard there, so the command was
  allowed more widely than configured, and brackets could make the rule
  malformed. Such a command is no longer added, and the agent is told it may
  need approval.

- An agent using a core could be called stalled when reading the CPU was
  slow. CPU use takes two readings to judge, and if the deadline came before
  the second, the grace for taking it was a fixed interval; on Windows CI
  one reading took over a second, the grace ran out, and a computing agent
  was handed on. The second reading is now taken at the deadline, once,
  however long it takes. An agent that finishes during a slow look is no
  longer called stalled either: the supervisor checks it has exited first.

- CPU use could keep a wedged agent alive indefinitely: a watcher, language
  server or MCP server it had started kept using a core, the stall clock was
  reset at every look, and the task was never handed on. CPU use alone now
  extends a silent agent's life for at most four stall timeouts; output and
  changes to the work tree have no such limit.

- Computing a test result's freshness read every untracked file whole, on
  every `status`, `pack`, `verify` and `resume` — twice in `resume`. Files
  are now hashed in pieces, and `resume` hashes the tree once.

- `handoff run` could rewrite the source agent of a task that was already
  `done` or `exited` before refusing to run it; the configured primary is
  now adopted only by a running task no agent has taken, checked again
  under the lock.

- `handoff config` did not say whether a `done_check` was set.

- A rename in the work tree was read as a garbled path by the stall check's
  `git status`; it is now read as a deletion and an addition.

## [0.11.0] — 2026-11-20

Supervised agents are now given the skill's checkpoint rules and told the
done check, which Claude Code may run without asking; a failover drill with
real agents, run in both directions, has taken the whole path end to end.
Upgrading:

- A supervised agent now checkpoints before its first edit, and records
  findings and test results as it reads them, so expect its first
  checkpoint earlier than before. Nothing needs configuring.
- With a `done_check` configured, every agent in the chain is told the
  command, and Claude Code may run exactly that command without asking,
  through Bash or PowerShell, and nothing else it could not run before. An
  override under `[agents.claude-code]` gets the permission only if its
  command line keeps `--allowedTools`.
- The skill is unchanged; there is nothing to reinstall.

### Changed

- The checkpoint protocol `handoff run` gives a supervised agent now
  carries the skill's rules: checkpoint before the first edit, record a
  finding when it is settled, and record a test result once its output has
  been read. It said only to checkpoint "when you complete a meaningful
  milestone", and an agent without the skill installed has nothing else: in
  a failover drill a Claude Code edited before checkpointing, was stopped,
  and handed over a diff and no checkpoint. With the new protocol it
  checkpointed its diagnosis and plan for all five fixes before its first
  edit.

### Added

- With a `done_check` configured, every agent in the chain is told it is
  the command that decides whether the task is done, and an agent whose
  command line lists the commands it may run (Claude Code's
  `--allowedTools`) may run it without asking, through Bash or PowerShell.
  In a real failover drill Claude Code took over and tried three times to
  run the tests, was refused each time, and could only judge its
  predecessor's work by reading it; it had also tried
  `python -m unittest` where the check was `python -m unittest -q`, which a
  permission for one does not cover. Run again with this, it verified the
  work itself and finished in 31 seconds instead of 49.

### Documented

- A failover drill with real agents (`docs/failover-drill.md`, with the
  wrapper and task under `benchmarks/failover_drill/`): Codex stopped with a
  usage-limit message mid-task, Claude Code taking over through
  `handoff resume`, the uncommitted work intact, the done check passing;
  and in reverse, Claude Code stopped on its first edit with the work
  half-done and Codex finishing it. The wrapper, now `drill_agent.py`,
  drives either agent.

## [0.10.0] — 2026-11-13

Supervised runs no longer take a clean exit as a finished task, and judge a
stall by every sign of work rather than by output alone; a successor takes
over with one command and can tell whether a recorded test result still
holds. Upgrading:

- Without a `done_check`, a clean exit that nothing verified now ends with
  the task in the new status `exited`, where it used to read `done`. Set
  `done_check` in the config (or pass `--done-check`) to have it verified.
- Start a takeover with `handoff resume`; it replaces running `status`,
  `verify`, reading `HANDOFF.md` and the diff separately.
- Under `handoff run`, Claude Code may now run the `handoff` CLI without
  asking, and nothing else it could not run before; override its command
  line under `[agents.claude-code]` to change that.
- The skill changed; reinstall it from `skills/agent-handoff/` wherever it
  is installed.

The recovery pilot, which ran alongside this work, found that on its tasks
a handoff package cost a recovery more than it saved; see
[the findings](docs/recovery-pilot-findings.md).

### Changed

- A supervised Claude Code may run the handoff CLI. Its built-in command
  line used `--permission-mode acceptEdits`, which allows edits but no
  commands, so it could not run `handoff checkpoint` or `handoff tests`: in
  a real supervised run it said they needed approval and recorded nothing,
  and a failure mid-task would have handed over a diff and no checkpoint.
  It now also passes `--allowedTools` for `handoff` and
  `python -m agent_handoff`, through Bash or PowerShell, and nothing else;
  allowing test commands is left to `[agents.claude-code]`. Checked against
  Claude Code 2.1.317 by having it record a checkpoint under these rules.

- A clean exit is no longer taken as a finished task. An agent can exit 0
  without doing what was asked — it gave up, ran out of turns, or stopped to
  ask a question nobody is there to answer — and `handoff run` marked every
  clean exit done. A new `done_check` setting (or `--done-check`) names a
  command that must pass: it is run after a clean exit and recorded as the
  latest test result; if it passes the task is done, and if it fails the
  next agent continues it, with the reason `exited_unfinished`, which puts
  no agent into cooldown. Without a done check, a clean exit is done only if
  the latest recorded test result passed on the code as it is now, and is
  otherwise recorded with the new status `exited` and reported as
  unverified.

- A supervised agent is stalled only when it shows no sign of work at all.
  Silence used to mean no output, so an agent that printed nothing while it
  worked was killed and the task handed on after the timeout: `claude -p`,
  the built-in Claude Code command, prints its answer only at the end, and a
  long test run or build prints nothing until it finishes. Once an agent has
  been quiet for half the timeout, the supervisor now also looks, at most
  every 30 seconds, for changes to the work tree and the checkpoint and for
  CPU use by the agent's process tree (`ps` on POSIX, CIM on Windows); any of
  them restarts the clock. An agent waiting on an unreachable endpoint shows
  none and is still handed on. A look that fails is no evidence either way.

- The skill asks for the first check after a fix to be recorded as soon as
  it is read, for a test result and the checkpoint it settles to be recorded
  in one shell command, and for `handoff pack` only when work is handed
  over. In pilot pair E-r06 the source fixed the offset and recorded nothing
  before the stop, and the recovery spent five calls keeping the package
  current, including a final pack, that paid nothing.

### Added

- `handoff resume`: take over in one read-only step. It runs the integrity
  check and prints the package rendered again against the live repository —
  checkpoint, repository state, diff, and whether the latest test result
  still holds — writing nothing and never waiting for the write lock. It
  exits 1 when the package is damaged, and prints it from the state anyway.
  The resume instructions and the skill now start a takeover with it. In the
  recovery pilot a Handoff recovery spent four to seven tool calls on the
  package before doing any work — status, verify, `HANDOFF.md`, the diff —
  each a command and a model turn.

- A recorded test result says whether it still describes the code.
  `handoff tests` records the tree the result was taken on — HEAD and a
  digest of every uncommitted change, tracked or untracked, leaving out the
  handoff layer's own files — and `HANDOFF.md`, `handoff status` and
  `handoff verify` compare it with the code as it is now: current, stale (and
  why), or unknown for records made before this. The resume instructions and
  the skill tell a successor that a current result need not be re-run. In the
  recovery pilot's task E v3 every recovery re-ran a ten-second check to
  learn what the package already said, because nothing told it whether the
  recorded result was taken on the code in front of it.

- An agent skill in `skills/agent-handoff/`. One directory serves both Codex
  and Claude Code: they read the same `SKILL.md`, `agents/openai.yaml` carries
  the interface metadata Codex shows, and a plugin manifest lets Claude Code
  install this repository directly. The skill exists because the CLI cannot
  tell an agent *when* to track a task — that judgement, and the rule that
  another agent is never launched unasked, live in the skill.

- A test of two handoffs in a row (A -> B -> C) in a real repository, with
  work at every hop: the third agent inherits both earlier agents'
  uncommitted work, including an untracked file, the second agent's
  checkpoint and test result marked current, and a package that verifies.

- Failure rehearsals for the four interruption shapes the drills had skipped:
  a silent stall, a journal line cut in half, a temp file from an unfinished
  write, and a lock whose holder is gone (plus the live-run lock that recovery
  must refuse to break).

- pytest always prints the names of failing tests (`-rf`). One intermittent
  failure in a full local run went unidentified because a quiet run reports
  only a count, and six further runs did not reproduce it.

### Fixed

- `handoff run` refused to start when the config named a different primary
  than `handoff init` had recorded. The config lives in the directory
  `init` creates, so the usual order is init, then config, and the task
  kept the default source agent: run failed with "primary agent does not
  match task source agent". A task no agent has taken yet now adopts the
  configured primary, and the switch is logged; a task already handed on
  is left as it is.

- The supervisor's own lines (`chain: ...`) waited in the output buffer
  when `handoff run` was piped to a log, and appeared only when the agent
  next printed; they are now flushed.

- On Windows, releasing the lock could fail while another process was
  waiting for it. A waiter opens the lock file to read who holds it, and
  Windows will not delete a file another handle has open: the release
  raised "being used by another process" (WinError 32), the lock file
  stayed, and the waiter timed out on a lock that should have been free.
  Deleting the lock file now retries for up to a second. Found by the
  busy-lock test failing again on Windows CI (Python 3.9) after the fix
  below; a new test holds a real read handle across the release.

- On Windows, a checkpoint or other state write could fail with "access
  denied" while a reader had the file open: Windows will not replace a file
  another handle has open, and `handoff resume`, `status` and watchers read
  `state.md`. The replace in `atomic_write` now retries for up to a second.

- Taking the lock could fail with "Permission denied" when its holder
  released it at the wrong moment. On Windows an exclusive create that
  collides with an existing lock can be reported as access denied; the lock
  then looked for the file to tell contention from a real ACL error, and if
  the holder had released it in between, raised the collision as an ACL
  error instead of taking the free lock. It now tries the open once more
  first. Found by the busy-lock test failing intermittently on Windows CI
  (Python 3.9), in three of six runs.

- On Windows, an exclusive lock-file create can report an existing lock as
  `PermissionError` instead of `FileExistsError`. The lock now treats that as
  contention only when the lock path exists, preserving real permission errors.

- Ctrl-C stopped `handoff run` but not its agent. Adapters start the agent
  in its own session (POSIX) or process group (Windows) so its whole tree can
  be killed, which also keeps a terminal's Ctrl-C from reaching it — Windows
  disables Ctrl+C for a new group outright. Interrupting the supervisor left
  the agent running unsupervised, spending quota and editing the repository.
  The supervisor now kills the agent's tree before letting any interruption
  through. `run_trial.py` had the same gap once it, too, began starting
  targets in their own session on POSIX; it is closed the same way. Checked
  on Linux with a real SIGINT.

- On macOS, a worker could outlive the kill of the agent that started it.
  When the agent had already exited but not been reaped, macOS refuses to
  signal its process group (`PermissionError`), where Linux signals it; the
  worker still in that group was left running. The leader is now reaped and
  the group signalled again. Found because a new test built its worker from a
  nested `-c` string whose newline became a real one: the leader died of a
  SyntaxError, Linux killed the group anyway and the test passed by accident,
  and macOS did not. Test scripts now go in files.

- On Linux and macOS, `_kill_process_tree` reported a process killed without
  killing it. `killpg` finds a group only when the process leads one; for a
  process started outside its own session it raises ProcessLookupError, and
  the previous change treated that as "the whole group had already gone".
  Every POSIX CI job failed. It now falls back to the direct child and reports
  the kill as partial. The benchmark harnesses also start their targets in
  their own session on POSIX, as the product's adapters always have, so a
  group kill reaches everything a target started.

- `handoff run` could wait forever for an agent that had already exited. Its
  output pipes close only when every process holding them has, so a worker the
  agent left in the background — or a descendant a refused `taskkill` could not
  reach — kept the supervisor joined on its readers, and the fallback agent
  never started. Output is now read for at most ten seconds after the agent
  exits, with what arrived by then kept. `_kill_process_tree` now reports
  whether the whole tree is known to be gone.

- `handoff status` died with `UnicodeEncodeError` when the console's code page
  could not encode the task title — a Chinese title on a `cp932` console. Found
  by running the tool that way: `init` had written the package correctly, so
  the state existed and was unreadable at the same time, which is the failure
  this tool exists to prevent. The CLI now relaxes the error policy on its own
  streams, so an unrepresentable character degrades to `?` instead of taking
  the command down. Only the policy is relaxed: forcing UTF-8 onto a legacy
  console would garble the text it *can* display.

  `checkpoint --show` failed the same way, and `runner`'s output pump would
  have too — it writes a supervised agent's output straight to `sys.stdout`,
  where the exception kills the thread rather than one command. The fix is at
  the process entry point, which is the only place that covers both.

- CI's Ubuntu job for Python 3.9 failed before running a test:
  `ubuntu-latest` became Ubuntu 26.04, for which `setup-python` has no 3.9.
  That job now runs on `ubuntu-24.04`; every other job is unchanged.

- CI never ran on a push. The workflow triggered on `main`; the default branch
  is `master`.

### Benchmark harness and recovery pilot

- Pilot pair E-r06, checking `handoff resume` and test-result freshness:
  the takeover took one call instead of four to seven, and a pre-fix result
  was correctly marked stale and re-run. The Handoff recovery was still 75
  seconds slower, mostly in its investigation.

- A recovery could be recorded as failing on one bad final check.
  E-baseline-r02 passed acceptance in its session, confirmed it with the
  public check, and exited; the harness's single final check then failed,
  and what the evaluator printed was not kept. The saved patch passes when
  re-evaluated. A failing final check is now repeated twice more, and every
  result and the failing evaluator's output are recorded.

- A failed calibration said only that it had failed. One task E v3 window
  measurement stopped on one that did not recur; the error now reports each
  variant's results and the end of its public check's output.

- Window measurements were blind between progress and acceptance. The
  checkpoint and edits were looked at only while progress was probed, which
  stops once it passes, so a checkpoint written in the window — the one
  stretch the measurement exists for — was recorded as seen at exit, and an
  edit landing in the same round as the progress it caused went unrecorded
  (task E v2's W03). Both are now watched every round, every edit is
  recorded with its files, and each checkpoint write is timed from the
  package's own log. Task E v2's W01–W08 cannot say whether the skill
  checkpointed inside the window.

- A recovery-pilot record could not say what the recovery session was handed.
  Only a hash of the package was kept and the workspace is deleted after each
  trial, so when D-handoff-r04 — in the first pair whose sessions were both
  interrupted — recovered about 40 seconds slower than its Baseline, there was
  no way to tell whether its package held a checkpoint or only the task.
  Records now keep the text of `HANDOFF.md` and the checkpoint behind it, as
  recovery received them and as recovery left them.

- The recovery pilot's first-progress trigger could not interrupt anything.
  Under it, D-baseline-r03 finished at 35.8 seconds without being stopped:
  progress and full acceptance first passed in the same probe round, about
  1.2 seconds apart at most. Five source sessions of five, under both rules
  tried, have shown the same: the agent writes the whole solution in one
  burst, so there is no partly-written state on disk to interrupt, and the
  work in progress lives only in the agent's context — what a checkpoint is
  for. New plans (schema 3) stop the source session at a fixed 30 seconds,
  calibrated on those five sessions; earlier plans still load as the rule
  they were registered under. `--withdraw` retires a pending pilot row with
  its reason; D-handoff-r03 was withdrawn, since without a Baseline recovery
  its pair could not yield a comparison.

- `python benchmarks/recovery_pilot.py` failed on its first import; only
  `python -m benchmarks.recovery_pilot` worked.

- The benchmark harnesses had the same wait, and worse consequences. A worker
  holding the pipes made `run_trial.py` sit out the whole wall-clock budget
  and then record the trial as over budget; after a kill that could not reach
  the whole tree, its second wait had no bound. In the recovery pilot, a
  session stopped by the progress trigger was recorded as timed out, and a
  surviving descendant could go on changing the project after the
  interruption. Both now wait boundedly, and a trial whose process tree
  outlived the stop is excluded (`process_tree_not_terminated`): neither the
  workspace nor the logs the contamination scan reads can be trusted. A
  workspace such a process still sits in — locked, on Windows — no longer
  fails a trial whose record was already written.

- A `handoff pack` that errored at the interruption would have discarded the
  whole recovery-pilot trial after its source session had spent quota. The
  error is now recorded and recovery starts from whatever exists.

- `run_trial.py` read the CLI version from `codex` or `claude` on PATH, though
  a config table can launch the agent from another executable. It now asks
  the executable the adapter will actually run.

- Every correct v0.5 recovery would have been scored out of scope. The
  recovery pilot's hand-written list of files a target may change left out
  `schema.py`, which the v0.5 prompt tells the target to edit and the
  reference solution does edit; the partial state at interruption failed the
  audit too. Unnoticed because no recovery session — the only phase the audit
  scores — had run, and because calibration checked the evaluators but not the
  audit. The list is now derived from what the fixture's own partial and
  reference variants change, and calibration runs both through the audit. With
  the old list, calibration now fails.

- The recovery pilot never interrupted anything. All four source sessions
  finished well inside the five-minute cutoff, so no recovery session ever
  ran. New plans (schema 2) stop the source session the moment the progress
  check first passes, unless acceptance passes in the same round, probing
  every second with no grace: in all four sessions progress and completion
  were first seen in the same five-second round, so the agent writes the
  solution in a burst and a grace period would mostly let it finish. The rule
  is frozen into each plan; D-r01 and D-r02 still read back as the wall-clock
  rule they ran under.

- A Handoff arm stopped mid-task was not handed over. The harness now runs
  `handoff pack` in that arm at the stop, as a failing `handoff run` or a
  `handoff switch` would; an agent stopped mid-task has usually not rendered
  `HANDOFF.md` itself. Only rendering: a session that never started tracking
  gets nothing created for it. Records keep what the agent left and what
  recovery received separately; a pack in the Baseline arm fails validation.

- Hand-typed CLI versions split cohorts. One Codex release was recorded as
  `codex-cli 0.160.0`, `codex-cli-0.160.0` and `0.160.0`, splitting the clean
  snapshot cohort in two and keeping it apart from the contaminated v0.3
  cohort only by a typo. `run_trial.py` now reads the version from the CLI and
  refuses a typed one that disagrees; the summary compares versions by release
  number and never pools record schemas.

- `summarize.py .trials`, the documented command, could not run. Two
  verification trials reused the id `A-60-baseline-r01`; a sandbox had left
  pytest records under `.trials/.sandbox-tmp`; and the pattern for exported
  records also matched pilot records and cohort plans. Verification runs now
  live in `.verification/`, dot-directories are skipped, and exported records
  must be named like one.

- The recovery pilot kept its own copy of the contamination scan, which no
  longer recognised `python -m agent_handoff`. It now uses the snapshot
  runner's scan, granting its Handoff arm the one skill its treatment
  consists of; the scan names whichever user skill was read rather than only
  agent-handoff.

- Recovery-pilot task E, an investigation whose findings are not on disk.
  Eight pairs on task D showed the package cannot help there: everything a
  session learns before the stop is reading four short files, which its
  successor has to redo to edit them. Task E's report is wrong for one store
  because of two bugs visible only by running it — an offset whose minutes
  lose their sign, and refunds booked to their UTC date — with a misleading
  rounding note and TODO to rule out. Hidden evaluator rows (another store,
  refunds in every store) fail fixes that special-case store B.

- The recovery pilot takes `--fixture`; plans record theirs, and pair and
  trial ids carry its letter (`E-r01`). A fixture can declare its public
  check in `public_check.txt` — task E's is `check_report.py`, not unittest.
  Plans without a fixture are read as task D.

- Window measurements record the first edit to a file the solution changes.
  On task E it came 1.2 to 4.8 seconds after the first checkpoint in four
  sessions that finished in 30 to 48 seconds: both bugs were plain from one
  run of `debug_report.py` and a rule stated in `NOTES.md`, so task E, like
  task D, leaves no window for a package to help in.

- Recovery-pilot task E v2. The offset bug stays; the tools stop printing it,
  the refund bug is gone, and the second cause is in a four-week ledger: two
  tills' exports re-imported, the same receipts under new ids. Evaluators
  check the ledger's hash and add a re-import at another store and two
  genuine look-alike sales. A fixture may widen its scope in `scope.txt`.

- Task E v2 has a window: eight sessions spent 21 to 64 seconds between
  fixing the offset and finding the re-imported receipts, findings that were
  on disk nowhere. With the skill revised to checkpoint before every edit
  that follows new findings, four more sessions all recorded the duplicates
  before removing them — but 8 to 13 seconds before acceptance, so a package
  holds them only in a stretch too short and too variable for a fixed stop.
  Revised again to record findings when established, sessions checkpoint the
  narrowing within seconds of the offset fix but still write the decisive
  finding just before, or after, the fix it calls for.

- Recovery-pilot task E v3: task E v2 with a nine-month, 1.8-million-row
  ledger, so that every run of the report takes 10 to 13 seconds and what an
  investigation establishes costs a successor real time to establish again.
  A fixture's `prepare.py` now writes what it cannot ship into each project
  copy; v3's generates the ledger and finance's figures from a fixed seed.
  The evaluators judge the code on v2's ledger, embedded, to stay fast.

- Task E v3's window is two minutes wide (106 to 142 seconds from the offset
  fix to acceptance in four sessions), but two of the four packages there
  claimed `check_report.py` passed while it still reported two mismatches,
  one recorded nothing new, and the duplicates were again recorded seconds
  before their fix. With the skill revised to record results only from their
  output, four more sessions made no false claim, three recorded the
  narrowing 22 to 24 seconds after the offset fix, and a stop at 100 seconds
  falls inside the investigation in all eight.

- Schema-5 pilot plans stop the source session at 100 seconds, chosen from
  task E v3's eight window measurements; schema-4 plans (task D, D-r07 and
  D-r08) still read back as the 45-second rule they ran under.

- Pilot pair E-r01, the first on task E v3: both sources stopped at 100
  seconds with the offset fixed; the Handoff package held only what the
  diff showed, and its recovery reached acceptance in 251.8 seconds against
  the Baseline's 133.3.

- Pilot pairs E-r02 and E-r03. E-r02's package was again only the plan, and
  Handoff was slower (131.2 seconds against 84.7); E-r03's held the
  narrowing, and Handoff was faster (106.3 against 115.2).

- Schema-6 pilot plans stop the source at 120 seconds. Under 100, both
  Handoff sources that fixed the offset late (E-r01, E-r02) were stopped
  before their next checkpoint could follow a ten-second check; schema-5
  plans still read back as 100.

- Pilot pairs E-r04 and E-r05, at 120 seconds. Over five task E v3 pairs
  Handoff recovered slower in four; recoveries handed the narrowing still
  re-ran the checker to verify, and spent four to seven calls on the package
  itself. On this task the package costs more than it saves.

- `plan.py --withdraw` marks a pending row that will never run, with the
  reason. Used on the four rows the `post-actions-r04` plan was left with,
  whose ids the contaminated v0.3 cohort had already used.

- Codex's pre-launch skill check searched every rendered message for a skill's
  bare name, so unrelated session-context mentions could block a trial. It now
  checks for the exact name-and-description entry in developer skill context,
  treats unknown output or unreadable metadata as unproven, and refuses a
  Codex launch unless the check passes. A no-model synthetic-skill probe
  verified that the installed CLI hides the catalogue entry when disabled.

- A Claude Code target could not run a single command. The adapter's
  `acceptEdits` mode refuses every shell command in print mode, so a Claude
  trial could not run the acceptance check it was told to pass — one
  verification trial was refused four times and finished by editing blind —
  nor the `handoff checkpoint` its package asks for, while a Codex target
  could do both. Benchmark launches now admit exactly `python acceptance.py`,
  read-only Git, and the recording `handoff` subcommands, for both arms. A
  probe against Claude Code 2.1.287 ran each of those and refused
  `python -c` and `handoff run`; a real trial then ran its own acceptance
  check with no refusals. The product adapter is unchanged.

- Claude Code trials were not auditable. Print mode logs only the final
  answer, so a skill read or a `handoff` command would have left no trace for
  the contamination scan. Targets now log stream JSON; the session's first
  event is checked for loaded skills, and the scan recognises Claude Code's
  memory paths as well as Codex's. Verified against Claude Code 2.1.287:
  `--disable-slash-commands` takes the session from 35 skills to none, and one
  real A/60 Baseline trial made eight tool calls, all inside its own neutral
  workspace, with no skill, memory or `handoff` reference in its log.

- The Baseline arm was never a no-handoff condition. Targets ran with their
  developer's own Codex setup, and three things reached them: a globally
  installed agent-handoff skill, which every Baseline agent from r02 on read
  before initialising handoff tracking and running the `handoff` CLI itself;
  persistent memories describing the Baseline/Handoff design, read in most
  trials of both arms; and a working directory named after the arm. All 24
  v0.3 trials are now excluded, each with its reason. Launched targets run in
  a neutral temporary directory with memories off and every user skill
  disabled; before launching, the model's input is rendered with
  `codex debug prompt-input` and the launch refused if a disabled skill is
  still in it; after the run, a log scan excludes any trial that was reached
  anyway. Verified against the installed Codex: the skill is in the rendered
  input without the arguments and absent with them, and one real A/60
  Baseline trial ran with no skill, memory or `handoff` reference in its logs.

- The progress metric carried no information of its own. Both checks run in
  one probe round, so every v0.3 B/60 progress time sat a fraction of a
  second before completion (20.079 s against 20.094 s) — one observation
  reported as two. Task C's milestone was behavioural, and a refactor keeps
  behaviour at every step, so it passed before any work at every snapshot.
  Records now say whether progress was seen in an earlier round
  (`progress_separable`), the summary takes the progress median from those
  trials only, and C's milestone is structural: the shared module exists and a
  consumer imports it.

- A balanced cohort plan recorded an arm order it never ran. `run_trial`
  recomputed the order with the unbalanced shuffle rather than reading the
  plan's rows. The real r06–r09 cohort agreed only by luck; with seed 1, half
  of four replicates would have recorded the wrong order.

- The r01 round was excluded because a Baseline trial ran over budget — an
  outcome, which is not a reason to exclude. Its logs show the independent
  cause: 12 stream disconnects and 17–18 reconnects each in three of four
  trials, with 502/503 responses. `summarize.py --exclusions` now takes such
  reasons from a file, so a summary and a written report set aside the same
  trials; it also prints times to the millisecond rather than as
  `37.617000000000004`.

- Cohort plans can restrict the pre-registered task/snapshot cells with
  repeatable `--task` and `--snapshot` filters, while recording those choices
  in the plan file. Defaults still include every task and snapshot.

- Cohort plans accept `--replicate-start` so a fresh addendum cohort can use
  new trial IDs without overwriting earlier records.

- Cohort plans can opt into `--balance-arm-order`, which deterministically
  balances which arm runs first across replicates within each task/snapshot.

- Benchmark schema v3 separates each fixture's first regression check from
  full acceptance, records independent progress and completion times, and adds
  a cohort-stratified summary that shows missing cells and does not pool tasks,
  snapshots, or pinned agent/model configurations.

- Cohort-plan files now have explicit pending/running/recorded states. A real
  runner launch can claim only the next pending pre-registered trial, preventing
  accidental arm reordering or concurrent duplicate runs. New trial records use
  schema v2, whose fixture, environment, start time, and scope-audit evidence
  are required by the validator while legacy v1 records remain readable.

- Benchmark runner v0.2 evidence: each new record includes fixture hashes,
  platform metadata, planned arm-order metadata when supplied, an externally
  sourced acceptance evaluation, final acceptance logs, a pre-registered scope
  audit, and separate first-completion and process-exit timings. Editing a
  workspace `acceptance.py` can no longer make a trial pass.

- Task B could never produce a completed trial. Its pre-registered edit
  surface allowed only `api.py`, but the source agent's own interrupted work —
  shipped in the 60% and 80% snapshots — had already edited `service.py`, so
  four of eighteen cells were disqualified before any target ran. Worse, the
  package told the Handoff arm to sort in the service layer, so the guardrail
  penalised the arm being evaluated for following the package being evaluated.
  The surface now includes `service.py`, and a test derives the invariant that
  missed it: every file a fixture's snapshots change must be inside the surface.

- A runner killed mid-trial wedged its cohort plan. The row stayed `running`
  forever, every later claim refused, and the only way out was hand-editing
  JSON. A claim now records the process that took it; the next claim names a
  dead holder, and `plan.py --release` returns the row to `pending` — refusing
  while the holder is still alive, since that would let one row be claimed
  twice.

- An invalid trial consumed its plan row as `recorded`, so a cell could end
  short of its required replicates with nothing saying so. It now ends as
  `invalid`, and `plan.py --status` names every short cell.

- The run order was reimplemented inside `run_trial.py` rather than imported
  from `plan.py`. The copies agreed; they would have stopped agreeing silently
  the first time either changed.

- A benchmark trial was never its own Git repository, so the comparison it
  exists to make could not be valid. Prepared inside a checkout — which the
  documented command line does — the package described the *enclosing*
  project: its branch, its HEAD, its commits. Prepared anywhere else, the
  Baseline arm had no history at all, while the design gives it the worktree
  *and* the history. Each decides the result before the target agent starts,
  in opposite directions. Every trial now commits the pre-task state and
  leaves the snapshot's interrupted progress uncommitted, which is what the
  design asked for in the first place.

- The documented benchmark commands could not run. `benchmarks/*.py` put only
  `src` on the path, so every `benchmarks.*` import failed — all of
  `run_trial.py` and Task C's preparation. The tests passed because pytest
  adds the project root itself and they import the modules rather than running
  the scripts; the regression tests now run them the way the README does.

- The checkpoint a trial measures was scrambled. Three fixture sections —
  progress, reasoning, next step — were flattened into "next step" by two
  string replacements, while "done" and "decisions" carried instrumentation
  notes. It is now parsed by heading and rendered through the product's own
  `Checkpoint`, so the package under test is shaped like one a real agent
  writes.

- The package told the target agent it was in an experiment: a
  `benchmark_preparation` reason (not a real handoff reason at all) and
  `benchmark-source` / `benchmark-target` agent names, all rendered into the
  `HANDOFF.md` the Handoff arm reads. That is not a neutral prompt.

- A trial that ran past its budget was recorded as `accepted` *and* invalid at
  once, putting it in the sample and out of it simultaneously. Over-budget is
  now an outcome (`budget_exceeded`) and `invalid_reason` means excluded; the
  validator rejects records that claim both.

- `task-b`'s 60% snapshot had no next step — the only one of nine missing it.

- `benchmarks/plan.py` prints a cohort's run order with arm order randomised
  per cell, as the design requires. Seeded by a string rather than `hash()`,
  because Python randomises string hashing per process and a plan that differs
  every run cannot be pre-registered.

- `run_trial.py` now records `first_verified_progress_seconds` — the design's
  leading comparative metric — by re-running the acceptance check while the
  target works. Turns and provider tokens stay null: collecting them needs a
  telemetry-capable harness, and the design forbids estimating them. A target
  that outruns its budget has its whole process tree killed, so a timed-out
  trial stops spending quota.

### Documented

- The recovery pilot's findings, in `docs/recovery-pilot-findings.md`: on
  these tasks a package costs a recovery more than it saves, because what it
  carries at a stop is re-derived by the successor's first verification and
  taking it over costs four to seven tool calls; agents record the decisive
  finding only as they act on it; and on slow checks they recorded results
  they had not seen, which the skill now forbids.

- Recovery-pilot pair D-r08, the first to run entirely as designed: both
  sources stopped at 45 seconds with nothing on disk, and the Handoff recovery
  received a substantive checkpoint. It recovered in 63.5 seconds against the
  Baseline's 55.5, after re-reading every file the checkpoint said had been
  read and re-deriving the same decision. To edit a file an agent has to read
  it, and on task D the progress before the stop is just that reading, which
  costs seconds to redo. Task D cannot show what a package is for; the next
  pilot needs a task whose pre-interruption findings are expensive to repeat
  and invisible on disk.

- Recovery-pilot pair D-r07, the first at 45 seconds. Its Handoff source
  finished at 33.5 seconds, before the stop — expected in about one session in
  four — so the pair yields no comparison; it is recorded, not excluded or
  re-run. Its Baseline recovery, at 32.4 seconds, was the fastest yet, against
  66.7 to 112.5 in earlier pairs.

- The window in which a handoff package can help, measured: four
  uninterrupted Handoff sessions with the revised skill wrote a substantive
  first checkpoint, before any edit, at 20.7 to 38.1 seconds and completed at
  39.3 to 93.9. Recovery-pilot plans now stop the source session at 45
  seconds (schema 4), inside the window in three of four; 30 seconds had been
  inside it in two. `--measure-window` runs such a session and keeps each
  version of the checkpoint with the time it appeared. Records are in
  `benchmarks/results/window-2026-10-16/`.

- Recovery-pilot pair D-r06, with the skill revised to checkpoint before the
  first edit. Its Handoff source had started tracking but written no
  checkpoint by the 30-second stop — it skipped the empty one as asked and
  had not reached the substantive one — so the package held only the task,
  and the Handoff recovery's 18.7-second lead is noise. The recovery's own
  checkpoint shows the revision working: it records the files read, what
  they do and the decisions taken, after 30 seconds. A package can help only
  between the first substantive checkpoint and completion; 30 seconds falls
  before that window.

- Recovery-pilot pair D-r05, run Handoff first to balance D-r04. Its Handoff
  recovery reached acceptance in 39.6 seconds against the Baseline's 66.7 —
  the reverse of D-r04 — and in each pair the arm that ran first was faster,
  so the two pairs support no direction. D-r05 was the first record to keep
  the package's text: the checkpoint the skill had written by the 30-second
  stop only restated the task, so the recovery received little its prompt did
  not already hold. The consequence is for the skill: in its first 30 seconds
  it records almost nothing a successor could use.

- Time to verified progress and completion time are the same measurement as
  implemented: each fixture has one acceptance script, so for every completed
  trial the two fields hold the same number. The design lists them as two
  comparative metrics; publishing both would present one result as two pieces
  of evidence. Separating them is a fixture change — acceptance split into a
  first regression check and the full set — and is left for that decision.

## [0.9.2] — 2026-09-08

### Fixed

- The built-in TOML reader — the one that loads *every* config on Python 3.9
  and 3.10, which have no `tomllib` — split arrays on commas inside strings and
  never resolved escapes. A command line containing a comma was cut into
  pieces, and every Windows path lost its backslashes. Found by running the
  suite on 3.10 for the first time, against a compatibility claim that had
  never been tested.
- A supervised agent inherited an open standard input. Codex appends piped
  stdin to its prompt, so `handoff run` hung until the stall timeout fired a
  quarter of an hour later. Supervised children now get `DEVNULL`; an
  interactive launch keeps its terminal.
- The commented cooldown in the starter config still suggested one hour, the
  value a real exhaustion had already disproved.

### Added

- A differential test that requires the built-in TOML reader to agree with
  `tomllib` wherever the reference implementation exists.
- A GitHub Actions matrix over three operating systems and Python 3.9–3.13.

### Removed

- `checkpoint.as_json` and `AgentAdapter.capabilities`, both unreachable.
  `capabilities` described what `handoff agents` already prints from the spec,
  and two descriptions of one thing drift apart.

## [0.9.0] — 2026-09-08

### Added

- Reading an agent's own session log, so an interactive handoff records why the
  agent stopped instead of a bare `manual_handoff`. Verified against real
  failures from codex-cli 0.153.4 and Claude Code 2.1.263.
- Both agents publish a real reset time, so a cooldown becomes a measured value
  rather than an estimate. `handoff health` marks those, and `--refresh`
  updates them without waiting for a handoff.
- `handoff sessions`, which prints exactly what was read and from which file.
  Reading someone's private logs has to be auditable.

### Fixed

- The failure classifier missed Claude Code's real message. Codex says "usage
  limit"; Claude Code says "session limit", and only the first was covered.
- Session files were matched to a project by the first record's working
  directory. Claude Code's transcripts open with several records that have no
  working directory at all, so every one of them was skipped.

### Security

- Session reading extracts only the failure message and the rate-limit
  telemetry, only from sessions recorded for the current project, and can be
  turned off entirely. A session log holds whatever the agent saw, and the
  handoff package is fed straight to another agent.

## [0.7.0] — 2026-09-08

### Added

- `handoff tests`, which fills the `Latest test results` section the package
  had always rendered and nothing had ever written.
- Previous tasks are archived under `.agent-handoff/archive/<task_id>/` instead
  of being left in place.

### Fixed

- `init --force` left the previous task's journal and checkpoint behind, so the
  next handoff handed the new agent the *old* task's reasoning. Being
  confidently wrong about the work is worse than knowing nothing about it.
- A manual `switch` never recorded that an agent had run out, so the chain
  could not later notice it had recovered.
- The chain gave up at its tail even when an earlier agent's window had reset.
- `switch` held the write lock while waiting for the agent it had launched,
  blocking the very checkpoints that agent was asked to record. Found while a
  real handoff was in progress.
- `handoff config` required an initialised store, though configuration belongs
  to the project and exists before any task.
- The quota cooldown was an hour. A real Codex exhaustion reported a five-hour
  window with 226 minutes left, so an hour called the agent ready almost three
  hours early.

## [0.6.0] — 2026-09-08

### Added

- Health-aware agent selection: an agent that recently ran out is moved to the
  back of the chain rather than launched to find out. Health is per user,
  because quota belongs to an account rather than to a repository.
- `handoff health`, with per-reason cooldowns configurable in `[cooldowns]`.

### Fixed

- The per-user directory shares its name with a project store and sits above
  every path under the home directory, so `find_root` mistook the home
  directory for a project root from anywhere. A store is now identified by its
  `task.json`.

## [0.5.0] — 2026-09-07

### Added

- Advisory locking, so only one command writes at a time. A lock whose holder
  is gone is broken automatically; a lock from another machine is respected.
- `handoff verify` and `handoff recover` for damage, drift and leftovers.
- Package validation before any handoff. An agent started on a truncated or
  stale package looks busy while working from the wrong state.
- A stall timeout. An agent retrying against an unreachable endpoint prints
  nothing and never exits, which is the same lost time this tool exists to
  prevent. Found by probing a real CLI, which produced no output for 90 seconds.

### Fixed

- An append after a killed write spliced two records into one unreadable line
  and lost the new one too.

### Notes

- Liveness is checked with `OpenProcess` on Windows, never `os.kill(pid, 0)` —
  CPython maps that to `TerminateProcess`, so the probe would kill the process
  it was asking about.

## [0.4.0] — 2026-09-07

### Added

- Agents are described as data. A config table is a complete adapter, and the
  same tables correct a built-in whose flags differ. Gemini, OpenCode and Pi
  ship alongside Codex and Claude Code.
- Each agent declares two command lines: `codex "<prompt>"` drives a terminal
  UI and refuses piped stdio, which is exactly how a supervised run starts it.

### Fixed

- `codex exec` defaults to a read-only sandbox, where the agent can reason but
  never change a file — a supervised run would have produced nothing to hand
  on. Both built-ins now ask for the least privilege that still works.

## [0.3.0] — 2026-09-07

### Added

- A configurable, ordered fallback chain, walked in either direction.
- `handoff config`, and a TOML reader that falls back to a built-in parser on
  Python versions without `tomllib`.

### Fixed

- `switch --dry-run` wrote the package and recorded a failure that never
  happened. A dry run must not touch the journal.

## [0.2.0] — 2026-09-07

### Added

- Semantic checkpoints in `state.md`, with a token budget and a staleness note.
  Deterministic state says what happened; this is the only place that records
  why.
- The checkpoint protocol given to the working agent, so it maintains its own.

## [0.1.0] — 2026-09-07

### Added

- Supervised runs with failure classification and automatic failover.

### Fixed

- The classifier matched an agent's output regardless of exit code, so an agent
  that finished cleanly after reading rate-limiting code was handed off anyway.

## [0.0.1] — 2026-09-07

### Added

- The handoff store, deterministic git state capture, `HANDOFF.md` rendering,
  and the adapter layer. Manual handoff only.
