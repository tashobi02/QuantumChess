# Accepted decisions

| Date | Decision | Reason / consequence |
|---|---|---|
| 2026-10-07 | Keep primary checkout and task base on Dev | Explicit user instruction; no switch or merge into main |
| 2026-10-07 | Use project-local .venv and .local/worktrees | Keep dependencies and generated work inside the project |
| 2026-10-07 | Keep copied kit ignored; version installed runtime | Preserve existing .gitignore choice; runtime is self-contained |
| 2026-10-07 | Two concurrent runs; Codex builder, Claude reviewer | Kit recommendation for first trial; independent review |
| 2026-10-07 | First task adds CLI help tests only | Small useful change with no chess or database behavior changes |
| 2026-10-07 | Offline demo during setup; no real model dispatch | Demonstrates repair/review/integration without model quota |
| 2026-10-07 | Isolate the pytest database singleton with an autouse fixture | Baseline tests passed but initialized the tracked database before replacing engine.db; prevents out-of-scope database edits |
| 2026-10-07 | Automate the lifecycle through headless CLIs, launched from terminal or VS Code tasks | User requested unattended planning, implementation, review and testing; replaces manual trial lifecycle |
| 2026-10-07 | Planner Opus 5.5; builders Sonnet 5.5 / Sol 6.1; reviewers and testers both Opus and Sol | User-selected models; explicit CLI model IDs; fresh sessions and four exact-SHA approvals; supersedes initial single reviewer decision |
| 2026-10-07 | Audit entire repository; execute at most four low-risk removal tasks per run | Preserve working features; defer uncertain/large changes; supersedes CLI-help task as primary goal |
| 2026-10-07 | Alternate task owners and run tasks sequentially | Avoid overlapping edits and simplify recovery; two-session global cap still applies |
| 2026-10-07 | Automatic setup/task/candidate/report commits; integration in separate worktree | Necessary for pinned worktree inputs; no automatic merge into Dev or push |
| 2026-10-07 | Three tiny live model probes permitted during setup | User requested working CLI automation; all requested profiles passed; a full live cleanup run is not setup verification |
| 2026-10-07 | Clarify generated AC5 absence checks to production Python source, excluding quoted task/report/test metadata | Codex verified candidate behavior but blocked the literal repo-wide grep because the criterion matched itself; all approvals must be repeated after this contract clarification |
| 2026-12-22 | D1-A: harden the one-way entanglement links instead of storing whole-board states | Matches exact probabilities in more cases and keeps old snapshots readable; observing the moving piece still does not fully update the blocker, so some impossible squares stay possible |
| 2026-12-22 | D2-A: retire the unreachable classical play screens and serializers | Keep `ChessEngine`, stored games, `saved_games` and classical replay; three old games stay incomplete because their moves were never stored |
| 2026-12-22 | D3-B: list stored quantum matches and replay them from their stored positions | Replay is read-only and never checks old positions against today's rules |
| 2026-12-22 | D4-A: remove the MCTS, Hybrid and `heuristic_v1` bots, seven unused packages and unused assets | MCTS and Hybrid could not be selected; MCTS picked the opponent's worst reply and Hybrid ignored its MCTS result; `heuristic_v2` had replaced `heuristic_v1`; `random_v1` stays, and stored results of removed bots stay listed |
| 2026-12-22 | D5-A: restore `agentflow/`, repair the 26 moved worktrees, stop tracking `data/quantum_chess.db` | The file stays on disk but is no longer in Git, so it needs its own backups; checking out an older commit that still tracks it can overwrite or remove it, and merging or pulling the commit that untracks it deletes an unchanged copy |
