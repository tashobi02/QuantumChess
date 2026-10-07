# Quantum Chess automated cleanup

Status: existing academic prototype, preparing behavior-preserving cleanup.
Decision owner: project maintainer. Primary branch: Dev.

Audit the entire repository, identify genuinely unnecessary Python code, and execute up to
four independent low-risk removal tasks in one automated run. Preserve classical and quantum
gameplay, GUI, CLI, public bots, simulation, saved games, replay, analytics and persisted data.

Opus 5.5 plans; Sol 6.1 challenges the plan. Sonnet 5.5 and Sol 6.1 alternate implementation
ownership. Fresh Opus and Sol sessions review each frozen candidate, then fresh sessions of
both test it. Agentflow runs the actual checks and owns bounded repairs, commits and integration.

Success: all required reviews/testing approve the exact candidate, all deterministic checks
pass, writable scope is respected, and final combined checks pass in the integration worktree.
A passing suite alone does not prove code is unused. Missing affected journey evidence blocks
approval. Unsupported/uncertain removals are deferred, not guessed. Model-written shell commands
are not executed; generated tasks use the configured check allowlist.

Inputs: the committed Dev baseline, cleanup-goal.md, actual consumers and existing tests.
Outputs: audit/plan JSON, reviewed task definitions, scoped candidates, four gate reports per
accepted candidate, and a separate integration branch with all records. Game data is user data
and remains outside the cleanup surface. Setup probes verify model availability only.
