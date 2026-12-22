"""Seeded randomized fuzz tests for quantum rule invariants."""

from __future__ import annotations

import random
import sys
from pathlib import Path
from typing import Optional

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from backend.ai.actions import apply_action, enumerate_legal_actions
from backend.quantum.engine import QuantumChessEngine
from backend.quantum.invariants import validate_piece

REGRESSION_SEEDS = (100006, 200001, 300003)
ADDITIONAL_SEEDS = (100001, 200002, 300001)


def _expected_capture_defender_id(engine: QuantumChessEngine, action) -> Optional[str]:
    if not action.is_capture:
        return None
    attacker = engine.board.get_piece(action.piece_id)
    if attacker is None:
        return None
    if engine._is_en_passant_capture(attacker, action.source, action.target):
        return engine.board.en_passant.pawn_piece_id
    return engine.preferred_defender_id(attacker.color, action.target)


def _play_seeded_game(seed: int, *, max_plies: int = 160) -> int:
    rng = random.Random(seed)
    engine = QuantumChessEngine(seed=seed, _record_history=False)
    plies_played = 0

    for ply in range(max_plies):
        if engine.board.winner:
            break
        actions = enumerate_legal_actions(engine)
        if not actions:
            break

        quantum = [a for a in actions if a.action_kind.value != "regular"]
        captures = [a for a in actions if a.is_capture]
        r = rng.random()
        action = rng.choice(
            quantum if quantum and r < 0.35 else captures if captures and r < 0.6 else actions
        )

        before = {k: dict(p.branches) for k, p in engine.board.pieces.items()}
        expected_defender_id = _expected_capture_defender_id(engine, action)

        outcome = apply_action(engine, action)
        assert outcome.success, (
            f"seed={seed} ply={ply} action={action} failed: {outcome.message}"
        )
        plies_played += 1

        for piece in engine.board.pieces.values():
            validate_piece(piece)

        for piece_id, prev_branches in before.items():
            if not prev_branches:
                continue
            current = engine.board.get_piece(piece_id)
            if current is not None and current.branches:
                continue

            if outcome.promoted_piece_id is not None and piece_id == action.piece_id:
                promoted = engine.board.get_piece(outcome.promoted_piece_id)
                assert promoted is not None and promoted.branches, (
                    f"seed={seed} ply={ply}: promotion target {outcome.promoted_piece_id} missing"
                )
                continue

            if (
                action.is_capture
                and outcome.capture_succeeded is True
                and piece_id == expected_defender_id
            ):
                continue

            raise AssertionError(
                f"seed={seed} ply={ply}: piece {piece_id} lost without capture on "
                f"{action.source.to_algebraic()}->{action.target.to_algebraic()} "
                f"(is_capture={action.is_capture}, capture_succeeded={outcome.capture_succeeded}, "
                f"expected_defender={expected_defender_id}, events={outcome.events})"
            )

    assert plies_played > 0
    return plies_played


def test_fuzz_regression_seed_100006() -> None:
    _play_seeded_game(100006)


def test_fuzz_regression_seed_200001() -> None:
    _play_seeded_game(200001)


def test_fuzz_regression_seed_300003() -> None:
    _play_seeded_game(300003)


def test_fuzz_additional_seeds() -> None:
    for seed in ADDITIONAL_SEEDS:
        _play_seeded_game(seed)
