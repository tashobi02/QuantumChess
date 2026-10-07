# Task definitions

One TOML file per task: `agentflow/tasks/<ID>.toml`. Commit it in the task's base before
`agentflow start <ID>`; agentflow pins the file's blob SHA into every handoff.

```toml
id = "T001"
wave = "w001"                    # tasks integrated together
objective = "Implement slugify() in textkit/slug.py"
owner = "codex"                  # builder (agent name from agentflow/config.toml)
reviewer = "claude"              # must differ from owner unless allow_same_tool_review = true
base = "main"                    # optional; a dependent task uses the integration branch
depends_on = []                  # IDs that must be ACCEPTED and contained in base
inputs = ["AGENTS.md", "docs/brief.md"]                     # pinned at base; listed in prompt + handoff
allowed_paths = ["textkit/slug.py", "tests/test_slug.py"]   # fnmatch globs; everything else read-only
outputs = ["textkit/slug.py"]

[[acceptance]]
id = "AC1"
text = "slugify('Hello, World!') == 'hello-world'"

[[checks]]                        # run by agentflow itself; agent claims are never evidence
id = "unit"
cmd = "python3 -m unittest -q tests.test_slug"
covers = ["AC1"]
```

Rules agentflow enforces:
- Two active tasks in the same wave cannot share a writable path (`start` refuses).
- `allowed_paths` may not include coordinator files (`AGENTS.md`, `CLAUDE.md`, `agentflow/**`,
  central `docs/` ledgers).
- Any edit outside `allowed_paths` blocks the attempt without committing it.
- A criterion that no passing check covers is listed as **unverified** in the handoff; only the
  independent reviewer can then verify it.
- Generated files that are not in `.gitignore` count as edits. Ignore build output first.
