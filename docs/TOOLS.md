# Tool installation record

Checked 2026-10-07 (Asia/Dhaka) with agentflow doctor. No global tools were installed.

| Tool | Actual version | Scope / result |
|---|---|---|
| Python | 3.13.15 | Project .venv; coordinator requires 3.11+ |
| Git | 2.56.0 | Existing system tool |
| Codex CLI | 0.155.1 | Existing PATH binary; authentication exit 0; configured flags present |
| Claude Code CLI | 2.1.292 | Existing PATH binary; authenticated; configured flags present |
| Antigravity | VS Code extension 1.7.0 | No agy CLI or desktop binary on PATH; manual mode only |
| agentflow | Local installed kit runtime | init and doctor exit 0; simulated demo and self-tests pass |
| pygame | 2.6.1 | Installed into .venv from requirements.txt |
| pytest | 9.1.1 | Installed into .venv; 55 project tests pass |

All three explicit model profiles passed tiny live structured-output probes: claude-opus-5-5,
claude-sonnet-5-5, and gpt-6.1-sol. Full model-driven cleanup execution remains unverified. systemd user scope was unavailable inside the sandbox; memory caps are
not configured. The root .venv is shared through the coordinator's inherited PATH, rather than
copied into each task worktree. Versions above are observations, not new dependency pins.
