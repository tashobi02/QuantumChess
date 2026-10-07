# Project state

Updated: 2026-10-07 (Asia/Dhaka).
Current goal: unattended whole-codebase cleanup audit and small behavior-preserving removals.
Primary checkout: Dev. Existing application baseline: e9ecdd83d5fdad2ebdfd8ac0e6308ecc5ec65693.
Role/model policy and automatic lifecycle are configured in agentflow/config.toml.
CLI-help T001 remains an optional trial task; automated cleanup generates its own reviewed tasks.
Visual contract is not applicable until a proposed task affects GUI behavior.

Verification: 55 project tests; 14 offline automation integration tests; all three pinned models
passed tiny live probes. Full live audit/build/review/test behavior is not yet verified.
Application/database edits already present in the primary checkout are preserved. Automation
uses committed Dev application code, never stages user database or .serena changes.

Start and recovery commands: docs/AUTOMATION.md. Live state comes from automate.py status and
agentflow.py status. Uncertain removals remain deferred; blocked runs retain all evidence.
