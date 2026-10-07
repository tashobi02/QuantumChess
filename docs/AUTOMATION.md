# Automated Quantum Chess cleanup

Run from the primary checkout on **Dev**:

```bash
.venv/bin/python agentflow/automate.py run --prepare
```

This is the complete unattended lifecycle. It makes real model calls using the existing CLI
logins and consumes their quota. The terminal stays attached so you can see progress and
interrupt it with Ctrl+C. No extension clicks or manual handoff files are required.

The first `--prepare` commits the installed workflow setup, shared docs, `.gitignore`, the test
database fixture and VS Code launch tasks on Dev. It stages only these managed setup paths.
Existing staged changes cause a refusal. Application/database edits and `.serena/` are preserved.
The audit uses **committed** Dev source; commit intended application edits before auditing them.

## Role assignments

| Stage | CLI profile | Exact model |
|---|---|---|
| Planner | claude_opus | claude-opus-5-5 |
| Independent plan audit | codex | gpt-6.1-sol |
| Implementation | claude_sonnet / codex, alternating task owners | claude-sonnet-5-5 / gpt-6.1-sol |
| Code review | both claude_opus and codex | Opus 5.5 and Sol 6.1 |
| Testing | both claude_opus and codex, fresh sessions | Opus 5.5 and Sol 6.1 |

The Python coordinator runs deterministic checks itself, commits scoped candidates, records
reports and controls the repair loop. A fresh Sol review of a Sol-built candidate is additional
corroboration; Opus remains the required cross-model reviewer. Source is read-only for planning,
reviews and testing. Claude testers can rerun only the configured check commands; coordinator
logs are the primary execution evidence.

## What one run does

1. Opus maps the entire codebase and proposes up to four low-risk, independent removal tasks.
2. Sol traces consumers and challenges the plan. Fixable plan findings return to Opus for repair.
3. The coordinator validates exact writable paths, pins the reviewed plan digest, generates
   task TOMLs and commits only those task definitions on Dev.
4. Sonnet and Sol alternate task ownership. Each task runs in its own worktree. Tasks execute
   sequentially for predictable recovery; the global cap remains two active model sessions.
5. The coordinator freezes each candidate and runs the configured checks. It also overlays the
   exact candidate characterization tests onto an isolated baseline checkout and runs them there,
   recording source SHAs, test blob IDs, command, exit code and logs. Baseline failure blocks approval.
6. Opus and Sol independently review the exact full commit SHA.
7. Fresh Opus and Sol tester sessions inspect coverage and retained behavior. The coordinator
   reruns the task checks in the frozen testing checkouts before collecting either report.
8. Findings return to the builder. Repairs clear all prior approvals. A successful repair with no
   source edits can reuse the existing candidate after coordinator checks, then repeat all four gates.
9. After four valid approvals per candidate, accepted tasks integrate into
   `integrate/cleanup-<run-id>`. Combined checks run again and all gate records are committed
   in that integration worktree under `docs/agentflow/cleanup-<run-id>/`.

The primary checkout stays on Dev. Cleanup results are not automatically merged into Dev or
pushed. The output is a checked integration branch/worktree ready to inspect.

Cleanup scope is in `agentflow/cleanup-goal.md`; commands/models/limits are in
`agentflow/config.toml`. Automatic tasks are restricted to Python source and relevant test
modules. No tests, data, assets, dependencies, working features or migrations may be removed.
Uncertain/high-risk candidates are deferred. No safe tasks is a successful audit outcome.

## VS Code

Open this project and use **Terminal → Run Task**:

- **Agentflow: automated cleanup** — the complete command above.
- **Agentflow: audit only (Opus + Sol)** — produce a reviewed plan without implementing deletions.
- **Agentflow: status** — show run IDs and task progress.
- **Agentflow: resume run** — enter an existing run ID to continue it.

These tasks launch the CLIs. The installed Claude Code/Codex extensions can be used to inspect
worktrees, but their chat panels do not dispatch this unattended coordinator. Do not run a
second editor agent against a worktree currently assigned to a builder.

## Audit, status and resume

```bash
# Audit and plan without implementing deletions:
.venv/bin/python agentflow/automate.py run --prepare --audit-only --run-id cleanup-audit

# Inspect state while a run is active:
.venv/bin/python agentflow/automate.py status

# Continue the audit into execution, or resume an interrupted run:
.venv/bin/python agentflow/automate.py run --run-id cleanup-audit
```

Plan/report evidence and automation state are under `.git/agentflow/automation/<run-id>/`.
Task evidence is under `.git/agentflow/tasks/<task-id>/`; worktrees are under `.local/worktrees/`.
A complete run is idempotent: resuming it makes no new calls.

Defaults: four proposed tasks, forty model-process calls per run, two repairs per plan/task,
bounded infrastructure retries, 30-minute planning/build timeout, 15-minute review/test timeout,
and 10 minutes per deterministic check. These are process-call and time bounds, not a monetary
spending cap. A BLOCKED run retains its logs and partial work; it does not waive failed gates.
Active processes cannot be recovered until stopped. Existing partial uncommitted builder edits,
quota/auth failures, scope violations, ambiguity or merge conflicts can require intervention.

To stop a task CLI process from another terminal, use `python3 agentflow/agentflow.py stop <ID>`.
For quota/network failures, fix the environment and resume the same run ID. For scope violations
or unresolved ambiguity, inspect the evidence and define a new task/run instead of forcing approval.

## Verification

The initial setup passed 55 project tests. Twenty offline automation integration tests now
exercise the complete lifecycle, all four approvals, test-triggered repair, automatic plan
revision, audit-to-execution resume, stale SHA rejection, edited-plan rejection, status during
an active coordinator lock, protection of pre-existing database edits, and termination of an active model process followed by resume.

Tiny live structured-output probes passed for all three exact requested model profiles. A full
live audit/build/review/test cycle has not been run during setup; the offline agents were scripted.
GUI interaction and performance are not established by headless pytest or model probes. Proposed
deletions affecting uncovered journeys must remain unverified until meaningful evidence exists.

CLI headless/model references: [Claude programmatic usage](https://code.claude.com/docs/en/headless),
[Claude model configuration](https://code.claude.com/docs/en/model-config), and
[GPT-6.1 Sol](https://developers.openai.com/api/docs/models/gpt-6.1-sol).

## Generated tool metadata

Serena tool initialization creates untracked `.serena/` files in worktrees. This local tool
metadata is excluded through both the project ignore file and the shared Git info/exclude,
so older planning/review worktrees also receive the exclusion. Tracked changes inside those
directories still fail source-integrity checks. A read-only violation now names the changed
files and HEAD.

For an older run blocked only by `Read-only plan-review changed the planning checkout`,
the coordinator can recover an already-successful saved approval without another model call:

```bash
.venv/bin/python agentflow/automate.py recover-plan-review --run-id <existing-run-id>
```

Recovery requires clean tracked source, the original HEAD, identical plan context and reviewer
prompt, the configured pinned command, exit zero, and an APPROVED report for the exact baseline.
A failed/rejected reviewer, changed source or changed plan cannot use this recovery.

## Acceptance clarifications after a candidate exists

When a criterion accidentally counts task metadata as a runtime reference, the coordinator
can clarify only the acceptance text, commit it on Dev, and pin that amendment:

```bash
python3 agentflow/agentflow.py amend-task <task-id> --reason "Clarify production-source search scope"
```

The command refuses scope, role, check or criterion-ID changes. It reruns the unchanged checks,
keeps the exact source candidate, records old/new task blobs and the reason, and invalidates
all approvals. Both reviews and both testing gates must pass again under the revised contract.
The explicit task-definition commit in prompts supersedes the older TOML inside the candidate
checkout. Search for absent implementation symbols in main.py and Python files in backend/
and frontend/; task definitions, reports and tests may quote the names without being consumers.

## Missing coordinator evidence after an older run

When a retained candidate was blocked because baseline checks were missing, refresh its evidence:

```bash
.venv/bin/python agentflow/agentflow.py refresh-evidence <task-id> --reason "Run missing baseline characterization"
```

This requires a clean checkout at the exact candidate SHA. It reruns candidate checks and the
exact changed test modules against unchanged baseline source, saves receipts, preserves historical
reports, and clears all approvals. Both reviews and both testing gates must pass again. Test files
named `tests/test_*_characterization.py` trigger baseline execution; criteria explicitly requiring
baseline and candidate runs trigger it for all changed test modules. The builder needs no extra
shell permissions. A failed baseline test remains a real repair requirement.

If earlier repairs were consumed solely by this coordinator defect, `--restore-attempts 2` records
two replacement repair opportunities with the supplied reason. It never grants approval or skips
a check. Resume the same automation run after a successful refresh.
