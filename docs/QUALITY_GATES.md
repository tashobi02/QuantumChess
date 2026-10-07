# Quality gates

From the primary checkout, activate `.venv` first: `source .venv/bin/activate`.
Run agentflow from the project root; spawned worktrees inherit the activated PATH.
Python 3.11+ is required for the coordinator. All commands below return nonzero on failure.

| Gate | Command | Expected result |
|---|---|---|
| Dependencies | `python3 -m pip check` | No broken requirements |
| Syntax | `python3 -m compileall -q main.py backend frontend` | Exit 0 |
| Domain, database, assets, AI | `SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy python3 -m pytest -q tests` | All collected tests pass |
| CLI help | `python3 main.py --cli --help` | Exit 0, commands listed |
| Simulation options | `python3 main.py --cli simulate --help` | Exit 0, heuristic_v2 and simulation options shown |
| Automation regression | `python3 -m unittest discover -s agentflow/tests -v` | All offline integration checks pass |
| Workflow/tool configuration | `python3 agentflow/agentflow.py doctor` | Supported CLI flags and auth; report unavailable optional tools |

No package build or type checker is configured in this repository; do not claim those checks.
UI/accessibility/visual review is not applicable to workflow setup. For cleanup tasks affecting GUI paths, actual journey evidence is required before approval. An interactive GUI
launch and resize check remain manual for future UI work; dummy SDL is not visual verification.
Help checks must not run stored simulations or write `data/quantum_chess.db`.

Record actual command exits, versions, candidate SHA and log locations. Setup evidence is in
`docs/SETUP.md` and `.local/`; task evidence is in `.git/agentflow/tasks/T001/` and integrated
reports in `docs/agentflow/w001/`. Never weaken assertions to hide baseline failures.

Every generated cleanup task needs both Opus/Sol code review and both Opus/Sol testing receipts for the full candidate SHA. Tester checks are rerun by the coordinator in the frozen checkout. Repair invalidates all previous approvals.
