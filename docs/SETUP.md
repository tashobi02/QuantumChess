# Quantum Chess setup

The project uses .venv and remains on Dev. Start the application with:

```bash
source .venv/bin/activate
python main.py
```

Dependencies are installed; all 55 project tests pass with dummy SDL video/audio. GUI
interaction was not manually verified. The pytest database singleton is isolated by
tests/conftest.py. Existing user database edits are preserved.

For the unattended multi-model workflow, use [AUTOMATION.md](AUTOMATION.md). It replaces the
initial manual CLI-help trial instructions. The workflow kit remains ignored; installed
runtime and shared documents are versioned when prepare runs.

Verification logs are under .local/: automation-tests.log, automation-doctor.log and
model-probe-{opus,sonnet,codex}.log. The initial offline kit demo and its evidence also remain
under .local/agentflow-demo-20261007*.
