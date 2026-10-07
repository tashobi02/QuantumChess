# Dispatch ledger

Live task status is held by agentflow, not by this file:

```bash
python3 agentflow/agentflow.py status
```

Task definitions (owner, reviewer, allowed paths, acceptance criteria, proof checks) live in
`agentflow/tasks/<ID>.toml`. Per-task handoffs and reviews are under `.git/agentflow/tasks/<ID>/`.
`agentflow integrate <wave>` commits the final handoffs, reviews and integration report to
`docs/agentflow/<wave>/` on the integration branch.

Do not maintain a second status table here.
