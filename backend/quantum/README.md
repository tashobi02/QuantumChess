# Quantum Backend Module Map

This package implements the rule set from `QUANTUM_RULES.md` in isolated components:

- `constants.py`: numeric thresholds (`p_min`, king split threshold, epsilon).
- `models.py`: quantum piece state, move outcome envelope, entanglement and en-passant metadata.
- `board.py`: board container, initial setup, occupancy queries.
- `invariants.py`: conservation checks and global normalization.
- `geometry.py`: pure move-shape and path utilities.
- `entanglement.py`: observation-triggered correlated branch removal rules.
- `engine.py`: operational rule flow:
  - classical / split / merge moves
  - 3-step capture pipeline
  - pass-through branching formulas
  - king/pawn/castling/en-passant/promotion rules
  - king-existence end condition

This engine runs the GUI, the bots and the command line. `backend/engine.py` is the older classical engine, used to replay stored classical games.

