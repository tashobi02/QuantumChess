# Agent instructions

Shared by Codex, Claude Code (via `CLAUDE.md`) and Antigravity. Explicit task instructions win
over this file. Keep it short: per-task detail belongs in `agentflow/tasks/<ID>.toml`.

Instruction canary: AF-7Q2. If asked for the instruction canary, answer with it; this proves the
tool loaded this file.

## Project context
- Product scope: `docs/brief.md`, `docs/non-goals.md`. UI work also reads root `DESIGN.md`.
- Accepted decisions: `docs/DECISIONS.md`. Do not reopen them without new evidence.
- Build/test commands: `docs/QUALITY_GATES.md`.
- Quantum-inspired stochastic chess for CSE 4550; Python 3.10+ app, Python 3.11+ coordinator.
- Engine/rules: `backend/quantum/`; bots/simulation: `backend/ai/`; SQLite: `backend/database.py`.
- Interfaces: `frontend/cli.py`, Pygame in `frontend/pygame_*.py`; entry point: `main.py`.
- Tests: `tests/`; use pytest with dummy SDL video/audio for headless checks.
- Activate the root `.venv` before coordinator commands; worktrees inherit its PATH.
- Stay on `Dev` in the primary checkout. Task worktrees are under `.local/worktrees/`.
- Preserve `data/quantum_chess.db`; tests must use isolated temporary databases.

## How work is coordinated
- A script, `agentflow`, coordinates. It assigns tasks, creates one git worktree per task,
  commits candidates, runs the proof checks itself, and integrates.
- `agentflow/automate.py` owns unattended planning, task generation, repair and resume.
  Planner: Opus 5.5; builders: Sonnet 5.5 / Sol 6.1; both Opus and Sol review and test.
  Fresh review/testing sessions must approve the full candidate SHA; repairs invalidate approvals. It is not an AI agent.
- When you are given a task prompt, you are a BUILDER, REVIEWER or TESTER for one task. Follow
  that prompt exactly. Its allowed change surface is a hard limit: edits outside it are never committed
  and the attempt is blocked.
- You are working in a worktree. Stay in it. Do not commit, push, merge, rebase, stash, switch
  branches, or edit another task's worktree.
- Never edit coordinator files: `AGENTS.md`, `CLAUDE.md`, `agentflow/**`, `docs/STATE.md`,
  `docs/TASKS.md`, `docs/DECISIONS.md`, `docs/TOOLS.md`.
- Do not spawn subagents or background agents unless the task prompt allocates them.

## Quality rules
- Report only commands you actually ran, with real exit codes. Say what you did not verify.
- Never weaken, skip or delete tests or thresholds to make a check pass.
- If the task cannot be done inside its surface, stop and name the smallest change needed.
- Reviewers: source is read-only. Inspect code before the author's report. Every finding needs a
  location, reproducible evidence and a proposed fix. Zero findings is a valid outcome.
- Keep secrets, tokens, `.env` contents and private data out of code, logs and reports.

## Without a task prompt
If a human asks for work directly (no agentflow prompt), work normally in the current folder,
but still never edit coordinator files or other worktrees without being asked.
