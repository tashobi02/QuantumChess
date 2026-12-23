# Quantum Chess Tests

The tests use `pytest`, which `pip install -r requirements.txt` installs. Run these from the project root.

## Run

```bash
python -m pytest -q tests          # the whole suite
python tests/run_tests.py          # the same, through the small wrapper
python tests/run_tests.py database # one suite: database, assets, ai or quantumdb
python -m pytest -q tests/test_cli.py
python -m pytest -q tests -k replay
```

## What is covered

| Files | Area |
| --- | --- |
| `test_quantum_rules_engine.py`, `test_quantum_fuzz.py` | Quantum rules, including random games |
| `test_engine_special_moves.py` | Classical engine used for replays |
| `test_ai_simulation.py`, `test_actions_equivalence.py` | Bots, legal actions and match runner |
| `test_*_characterization.py` | Behaviour that code cleanups must keep |
| `test_database.py`, `test_quantum_database.py` | Stored games, matches and statistics |
| `test_cli.py` | `main.py` and database viewer commands |
| `test_gui_logic.py` | Pygame screens |
| `test_ui.py` | Contrast, fonts, wording, board marks, keyboard, wheel, help sheet and result dialog |
| `test_replay_and_limits.py` | Replay screens, move time limits, SplitMind and viewer listings |
| `test_assets.py` | Images, sounds and fallbacks |

## Good to know

- Each test gets its own temporary database (`conftest.py`), so `data/quantum_chess.db` is not touched.
- Screen tests use SDL's dummy drivers, so no window opens and no display is needed.
- Some tests check time limits. They can fail on a very busy machine; run them again on their own.

## Adding a test

Create `tests/test_<topic>.py` with `test_...` functions that `assert` what they expect. `pytest` finds it by name; nothing needs to be registered.

Manual check of window resizing, not part of the suite: `python scripts/resize_check.py`.
