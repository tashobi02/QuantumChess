# File ownership

| Paths | Owner | Notes |
|---|---|---|
| AGENTS.md, CLAUDE.md, agentflow/**, docs/** | coordinator | Shared configuration, tasks and ledgers |
| .gitignore, requirements.txt | coordinator | Shared setup files; one writer |
| DESIGN.md, frontend/**, assets/** | coordinator | Out of scope for w001 |
| tests/conftest.py | coordinator | Shared temporary database isolation fixture |
| .vscode/tasks.json | coordinator | Launches the same CLI automation from VS Code |
| tests/test_cli_help.py | T001 | Only writable path for the first trial |
| backend/**, main.py, data/**, other tests/** | unassigned | Read-only during T001 |

The task TOML is the enforced change surface. Add independent tasks only after T001 works;
assign non-overlapping writable paths before parallel dispatch.

Generated cleanup task files define exact non-overlapping Python/test paths. Planner/reviewer/tester source is read-only; only the assigned builder changes its task surface.
