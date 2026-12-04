---
name: agent-handoff
description: Track coding work in a Git repository with the handoff CLI, so that another agent can take it over if this one stops partway. Use before changing any file in a Git repository to implement, fix, debug, or test something, however small the task looks, and whenever the repository has a .agent-handoff/ directory or a HANDOFF.md. Do not use for answers, translations, or read-only questions that change no files.
---

# Agent Handoff

The `handoff` CLI keeps durable task state in a gitignored `.agent-handoff/` directory: repository evidence, your checkpoints and test results. If you stop partway, the next agent starts from them. Keep the cost low: a handful of commands per task, each at a moment that matters, never one after every command.

If `handoff` is not on `PATH`, run `python -m agent_handoff` with `PYTHONPATH` set to a source checkout's `src` directory (PowerShell: `$env:PYTHONPATH = "<checkout>\src"`). If neither works, say so once and carry on with the task; do not invent another state format.

## Starting

- **A package exists** (`.agent-handoff/` or `HANDOFF.md`): run `handoff resume`. It checks the package and prints it against the code as it is now: checkpoint, repository state, live diff, and whether the latest test result still holds. You do not need `status`, `verify`, or a separate read of `HANDOFF.md` or the diff. Where the live diff and a checkpoint disagree, the diff is right. A result marked current need not be re-run; re-run a stale or unknown one before relying on it. Preserve worktree changes unrelated to the task.
- **No package**: read the code the task touches and choose an approach, then, before your first edit, start tracking and write the first checkpoint in one shell command:

```text
handoff init --source <you> "<the user's task, faithfully>"; handoff checkpoint --objective "..." --done "..." --decision "..." --next "..."
```

`<you>` is the agent you are (`codex`, `claude-code`, ...); without it the package names the configured primary, which may be another agent. Do this without asking, unless the user says not to track the task.

## Checkpoints

Record only what a successor cannot get from Git or from re-running a command: what you found, why you chose what you chose, and the next step. The diff already shows what changed.

- **Before the first edit:** which files and functions matter and what they do now, the approach and why, the concrete first change.
- **When a run or a reading settles something:** a cause confirmed or ruled out, what a still-failing check's remaining failures have in common, the evidence that located a fault. Write it then, with the evidence, even if the change it calls for is some way off. Until it is written, it exists only in your context.
- Skip checkpoints that only restate the task or say work has started.

`--done` and `--decision` are repeatable; later calls patch the checkpoint (`--show` reads it; `--replace` starts afresh). Add `--problem` only for something that blocks progress.

On a small change this comes to one checkpoint before the edit and one test record after it. Add more only when something is settled that the diff will not show.

## Test results

Record a meaningful run's actual command and exit code once you have read its output, before editing again. The record is tied to the code as it is then. Above all, record the first check after a fix: whether the fix worked exists nowhere else.

```text
handoff tests "python -m pytest -q" --exit-code 0 --summary "291 passed"; handoff checkpoint --done "..."
```

- Add the checkpoint, as above, only when the result settles something.
- State what the output said ("2 mismatches, B 09-17 and 09-23"), not what you expect. Never chain `handoff tests` onto the command that produces the result, and never record a check that has not returned: a successor trusts a recorded pass.
- Never claim a test passed or a package was verified without running the command in this task.

## Handing over

- `handoff pack --to <agent>` renders `HANDOFF.md`. Run it only when handing work over or when the user asks for a package; at the end of finished work it gives no one anything.
- `handoff switch` and `handoff run` start another agent and spend the user's quota: run them only with the user's explicit authorization, and use `--dry-run` or `--no-launch` when they ask only to prepare a handoff.
- If `handoff verify` reports damage or drift, say so before handing over. `handoff recover --dry-run` shows what recovery would do; `--break-lock` needs explicit authorization, since it can disrupt a live process.
