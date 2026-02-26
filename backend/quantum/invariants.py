"""Probability invariants and normalization utilities."""

from __future__ import annotations

from typing import Iterable, List, Tuple

from backend.quantum.constants import EPSILON, MIN_BRANCH_PROBABILITY
from backend.quantum.exceptions import QuantumRuleError
from backend.quantum.models import QuantumPiece
from backend.state import Position


def _is_close(value: float, target: float, tolerance: float = EPSILON) -> bool:
    return abs(value - target) <= tolerance


def ensure_probability_range(probability: float) -> None:
    """Ensure a probability value is in [0, 1] with small tolerance."""
    if probability < -EPSILON or probability > 1.0 + EPSILON:
        raise QuantumRuleError(f"Probability out of range: {probability:.6f}")


def ensure_piece_conservation(piece: QuantumPiece) -> None:
    """Enforce per-piece conservation (sum=1 for living pieces, 0 for eliminated pieces)."""
    total = piece.existence_probability()
    ensure_probability_range(total)
    if piece.is_eliminated():
        if not _is_close(total, 0.0):
            raise QuantumRuleError(
                f"Eliminated piece {piece.piece_id} must have 0 total probability, got {total:.6f}"
            )
        return
    if not _is_close(total, 1.0):
        raise QuantumRuleError(
            f"Conservation violated for {piece.piece_id}: expected 1.0, got {total:.6f}"
        )


def ensure_minimum_branch_probabilities(
    piece: QuantumPiece, minimum: float = MIN_BRANCH_PROBABILITY
) -> None:
    """Verify all non-zero branches of a living piece respect the minimum threshold."""
    if piece.is_eliminated():
        return
    for square, probability in piece.branches.items():
        if probability <= EPSILON:
            raise QuantumRuleError(
                f"Non-positive branch probability for {piece.piece_id} at {square.to_algebraic()}"
            )
        if probability + EPSILON < minimum:
            raise QuantumRuleError(
                f"Branch below minimum for {piece.piece_id} at {square.to_algebraic()}: "
                f"{probability:.6f} < {minimum:.6f}"
            )


def validate_piece(piece: QuantumPiece, minimum: float = MIN_BRANCH_PROBABILITY) -> None:
    """Run all consistency checks for one piece."""
    ensure_piece_conservation(piece)
    ensure_minimum_branch_probabilities(piece, minimum=minimum)


def normalize_piece(piece: QuantumPiece) -> None:
    """Rescale remaining branches so their total equals 1.0."""
    if piece.is_eliminated():
        return
    total = piece.existence_probability()
    if _is_close(total, 1.0):
        return
    if total <= EPSILON:
        piece.branches = {}
        return
    piece.branches = {square: probability / total for square, probability in piece.branches.items()}


def remove_branch_and_normalize(piece: QuantumPiece, square: Position) -> float:
    """Remove one branch and globally normalize the remaining branches.

    Returns:
        The removed branch probability (0 when no branch existed at that square).
    """
    removed = piece.remove_square(square)
    if removed <= EPSILON:
        return 0.0
    if piece.is_eliminated():
        return removed
    normalize_piece(piece)
    return removed


def check_new_branch_probabilities(
    branches: Iterable[Tuple[Position, float]], minimum: float = MIN_BRANCH_PROBABILITY
) -> None:
    """Validate prospective branch probabilities before mutating state."""
    failing: List[str] = []
    for square, probability in branches:
        if probability + EPSILON < minimum:
            failing.append(f"{square.to_algebraic()}={probability:.6f}")
    if failing:
        raise QuantumRuleError(
            f"Operation would create branch(es) below minimum {minimum:.6f}: {', '.join(failing)}"
        )

