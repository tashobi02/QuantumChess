# Review Cr20261007065042_01 #7 — APPROVED

**Reviewer:** claude_opus (cli) · **Builder:** claude_sonnet
**Base:** `3d4cb549197403b55a9a123d4090f9759e53216b` · **Candidate inspected:** `853ae354941b2c19c3dfaa17c3171e16f15caab6`
**Resulting status:** READY_FOR_REVIEW

## Coordinator notes
- none

## Criterion outcomes
| Criterion | Outcome | Evidence |
|---|---|---|
| AC1 | verified | diff.patch has exactly three hunks in backend/ai/controllers.py, and they only delete lines: _score_my_action (old 258-271), _three_ply_score plus _best_counter_score (old 333-464), and HybridBotController._anti_repetition_adjustment plus one trailing blank line (old 1168-1181). No lines were added. Grep of the candidate file finds no remaining definition or call of the three HeuristicV2 methods. The only _anti_repetition_adjustment definitions and calls left are controllers.py:350/353 (HeuristicV2, returns -1.8 at :364) and :717/:720 (MCTS). HybridBotController (controllers.py:920-1019) never calls the method and has no subclasses (grep for 'HybridBotController)' finds nothing). The import block (controllers.py:5-21) is unchanged, and every import is still used. For example, live_branch_count and expected_capture_value are still used in HeuristicBotController at :118/:121. Dataclass fields at :159-167, choose_action, _two_ply_score, _reply_priority, _root_priority, the catalog and build_controller are untouched. |
| AC2 | verified | tests/test_controller_cleanup_characterization.py covers all four parts. (a) :62-73 builds two heuristic_v2 controllers with seed=11 and move_time_limit_ms=None on a small fixed position (white king e1, pawn e2; black king e8, pawn d3). It asserts both return the same action and chosen_score, and that search_mode is 'maximin_2ply'. (b) :76-94 is parametrised over HeuristicV2 (-1.8) and MCTS (-0.9). It checks the penalty for an immediate reversal, and 0.0 when there is no previous move, for a different target, a different piece, a capture action, or a capture as the previous move. (c) :97-113 passes all five tuning kwargs and asserts they are stored. (d) :116-120 is parametrised over every CONTROLLER_CATALOG key. Coordinator evidence: baseline-checks.json ran test blob 3c4a8565cb7517afab289cd7331f15858fcd9515 (the same blob index shown in diff.patch) against baseline 3d4cb549 for candidate 853ae354, with exit 0 and '11 passed' (1 + 2 + 1 + 7 tests = 11, as expected). On the candidate, gate1 ran the full test suite, which includes this file: exit 0, 66 passed. |
| AC3 | verified | diff.patch does not touch tests/test_ai_simulation.py. test_heuristic_v2_matches_strict_maximin (:296) and test_hybrid_v1_prefers_promotion (:457) still exist. gate1 ran the full test suite on the candidate: exit 0, 66 passed. |
| AC4 | verified | From checks.json (run by agentflow): gate1 full pytest with dummy SDL, exit 0, 66 passed. gate2 compileall of main.py, backend and frontend, exit 0. gate3 'python3 main.py --cli --help', exit 0, help output shows botmatch and simulate. gate4 'python3 main.py --cli simulate --help', exit 0. |
| AC5 | verified | A repo-wide Grep for _score_my_action|_three_ply_score|_best_counter_score (excluding .agentflow-run) matches only agentflow/tasks/Cr20261007065042_01.toml, which is coordinator metadata. Nothing matches in main.py, backend/ or frontend/. |

## Findings
| ID | Severity | Location | Evidence | Proposed fix |
|---|---|---|---|---|
| - | - | - | none | - |

## Coverage / limitations
I read the full diff.patch, the whole new test file, controllers.py lines 1-370 (all of HeuristicV2) and 915-1163 (all of HybridBotController, the catalog and build_controller), plus Grep results for imports, method call sites and time/RNG uses across the whole file. I ran repo-wide Greps for the removed names, for HybridBotController subclasses and for getattr references. I checked that the two required tests still exist in tests/test_ai_simulation.py. I checked the SHAs, test blob, exit codes and pass counts in checks.json and baseline-checks.json. I read author_report.json last.
- No Bash tool in this session: I did not run pytest, compileall or the CLI gates myself. AC2-AC4 rest on agentflow's receipts in checks.json and baseline-checks.json; I did not open the log files they point to.
- No Write tool in this session, so .agentflow-run/result.json was not written. This JSON is returned only as the final message.
- The determinism test (AC2a) compares two runs on the same build, not baseline against candidate. Behavioural equivalence across the change rests on the static fact that the removed methods were never called, plus the existing test_heuristic_v2_matches_strict_maximin.
