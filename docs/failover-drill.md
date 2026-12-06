# Failover Drill

What happens when the agent doing the work runs out of quota partway
through, with real agents end to end: does `handoff run` notice, hand the
task on, and does the next agent continue from where the first stopped? The
offline tests rehearse this with scripted agents; this drill runs it with
Codex and Claude Code. It was run twice on 2026-11-13, against agent-handoff
0.10.0 and then with the change it led to, using Codex CLI 0.166.0 and
Claude Code 2.1.317.

## How it is run

The task is `benchmarks/failover_drill/project`: two small modules,
`stats.py` and `report.py`, with five bugs between them and nine unit tests,
of which seven fail and one errors. The prompt asks for the tests to pass
without changing them.

Waiting for a real quota exhaustion is not practical, so the primary is a
wrapper, `benchmarks/failover_drill/drill_agent.py`. It starts the real
agent exactly as the built-in adapter does, with the project's done check
allowed, and passes its output through; once the agent first changes
`stats.py` or `report.py` it waits `--grace` seconds (eight by default),
kills the agent's whole process tree, prints the usage-limit message that
agent itself prints, and exits 1. To the supervisor that is a real
exhaustion.

```text
cp -r benchmarks/failover_drill/project <scratch>/drill && cd <scratch>/drill
git init -q && git add . && git commit -qm "drill"
handoff init "Fix the bugs in stats.py and report.py so that python -m unittest passes. Do not change the test files."
```

and in `.agent-handoff/config.toml`:

```toml
primary = "codex-drill"
fallback = ["claude-code"]
health = false            # the drill agent is not real; keep it out of the health record
done_check = "python -m unittest -q"

[agents.codex-drill]
executable = "python"
exec = ["<checkout>/benchmarks/failover_drill/drill_agent.py", "codex", "{prompt}"]
```

For the reverse direction, `primary = "claude-drill"` and
`fallback = ["codex"]`, with
`exec = [".../drill_agent.py", "claude-code", "--grace", "0", "{prompt}"]`.

then `handoff run`. The drill spends a little of both agents' quota.

## First run: 0.10.0

| Time | |
|---:|---|
| 0 s | `handoff run` adopts `codex-drill`, the configured primary, over the default `init` had recorded |
| 34.7 s | Codex runs the tests (7 failures, 1 error), records the result and a checkpoint |
| 39 s | Codex fixes all five bugs in one patch |
| 42.6 s | Codex runs the tests again: all nine pass. It is about to record that |
| 47.7 s | The wrapper stops Codex with a usage-limit message |
| 48 s | The supervisor classifies it as `quota_exhausted`, writes the package, starts Claude Code |
| 97 s | Claude Code exits; the done check passes; the task is `done` after one handoff |

What held:

- **The failure was recognised and handed on**, and Codex's uncommitted
  fixes reached Claude Code intact: the final diff is exactly Codex's.
- **Claude Code began with `handoff resume`**, as the resume instructions
  now say, and ran it through PowerShell — so allowing the handoff CLI
  through PowerShell as well as Bash was necessary.
- **Freshness was right.** Codex was stopped before recording the passing
  run, so the latest result in the package was the failing one from before
  the fix, and it was marked stale; Claude Code's checkpoint said so.
- **Claude Code could checkpoint**, which it could not before 0.10.0.
- **The done check verified the work.**

What did not: **Claude Code could not run the tests.** Its command line
allows the handoff CLI and nothing else, so it tried `python -m unittest`
three times, was refused each time, and could only check its predecessor's
work by reading it. It recorded "run the tests" as its next step. The done
check made the outcome right, but had the task been handed on again, the
next agent would have inherited a conclusion nobody had verified.

## Second run: the done check allowed and named

With a `done_check` configured, an agent whose command line lists the
commands it may run — Claude Code's `--allowedTools` — is now also allowed
that one command, through either shell, and every agent in the chain is
told it is the command that decides whether the task is done. Naming it
matters: in the first run Claude Code tried `python -m unittest` where the
check was `python -m unittest -q`, and a permission for one does not cover
the other.

The same drill again: Codex fixed everything by 38.4 seconds and was stopped
at 47.1. Claude Code then made five calls and no others — `handoff resume`,
`python -m unittest -q`, `handoff tests --help`, recording the passing
result, and a checkpoint — none refused, and finished in 31 seconds from
the handoff against 49 in the first run. The task ended `done` after one
handoff, with the successor's own verified result as the latest test
record.

## Claude Code to Codex, stopped mid-change

The first two runs left the successor nothing to continue: Codex fixes all
five bugs in one patch, so by the time it was stopped the work was done.
Claude Code edits one file at a time, so with it as the primary and the
wrapper stopping it on its first edit (`--grace 0`), the work is genuinely
half-done. Codex takes over. Run twice on 2026-11-15, the second time with
the change the first led to.

**First run.** Claude Code read the four files, fixed the median in
`stats.py` at 18.4 seconds, and was stopped at 19.0, with four of the five
bugs still in place. Codex took over, kept that fix, made the other four,
ran the done check itself, recorded the passing result and checkpointed; the
task ended `done` after one handoff, 67 seconds after the handoff.

But the package's checkpoint read "None recorded": Claude Code had edited
before checkpointing, and never ran a `handoff` command at all. It has no
agent-handoff skill installed on this machine — Codex does — so all it had
was the checkpoint protocol `handoff run` appends to the task, and that
still said to checkpoint "when you complete a meaningful milestone". The
rules the recovery pilot had arrived at — checkpoint before the first edit,
record findings when they are settled, record results from their output —
were in the skill and nowhere else. Codex recovered anyway, because one
reading of the code was enough here; on a task where the first agent's
reading is expensive, the successor would have had to repeat it.

**Second run.** The protocol now carries those rules. Claude Code read the
files and, at 28 seconds, before touching anything, checkpointed what it had
found and meant to do: all five fixes, each with its reason, and "apply the
5 fixes, run python -m unittest -q" as the next step. It edited `stats.py`
at 31.8 seconds and was stopped at 32.3. Codex took over with that plan,
completed it and verified it, and the task ended `done` 47 seconds after
the handoff.

| | First run | Second run |
|---|---|---|
| Checkpoint before Claude Code's first edit | none | diagnosis and plan for all five fixes |
| Claude Code stopped at | 19.0 s, one fix made | 32.3 s, one fix made |
| Codex kept the fix and made the rest | yes | yes |
| Handoff to acceptance | 67 s | 47 s |

## Claude Code working directly, with the skill installed

The drills above run the agent under `handoff run`, which tells it the
checkpoint rules. Worked with directly, an agent has only its skill. After
the Claude Code on this machine was given the skill, the same task was given
to it directly on 2026-11-23 — `claude -p` with the task alone, not
mentioning handoff, allowed to run `handoff` and the tests — to see whether
it would track the work by itself.

**It did not.** The skill was loaded — Claude Code listed it at start-up —
but never used: Claude Code read the four files, made five edits, ran the
tests, and finished in 36 seconds with no `handoff` command at all, so a
stop partway would again have handed over only a diff. Claude Code decides
whether to use a skill from its description, which said to use it for work
"that may outlast one agent"; an agent cannot know that, and a task that
looks like half a minute's work plainly will not.

**The description now says when, in terms an agent can check**: before
changing any file in a Git repository to implement, fix, debug or test
something, however small the task looks, and whenever the repository
already has a package. Run twice more with that, Claude Code used the skill
both times, and both times as it asks: `handoff init`, then, before its
first edit, a checkpoint with the diagnosis of all five bugs and the fix
for each; after the tests, the result recorded from their output together
with a closing checkpoint, in one command.

| | Before | After, run 1 | After, run 2 |
|---|---|---|---|
| Skill used | no | yes | yes |
| Checkpoint before first edit | none | five bugs and fixes | five bugs and fixes |
| Test result recorded | no | yes, current | yes, current |
| Time | 36 s | 49 s | 48 s |

Both packages, though, named Codex as the agent doing the work:
`handoff init` without `--source` records the configured primary, here the
default. A `handoff switch` from such a package would have handed the task
to its fallback — Claude Code itself. The skill now tells the agent to
pass `--source` with its own name.

Run once more with that, Claude Code passed `--source claude-code`, and
`handoff init` refused it: "no fallback agent for 'claude-code'". With the
default chain, Codex then Claude Code, nothing comes after Claude Code, and
`init` looked only after the source. Claude Code worked it out in three more
calls — reading `init --help`, then adding `--to codex` — and the package
recorded it correctly, with its diagnosis checkpointed before the first edit
as before. `handoff switch` had the same gap. Both now hand to the first
other agent in the chain that has not run out on the task when nothing
comes after the source.

## The shorter skill, measured with Codex

The skill was then cut to cost fewer steps: no separate version check,
`handoff init` and the first checkpoint in one shell command before the
first edit, and about 30% fewer words. On 2026-12-06 the same task was
given directly to Codex (0.172.0, `gpt-6.2-sol`, medium) four times, twice
with the 0.13.0 skill and twice with the new one, in the order old, new,
new, old. Memories were off, `agent-handoff` was the only user skill
enabled, a preflight confirmed it was the only one Codex could see, and
each run worked in a directory with a random name. Claude Code could not
be used: its login had expired.

| | Old, 1 | Old, 2 | New, 1 | New, 2 |
|---|---|---|---|---|
| Commands that ran `handoff` | 4 | 5 | 2 | 2 |
| All commands | 10 | 11 | 9 | 10 |
| Checkpoint before first edit | yes | yes | yes | yes |
| Test result recorded | yes | yes | yes | yes |
| Tests pass | yes | yes | yes | yes |
| Time | 54 s | 51 s | 51 s | 51 s |

With the old skill Codex spent a command on `handoff --version` each time,
and once on `handoff resume` with no package to resume; then `init`, the
checkpoint and the test record. With the new one it ran `init` and the
checkpoint together, then the test record — in one run the result and a
closing checkpoint, as the skill allows. What it recorded was as
substantive as before: each pre-edit checkpoint named the fixes for the
bugs it had found. Two runs a side on one small task show the saving in
commands, two or three per task; the times are too close, and the runs
too few, to show one in seconds.

## What the drills do not show

They are one small task, run once or twice in each direction; the times
are indications, not measurements. In every run one reading of the code
was enough for the successor to finish, so they show that the path works
and that the package carries what it should, not how much it saves on work
whose findings are expensive to repeat — the question the recovery pilot
studied, with the answer in its [findings](recovery-pilot-findings.md).
