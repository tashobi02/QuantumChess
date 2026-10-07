# Cleanup goal

Audit the entire Quantum Chess repository and remove genuinely unnecessary Python code in
small, behavior-preserving tasks. Keep classical and quantum gameplay, the Pygame GUI, CLI,
public bot modes, simulation, saved games, replay and analytics working. Preserve the tracked
SQLite database and existing test assertions. Find unreachable code, obsolete private helpers
and redundant implementation fragments only when actual consumers have been traced.

Start with up to four low-risk, independent tasks. Alternate Sonnet 5.5 and Sol 6.1 as owners.
Require Opus 5.5 and Sol 6.1 review, then fresh testing sessions from both, on each exact commit.
The coordinator runs all project tests, syntax checks and CLI help checks. Missing GUI or
save/replay verification is a gap if the proposed deletion affects those paths.

Do not retire working features, alter chess rules, redesign the GUI, remove tests, change
schema/data, remove assets, or edit requirements. Defer uncertain and high-risk candidates.
Integrate accepted tasks into a separate cleanup branch/worktree; keep the primary checkout
on Dev. Do not push or automatically merge cleanup results into Dev.
