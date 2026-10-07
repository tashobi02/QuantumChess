# Work protocol

1. Coordinator (you) accepts the brief, non-goals and measurable criteria.
2. Write one `agentflow/tasks/<ID>.toml` per task: owner, a *different* reviewer, inputs,
   allowed paths, acceptance criteria and deterministic checks. Commit them in the base.
3. Commit shared contracts, fixtures and the `DESIGN.md` baseline before parallel tasks start.
4. `agentflow start <ID>` creates the task's branch and worktree from the pinned base.
5. `agentflow dispatch <ID>`: the builder edits; agentflow commits, checks scope, runs the
   checks itself and writes the handoff.
6. `agentflow review <ID>`: a different tool reviews the frozen SHA in a fresh, read-only
   checkout. A REVISE verdict feeds its findings into the next attempt.
7. The repair budget is 1 build plus 2 repairs by default; once exhausted, the task is BLOCKED
   and you decide what happens.
8. `agentflow integrate <wave>` merges only reviewed SHAs into `integrate/<wave>`, reruns every
   check and records the outcome. You merge to your base branch and push yourself.

## Status vocabulary

| Status | Meaning |
|---|---|
| UNSTARTED | Task file exists; no worktree yet |
| READY | Worktree exists; can be dispatched |
| BUILDING | A builder run (CLI or manual session) is open |
| READY_FOR_REVIEW | Candidate committed and frozen; all checks passed |
| REVIEWING | An independent review is open |
| REVISE | Checks failed or reviewer requested changes; budget remains |
| BLOCKED | Scope violation, budget exhausted, reviewer BLOCKED, or repeated infra failure: human decision |
| ACCEPTED | A different tool APPROVED this exact SHA, and its checks passed |
| INTEGRATED | Merged with the rest of the wave; integrated checks passed at a recorded SHA |

APPROVED applies to one SHA only. Any new commit needs a new review.
