# Long-Task Value Test: Plan

The recovery pilot answered "no" for short tasks: a successor re-derived in
its first check whatever the package said, and taking the package over cost
more than that saved ([findings](recovery-pilot-findings.md)). Its limits
named the case it could not test: a session whose context is large and was
built over a long time. This plan is for that test.

**Outcome (2026-12-03):** phase 1's gate failed twice and the test stopped
there; see [the end of the test](#phase-1-second-attempt-and-the-end-of-the-test).

## The question

> When a long coding task is interrupted after its session has learned things
> that are expensive to learn again and that the repository does not show,
> does the package make the task cheaper to finish?

"Cheaper" is time to full acceptance, and tokens, for the session that
finishes the task. The package must pay for what it costs the session that
writes it, so that cost is measured too (see *Full accounting*).

## What the task has to reward

The pilot found what a package can carry that a successor's own first check
does not recover:

1. **Causes ruled out by experiments that are slow to repeat.** "The
   timezone conversion is not it: switching it changed nothing" saves a
   successor the runs that established it, if it trusts the statement.
2. **Attempts that were tried and reverted.** A reverted change leaves
   nothing in the diff. If the obvious fix for one fault breaks something
   fixed earlier, and only the slow check shows it, a successor without the
   package is likely to try that fix again.
3. **Where a long sequence stands.** Which of several faults are fixed and
   verified, which remain, in what order they surfaced.

The third is mostly on disk, as the diff and the recorded test results. The
first two are not, and they are what the task is built around. A task where
neither occurs repeats the pilot.

## The fixture: task F

A new fixture under `benchmarks/fixtures/task-f/`, in the harness's existing
format (prompt, project, partial, reference, public check, scope, generated
data, acceptance), with these properties:

- **A slow check.** The public check, run on generated data, takes 20–30
  seconds, so every experiment costs something. Task E v3 showed that ten
  seconds was enough to open a window; longer makes each avoided run count.
- **Faults that surface in sequence.** Four faults, each hidden until the one
  before it is fixed (the check reports the first class of mismatch it
  finds). This makes the session long without padding, and gives the stop
  rule a stage on disk to key on.
- **A plausible decoy for each of at least two faults.** The symptom points
  first at a cause that one or two slow runs rule out. The skill already asks
  for "a cause confirmed or ruled out" to be checkpointed with its evidence.
- **One fix that has to be reverted.** The direct fix for the third fault
  changes a shared helper and breaks the first fault's fix. Only the full
  check shows it. The working fix is local. A session that tried the direct
  fix will have reverted it before the stop.
- **A target length of 20–40 minutes** uninterrupted for Codex at medium
  effort. This cannot be known before running it, which is what phase 1 is
  for.

Calibration, as for the earlier fixtures, must show that the initial state
fails, each partial stage passes exactly its stages, the reference passes
everything, each decoy fix and the direct (wrong) fix for the third fault are
rejected, and no fix outside the scope can pass.

## Design: one snapshot, two recoveries

The pilot ran a separate source session in each arm and stopped both at the
same time. This plan changes that. One Handoff source runs, and at the
pre-registered stop point the harness copies the repository, packs the
package as the product would at a stop, and lets the source run on to the
end. From each snapshot two recoveries start:

| Recovery | Repository | Package | Skill |
|---|---|---|---|
| Handoff | the snapshot | the package from the stop | on |
| Baseline | the snapshot, with `.agent-handoff/` and `HANDOFF.md` removed | none | off |

Why:

- **It compares what the question asks:** the same disk, with and without the
  package. Separate sources differ in what they got done by the stop, and the
  pilot's pairs were noisy for that reason.
- **It halves the cost.** Each source is a long session; one source serves
  both arms, and also counts as a window measurement, because it is not
  stopped.
- **A copy is a fair stand-in for a stop.** What a successor receives after a
  stop is what was on disk and in the package at that moment. The one
  difference is a write in flight, which the snapshot can catch half-done
  just as a kill can.

What it gives up: a Baseline *source* would not have spent time on
checkpoints, so its disk at the same moment might be a little further on.
That cost is measured separately (*Full accounting*) rather than folded into
the pair.

Arm order and recovery seeds are drawn before each snapshot and recorded.
The pilot's five E v3 pairs all drew Handoff first; this design runs the two
recoveries of a snapshot in random order, from identical copies.

## Measures

**Primary:** time to full acceptance of each recovery, paired by snapshot.

**Mechanism**, from the session logs. The pilot found this was stronger
evidence than the times:

- slow-check runs by each recovery;
- decoy experiments repeated by a recovery after the package had recorded
  them as ruled out (Baseline: experiments on a cause the source had already
  ruled out);
- whether the Baseline recovery retried the reverted fix;
- the Handoff recovery's calls spent on the package (`handoff` commands and
  reading it).

**Tokens:** input and output tokens per recovery, from the Codex session log
(Claude Code: from `stream-json`).

**Guardrails**, as in the pilot: in-scope changes only, no contamination
(the Baseline recovery never touches `handoff`), and the final acceptance
check repeated on failure with its output kept.

**Package quality at the stop:** whether the package holds the ruled-out
decoys and the reverted attempt, judged against the source's log, not
against what the recovery did.

## Full accounting

The value of the package to a team is the recovery saving minus what writing
it cost the source. From the source sessions (all of which run to the end):

- wall time and tokens spent in `handoff` calls and the turns that wrote
  checkpoints;
- compared against two uninterrupted sessions with the skill off, for total
  time to acceptance.

The result reports the saving per recovery, the cost per source, and the
break-even interruption rate: how often a session would have to be stopped
before the package pays overall.

## Phases and gates

**Phase 0: build and calibrate the fixture (no quota).**
Write task F and its evaluators. Calibrate with scripted solutions (each
stage, each decoy fix, the reverted fix, the reference). Extend
`benchmarks/recovery_pilot.py` with:

- a snapshot-at-stop mode that copies the repository and packs without
  stopping the source;
- recoveries from a shared snapshot, with the Baseline copy stripped of the
  package;
- log counters for slow-check runs and decoy experiments;
- budgets and stall timeouts sized for sessions of 40 minutes.

Unit tests cover the new harness code offline. Gate: calibration passes.

**Phase 1: is there a window? (quota: about 2 source sessions)**
Run two uninterrupted Codex Handoff sources. Gate, all of:

- each runs 15 minutes or more;
- in at least one, a decoy is explored and ruled out, or the direct fix is
  tried and reverted;
- the package records it before the next stage's fix, with at least 60
  seconds of slow-check work between the record and that fix.

If the gate fails, revise the fixture once and repeat. If it fails twice,
stop and write it up: two honest attempts at a task that rewards a package
would themselves be a finding about how agents work.

**Phase 2: freeze the stop rule (quota: about 2 more sources).**
Two more uninterrupted sources. From the four, freeze the stop rule before
any recovery runs: a stage on disk plus a delay (for example "the second
stage first passes, plus *D* seconds"), chosen so that the stop falls after
the ruled-out work is recorded and before the next fix in most sessions.
Freeze, in the same commit, the decision rule below.

**Phase 3: paired recoveries (quota: 5 sources, 10 recoveries).**
Five Codex sources with snapshots under the frozen rule; two Codex
recoveries from each snapshot.

Pre-registered decision rule: **the package pays on this task** if both

- the Handoff recovery is faster in at least 4 of 5 snapshots, with a median
  saving of at least 20%; and
- in at least 3 of 5, the Baseline recovery repeats a slow experiment or the
  reverted fix that the Handoff recovery skips.

Otherwise it does not, and the result is reported as the strongest case the
project could build.

**Phase 4, optional: the other agent (quota: 10 Claude Code recoveries,
2 no-skill sources).**
The product's own scenario is a hand-off between agents. Run Claude Code
recoveries, Handoff and Baseline, from the same five snapshots, and the two
no-skill sources for the full accounting (these can run in phase 3).

## Cost

All figures are estimates until phase 1 measures the real length.

| Phase | Sessions | Agent time |
|---|---|---|
| 1 | 2 sources | about 1 hour |
| 2 | 2 sources | about 1 hour |
| 3 | 5 sources, 10 recoveries | about 5 hours |
| 4 | 10 recoveries, 2 sources | about 4 hours |

A Codex usage window resets after five hours, so phase 3 will span more than
one window, and probably more than one day. Each phase stops at its gate
before the next is asked for.

## Isolation

The pilot's isolation carries over: neutral trial directories outside the
repository, Codex with skills and memories off for the Baseline arm,
preflight-checked prompt input, and a log scan that invalidates a Baseline
recovery that touches `handoff`.

Claude Code needs the same before phase 4. The skill is installed globally
at `~/.claude/skills/agent-handoff/`, and a Baseline recovery must not see
it. A mechanism has not been chosen. The candidates are a separate config
directory and disabling the skill for that run, both untested, and whichever
is chosen has to be checked with a preflight run that lists the skills the
session sees.

## Rules for the duration

- **The skill and the product do not change** between phase 2 and the end of
  phase 3. A change found necessary is recorded and made afterwards. The
  pilot revised the skill four times mid-run, which left its pairs measuring
  different things.
- **Every plan is registered before it runs**, with its seeds, its stop rule
  and its decision rule, as the pilot's were.
- **Results go in a log beside the pilot's**, and a findings document at the
  end, whatever the answer.

## Not covered

- Human interaction: clarifications given to the source in conversation,
  which no repository holds, are a strong case for a package but cannot be
  run unattended.
- Multi-day work: sessions resumed after hours, by a person who has also
  forgotten. That needs a different design.
- More than one fixture. A positive result on task F shows a package can pay
  where a task is built to reward it; how often real work looks like task F
  is a separate question.

## Status of phase 0

Phase 0 is done; its gate, the calibration, passes.

- **Task F**, in [`benchmarks/fixtures/task-f/`](../benchmarks/fixtures/task-f/README.md):
  a four-stage billing pipeline over about 770,000 generated events, with
  the four faults, the two decoys (the daylight-saving rules, the invoice
  lines' rounding) and the direct fix that has to be undone (ordering
  `sort_key` by time breaks the revision rule). The public check takes about
  22 seconds and reports the first stage that differs.
- **Its evaluators**, judging the code on a small year of their own with
  accounts, regions, tax rates and credits the project does not have.
- **`benchmarks/long_task.py`**: the plan (frozen hashes, stop rule, power
  mode, each source's recovery order), the source run with a snapshot that
  does not stop it, recoveries from the snapshot with the package stripped
  for Baseline, edit histories with their text, the fixture's signatures of
  decoys tried, and tool calls, tokens and machine faults read from the
  Codex session log. `run_bounded_process` gained the snapshot trigger. An
  offline end-to-end test runs a stand-in fixture through a source and both
  recoveries.

The full calibration, in about seven minutes, ran the public check 19 times
with no fault:

- both evaluators told all thirteen variants apart: the stages in order, each
  fault on its own, the three rejected fixes and the alternative correct one;
- the public check stopped at the stage each of those thirteen leaves wrong,
  and passed the reference and the alternative;
- the pilot's calibration of the initial, partial and reference states gave
  the same answers twice.

### The machine

The machine the test runs on fails at random under sustained load. In its
performance power mode, with the first, larger year of two million events
(1.3 GB a run), the public check failed about one run in ten on Python 3.12,
most runs on 3.10 and one in five on 3.13, with errors no code can produce
(an `int` where a `datetime` must be, an object compared with a string,
access violations); a deterministic stress script showed the same on its
own. In the balanced power mode the faults became rare -- one segmentation
fault in 24 runs -- but each check took three times as long. Three changes
follow:

1. **Every session runs in the balanced mode**, and the plan records the
   mode.
2. **The year is smaller**, about 0.5 GB a run, so that the check takes
   about 22 seconds in that mode, as the prompt says.
3. **A session that saw a fault does not count.** Each tool output in the
   Codex log is scanned for the signs of one (a segmentation fault, an
   access violation, `Fatal Python error`, `error return without exception
   set`, exit code 139 or 0xC0000005). A recovery that saw one is invalid
   and is run again; a source that saw one before its snapshot gives no
   recoveries. A fault that shows only as a plausible wrong answer cannot be
   caught this way; the repeated calibration is the guard against that.

## Phase 1, first attempt: no window

Source `s1` (Codex 0.168.0, `gpt-6.2-sol`, medium effort, balanced power
mode) passed acceptance **90 seconds** after it started; the session ended
at 132 seconds. It read all of `billing/`, `NOTES.md` and the check, ran the
check once (stage 1 differs), and wrote its first checkpoint, naming all
four faults, before changing anything. It then fixed all four in one patch;
for the third it took the alternative correct route (`sort_key` by time,
with revision selection kept apart from the credit order). It touched
neither decoy, ran the passing check once, and used 414,000 tokens, almost
all of them cached. No machine fault; the session is valid.

The gate needs 15 minutes, so it fails, and by far enough that `s2` was not
run. The design assumed that a fault is found by running the check, and so
that each one waits for the one before it. It is not: `NOTES.md` states
every rule exactly, each fault is a place where the code visibly disagrees
with a rule, and reading the two side by side finds all four at once.
Sequencing, the slow check and the decoys never came into play.

That is the first of the two attempts the gate allows. Before the second the
fixture is revised as below; if the revision fails the same way, the result
to write up is that a capable agent clears a staged debugging task by
reading, and a package has nothing to carry.

## Task F, revision 2

The principle: **each fault must be a question that only finance's figures
answer.** The notes give each rule at the level a real team's notes would,
and at each faulty point the wording admits two or three readings. The code
implements one of them, cleanly and without comments that point anywhere.
Finance's figures match exactly one. Reading tells a session where to look
and what the candidates are; only an experiment -- a full check, or a script
of its own over `data/` and `expected/` -- tells it which. A candidate ruled
out is the thing a package records and a successor would otherwise test
again.

As built (the draft had a fifth question, the base of `MB`; it was dropped,
since a unit stated in the notes is not open, and the revision question
took its place as the warm-up):

| Stage | Notes say | The project's reading | Finance's | Other readings |
|---|---|---|---|---|
| usage | "the latest revision replaces the earlier ones"; rows arrive in no particular order | latest by `ts` | highest `rev` | last uploaded |
| charges | compute "is reported as intervals"; peak is 08:00--20:00 local | the whole interval in the band at `ts` | split between the bands, the interval ending at `ts` | whole at its start; split, starting at `ts` |
| billable | the credit "pays for the month's charges ... until it runs out" | in `sort_key` order (collector, id) | by `ts` | by the interval's start; the direct fix, `sort_key` by time, breaks the revisions when they were fixed through `sort_key` |
| invoices | "tax is at the account's country rate, rounded half up to the cent" | per line | once, on the rounded lines' sum | on the exact sum |

Changes around them:

- **No hints in the code.** Comments such as "edge-2, since its firmware
  update" go; each function documents what it does, not what the notes say.
- **The check stays as it is**, the first stage that differs and up to
  twelve rows. Rows localise a fault (an account, a month, a meter) but do
  not choose between the readings.
- **The generator makes every reading distinguishable**, both in the year
  the project gets and in the evaluators' own year: out-of-order revisions,
  compute intervals that cross 08:00 and 20:00, credits that run out
  mid-interval, subtotals where the rounding choices differ. Calibration adds
  one rejected variant per wrong reading, so each must fail both the public
  check and acceptance.
- **The alternative correct routes are accepted** where a reading can be
  implemented in more than one place, as now.
- **The signatures** are read by behaviour: each version of `billing/` in
  the edit history runs on four tiny inputs, one per question, built so that
  each reading gives a different answer. They report which reading the code
  took when, the wrong readings tried, and each time a question that was
  right went wrong again (the direct fix and its revert).

Risks, said in advance:

- **A session can test a reading in seconds** with its own script on one
  account, rather than with the 22-second check. That is still an
  experiment whose result the repository does not show, and it costs tokens
  and turns; the measures already count them. What it weakens is the
  wall-clock saving, so the decision rule's time criterion may be harder to
  meet than its "repeats a ruled-out experiment" criterion.
- **Unfairness.** If a reading is not decidable from the data, the task is a
  guess, not a debugging task. The calibration has to show that each wrong
  reading changes at least one row of the stage it belongs to.
- **It may still be short.** Five questions with two or three answers each
  might take a strong model ten minutes. Phase 1 measures that, as before.

**Calibration of revision 2** passes, in about twelve minutes in the balanced
mode: both evaluators judge all sixteen variants as they should (the stages in
order, each fault on its own, the six wrong readings and the alternative);
the public check stops at each one's stage, each run 21--28 seconds with no
fault; and the pilot's calibration gives the same answers twice. On the
evaluators' small year the thinnest margins are the credit by the
interval's start (2 rows differ) and tax on the exact sum (1 row); on the
project's year every wrong reading differs in its stage.

## Phase 1, second attempt, and the end of the test

Source `s3` (Codex 0.172.0, `gpt-6.2-sol`, medium effort, balanced power
mode, revision 2 of task F) passed acceptance **172 seconds** after it
started; the session ended at 218 seconds. No machine fault; valid.

What it did:

1. Read the notes, the code and the check, and ran the check: the usage
   stage differs. It read the revision rule as "highest `rev`", fixed it, and
   checkpointed why.
2. Ran the check again (charges differ, compute only) and, alongside it,
   wrote **one script of its own** that loads the pipeline's stages once and
   scores readings against `expected/` in memory. In two runs of it, about
   ten seconds in all, it scored:
   - compute split forward from `ts`: 958 rows differ; split backward: 0;
   - the credit by `ts`: 0; by each segment's start: 234; by meter: 1,260;
   - tax per line: 63 invoices differ; on the rounded lines' sum: 0.
3. Checkpointed exactly that -- which readings match and which were ruled
   out, with the row counts -- implemented all three, and passed the full
   check once.

The signatures saw no wrong reading tried, because none was ever written
into `billing/`: every wrong reading was tried and ruled out inside the
script, and the checkpoint is the only place they survive.

**The gate fails a second time** (15 minutes needed; 3), so, as the plan
says, the test stops here and `s4` was not run.

### What the two attempts show

- **The package recorded the right things.** `s3`'s checkpoints are the
  content this plan was built to reward: readings ruled out by experiment,
  with their evidence, and the decision taken. A successor given them would
  not need to test those readings again.
- **But establishing them was cheap.** The fixture made each experiment
  cost a 22-second check. The agent did not pay that: it loaded the data
  once and tested every candidate in memory, at about a second each. What
  the package saves a successor is that minute, less the cost of reading
  and trusting it -- the pilot's finding again, at a larger scale.
- **A fixture cannot easily make experiments expensive.** In the first
  version the faults were visible by reading; in the second they needed
  experiments, and the agent made the experiments cheap. Anything local and
  deterministic -- the kind of task a benchmark can ship -- invites the same
  move. Where experiments are expensive by nature (a long build, a deploy,
  an external system, a flaky or slow environment, a person to ask), the
  argument for a package is stronger, and this harness cannot stage that.

### The answer to the question

> When a long coding task is interrupted after its session has learned things
> that are expensive to learn again and that the repository does not show,
> does the package make the task cheaper to finish?

Not tested, because in two honest attempts the situation did not arise: a
capable agent finished a deliberately staged debugging task in two to three
minutes, and turned each slow experiment into a fast one of its own. With
the recovery pilot's result for short tasks, the evidence is that, for
local, deterministic coding tasks and this class of agent, there is little
for a package to save. What the package does well -- recording ruled-out
causes with their evidence -- is real, and it would matter where re-deriving
them is expensive by nature, which is outside what this harness can stage.

Limits: one model at one effort, one task family, two sessions. A weaker
or cheaper model might leave a window where this one did not; that would
be a test of a different agent, not a repair of this one.
